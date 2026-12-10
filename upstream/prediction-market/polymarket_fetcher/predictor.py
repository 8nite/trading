"""
3-agent debate predictor for Polymarket markets.
Bull vs Bear → Judge synthesizes final probability using opencode CLI.
Uses deepseek-v4.1-flash-free via opencode's internal routing (free tier).
"""
import json
import logging
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from .models import Market

MODEL = "opencode/deepseek-v4.1-flash-free"

logger = logging.getLogger(__name__)


def _opencode_bin() -> str:
    # ponytail: absolute path, fetch procs often lack ~/.local/bin on PATH
    found = shutil.which("opencode")
    if found:
        return found
    cand = Path.home() / ".local" / "bin" / "opencode"
    if cand.is_file():
        return str(cand)
    return "opencode"


def _opencode_chat(prompt: str, max_retries: int = 3) -> str:
    """Call opencode CLI with a prompt. Returns the model's response."""
    cmd = [
        _opencode_bin(), "run",
        "--model", MODEL,
        "--print-logs",
        prompt,
    ]
    for attempt in range(max_retries):
        try:
            logger.info(f"  opencode call attempt {attempt+1}/{max_retries}")
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=120,
            )
            output = result.stdout.strip()
            # Strip ANSI codes and opencode header
            ansi_re = re.compile(r'\x1b\[[0-9;]*m')
            output = ansi_re.sub('', output)
            # Remove "> planner · ..." header line
            lines = output.split('\n')
            content_lines = []
            skip_next = False
            for line in lines:
                if line.strip().startswith('>'):
                    skip_next = True
                    continue
                if skip_next and line.strip() == '':
                    skip_next = False
                    continue
                content_lines.append(line)
            content = '\n'.join(content_lines).strip()
            if content:
                return content
            elif result.stderr:
                logger.warning(f"  Empty stdout, stderr: {result.stderr[:200]}")
        except subprocess.TimeoutExpired:
            logger.warning(f"  opencode call timed out (attempt {attempt+1})")
        except Exception as e:
            logger.warning(f"  opencode call failed: {e}")
        
        if attempt < max_retries - 1:
            import time
            wait = 10 * (2 ** attempt)
            logger.info(f"  Waiting {wait}s before retry...")
            time.sleep(wait)
    
    raise RuntimeError(f"opencode chat failed after {max_retries} attempts")


def _extract_json(text: str) -> dict:
    """Pull JSON from a response that may be wrapped in markdown fences."""
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if m:
        text = m.group(1)
    else:
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if m:
            text = m.group(0)
    return json.loads(text)


def _broaden_question(question: str) -> tuple[str, str | None]:
    """Strip threshold from question so agents reason freely."""
    threshold_re = re.compile(
        r"(above|below|dip to|reach|exceed|more than|less than|at least|at most|higher than|lower than|greater than)"
        r"\s+"
        r"(\$[\d,.]+[BMKbmk]?|[\d,.]+%|[\d,.]+[BMKbmk])",
        re.I,
    )
    m = threshold_re.search(question)
    if not m:
        return question, None

    threshold_clause = m.group(0)
    broad = threshold_re.sub("", question).strip(" ?")
    broad = re.sub(r"\s{2,}", " ", broad).strip(" ,")
    if not broad.endswith("?"):
        broad += "?"

    return broad, threshold_clause


def predict_market(market: Market) -> dict:
    """Run 3-agent debate on a Polymarket market via opencode CLI."""
    outcomes_str = ", ".join(market.outcomes) if market.outcomes else "Yes, No"
    broad_question, threshold_clause = _broaden_question(market.question)

    broad_context = (
        f"Market: {broad_question}\n"
        f"Outcomes: {outcomes_str}\n"
        f"Liquidity: ${market.liquidity:,.2f}\n"
        f"End Date: {market.end_date or 'Unknown'}\n"
    )
    full_context = (
        f"Market: {market.question}\n"
        + (f"Threshold: {threshold_clause}\n" if threshold_clause else "")
        + f"Outcomes: {outcomes_str}\n"
        f"Liquidity: ${market.liquidity:,.2f}\n"
        f"End Date: {market.end_date or 'Unknown'}\n"
    )

    logger.info(f"Predicting: {market.question[:60]}...")
    if threshold_clause:
        logger.info(f"  Broad: {broad_question} (threshold: {threshold_clause})")

    metric_hint = (
        f"Estimate the actual outcome for: {broad_question}\n"
        f"Market resolves YES if: {threshold_clause}\n"
        if threshold_clause else
        f"Market: {market.question}\n"
    )

    # --- Agent 1: Bull ---
    logger.info("  Running Bull agent...")
    bull = _opencode_chat(
        f"{broad_context}\n{metric_hint}\n"
        "You are a sharp prediction-market bull analyst. "
        "Give 3 concise bullish arguments and your probability estimate (0-1) for YES. "
        "End with: BULL_PROB: <0-1>"
    )

    # --- Agent 2: Bear ---
    logger.info("  Running Bear agent...")
    bear = _opencode_chat(
        f"{broad_context}\n{metric_hint}\n"
        "You are a sharp prediction-market bear analyst. "
        "Give 3 concise bearish arguments and your probability estimate (0-1) for YES. "
        "End with: BEAR_PROB: <0-1>"
    )

    # --- Agent 3: Judge ---
    logger.info("  Running Judge agent...")
    bull_summary = bull[:600] + ("…" if len(bull) > 600 else "")
    bear_summary = bear[:600] + ("…" if len(bear) > 600 else "")

    judge_raw = _opencode_chat(
        f"{full_context}\n"
        f"BULL:\n{bull_summary}\n\n"
        f"BEAR:\n{bear_summary}\n\n"
        "You are an impartial prediction market judge. "
        "Synthesize bull and bear arguments, then output ONLY JSON:\n"
        '{"probability_yes": 0.0, "confidence": 0.0, '
        '"reasoning": "2-3 sentences", '
        '"key_factors": ["factor1", "factor2", "factor3"]}'
    )

    try:
        judge = _extract_json(judge_raw)
        prob_yes = float(judge.get("probability_yes", 0.5))
        confidence = float(judge.get("confidence", 0.5))
        reasoning = str(judge.get("reasoning", judge_raw[:300]))
        key_factors = judge.get("key_factors", [])
    except Exception as e:
        logger.warning(f"Judge JSON parse failed ({e}), using fallback")
        prob_yes = 0.5
        confidence = 0.2
        reasoning = judge_raw[:400]
        key_factors = []

    prob_yes = max(0.01, min(0.99, prob_yes))
    confidence = max(0.01, min(0.99, confidence))

    result = {
        "market_id": market.id,
        "question": market.question,
        "probability_yes": prob_yes,
        "probability_no": round(1 - prob_yes, 4),
        "confidence": confidence,
        "bull_argument": bull,
        "bear_argument": bear,
        "reasoning": reasoning,
        "key_factors": key_factors if isinstance(key_factors, list) else [],
        "predicted_at": datetime.now(timezone.utc).isoformat(),
        "model": "deepseek-v4.1-flash-free",
    }
    result.update(analyze_odds(prob_yes, confidence, market.yes_price))
    return result


EDGE_THRESHOLD = 0.05


def analyze_odds(prob_yes: float, confidence: float, market_yes_price: float | None) -> dict:
    """Compare model probability vs market-implied probability."""
    if market_yes_price is None:
        return {
            "market_price_yes": None,
            "edge": None,
            "recommended_side": "UNKNOWN",
            "kelly_fraction": None,
        }

    market_yes = max(0.0001, min(0.9999, float(market_yes_price)))
    edge = round(prob_yes - market_yes, 4)

    if edge >= EDGE_THRESHOLD:
        side = "YES"
        p, price = prob_yes, market_yes
    elif edge <= -EDGE_THRESHOLD:
        side = "NO"
        p, price = 1 - prob_yes, 1 - market_yes
    else:
        side = "PASS"
        return {
            "market_price_yes": round(market_yes, 4),
            "edge": edge,
            "recommended_side": side,
            "kelly_fraction": 0.0,
        }

    b = (1.0 / price) - 1.0
    q = 1.0 - p
    kelly = (b * p - q) / b if b > 0 else 0.0
    kelly = max(0.0, min(1.0, kelly)) * confidence
    return {
        "market_price_yes": round(market_yes, 4),
        "edge": edge,
        "recommended_side": side,
        "kelly_fraction": round(kelly, 4),
    }
