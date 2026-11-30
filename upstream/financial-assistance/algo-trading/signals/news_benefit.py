"""Daily news → stock-benefit analysis (top-50 universe, advisory-only).

Once a day the wrapper (`scripts/ai-team/news-benefit.sh`) feeds the top-50
FM candidates + the last 24h of `news_articles` to one LLM call, validates the
strict-JSON answer here, and upserts it into `news_benefit`. A daily resolver
labels matured T+1/T+5 rows against official closes into
`news_benefit_outcomes`.

Advisory-only: rows are review notes (benefit|harm + reason), never scores,
never orders. Nothing here touches the 0.50/0.20/0.30 blend, the debate, or
sizing. Kill switch: NEWS_BENEFIT_ENABLED=0 (wrapper no-ops).

CLI:
    python -m signals.news_benefit input [--date YYYY-MM-DD] [--out FILE]
    python -m signals.news_benefit validate --in LLM_JSON [--date YYYY-MM-DD] [--out FILE]
    python -m signals.news_benefit store --in DOCS_JSON
    python -m signals.news_benefit resolve [--date YYYY-MM-DD]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from typing import Optional

log = logging.getLogger(__name__)

TOP_N = int(os.getenv("NEWS_BENEFIT_TOP_N", "50"))
ARTICLE_LIMIT = int(os.getenv("NEWS_BENEFIT_ARTICLES", "20"))
LOOKBACK_HOURS = int(os.getenv("NEWS_BENEFIT_LOOKBACK_H", "24"))

DIRECTIONS = ("benefit", "harm")
HORIZONS = ("T+1", "T+5")
TICKER_RE = re.compile(r"^[A-Z0-9.\-]{1,12}$")
# Advisory-only allowlist: anything shaped like an execution directive is rejected.
BANNED_KEYS = ("lots", "shares", "qty", "order", "market_buy", "market_sell",
               "exec", "shell", "http")


def dedupe_id(date_str: str, ticker: str) -> str:
    return f"{date_str}:{ticker.upper()}"


def _banned_found(raw: object) -> Optional[str]:
    blob = json.dumps(raw, default=str)
    for key in BANNED_KEYS:
        if re.search(rf'"{key}"\s*:', blob, re.IGNORECASE):
            return key
    return None


def validate_item(raw: dict, universe: set[str], date_str: str) -> tuple[list[str], Optional[dict]]:
    """Validate one benefit/harm row. Returns (errors, doc|None). Pure."""
    errors: list[str] = []
    if not isinstance(raw, dict):
        return ["item must be an object"], None
    banned = _banned_found(raw)
    if banned:
        return [f'field "{banned}" is not allowed in advisory rows'], None
    ticker = str(raw.get("ticker", "")).upper().strip()
    direction = str(raw.get("direction", "")).strip()
    horizon = str(raw.get("horizon", "")).strip()
    reason = str(raw.get("reason", "")).strip()
    invalidation = str(raw.get("invalidation", "")).strip()
    magnitude = raw.get("magnitude")
    article_ids = raw.get("article_ids", [])

    if not TICKER_RE.match(ticker):
        errors.append(f"ticker {ticker!r} must match [A-Z0-9.-]{{1,12}}")
    elif ticker not in universe:
        errors.append(f"ticker {ticker} outside the top-50 universe")
    if direction not in DIRECTIONS:
        errors.append(f"direction must be one of {'|'.join(DIRECTIONS)}")
    if not isinstance(magnitude, (int, float)) or not (0 <= magnitude <= 1):
        errors.append("magnitude must be a number in [0,1]")
    if horizon not in HORIZONS:
        errors.append(f"horizon must be one of {'|'.join(HORIZONS)}")
    if not reason or len(reason) > 140:
        errors.append("reason is required (<=140 chars)")
    if len(invalidation) > 160:
        errors.append("invalidation must be <=160 chars")
    if not isinstance(article_ids, list) or len(article_ids) > 8 or \
            any(not isinstance(a, str) or not a for a in article_ids):
        errors.append("article_ids must be a list of <=8 id strings")
    if errors:
        return errors, None
    return [], {
        "_id": dedupe_id(date_str, ticker),
        "date": date_str,
        "ticker": ticker,
        "direction": direction,
        "magnitude": round(float(magnitude), 3),
        "horizon": horizon,
        "reason": reason,
        "invalidation": invalidation,
        "article_ids": [str(a)[:120] for a in article_ids],
    }


def validate_payload(raw: dict, universe: set[str], date_str: str) -> tuple[list[str], list[dict]]:
    """Validate a whole LLM answer. Returns (errors, docs). Pure."""
    if not isinstance(raw, dict):
        return ["payload must be an object"], []
    items = raw.get("items")
    if not isinstance(items, list):
        return ["payload.items must be a list"], []
    if len(items) > TOP_N:
        return [f"payload.items capped at {TOP_N}"], []
    errors: list[str] = []
    docs: list[dict] = []
    seen: set[str] = set()
    for i, item in enumerate(items):
        item_errors, doc = validate_item(item if isinstance(item, dict) else {}, universe, date_str)
        if doc is None:
            errors.extend(f"items[{i}]: {e}" for e in item_errors)
            continue
        if doc["_id"] in seen:
            errors.append(f"items[{i}]: duplicate ticker {doc['ticker']}")
            continue
        seen.add(doc["_id"])
        docs.append(doc)
    return errors, docs


def build_analyzer_input(date_str: str, tickers: list[str], articles: list[dict]) -> dict:
    """Build the compact JSON fed to the one daily LLM call. Pure."""
    clipped = []
    for a in articles[:ARTICLE_LIMIT]:
        clipped.append({
            "id": str(a.get("article_id", ""))[:120],
            "ticker": str(a.get("ticker", "")).upper()[:12],
            "title": str(a.get("title", ""))[:200].replace("\n", " "),
            "summary": str(a.get("summary", ""))[:600].replace("\n", " "),
            "source": str(a.get("source", ""))[:60],
            "published_at": str(a.get("published_at", ""))[:30],
        })
    return {"date": date_str, "universe": [t.upper() for t in tickers[:TOP_N]], "articles": clipped}


def direction_correct(predicted: str, realized_bps: float) -> bool:
    """Pure: benefit→up (>0), harm→down (<0). Zero realized never counts as a hit."""
    if realized_bps > 0:
        return predicted == "benefit"
    if realized_bps < 0:
        return predicted == "harm"
    return False


# ─── Thin Mongo edges (not pure; keep minimal) ───────────────────────────

def _col(name: str):
    from db.mongo import get_collection
    return get_collection(name)


def get_universe(top_n: int = TOP_N) -> list[str]:
    rows = list(_col("candidates").find({"eligible": {"$ne": False}})
                .sort("fundamental_score", -1).limit(top_n * 2))
    out = [str(r.get("ticker", "")).upper() for r in rows
           if TICKER_RE.match(str(r.get("ticker", "")).upper())]
    return out[:top_n]


def get_fresh_articles(since) -> list[dict]:
    col = _col("news_articles")
    try:
        rows = list(col.find({"$or": [{"first_seen_at": {"$gte": since}},
                                        {"first_seen_at": None, "fetched_at": {"$gte": since}}]})
                    .sort("first_seen_at", -1).limit(ARTICLE_LIMIT * 2))
    except Exception:
        rows = []
    for r in rows:
        r.pop("_id", None)
        for k in ("published_at", "first_seen_at", "fetched_at"):
            v = r.get(k)
            r[k] = v.isoformat() if hasattr(v, "isoformat") else (str(v or "")[:30])
    return rows[:ARTICLE_LIMIT]


def store_docs(docs: list[dict], generated_at: str) -> int:
    col = _col("news_benefit")
    try:
        col.create_index([("date", 1), ("ticker", 1)], name="date_ticker")
    except Exception:
        pass
    n = 0
    for d in docs:
        col.update_one({"_id": d["_id"]},
                       {"$set": {**d, "generated_at": generated_at}}, upsert=True)
        n += 1
    return n


def _closes(ticker: str) -> list[tuple[str, float]]:
    import yfinance as yf
    hist = yf.Ticker(ticker).history(period="1mo", auto_adjust=True)
    if hist is None or hist.empty:
        return []
    out = []
    for ts, row in hist.iterrows():
        try:
            out.append((ts.date().isoformat(), float(row["Close"])))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def resolve(date_str: str) -> dict:
    """Label matured rows for date_str (T+1 needs 1 later session, T+5 needs 5)."""
    rows = list(_col("news_benefit").find({"date": date_str}))
    horizon_sessions = {"T+1": 1, "T+5": 5}
    resolved = skipped = 0
    for r in rows:
        need = horizon_sessions.get(r.get("horizon", ""), 1)
        try:
            closes = _closes(r["ticker"])
        except Exception as e:
            log.warning(f"[resolve] {r['ticker']}: price fetch failed: {e}")
            skipped += 1
            continue
        idx = next((i for i, (d, _) in enumerate(closes) if d >= date_str), None)
        if idx is None or idx + need >= len(closes):
            skipped += 1  # not matured yet
            continue
        base, last = closes[idx][1], closes[idx + need][1]
        if not base:
            skipped += 1
            continue
        bps = round((last - base) / base * 10_000, 1)
        _col("news_benefit_outcomes").update_one(
            {"_id": f"{r['_id']}:{r['horizon']}"},
            {"$set": {"_id": f"{r['_id']}:{r['horizon']}", "date": date_str,
                      "ticker": r["ticker"], "direction": r["direction"],
                      "horizon": r["horizon"], "realized_return_bps": bps,
                      "direction_correct": direction_correct(r["direction"], bps),
                      "resolved_at": datetime.now(timezone.utc)}},
            upsert=True)
        resolved += 1
    return {"date": date_str, "resolved": resolved, "skipped": skipped}


def _cli() -> int:
    p = argparse.ArgumentParser(description="Daily news-benefit analyzer")
    sub = p.add_subparsers(dest="cmd", required=True)
    s_in = sub.add_parser("input", help="Build analyzer input JSON from Mongo")
    s_in.add_argument("--date", default=None)
    s_in.add_argument("--out", default=None)
    s_val = sub.add_parser("validate", help="Validate an LLM answer file")
    s_val.add_argument("--in", dest="src", required=True)
    s_val.add_argument("--date", default=None)
    s_val.add_argument("--out", default=None)
    s_st = sub.add_parser("store", help="Upsert validated docs into Mongo")
    s_st.add_argument("--in", dest="src", required=True)
    s_res = sub.add_parser("resolve", help="Resolve matured rows vs closes")
    s_res.add_argument("--date", default=None)
    args = p.parse_args()

    if args.cmd == "input":
        date_str = args.date or datetime.now(timezone.utc).date().isoformat()
        tickers = get_universe()
        since = datetime.now(timezone.utc) - timedelta(hours=LOOKBACK_HOURS)
        payload = build_analyzer_input(date_str, tickers, get_fresh_articles(since))
        blob = json.dumps(payload, indent=2)
        (open(args.out, "w").write(blob) if args.out else print(blob))
        log.info(f"[input] date={date_str} tickers={len(payload['universe'])} articles={len(payload['articles'])}")
        return 0
    if args.cmd == "validate":
        date_str = args.date or datetime.now(timezone.utc).date().isoformat()
        raw = json.load(open(args.src))
        # LLM may wrap in {payload:...} or return the items list bare
        if isinstance(raw, list):
            raw = {"items": raw}
        universe = set(get_universe())
        errors, docs = validate_payload(raw, universe, date_str)
        if errors:
            print(json.dumps({"errors": errors}, indent=2))
            return 1
        blob = json.dumps({"date": date_str, "docs": docs}, indent=2)
        (open(args.out, "w").write(blob) if args.out else print(blob))
        log.info(f"[validate] date={date_str} docs={len(docs)}")
        return 0
    if args.cmd == "store":
        raw = json.load(open(args.src))
        docs = raw.get("docs", raw if isinstance(raw, list) else raw.get("items", []))
        # Accept validated docs or raw items (re-validate against live universe)
        if docs and "_id" not in docs[0]:
            universe = set(get_universe())
            date_str = raw.get("date", datetime.now(timezone.utc).date().isoformat())
            errors, docs = validate_payload({"items": docs}, universe, date_str)
            if errors:
                print(json.dumps({"errors": errors}, indent=2))
                return 1
        n = store_docs(docs, datetime.now(timezone.utc).isoformat())
        print(json.dumps({"stored": n}))
        return 0
    if args.cmd == "resolve":
        date_str = args.date or (datetime.now(timezone.utc) - timedelta(days=7)).date().isoformat()
        print(json.dumps(resolve(date_str), indent=2))
        return 0
    return 1


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    sys.exit(_cli())
