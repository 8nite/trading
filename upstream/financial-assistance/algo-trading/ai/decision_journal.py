"""Decision Journal with Deferred Reflection — architecture C3.

Phase A: append a pending entry per daily decision (ticker, action, scores,
         thesis hash, as_of) with ZERO LLM cost.
Phase B: on next run, resolve pending entries with realized return + alpha
         vs SPY/QQQ benchmark; one flash call generates a 2-4 sentence
         plain-prose lesson; atomic rewrite (mocked-failure tested);
         stored in Mongo collection `fm_decisions` + JSONL file.
Injection: 5 same-ticker + 3 cross-ticker resolved lessons into the FINAL
           APPROVER (debate) prompt only.
Cold start: zero history degrades gracefully.

Skip/retry codes:
  - BENCHMARK_UNAVAILABLE: SPY/QQQ fetch failed for the window
  - INSUFFICIENT_PRICE_DATA: ticker price data missing/incomplete
  - DEFERRED_COST_CAP: LLM_DAILY_COST_CAP_USD reached, lesson deferred

Feature flag: FM_DECISION_JOURNAL (default off = zero behavior change).
Rollback: FM_DECISION_JOURNAL=off (or unset).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"), override=True)

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

FM_DECISION_JOURNAL = os.getenv("FM_DECISION_JOURNAL", "off").lower() in ("1", "true", "yes", "on")

JOURNAL_COLL = "fm_decisions"
JOURNAL_JSONL = os.getenv(
    "FM_DECISION_JOURNAL_JSONL",
    str(Path(__file__).resolve().parent.parent / "output" / "fm_decision_journal.jsonl"),
)

# Default resolution horizon: resolve pending entries after N trading days.
# Entries are resolved when the calendar days since as_of >= this value.
RESOLUTION_HORIZON_DAYS = int(os.getenv("FM_DECISION_JOURNAL_HORIZON", "5"))

# Injection caps (architecture C3)
SAME_TICKER_LIMIT = 5
CROSS_TICKER_LIMIT = 3

# Benchmark symbols (tried in order)
BENCHMARK_SYMBOLS = ["SPY", "QQQ"]

# Skip/retry codes
SKIP_BENCHMARK_UNAVAILABLE = "BENCHMARK_UNAVAILABLE"
SKIP_INSUFFICIENT_DATA = "INSUFFICIENT_PRICE_DATA"
DEFERRED_COST_CAP = "DEFERRED_COST_CAP"
DEFERRED_LLM_FAILED = "DEFERRED_LLM_FAILED"

# Lesson schema for the structured-output ladder
LESSON_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "lesson": {
            "type": "string",
            "description": "A 2-4 sentence plain-prose lesson derived from the trade outcome.",
        },
    },
    "required": ["lesson"],
}

# Mongo imports are lazy so pure functions are testable without pymongo.
_get_collection = None


def _mongo():
    global _get_collection
    if _get_collection is None:
        from db.mongo import get_collection
        _get_collection = get_collection
    return _get_collection


def _coll():
    return _mongo()(JOURNAL_COLL)


# ---------------------------------------------------------------------------
# Thesis hash
# ---------------------------------------------------------------------------

def compute_thesis_hash(signal_data: dict) -> str:
    """Compute a deterministic SHA-256 hash of the decision thesis.

    Captures the key fields that constitute the "thesis" behind a decision:
    ticker, decision, scores, sector, regime, key indicators. The hash lets
    later analysis detect when the same thesis recurs.
    """
    thesis_fields = {
        "ticker": signal_data.get("ticker", ""),
        "decision": signal_data.get("decision", ""),
        "side": signal_data.get("side", ""),
        "scores": signal_data.get("scores", {}),
        "sector": signal_data.get("sector", ""),
        "regime": signal_data.get("regime", ""),
        "final_score": round(float(signal_data.get("final_score", 0)), 4),
    }
    # Stable serialization
    raw = json.dumps(thesis_fields, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Phase A: append pending entry (ZERO LLM cost)
# ---------------------------------------------------------------------------

def append_pending_entry(
    ticker: str,
    action: str,
    scores: dict,
    thesis_hash: str,
    as_of: str,
    signal_id: Optional[str] = None,
    run_id: Optional[str] = None,
    entry_price: Optional[float] = None,
    _coll_fn=None,
    _jsonl_path: Optional[str] = None,
) -> Optional[str]:
    """Append a pending journal entry to Mongo + JSONL. Zero LLM cost.

    Args:
        ticker: Stock symbol.
        action: Decision string (BUY, STRONG_BUY, SELL, HOLD, etc.).
        scores: Factor scores dict {news, technical, fundamental}.
        thesis_hash: SHA-256 hash of the decision thesis.
        as_of: ISO date string (the trading date of the decision).
        signal_id: Mongo ObjectId string of the signal doc (for cross-ref).
        run_id: Signal pass run ID.
        entry_price: Price at decision time (for later return computation).
        _coll_fn: Injectable collection getter (for testing).
        _jsonl_path: Injectable JSONL path (for testing).

    Returns:
        The entry_id string, or None on failure.
    """
    entry = {
        "ticker": ticker,
        "action": action,
        "scores": scores,
        "thesis_hash": thesis_hash,
        "as_of": as_of,
        "signal_id": signal_id,
        "run_id": run_id,
        "entry_price": entry_price,
        "status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    jsonl_path = _jsonl_path or JOURNAL_JSONL

    # Write JSONL first (append-only, safe)
    try:
        Path(jsonl_path).parent.mkdir(parents=True, exist_ok=True)
        with open(jsonl_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    except Exception as e:
        log.error(f"[journal] Phase A JSONL write failed: {e}")
        return None

    # Write Mongo
    try:
        coll = _coll_fn() if _coll_fn else _coll()
        result = coll.insert_one(entry)
        entry_id = str(result.inserted_id)
        log.info(f"[journal] Phase A: pending entry appended for {ticker} (id={entry_id})")
        return entry_id
    except Exception as e:
        log.error(f"[journal] Phase A Mongo write failed (JSONL already written): {e}")
        return None


# ---------------------------------------------------------------------------
# Phase B: resolve pending entries
# ---------------------------------------------------------------------------

def resolve_pending_entries(
    horizon_days: int = RESOLUTION_HORIZON_DAYS,
    _coll_fn=None,
    _jsonl_path: Optional[str] = None,
    _price_fn=None,
    _benchmark_fn=None,
    _llm_caller=None,
    _cost_cap_fn=None,
) -> dict:
    """Resolve pending entries whose horizon has elapsed.

    For each eligible entry:
      1. Compute realized return from price data.
      2. Compute alpha vs SPY/QQQ benchmark.
      3. Generate a 2-4 sentence lesson via one flash call (if cost cap not reached).
      4. Atomically rewrite the entry (pending→resolved) in both Mongo + JSONL.

    Returns a summary dict: {resolved, deferred, skipped, errors}.
    """
    summary = {"resolved": 0, "deferred": 0, "skipped": 0, "errors": 0, "details": []}
    jsonl_path = _jsonl_path or JOURNAL_JSONL

    # Find eligible pending entries
    try:
        coll = _coll_fn() if _coll_fn else _coll()
        cutoff = datetime.now(timezone.utc) - timedelta(days=horizon_days)
        pending = list(coll.find({"status": "pending", "created_at": {"$lte": cutoff.isoformat()}}))
    except Exception as e:
        log.warning(f"[journal] Phase B: cannot query pending entries: {e}")
        # Still log the no-op cleanly for cold start
        log.info("[journal] Phase B: no pending entries to resolve (query failed or empty)")
        return summary

    if not pending:
        log.info("[journal] Phase B: no pending entries to resolve (clean no-op)")
        return summary

    log.info(f"[journal] Phase B: resolving {len(pending)} pending entries")

    for entry in pending:
        try:
            result = _resolve_one_entry(
                entry, coll, jsonl_path,
                _price_fn=_price_fn,
                _benchmark_fn=_benchmark_fn,
                _llm_caller=_llm_caller,
                _cost_cap_fn=_cost_cap_fn,
            )
            summary[result["status"]] = summary.get(result["status"], 0) + 1
            summary["details"].append(result)
        except Exception as e:
            log.error(f"[journal] Phase B: error resolving entry {entry.get('ticker')}: {e}")
            summary["errors"] += 1
            summary["details"].append({"ticker": entry.get("ticker"), "status": "error", "error": str(e)})

    log.info(
        f"[journal] Phase B complete: resolved={summary['resolved']}, "
        f"deferred={summary['deferred']}, skipped={summary['skipped']}, "
        f"errors={summary['errors']}"
    )
    return summary


def _resolve_one_entry(
    entry: dict,
    coll,
    jsonl_path: str,
    _price_fn=None,
    _benchmark_fn=None,
    _llm_caller=None,
    _cost_cap_fn=None,
) -> dict:
    """Resolve a single pending entry. Returns a result dict."""
    ticker = entry["ticker"]
    entry_id = str(entry.get("_id", ""))
    as_of = entry.get("as_of", entry.get("created_at", ""))

    # 1. Compute realized return
    price_fn = _price_fn or _fetch_ticker_return
    try:
        realized_return = price_fn(ticker, as_of)
    except Exception as e:
        log.warning(f"[journal] Phase B: price fetch failed for {ticker}: {e}")
        realized_return = None

    if realized_return is None:
        # Insufficient price data — skip with code
        resolved_doc = {
            **entry,
            "status": "resolved",
            "resolved_at": datetime.now(timezone.utc).isoformat(),
            "realized_return": None,
            "alpha": None,
            "benchmark_symbol": None,
            "skip_code": SKIP_INSUFFICIENT_DATA,
            "lesson": None,
            "lesson_status": "skipped",
        }
        _atomic_rewrite(entry_id, resolved_doc, jsonl_path, coll)
        return {"ticker": ticker, "status": "skipped", "skip_code": SKIP_INSUFFICIENT_DATA}

    # 2. Compute benchmark alpha
    benchmark_fn = _benchmark_fn or _fetch_benchmark_return
    benchmark_symbol = None
    benchmark_return = None
    alpha = None
    skip_code = None

    for sym in BENCHMARK_SYMBOLS:
        try:
            bench_ret = benchmark_fn(sym, as_of)
            if bench_ret is not None:
                benchmark_symbol = sym
                benchmark_return = bench_ret
                alpha = round(realized_return - bench_ret, 6)
                break
        except Exception as e:
            log.debug(f"[journal] Phase B: benchmark {sym} fetch failed: {e}")
            continue

    if benchmark_return is None:
        # Benchmark unavailable — skip alpha with explicit code
        skip_code = SKIP_BENCHMARK_UNAVAILABLE
        log.warning(f"[journal] Phase B: benchmark unavailable for {ticker} — alpha skipped with code")

    # 3. Check cost cap before LLM call
    cost_cap_fn = _cost_cap_fn or _is_cost_cap_reached
    cost_cap_reached = False
    try:
        cost_cap_reached = cost_cap_fn()
    except Exception:
        cost_cap_reached = False

    lesson = None
    lesson_status = "pending"

    if cost_cap_reached:
        lesson_status = DEFERRED_COST_CAP
        log.info(f"[journal] Phase B: cost cap reached — lesson deferred for {ticker}")
    else:
        # 4. Generate lesson via one flash call through the ladder
        llm_caller = _llm_caller or _default_lesson_caller
        try:
            lesson = llm_caller(entry, realized_return, alpha if alpha is not None else 0.0, skip_code)
            if lesson:
                lesson_status = "generated"
            else:
                lesson_status = DEFERRED_LLM_FAILED
                log.warning(f"[journal] Phase B: LLM returned no lesson for {ticker} — deferred")
        except Exception as e:
            lesson_status = DEFERRED_LLM_FAILED
            log.warning(f"[journal] Phase B: lesson generation failed for {ticker}: {e} — deferred")

    # 5. Atomic rewrite
    resolved_doc = {
        **entry,
        "status": "resolved",
        "resolved_at": datetime.now(timezone.utc).isoformat(),
        "realized_return": round(realized_return, 6) if realized_return is not None else None,
        "alpha": alpha,
        "benchmark_symbol": benchmark_symbol,
        "benchmark_return": round(benchmark_return, 6) if benchmark_return is not None else None,
        "skip_code": skip_code,
        "lesson": lesson,
        "lesson_status": lesson_status,
    }

    success = _atomic_rewrite(entry_id, resolved_doc, jsonl_path, coll)

    if success:
        if lesson_status == "generated":
            return {"ticker": ticker, "status": "resolved", "lesson_status": "generated"}
        elif lesson_status in (DEFERRED_COST_CAP, DEFERRED_LLM_FAILED):
            return {"ticker": ticker, "status": "deferred", "lesson_status": lesson_status}
        else:
            return {"ticker": ticker, "status": "skipped", "skip_code": skip_code or SKIP_INSUFFICIENT_DATA}
    else:
        return {"ticker": ticker, "status": "error", "error": "atomic_rewrite_failed"}


# ---------------------------------------------------------------------------
# Atomic rewrite (mocked-failure safe)
# ---------------------------------------------------------------------------

def _atomic_rewrite(entry_id: str, resolved_doc: dict, jsonl_path: str, coll) -> bool:
    """Atomically rewrite an entry in both JSONL and Mongo.

    Strategy (pre-transaction state preserved on failure):
      1. Read current JSONL, find the line matching this entry.
      2. Write updated JSONL to a temp file.
      3. Update Mongo (atomic document update).
      4. If Mongo succeeds: rename temp file → real JSONL (atomic on POSIX).
      5. If Mongo fails: discard temp file. Entry stays pending in both stores.

    Returns True on success, False on failure (both stores unchanged).
    """
    # Build the resolved JSONL line (strip Mongo _id for JSONL purity)
    jsonl_doc = {k: v for k, v in resolved_doc.items() if k != "_id"}
    jsonl_line = json.dumps(jsonl_doc, ensure_ascii=False, default=str)

    # 1. Read current JSONL
    try:
        if os.path.exists(jsonl_path):
            with open(jsonl_path, "r", encoding="utf-8") as f:
                lines = f.readlines()
        else:
            lines = []
    except Exception as e:
        log.error(f"[journal] atomic_rewrite: cannot read JSONL: {e}")
        return False

    # 2. Find and replace the matching line (match on thesis_hash + ticker + as_of + status=pending)
    thesis_hash = resolved_doc.get("thesis_hash", "")
    ticker = resolved_doc.get("ticker", "")
    as_of = resolved_doc.get("as_of", "")
    replaced = False
    new_lines = []
    for line in lines:
        line_stripped = line.strip()
        if not line_stripped:
            new_lines.append(line)
            continue
        try:
            obj = json.loads(line_stripped)
        except json.JSONDecodeError:
            new_lines.append(line)
            continue
        if (
            obj.get("thesis_hash") == thesis_hash
            and obj.get("ticker") == ticker
            and obj.get("as_of") == as_of
            and obj.get("status") == "pending"
            and not replaced
        ):
            new_lines.append(jsonl_line + "\n")
            replaced = True
        else:
            new_lines.append(line)

    if not replaced:
        # Entry not found in JSONL — append it (may have been Mongo-only)
        new_lines.append(jsonl_line + "\n")

    # Write to temp file
    try:
        tmp_fd, tmp_path = tempfile.mkstemp(
            dir=os.path.dirname(jsonl_path) or ".",
            suffix=".tmp",
        )
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
            f.writelines(new_lines)
            f.flush()
            os.fsync(f.fileno())
    except Exception as e:
        log.error(f"[journal] atomic_rewrite: cannot write temp JSONL: {e}")
        try:
            os.unlink(tmp_path)
        except (OSError, NameError):
            pass
        return False

    # 3. Update Mongo
    try:
        # Try ObjectId conversion for real Mongo; fall back to raw string for test mocks
        query_id = entry_id
        try:
            from bson import ObjectId
            query_id = ObjectId(entry_id)
        except Exception:
            pass  # Not a valid ObjectId — use the raw string (test mocks)
        if query_id is None:
            log.error("[journal] atomic_rewrite: no entry_id for Mongo update")
            os.unlink(tmp_path)
            return False
        update_doc = {k: v for k, v in resolved_doc.items() if k != "_id"}
        result = coll.update_one({"_id": query_id, "status": "pending"}, {"$set": update_doc})
        if result.matched_count == 0:
            log.warning(f"[journal] atomic_rewrite: Mongo entry not found or not pending (id={entry_id})")
            os.unlink(tmp_path)
            return False
    except Exception as e:
        log.error(f"[journal] atomic_rewrite: Mongo update failed: {e}")
        # Discard temp file — entry stays pending in both stores
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        return False

    # 4. Mongo succeeded — rename temp → real (atomic on POSIX)
    try:
        os.rename(tmp_path, jsonl_path)
    except Exception as e:
        log.error(f"[journal] atomic_rewrite: JSONL rename failed after Mongo update: {e}")
        # Mongo is now resolved but JSONL is still pending — this is a torn state.
        # We log it loudly but cannot auto-recover (rename is atomic or it isn't).
        # In practice os.rename on same filesystem never partially fails.
        return False

    log.info(f"[journal] atomic_rewrite: entry {entry_id} resolved in both stores")
    return True


# ---------------------------------------------------------------------------
# Price data helpers
# ---------------------------------------------------------------------------

def _fetch_ticker_return(ticker: str, as_of: str, days: int = None) -> Optional[float]:
    """Fetch realized return for a ticker from as_of to now (or +days).

    Uses yfinance. Returns the percentage return (e.g. 0.05 for +5%), or
    None if data is unavailable.
    """
    horizon = days or RESOLUTION_HORIZON_DAYS
    try:
        import yfinance as yf
        from datetime import datetime as _dt

        # Parse the as_of date
        as_of_date = _dt.fromisoformat(as_of.replace("Z", "+00:00")).date() if "T" in as_of else _dt.fromisoformat(as_of).date()
        end_date = as_of_date + timedelta(days=horizon + 5)  # buffer for weekends/holidays

        hist = yf.Ticker(ticker).history(
            start=as_of_date.isoformat(),
            end=min(end_date, _dt.now().date()).isoformat(),
            auto_adjust=True,
        )
        if hist.empty or len(hist) < 2:
            return None

        entry_price = hist["Close"].iloc[0]
        exit_price = hist["Close"].iloc[-1]
        if entry_price <= 0:
            return None
        return (exit_price - entry_price) / entry_price
    except Exception as e:
        log.debug(f"[journal] ticker return fetch failed for {ticker}: {e}")
        return None


def _fetch_benchmark_return(symbol: str, as_of: str, days: int = None) -> Optional[float]:
    """Fetch benchmark return for the same window as the ticker."""
    horizon = days or RESOLUTION_HORIZON_DAYS
    try:
        import yfinance as yf
        from datetime import datetime as _dt

        as_of_date = _dt.fromisoformat(as_of.replace("Z", "+00:00")).date() if "T" in as_of else _dt.fromisoformat(as_of).date()
        end_date = as_of_date + timedelta(days=horizon + 5)

        hist = yf.Ticker(symbol).history(
            start=as_of_date.isoformat(),
            end=min(end_date, _dt.now().date()).isoformat(),
            auto_adjust=True,
        )
        if hist.empty or len(hist) < 2:
            return None

        entry_price = hist["Close"].iloc[0]
        exit_price = hist["Close"].iloc[-1]
        if entry_price <= 0:
            return None
        return (exit_price - entry_price) / entry_price
    except Exception as e:
        log.debug(f"[journal] benchmark return fetch failed for {symbol}: {e}")
        return None


# ---------------------------------------------------------------------------
# Cost cap check
# ---------------------------------------------------------------------------

def _is_cost_cap_reached() -> bool:
    """Check if LLM_DAILY_COST_CAP_USD has been reached today.

    Delegates to the LLM router's cost tracking (llm_calls Mongo collection).
    """
    try:
        from signals.agents.llm_router import get_router, DAILY_COST_CAP_USD
        if DAILY_COST_CAP_USD <= 0:
            return False
        router = get_router()
        return router._daily_cost_exceeded()
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Lesson generation (one flash call via the ladder)
# ---------------------------------------------------------------------------

def _default_lesson_caller(
    entry: dict,
    realized_return: float,
    alpha: float,
    skip_code: Optional[str] = None,
) -> Optional[str]:
    """Generate a 2-4 sentence lesson via one flash call through the ladder.

    Uses llm_io.run_structured() for structured-output hardening.
    Returns the lesson text, or None on failure.
    """
    try:
        from ai.llm_io import run_structured

        ticker = entry.get("ticker", "?")
        action = entry.get("action", "?")
        scores = entry.get("scores", {})

        prompt = _build_lesson_prompt(ticker, action, scores, realized_return, alpha, skip_code)

        result = run_structured(
            prompt=prompt,
            schema=LESSON_SCHEMA,
            system_prompt=(
                "You are a trading reflection assistant. "
                "Generate a concise 2-4 sentence lesson from a completed trade. "
                "Output ONLY valid JSON."
            ),
            agent="journal_lesson",
            timeout=30,
        )

        if result and "lesson" in result:
            lesson = result["lesson"].strip()
            if lesson:
                return lesson
        return None
    except Exception as e:
        log.warning(f"[journal] lesson generation failed: {e}")
        return None


def _build_lesson_prompt(
    ticker: str,
    action: str,
    scores: dict,
    realized_return: float,
    alpha: float,
    skip_code: Optional[str] = None,
) -> str:
    """Build the prompt for the lesson-generating flash call."""
    scores_str = json.dumps(scores, ensure_ascii=False) if scores else "{}"
    alpha_str = f"{alpha:+.4f}" if alpha is not None else "N/A (benchmark unavailable)"
    # Format the float directly (not a pre-formatted string) — applying a %
    # specifier to a string raises ValueError, which previously caused ALL
    # lesson generation to silently fail (DEFERRED_LLM_FAILED).
    return_str = (
        f"{realized_return:+.4f} ({realized_return:+.2%})"
        if realized_return is not None
        else "N/A"
    )

    benchmark_note = ""
    if skip_code == SKIP_BENCHMARK_UNAVAILABLE:
        benchmark_note = "\nNote: Benchmark data was unavailable, so alpha could not be computed. Focus the lesson on the realized return and the decision factors."

    return f"""Analyze this completed trade decision and write a 2-4 sentence lesson.

Ticker: {ticker}
Action taken: {action}
Factor scores at decision time: {scores_str}
Realized return: {return_str}
Alpha vs benchmark: {alpha_str}{benchmark_note}

Write a concise, actionable lesson (2-4 sentences) about what this trade outcome teaches.
Focus on: what factors predicted the outcome, what was missed, or what pattern to watch for next time.
Do NOT use bullet points — write plain prose sentences.

Respond with ONLY valid JSON: {{"lesson": "your 2-4 sentence lesson here"}}"""


# ---------------------------------------------------------------------------
# Sentence count validation
# ---------------------------------------------------------------------------

def count_sentences(text: str) -> int:
    """Count sentences in text, ignoring abbreviations and decimals.

    Splits on sentence terminators (. ! ?) that are followed by whitespace
    or end-of-string, while avoiding splits on decimals (e.g. "0.05") and
    common abbreviations.
    """
    if not text:
        return 0
    # Protect decimals: replace X.Y patterns temporarily
    protected = re.sub(r'(\d)\.(\d)', r'\1<DOT>\2', text)
    # Protect common abbreviations
    for abbr in ["Mr.", "Mrs.", "Dr.", "Inc.", "Corp.", "Ltd.", "vs.", "e.g.", "i.e."]:
        protected = protected.replace(abbr, abbr.replace(".", "<DOT>"))
    # Split on sentence terminators followed by space or end
    sentences = re.split(r'[.!?]+(?:\s+|$)', protected)
    # Filter out empty/whitespace-only
    sentences = [s for s in sentences if s.strip()]
    return len(sentences)


# ---------------------------------------------------------------------------
# Injection: get lessons for final approver prompt
# ---------------------------------------------------------------------------

def get_lessons_for_injection(
    ticker: str,
    same_limit: int = SAME_TICKER_LIMIT,
    cross_limit: int = CROSS_TICKER_LIMIT,
    _coll_fn=None,
) -> dict:
    """Get resolved lessons for final approver injection.

    Returns a dict with:
      - same_ticker: up to `same_limit` resolved lessons for this ticker
      - cross_ticker: up to `cross_limit` resolved lessons from other tickers
      - summary_text: formatted block for prompt injection (or empty string)
      - n_same, n_cross: counts

    Only entries with status="resolved" AND a non-empty lesson are included.
    """
    try:
        coll = _coll_fn() if _coll_fn else _coll()
        # Same-ticker lessons (most recent first)
        same = list(
            coll.find({
                "ticker": ticker,
                "status": "resolved",
                "lesson": {"$ne": None},
                "lesson_status": "generated",
            }).sort("resolved_at", -1).limit(same_limit)
        )
        # Cross-ticker lessons (most recent first, excluding this ticker)
        cross = list(
            coll.find({
                "ticker": {"$ne": ticker},
                "status": "resolved",
                "lesson": {"$ne": None},
                "lesson_status": "generated",
            }).sort("resolved_at", -1).limit(cross_limit)
        )
        return {
            "ticker": ticker,
            "same_ticker": same,
            "cross_ticker": cross,
            "summary_text": format_lessons_for_prompt(ticker, same, cross),
            "n_same": len(same),
            "n_cross": len(cross),
        }
    except Exception as e:
        log.debug(f"[journal] lesson injection fetch failed: {e}")
        return {"ticker": ticker, "same_ticker": [], "cross_ticker": [], "summary_text": "", "n_same": 0, "n_cross": 0}


def format_lessons_for_prompt(
    ticker: str,
    same_ticker: list[dict],
    cross_ticker: list[dict],
) -> str:
    """Format resolved lessons for injection into the final approver prompt.

    Returns an empty string when no lessons are available (cold start clean —
    no empty headers or template artifacts).
    """
    if not same_ticker and not cross_ticker:
        return ""

    lines = []
    for r in same_ticker:
        alpha = r.get("alpha")
        ret = r.get("realized_return")
        date = r.get("as_of", "?")
        lesson = r.get("lesson", "")
        alpha_str = f"α{alpha:+.2%}" if alpha is not None else "α=N/A"
        ret_str = f"ret={ret:+.2%}" if ret is not None else "ret=N/A"
        lines.append(f"[{date} {ret_str} {alpha_str}] {lesson}")

    for r in cross_ticker:
        alpha = r.get("alpha")
        ret = r.get("realized_return")
        date = r.get("as_of", "?")
        other = r.get("ticker", "?")
        lesson = r.get("lesson", "")
        alpha_str = f"α{alpha:+.2%}" if alpha is not None else "α=N/A"
        ret_str = f"ret={ret:+.2%}" if ret is not None else "ret=N/A"
        lines.append(f"[{other} {date} {ret_str} {alpha_str}] {lesson}")

    return (
        "=== DECISION JOURNAL LESSONS (prior trade reflections) ===\n  "
        + "\n  ".join(lines)
        + "\n=== END LESSONS ==="
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Decision Journal CLI")
    sub = parser.add_subparsers(dest="cmd")

    sub.add_parser("resolve", help="Resolve pending entries (Phase B)")
    sub.add_parser("status", help="Show journal status")

    args = parser.parse_args()
    if args.cmd == "resolve":
        summary = resolve_pending_entries()
        print(json.dumps(summary, indent=2, default=str))
    elif args.cmd == "status":
        try:
            coll = _coll()
            pending = coll.count_documents({"status": "pending"})
            resolved = coll.count_documents({"status": "resolved"})
            with_lesson = coll.count_documents({"status": "resolved", "lesson_status": "generated"})
            deferred = coll.count_documents({"status": "resolved", "lesson_status": {"$in": [DEFERRED_COST_CAP, DEFERRED_LLM_FAILED]}})
            print(json.dumps({
                "pending": pending,
                "resolved": resolved,
                "with_lesson": with_lesson,
                "deferred_lesson": deferred,
            }, indent=2))
        except Exception as e:
            print(f"Status query failed: {e}")
    else:
        parser.print_help()
