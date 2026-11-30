"""Fundamental Research — SEC Filing Fetch + LLM Summarization

Inspired by ValueCell's `agents/research_agent/{core,sources,prompts}.py`
(Apache 2.0). The original is an Agno-based RAG agent over SEC filings with
LanceDB. This implementation is the lean version tailored to the FundManager:

  - Direct fetch + summarize (Phase 1a — this file)
  - Vector RAG over full 10-K text (Phase 1b — separate file: fundamentals_rag.py)

What it does:
  1. Fetches the latest 10-K, 10-Q, and recent 8-K filings via `edgartools`
     (a thin wrapper over the SEC EDGAR REST API).
  2. Truncates / extracts key sections (Business, Risk Factors, MD&A) from the
     10-K markdown — the LLM doesn't need 200K chars of boilerplate.
  3. Calls the LLM router to produce a structured summary (business overview,
     moat signals, risk flags, key metrics, recent events) with explicit
     citations to the source filing.
  4. Persists the summary in MongoDB `fundamental_research` keyed on
     (ticker, form_type, period_of_report) with TTL-based refresh.

Constraints respected:
  - Per-stock only (no ETFs / market aggregates)
  - Caches aggressively (10-K: 90d, 10-Q: 30d, 8-K: 7d)
  - Cost-capped via `FUNDAMENTALS_LLM_MAX_PER_RUN` (default 10)
  - Graceful failure — never blocks the signal pipeline

Usage:
    from signals.fundamentals import get_fundamental_context
    ctx = get_fundamental_context("AAPL", force=False)
    if ctx:
        print(ctx["summary_text"])
"""

from __future__ import annotations

import os
import sys
import json
import re
import time
import logging
import urllib.request
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone, timedelta
from typing import Optional

from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from db.log_setup import get_logger
from db.mongo import get_collection

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"), override=True)

log = get_logger(__name__)

# ── Config ────────────────────────────────────────────────────────────
FUNDAMENTALS_ENABLED = os.getenv("FUNDAMENTALS_ENABLED", "true").lower() == "true"
FUNDAMENTALS_CACHE_TTL_DAYS = int(os.getenv("FUNDAMENTALS_CACHE_TTL_DAYS", "7"))
FUNDAMENTALS_LLM_MAX_PER_RUN = int(os.getenv("FUNDAMENTALS_LLM_MAX_PER_RUN", "10"))
FUNDAMENTALS_SECTION_MAX_CHARS = int(os.getenv("FUNDAMENTALS_SECTION_MAX_CHARS", "4000"))

# MongoDB
FUNDAMENTAL_RESEARCH_COLLECTION = "fundamental_research"

# SEC EDGAR fair-use policy requires an identifying User-Agent
SEC_EMAIL = os.getenv("SEC_EMAIL", "FinancialAssistance research-agent financial-assistance@local")

# Refresh windows per form type (in days)
FORM_TTL_DAYS = {
    "10-K": int(os.getenv("FUNDAMENTALS_10K_TTL_DAYS", "90")),
    "10-Q": int(os.getenv("FUNDAMENTALS_10Q_TTL_DAYS", "30")),
    "8-K":  int(os.getenv("FUNDAMENTALS_8K_TTL_DAYS", "7")),
}

# Sections to extract from 10-K markdown (rough headers — we just substring-match)
SECTION_PATTERNS = {
    "business":        r"(?im)^#+\s*(?:item\s*1\.?\s*)?business",
    "risk_factors":    r"(?im)^#+\s*item\s*1a\.?\s*risk\s*factors",
    "mda":             r"(?im)^#+\s*item\s*7\.?\s*management",
    "financials":      r"(?im)^#+\s*item\s*8\.?\s*financial",
}


# ── Data model ────────────────────────────────────────────────────────


@dataclass
class FundamentalSummary:
    """A single fundamental research record (one filing)."""
    ticker: str
    form_type: str
    period_of_report: str        # e.g. "2024-09-28"
    filing_date: str             # e.g. "2024-11-01"
    fetched_at: str              # ISO UTC
    summary: dict                # structured summary (business, risks, mda, metrics)
    summary_text: str            # token-efficient one-liner for debate injection
    citations: list[str]         # URLs back to the filing
    risk_flags: list[str]        # pre-computed flags (going_concern, material_weakness, etc.)
    accession_no: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)


def filing_source_url(meta: dict) -> Optional[str]:
    """Link the actual filing, not a company-search page."""
    accession = str(meta.get("accession_no") or "")
    cik = str(meta.get("cik") or "")
    if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession) or not cik.isdigit():
        return None
    return (f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/"
            f"{accession.replace('-', '')}/{accession}-index.html")


# ── SEC EDGAR fetch ───────────────────────────────────────────────────


def _init_edgar() -> None:
    """Initialize edgartools identity. Idempotent."""
    try:
        import edgar
        edgar.set_identity(SEC_EMAIL)
    except Exception as e:
        log.warning(f"edgartools init failed: {e}")


# ── SEC issuer validation ────────────────────────────────────────────
# edgartools' ticker→company resolution has matched the WRONG issuer
# (2026-08-04: CVSA resolved to an ATGE/Adtalem 10-K — wrong content,
# degenerate fundamentals). These helpers validate that a filing actually
# belongs to the requested ticker using SEC's own company_tickers.json +
# submissions ticker lists, plus a cover-page name check on the markdown.

_cik_cache: dict[str, Optional[str]] = {}
_submissions_cache: dict[str, list[str]] = {}


def _sec_get_json(url: str, timeout: int = 15) -> Optional[dict]:
    """GET an SEC EDGAR JSON endpoint with the identifying User-Agent (cached).

    Uses `requests` (not urllib): SEC's edge rejects urllib's HTTP signature
    with 403 even when the User-Agent is correct.
    """
    try:
        import requests
        resp = requests.get(url, headers={"User-Agent": SEC_EMAIL}, timeout=timeout)
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        log.warning(f"SEC GET failed for {url}: {e}")
        return None


def _resolve_ticker_cik(ticker: str) -> Optional[str]:
    """Map ticker → CIK (10-digit) via SEC company_tickers.json (module cache)."""
    ticker = (ticker or "").strip().upper()
    if not ticker:
        return None
    if ticker in _cik_cache:
        return _cik_cache[ticker]
    cik: Optional[str] = None
    data = _sec_get_json("https://www.sec.gov/files/company_tickers.json")
    if isinstance(data, dict):
        for row in data.values():
            if str(row.get("ticker", "")).upper() == ticker:
                cik = str(row["cik_str"]).zfill(10)
                break
    _cik_cache[ticker] = cik
    return cik


def _submissions_tickers(cik: str) -> list[str]:
    """Tickers currently listed for a CIK (SEC submissions JSON, cached)."""
    cik = str(cik).zfill(10)
    if cik in _submissions_cache:
        return _submissions_cache[cik]
    data = _sec_get_json(f"https://data.sec.gov/submissions/CIK{cik}.json")
    tickers = [str(t) for t in (data or {}).get("tickers", [])] if isinstance(data, dict) else []
    _submissions_cache[cik] = tickers
    return tickers


def _norm_ticker(t: str) -> str:
    """Normalize a ticker for comparison (BRK.B → BRKB)."""
    return re.sub(r"[^A-Z0-9]", "", (t or "").upper())


def _markdown_matches_company(markdown: str, ticker: str, company_name: str) -> bool:
    """Cover-page check: does the filing's first page name the requested company?

    Catches wrong-issuer content even when the filing object is labeled
    correctly (CVSA → ATGE/Adtalem case: CIK+submissions checks pass, but the
    markdown cover names a different registrant).
    """
    if not markdown:
        return False
    flat = re.sub(r"[^a-z0-9]", "", markdown[:8000].lower())
    t = _norm_ticker(ticker).lower()
    if t and len(t) >= 2 and t in flat:
        return True
    if company_name:
        for token in re.findall(r"[A-Za-z][A-Za-z0-9&.' -]{3,}", company_name):
            norm = re.sub(r"[^a-z0-9]", "", token.lower())
            if len(norm) >= 5 and norm in flat:
                return True
    return False


def _mark_filing_bad(ticker: str, form_type: str, period: Optional[str] = None,
                     filing=None) -> None:
    """Flag a cached fundamental_research record as poisoned (wrong issuer).

    `_is_fresh` rejects flagged records, so the wrong content is never reused
    and the pipeline retries with the (guarded) fetch on the next run.
    """
    if not period and filing is not None:
        try:
            period = str(filing.period_of_report) if getattr(filing, "period_of_report", None) else None
        except Exception:
            pass
    if not period and filing is not None:
        period = str(filing.filing_date) if getattr(filing, "filing_date", None) else None
    if not period:
        return
    try:
        get_collection(FUNDAMENTAL_RESEARCH_COLLECTION).update_one(
            {"ticker": ticker, "form_type": form_type, "period_of_report": period},
            {"$set": {"bad_filing": True, "bad_filing_reason": "wrong issuer matched by SEC filing validator"}},
        )
    except Exception as e:
        log.debug(f"mark_filing_bad failed: {e}")


def _latest_valid_filing(ticker: str, form_type: str):
    """Return (filing_object, meta) for the most recent filing belonging to `ticker`.

    Skips filings whose CIK/ticker list does not match the requested ticker
    (edgartools wrong-issuer bug). Returns (None, None) when no recent filing
    validates. Poisons the cached record for any mismatched filing found.
    """
    import edgar
    company = edgar.Company(ticker)
    filings = company.get_filings(form=form_type)
    if filings is None or len(filings) == 0:
        log.debug(f"No {form_type} filings for {ticker}")
        return None, None
    expected_cik = _resolve_ticker_cik(ticker)
    n = min(len(filings), 10)
    for i in range(n):
        filing = filings[i]
        f_cik = getattr(filing, "cik", None)
        if expected_cik and f_cik and str(f_cik).zfill(10) != str(expected_cik).zfill(10):
            log.warning(
                f"SEC filing mismatch for {ticker} {form_type}: filing CIK {f_cik} "
                f"!= expected CIK {expected_cik} — skipping (wrong-issuer guard)"
            )
            _mark_filing_bad(ticker, form_type, filing=filing)
            continue
        f_tickers = _submissions_tickers(f_cik) if f_cik else []
        if f_tickers and _norm_ticker(ticker) not in {_norm_ticker(t) for t in f_tickers}:
            log.warning(
                f"SEC filing mismatch for {ticker} {form_type}: filing belongs to "
                f"{f_tickers} — skipping (wrong-issuer guard)"
            )
            _mark_filing_bad(ticker, form_type, filing=filing)
            continue
        meta = {
            "form": filing.form,
            "filing_date": str(filing.filing_date) if filing.filing_date else None,
            "period_of_report": str(filing.period_of_report) if hasattr(filing, "period_of_report") and filing.period_of_report else None,
            "accession_no": filing.accession_no if hasattr(filing, "accession_no") else None,
            "primary_document": filing.primary_document if hasattr(filing, "primary_document") else None,
            "cik": str(f_cik) if f_cik else None,
            "company": getattr(filing, "company", None),
        }
        return filing, meta
    log.warning(f"No {form_type} filing of the last {n} belongs to {ticker} (CIK {expected_cik})")
    return None, None


def fetch_latest_filing(ticker: str, form_type: str) -> Optional[dict]:
    """Fetch the most recent filing of the given form type for a ticker.

    Returns a dict with keys: form, filing_date, period_of_report, accession_no,
    primary_document, cik, company. Returns None on failure or when the most
    recent filings do not belong to the requested ticker (wrong-issuer guard).

    The full markdown can be 100K+ chars; callers should pass it through
    `extract_key_sections` before sending to the LLM.
    """
    if not FUNDAMENTALS_ENABLED:
        return None
    try:
        _init_edgar()
        filing, meta = _latest_valid_filing(ticker, form_type)
        return meta
    except Exception as e:
        log.warning(f"SEC fetch failed for {ticker} {form_type}: {e}")
        return None


def fetch_filing_markdown(ticker: str, form_type: str) -> Optional[str]:
    """Fetch the full markdown of the latest filing. Use sparingly — can be 200K+ chars.

    Guarded: returns None if the filing's cover page does not name the
    requested company (wrong-issuer protection), and flags any cached record
    for that period as bad so it is never reused.
    """
    if not FUNDAMENTALS_ENABLED:
        return None
    try:
        _init_edgar()
        filing, meta = _latest_valid_filing(ticker, form_type)
        if filing is None:
            return None
        md = filing.markdown()
        if not md:
            return None
        if not _markdown_matches_company(md, ticker, meta.get("company") if meta else None):
            log.warning(
                f"SEC markdown mismatch for {ticker} {form_type}: cover page does not "
                f"name {ticker} ({meta.get('company') if meta else 'unknown'}) — "
                f"rejecting (wrong-issuer guard)"
            )
            if meta:
                _mark_filing_bad(ticker, form_type, period=meta.get("period_of_report"))
            return None
        return md
    except Exception as e:
        log.warning(f"SEC markdown fetch failed for {ticker} {form_type}: {e}")
        return None


def extract_key_sections(markdown: str, form_type: str = "10-K") -> dict:
    """Extract the most useful sections from a 10-K markdown.

    For 10-K: business, risk_factors, MD&A, key financials.
    For 10-Q: MD&A, financial statements.
    For 8-K: full text (usually short).

    Returns dict of section_name -> text (truncated to FUNDAMENTALS_SECTION_MAX_CHARS).
    Falls back to first N chars if pattern matching fails.
    """
    if not markdown:
        return {}
    if form_type == "8-K":
        # 8-Ks are short — just truncate
        return {"full": markdown[:FUNDAMENTALS_SECTION_MAX_CHARS]}

    sections = {}
    lines = markdown.split("\n")

    for section_name, pattern in SECTION_PATTERNS.items():
        # Find all section starts
        starts = []
        for i, line in enumerate(lines):
            if re.search(pattern, line):
                starts.append(i)
        if not starts:
            continue
        # Take the first occurrence and read until next "# Item" or end
        start = starts[0]
        end = len(lines)
        for j in range(start + 1, len(lines)):
            if re.match(r"(?i)^#+\s*item\s*\d", lines[j]):
                end = j
                break
        section_text = "\n".join(lines[start:end])
        if section_text.strip():
            sections[section_name] = section_text[:FUNDAMENTALS_SECTION_MAX_CHARS]

    # If we got nothing useful, fall back to first N chars
    if not sections and form_type == "10-K":
        sections["head"] = markdown[:FUNDAMENTALS_SECTION_MAX_CHARS]

    return sections


# ── LLM summarization ─────────────────────────────────────────────────


SUMMARIZE_SYSTEM_PROMPT = """You are a fundamental analyst extracting structured facts from SEC filings. Output ONLY valid JSON. No markdown, no preamble, no explanation."""


SUMMARIZE_USER_TEMPLATE = """Analyze these SEC {form_type} sections for {ticker} (period: {period}, filed: {filing_date}) and extract structured fundamentals.

=== SECTIONS (truncated) ===
{sections_text}

=== OUTPUT FORMAT (exact JSON) ===
{{
  "business_overview": "2-3 sentence summary of what the company does and its main segments",
  "moat_signals": ["list of specific evidence for competitive moat — e.g. 'gross margin 38.2% sustained 5y', 'patents in X', 'network effect via Y'"],
  "moat_concerns": ["list of specific evidence moat is weakening or threatened"],
  "key_risks": ["top 3-5 risk factors from the filing, each ≤15 words"],
  "going_concern": true|false,
  "material_weakness": true|false,
  "key_metrics": {{
    "revenue_growth_yoy": "e.g. +12% or 'not disclosed in this section'",
    "gross_margin": "e.g. 38.2% or 'not disclosed'",
    "operating_margin": "e.g. 24.1% or 'not disclosed'",
    "fcf": "e.g. $24.5B or 'not disclosed'"
  }},
  "recent_material_events": ["any 8-K-level material events mentioned — leadership changes, M&A, debt issuances, restatements"]
}}

Strict rules:
- Use ONLY information from the sections provided. Unknown values go in quotes as "not disclosed in this section".
- No fabrication. If the section is truncated and a value is missing, say so.
- Output valid JSON only. No markdown fences."""


def _format_sections_for_prompt(sections: dict) -> str:
    """Format extracted sections for the LLM prompt — compact, with section labels."""
    parts = []
    for name, text in sections.items():
        parts.append(f"--- {name.upper()} ---\n{text}")
    return "\n\n".join(parts)


def summarize_filing(ticker: str, form_type: str, sections: dict,
                      period: str, filing_date: str) -> Optional[dict]:
    """Send extracted sections to LLM router for structured summarization.

    Returns the parsed dict (matching SUMMARIZE_USER_TEMPLATE) or None on failure.
    """
    if not sections:
        return None
    try:
        from signals.agents.llm_router import call_llm
        sections_text = _format_sections_for_prompt(sections)
        prompt = SUMMARIZE_USER_TEMPLATE.format(
            form_type=form_type,
            ticker=ticker,
            period=period or "unknown",
            filing_date=filing_date or "unknown",
            sections_text=sections_text,
        )
        raw = call_llm(prompt, agent=f"fundamentals_{form_type.lower().replace('-', '_')}", timeout=90)
        if not raw:
            log.warning(f"LLM returned no response for {ticker} {form_type} summarization")
            return None
        # Extract JSON
        from signals.agents.debate import _extract_json
        json_str = _extract_json(raw)
        if not json_str:
            log.warning(f"Could not extract JSON from fundamentals response for {ticker}")
            return None
        parsed = json.loads(json_str)
        return parsed
    except json.JSONDecodeError as e:
        log.warning(f"Fundamentals JSON parse failed for {ticker}: {e}")
        return None
    except Exception as e:
        log.warning(f"Fundamentals summarization failed for {ticker}: {e}")
        return None


# ── Persistence ───────────────────────────────────────────────────────


def _is_fresh(record: dict, form_type: str) -> bool:
    """Check if a cached record is still within its TTL window."""
    if not record or "fetched_at" not in record:
        return False
    if record.get("bad_filing"):
        return False  # wrong-issuer content — never reuse; retry guarded fetch
    try:
        fetched = datetime.fromisoformat(record["fetched_at"])
        ttl = FORM_TTL_DAYS.get(form_type, 7)
        return (datetime.now(timezone.utc) - fetched) < timedelta(days=ttl)
    except Exception:
        return False


def _save_summary(summary: FundamentalSummary) -> None:
    try:
        doc = summary.to_dict()
        key = {
            "ticker": summary.ticker,
            "form_type": summary.form_type,
            "period_of_report": summary.period_of_report,
        }
        get_collection(FUNDAMENTAL_RESEARCH_COLLECTION).update_one(
            key, {"$set": doc}, upsert=True
        )
    except Exception as e:
        log.warning(f"Save fundamental_research failed: {e}")


def _load_summary(ticker: str, form_type: str, period: str) -> Optional[dict]:
    try:
        return get_collection(FUNDAMENTAL_RESEARCH_COLLECTION).find_one({
            "ticker": ticker,
            "form_type": form_type,
            "period_of_report": period,
        })
    except Exception as e:
        log.debug(f"Load fundamental_research failed: {e}")
        return None


def _list_summaries_for_ticker(ticker: str) -> list[dict]:
    """Return all cached summaries for a ticker, newest first."""
    try:
        cursor = get_collection(FUNDAMENTAL_RESEARCH_COLLECTION).find(
            {"ticker": ticker}
        ).sort("filing_date", -1)
        return list(cursor)
    except Exception as e:
        log.debug(f"List fundamental_research failed: {e}")
        return []


# ── Public API ────────────────────────────────────────────────────────


def get_fundamental_context(ticker: str, force: bool = False) -> dict:
    """Get the fundamental context for a ticker — one record per form type.

    Returns a dict with:
      - ticker, fetched_at, has_data (bool), n_filings
      - filings: list of FundamentalSummary.to_dict() (one per form type)
      - summary_text: token-efficient combined one-liner for debate prompt
      - risk_flags: aggregated flags across filings

    Cache-first: hits MongoDB before going to SEC EDGAR. LLM summarization
    only runs when cache is stale or missing.
    """
    if not FUNDAMENTALS_ENABLED:
        return {"ticker": ticker, "has_data": False, "summary_text": "", "risk_flags": []}

    result = {
        "ticker": ticker,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "has_data": False,
        "n_filings": 0,
        "filings": [],
        "summary_text": "",
        "risk_flags": [],
    }

    forms_to_fetch = ["10-K", "10-Q", "8-K"]
    llm_calls_made = 0

    for form_type in forms_to_fetch:
        try:
            # Check cache first
            meta = fetch_latest_filing(ticker, form_type)
            if not meta or not meta.get("filing_date"):
                continue
            period = meta.get("period_of_report") or meta.get("filing_date")
            cached = None if force else _load_summary(ticker, form_type, period)
            if cached and _is_fresh(cached, form_type):
                result["filings"].append(cached)
                continue

            # Cache miss or stale — fetch + summarize
            if llm_calls_made >= FUNDAMENTALS_LLM_MAX_PER_RUN:
                log.debug(f"LLM cost cap hit, skipping {ticker} {form_type}")
                continue
            markdown = fetch_filing_markdown(ticker, form_type)
            if not markdown:
                continue
            sections = extract_key_sections(markdown, form_type)
            if not sections:
                continue
            summary_dict = summarize_filing(
                ticker, form_type, sections,
                period, meta["filing_date"],
            )
            if not summary_dict:
                continue
            llm_calls_made += 1

            # Extract risk flags
            risk_flags = []
            if summary_dict.get("going_concern"):
                risk_flags.append(f"{form_type}: going_concern flag")
            if summary_dict.get("material_weakness"):
                risk_flags.append(f"{form_type}: material_weakness flag")

            # Build summary text
            summary_text = _format_summary_for_debate(form_type, summary_dict, ticker, period)

            summary = FundamentalSummary(
                ticker=ticker,
                form_type=form_type,
                period_of_report=period,
                filing_date=meta["filing_date"],
                fetched_at=datetime.now(timezone.utc).isoformat(),
                summary=summary_dict,
                summary_text=summary_text,
                citations=[filing_source_url(meta)] if filing_source_url(meta) else [],
                risk_flags=risk_flags,
                accession_no=meta.get("accession_no"),
            )
            _save_summary(summary)
            result["filings"].append(summary.to_dict())

        except Exception as e:
            log.warning(f"Fundamental context fetch failed for {ticker} {form_type}: {e}")
            continue

    # Aggregate
    if result["filings"]:
        result["has_data"] = True
        result["n_filings"] = len(result["filings"])
        result["summary_text"] = _combine_summaries_for_debate(result["filings"])
        all_flags = []
        for f in result["filings"]:
            all_flags.extend(f.get("risk_flags", []))
        result["risk_flags"] = all_flags

    return result


def _format_summary_for_debate(form_type: str, summary: dict, ticker: str, period: str) -> str:
    """Compact one-line-per-section summary for the debate prompt."""
    parts = [f"[{form_type} {period}]"]
    biz = summary.get("business_overview", "")
    if biz:
        parts.append(f"biz: {biz[:200]}")
    moats = summary.get("moat_signals", [])
    if moats:
        parts.append(f"moat+{len(moats)}: {'; '.join(moats[:2])[:150]}")
    risks = summary.get("key_risks", [])
    if risks:
        parts.append(f"risks: {'; '.join(risks[:3])[:200]}")
    if summary.get("going_concern"):
        parts.append("GOING_CONCERN")
    if summary.get("material_weakness"):
        parts.append("MATERIAL_WEAKNESS")
    return " | ".join(parts)


def _combine_summaries_for_debate(filings: list[dict]) -> str:
    """Combine multiple filing summaries into one prompt block.

    Most-recent 10-K is the anchor. 10-Q adds the latest quarter. 8-K is most recent event.
    """
    if not filings:
        return ""
    by_form = {}
    for f in filings:
        by_form.setdefault(f.get("form_type", ""), []).append(f)
    # Take most recent of each
    lines = ["=== FUNDAMENTALS (SEC-sourced, cited) ==="]
    for form_type in ["10-K", "10-Q", "8-K"]:
        recs = by_form.get(form_type, [])
        if not recs:
            continue
        rec = recs[0]  # already sorted newest first in list
        lines.append(rec.get("summary_text", ""))
    return "\n".join(lines)


# ── CLI ───────────────────────────────────────────────────────────────


def _collect_refresh_tickers() -> list[str]:
    """Collect the ticker list for the cron refresh step.

    Sources (in priority order, dedup):
      1. Current Alpaca positions (open holdings)
      2. Recent BUY-side signals in `signals` collection (still in trade window)
      3. Watchlist collection if present
    """
    tickers: set[str] = set()

    # 1. Current Alpaca positions
    try:
        from execution.risk import get_trading_client
        client = get_trading_client()
        positions = client.get_all_positions()
        for p in positions:
            t = getattr(p, "symbol", None) or getattr(p, "asset_id", None)
            if t:
                tickers.add(str(t).upper())
    except Exception as e:
        log.debug(f"Alpaca positions fetch failed: {e}")

    # 2. Recent signals (last 7d, BUY-side or debate-completed)
    try:
        from datetime import timedelta
        cutoff = datetime.now(timezone.utc) - timedelta(days=7)
        col = get_collection("signals")
        cursor = col.find(
            {"created_at": {"$gte": cutoff.isoformat()}, "status": {"$in": ["ready", "completed", "blocked"]}}
        ).limit(100)
        for doc in cursor:
            t = doc.get("ticker")
            if t:
                tickers.add(str(t).upper())
    except Exception as e:
        log.debug(f"Signals fetch failed: {e}")

    return sorted(tickers)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Fundamental research (SEC filings)")
    parser.add_argument("ticker", nargs="?", default=None, help="Ticker to research (e.g. AAPL)")
    parser.add_argument("--force", action="store_true", help="Bypass cache")
    parser.add_argument("--json", action="store_true", help="Output full JSON")
    parser.add_argument(
        "--refresh-watchlist",
        action="store_true",
        help="Refresh fundamentals for all current Alpaca positions + active candidates (cron use)",
    )
    args = parser.parse_args()

    if args.refresh_watchlist:
        # Cron-mode: pull tickers from Alpaca + active signals
        tickers = _collect_refresh_tickers()
        if not tickers:
            print("No tickers to refresh")
            sys.exit(0)
        print(f"Refreshing fundamentals for {len(tickers)} ticker(s): {tickers}")
        successes, failures = 0, 0
        for t in tickers:
            try:
                ctx = get_fundamental_context(t, force=False)
                if ctx.get("has_data"):
                    successes += 1
                    print(f"  {t}: OK ({ctx['n_filings']} filings)")
                else:
                    print(f"  {t}: no data")
                    failures += 1
            except Exception as e:
                print(f"  {t}: FAILED ({e})")
                failures += 1
        print(f"\nDone: {successes} ok, {failures} skipped/failed")
        sys.exit(0 if failures == 0 else 1)

    if not args.ticker:
        parser.error("ticker is required (or use --refresh-watchlist)")

    ctx = get_fundamental_context(args.ticker, force=args.force)
    if args.json:
        # Convert ObjectId to str if present
        print(json.dumps(ctx, indent=2, default=str))
    else:
        print(f"\n=== FUNDAMENTAL CONTEXT: {args.ticker} ===")
        print(f"Has data: {ctx['has_data']} | Filings: {ctx['n_filings']}")
        if ctx.get("summary_text"):
            print(f"\n{ctx['summary_text']}")
        if ctx.get("risk_flags"):
            print(f"\nRisk flags: {ctx['risk_flags']}")
