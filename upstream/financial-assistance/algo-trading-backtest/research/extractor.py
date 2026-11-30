"""Factor Research — LLM extraction from paper text

Calls our existing LLM router (`signals/agents/llm_router.py`) to extract
a structured `Factor` record from a paper's cleaned text. The router tries
opencode CLI → OpenAI-compat → SiliconFlow → OpenRouter, logs to
`llm_calls` MongoDB, and enforces `LLM_DAILY_COST_CAP_USD`.

This is the analog of upstream's `quantmind.flows.paper_flow` agent call,
deliberately implemented without the OpenAI Agents SDK dependency.

Constraints:
  - One paper = one Factor (multi-factor papers are summarized in the
    `methodology` field; we keep the schema flat for v1)
  - LLM call cap per refresh: `FACTOR_RESEARCH_LLM_MAX_PER_RUN` (default 8)
  - Failure modes logged but never raised — caller decides what to skip
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from typing import Optional

from pydantic import ValidationError

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from db.log_setup import get_logger

log = get_logger(__name__)

FACTOR_RESEARCH_LLM_MAX_PER_RUN = int(os.getenv("FACTOR_RESEARCH_LLM_MAX_PER_RUN", "8"))
FACTOR_RESEARCH_TEXT_MAX_CHARS = int(os.getenv("FACTOR_RESEARCH_TEXT_MAX_CHARS", "12000"))

EXTRACTION_SYSTEM_PROMPT = """You are a quantitative-finance research analyst. You will be given the cleaned text of an arXiv paper. Extract ONE primary factor/strategy the paper proposes or analyzes, into a strict JSON schema.

Output ONLY valid JSON — no markdown, no preamble, no explanation, no trailing text. The JSON must parse cleanly with json.loads()."""

EXTRACTION_USER_TEMPLATE = """Paper metadata:
- arxiv_id: {arxiv_id}
- title: {title}
- authors: {authors}
- primary_category: {primary_category}
- published_at: {published_at}
- abstract: {abstract}

Paper text (truncated to {max_chars} chars):
{paper_text}

=== EXTRACTION SCHEMA (exact JSON) ===
{{
  "summary": "1-2 sentence summary of what the paper does, in plain English",
  "methodology": "1-2 sentence description of the data, method, and test design",
  "key_findings": ["list of 2-4 key results, each a single sentence with numbers if reported (e.g. 'Sharpe 1.2 over 1990-2020', 'alpha decays after 6 months')"],
  "limitations": ["list of 1-3 explicit limitations the paper itself notes, OR limitations visible from methodology (e.g. 'survivorship bias in Russell 1000', 'transaction costs ignored')"],
  "asset_classes": ["list of asset classes the paper targets: equity_us / equity_global / fx / rates / credit / commodity / multi"],
  "factor": {{
    "name": "concise name (e.g. 'Cross-sectional momentum (12-1)', 'Quality-minus-junk', 'Term-structure carry')",
    "category": "ONE OF: momentum | value | quality | volatility | carry | liquidity | growth | macro | sentiment | other",
    "signal_construction": "ONE-LINE ≤200 chars describing how the signal is built (e.g. 'Long top decile by 12mo return ex last 1mo, short bottom decile, monthly rebalance')",
    "asset_class": "ONE OF: equity_us | equity_global | fx | rates | credit | commodity | multi | other",
    "universe": "e.g. 'Russell 1000', 'S&P 500', 'US Treasuries', 'Global equities (23 countries)'",
    "reported_sharpe": number OR null,
    "reported_alpha_bps": number OR null,
    "reported_period": "e.g. '1990-2020' OR null",
    "lookback_days": number OR null,
    "holding_days": number OR null,
    "regime_notes": "1 sentence on regime applicability (e.g. 'Performs in low-vol regimes; degrades in 2008-style stress'). Empty string if paper does not discuss.",
    "confidence": "0.0-1.0 — your confidence that this factor is robust and reproducible, given methodology rigor",
    "decay_months": "integer — estimated half-life of the edge in months, default 24"
  }}
}}

Strict rules:
- Use ONLY information in the paper text. Unknown fields become null (numbers) or "" (strings).
- If the paper does NOT propose a tradable factor (pure theory, review, econometric only), set "factor" to null and explain briefly in summary.
- No fabrication. If a number is not reported, null — do not invent.
- Output must parse with json.loads() with no trailing commas or comments."""


def _extract_json_from_text(text: str) -> Optional[str]:
    """Find a JSON object inside LLM response text. Mirrors debate._extract_json.

    Tries (in order): direct parse, first-{ to last-}, ```json``` fenced block.
    """
    if not text:
        return None
    text = text.strip()

    # 1. Direct
    if text.startswith("{") and text.endswith("}"):
        try:
            json.loads(text)
            return text
        except json.JSONDecodeError:
            pass

    # 2. First { to last }
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        candidate = text[start:end + 1]
        try:
            json.loads(candidate)
            return candidate
        except json.JSONDecodeError:
            pass

    # 3. Code-fenced
    import re
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    if m:
        try:
            json.loads(m.group(1))
            return m.group(1)
        except json.JSONDecodeError:
            pass

    return None


def extract_factor_from_paper(
    paper_card: dict,
    *,
    llm_calls_made: list[int] = None,
    timeout: int = 90,
) -> Optional[dict]:
    """Extract a `Factor` dict from a paper_card (raw_text already populated).

    Returns a dict matching the `Factor` Pydantic schema (or None on failure).
    The caller is responsible for persisting the result.

    Args:
        paper_card: dict with keys: arxiv_id, title, authors, abstract,
            primary_category, published_at, raw_text, ...
        llm_calls_made: optional list with one int (mutated in place) — for
            budget tracking across batch calls. Defaults to a fresh list.
        timeout: per-provider LLM timeout in seconds.

    The returned dict has `arxiv_id` already merged in (the LLM does not
    supply it; we attach it from the paper_card).
    """
    if llm_calls_made is None:
        llm_calls_made = [0]
    if llm_calls_made[0] >= FACTOR_RESEARCH_LLM_MAX_PER_RUN:
        log.info(f"LLM cap ({FACTOR_RESEARCH_LLM_MAX_PER_RUN}) hit; skipping {paper_card.get('arxiv_id')}")
        return None

    raw_text = (paper_card.get("raw_text") or "").strip()
    if not raw_text:
        log.debug(f"No raw_text for {paper_card.get('arxiv_id')}; cannot extract")
        return None

    truncated = raw_text[:FACTOR_RESEARCH_TEXT_MAX_CHARS]
    user_prompt = EXTRACTION_USER_TEMPLATE.format(
        arxiv_id=paper_card.get("arxiv_id", "unknown"),
        title=(paper_card.get("title") or "")[:200],
        authors=", ".join((paper_card.get("authors") or [])[:5]),
        primary_category=paper_card.get("primary_category") or "unknown",
        published_at=paper_card.get("published_at") or "unknown",
        abstract=(paper_card.get("abstract") or "")[:1500],
        paper_text=truncated,
        max_chars=FACTOR_RESEARCH_TEXT_MAX_CHARS,
    )

    try:
        from signals.agents.llm_router import call_llm
        full_prompt = f"{EXTRACTION_SYSTEM_PROMPT}\n\n{user_prompt}"
        llm_calls_made[0] += 1
        raw = call_llm(full_prompt, agent="factor_research", timeout=timeout)
    except Exception as e:
        log.warning(f"LLM call failed for {paper_card.get('arxiv_id')}: {e}")
        return None

    if not raw:
        log.warning(f"LLM returned empty for {paper_card.get('arxiv_id')}")
        return None

    json_str = _extract_json_from_text(raw)
    if not json_str:
        log.warning(f"Could not extract JSON from factor response for {paper_card.get('arxiv_id')}")
        return None

    try:
        parsed = json.loads(json_str)
    except json.JSONDecodeError as e:
        log.warning(f"Factor JSON parse failed for {paper_card.get('arxiv_id')}: {e}")
        return None

    factor = parsed.get("factor")
    if not factor or not isinstance(factor, dict):
        # Pure theory / review — record summary but no factor
        return {
            "arxiv_id": paper_card.get("arxiv_id"),
            "name": "(no tradable factor)",
            "category": "other",
            "signal_construction": "",
            "asset_class": "other",
            "universe": "",
            "reported_sharpe": None,
            "reported_alpha_bps": None,
            "reported_period": None,
            "lookback_days": None,
            "holding_days": None,
            "regime_notes": parsed.get("summary", ""),
            "confidence": 0.0,
            "decay_months": 0,
            "extracted_at": datetime.now(timezone.utc).isoformat(),
            "extraction_model": "llm_router",
            # paper-level fields stored alongside (not in Factor schema, but
            # useful for callers writing back to PaperCard)
            "_paper_summary": parsed.get("summary"),
            "_paper_methodology": parsed.get("methodology"),
            "_paper_key_findings": parsed.get("key_findings", []),
            "_paper_limitations": parsed.get("limitations", []),
            "_paper_asset_classes": parsed.get("asset_classes", []),
        }

    # Build the Factor dict, merging paper-level fields
    out = {
        "arxiv_id": paper_card.get("arxiv_id"),
        "name": str(factor.get("name", "")).strip()[:200],
        "category": str(factor.get("category", "other")).strip().lower(),
        "signal_construction": str(factor.get("signal_construction", "")).strip()[:300],
        "asset_class": str(factor.get("asset_class", "other")).strip().lower(),
        "universe": str(factor.get("universe", "")).strip()[:200],
        "reported_sharpe": _safe_float(factor.get("reported_sharpe")),
        "reported_alpha_bps": _safe_float(factor.get("reported_alpha_bps")),
        "reported_period": str(factor.get("reported_period") or "").strip()[:50] or None,
        "lookback_days": _safe_int(factor.get("lookback_days")),
        "holding_days": _safe_int(factor.get("holding_days")),
        "regime_notes": str(factor.get("regime_notes", "")).strip()[:500],
        "confidence": max(0.0, min(1.0, _safe_float(factor.get("confidence"), 0.5) or 0.5)),
        "decay_months": max(1, _safe_int(factor.get("decay_months"), 24) or 24),
        "extracted_at": datetime.now(timezone.utc).isoformat(),
        "extraction_model": "llm_router",
        # paper-level sidecar for storage writeback
        "_paper_summary": parsed.get("summary"),
        "_paper_methodology": parsed.get("methodology"),
        "_paper_key_findings": parsed.get("key_findings", []),
        "_paper_limitations": parsed.get("limitations", []),
        "_paper_asset_classes": parsed.get("asset_classes", []),
    }
    return out


def _safe_float(x, default=None):
    if x is None or x == "" or x == "null":
        return default
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def _safe_int(x, default=None):
    if x is None or x == "" or x == "null":
        return default
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return default


def format_factors_for_debate(factors: list[dict], sector: str = "", style: str = "") -> str:
    """Compact one-line-per-factor summary for the debate prompt.

    Args:
        factors: list of Factor dicts (already filtered to relevant set)
        sector: optional sector hint (e.g. "technology") for the header
        style: optional style hint (e.g. "momentum") for the header

    Returns a single string suitable for prompt injection. If no factors
    are relevant, returns "Factor research: no recent papers match this setup."
    """
    if not factors:
        return "Factor research: no recent papers match this setup"
    lines = ["=== FACTOR RESEARCH (recent arXiv q-fin.* papers) ==="]
    if sector or style:
        lines.append(f"Filter: sector={sector or 'any'} | style={style or 'any'}")
    for f in factors[:5]:  # cap at 5 most relevant for prompt budget
        parts = [f"[{f.get('category', '?')}] {f.get('name', '?')[:80]}"]
        if f.get("signal_construction"):
            parts.append(f"signal: {f['signal_construction'][:150]}")
        if f.get("reported_sharpe") is not None:
            parts.append(f"Sharpe={f['reported_sharpe']:+.2f}")
        if f.get("reported_period"):
            parts.append(f"period={f['reported_period']}")
        if f.get("regime_notes"):
            parts.append(f"regime: {f['regime_notes'][:100]}")
        parts.append(f"conf={f.get('confidence', 0):.2f}")
        lines.append(" | ".join(parts))
        if f.get("arxiv_id"):
            lines.append(f"  source: arXiv:{f['arxiv_id']}")
    if len(factors) > 5:
        lines.append(f"  (+{len(factors) - 5} more recent papers available)")
    return "\n".join(lines)
