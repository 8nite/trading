"""Jev news pre-filter shadow (top-50 universe, advisory-only).

Same inputs as news_benefit (top-50 FM candidates + last-24h news_articles),
but verdicts come from Jev SystemOne (Noul + Choice) instead of the debate
LLM. Rows land in `jev_news_shadow`, outcomes in
`jev_news_shadow_outcomes` — directly comparable to news_benefit(_outcomes)
for the two-week shadow review (Jev vs LLM vs VADER).

Shadow-only: verdicts never enter the score blend, debate, or sizing.
Tickers with no linked articles are skipped honestly (no coverage, zero
spend). Kill switches: JEV_SHADOW_ENABLED=0 (wrapper no-ops) and
JEV_ENABLED=0 (call_jev no-ops, zero network).

CLI:
    python -m signals.jev_news_shadow collect [--date YYYY-MM-DD]
    python -m signals.jev_news_shadow resolve [--date YYYY-MM-DD]
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime, timedelta, timezone
from typing import Optional

from signals import news_benefit as nb
from signals.agents.llm_router import call_jev

log = logging.getLogger(__name__)

QUESTIONS = {
    "benefit": {"type": "noul",
                "instructions": "Is this news beneficial for the ticker over the next 1-5 sessions?"},
    "direction": {"type": "choice",
                  "instructions": "Which way does this news point the ticker?",
                  "criteria": {"benefit": "News supports higher prices",
                               "harm": "News supports lower prices"}},
}

HORIZONS = ("T+1", "T+5")


def _col(name: str):
    from db.mongo import get_collection
    return get_collection(name)


def articles_for_ticker(ticker: str, articles: list[dict]) -> list[dict]:
    """Articles tagged to ticker; empty means no coverage (skip, don't guess)."""
    return [a for a in articles if str(a.get("ticker", "")).upper() == ticker.upper()]


def build_state(ticker: str, articles: list[dict]) -> str:
    """Compact Jev state: ticker + clipped headlines. Pure."""
    lines = [f"Ticker {ticker.upper()}. Headlines (last 24h):"]
    for a in articles[:8]:
        title = str(a.get("title", ""))[:160].replace("\n", " ")
        summary = str(a.get("summary", ""))[:300].replace("\n", " ")
        lines.append(f"[{a.get('id', '?')}] {title} — {summary}")
    return "\n".join(lines)


def parse_answers(answers: dict) -> tuple[Optional[float], Optional[str]]:
    """Extract (noul, direction) or (None, None) on anything invalid. Pure."""
    try:
        b = answers.get("benefit", {})
        d = answers.get("direction", {})
        noul = float(b.get("noul")) if isinstance(b, dict) else float("nan")
        direction = d.get("choice") if isinstance(d, dict) else None
    except (TypeError, ValueError):
        return None, None
    if not (0.0 <= noul <= 1.0):
        return None, None
    if direction not in ("benefit", "harm"):
        return None, None
    return round(noul, 3), direction


def collect(date_str: str, since=None, closes_cache: dict = None) -> dict:
    """One Jev verdict per covered ticker; upserts into jev_news_shadow.

    `since` anchors the 24h article window (default: now-24h, the daily
    shape). Backfill passes an explicit anchor so past dates replay the
    window the daily run would have seen.
    """
    tickers = nb.get_universe()
    since = since or (datetime.now(timezone.utc) - timedelta(hours=nb.LOOKBACK_HOURS))
    articles = nb.get_fresh_articles(since)
    stored = skipped = 0
    for ticker in tickers:
        tagged = articles_for_ticker(ticker, articles)
        if not tagged:
            skipped += 1  # no coverage — honest skip, zero spend
            continue
        answers = call_jev(build_state(ticker, tagged), QUESTIONS,
                           agent="jev-news-shadow")
        if not answers:
            skipped += 1  # Jev abstained / disabled / down
            continue
        noul, direction = parse_answers(answers)
        if direction is None:
            log.warning(f"[collect] {ticker}: invalid Jev answers, skipped")
            skipped += 1
            continue
        _col("jev_news_shadow").update_one(
            {"_id": nb.dedupe_id(date_str, ticker)},
            {"$set": {"_id": nb.dedupe_id(date_str, ticker), "date": date_str,
                      "ticker": ticker, "jev_noul": noul,
                      "jev_direction": direction,
                      "article_ids": [str(a.get("id", ""))[:120] for a in tagged[:8]],
                      "model": "jev-1.13-free",
                      "generated_at": datetime.now(timezone.utc).isoformat()}},
            upsert=True)
        stored += 1
    return {"date": date_str, "universe": len(tickers),
            "articles": len(articles), "stored": stored, "skipped": skipped}


def resolve(date_str: str, closes_cache: dict = None) -> dict:
    """Label matured rows for date_str, both horizons, vs official closes."""
    rows = list(_col("jev_news_shadow").find({"date": date_str}))
    closes_cache = closes_cache if closes_cache is not None else {}
    need = {"T+1": 1, "T+5": 5}
    resolved = skipped = 0
    for r in rows:
        if r["ticker"] not in closes_cache:
            try:
                closes_cache[r["ticker"]] = nb._closes(r["ticker"])
            except Exception as e:
                log.warning(f"[resolve] {r['ticker']}: price fetch failed: {e}")
                skipped += 1
                continue
        closes = closes_cache[r["ticker"]]
        idx = next((i for i, (d, _) in enumerate(closes) if d >= date_str), None)
        if idx is None:
            skipped += 1
            continue
        for horizon, n in need.items():
            if idx + n >= len(closes):
                skipped += 1  # not matured yet
                continue
            base, last = closes[idx][1], closes[idx + n][1]
            if not base:
                skipped += 1
                continue
            bps = round((last - base) / base * 10_000, 1)
            _col("jev_news_shadow_outcomes").update_one(
                {"_id": f"{r['_id']}:{horizon}"},
                {"$set": {"_id": f"{r['_id']}:{horizon}", "date": date_str,
                          "ticker": r["ticker"], "direction": r["jev_direction"],
                          "horizon": horizon, "jev_noul": r.get("jev_noul"),
                          "realized_return_bps": bps,
                          "direction_correct": nb.direction_correct(r["jev_direction"], bps),
                          "resolved_at": datetime.now(timezone.utc)}},
                upsert=True)
            resolved += 1
    return {"date": date_str, "resolved": resolved, "skipped": skipped}


def compare() -> dict:
    """Head-to-head table: Jev vs LLM pilot outcomes per horizon. Pure reads."""
    out: dict = {}
    for key, colname in (("jev", "jev_news_shadow_outcomes"),
                         ("llm", "news_benefit_outcomes")):
        rows = list(_col(colname).find({}))
        per: dict = {}
        for h in HORIZONS:
            r = [x for x in rows if x.get("horizon") == h]
            hits = sum(1 for x in r if x.get("direction_correct"))
            per[h] = {"n": len(r), "hits": hits,
                      "hit_rate": round(hits / len(r), 3) if r else None}
        out[key] = per
    jrows = list(_col("jev_news_shadow_outcomes").find({}))
    strong = [r for r in jrows if abs(r.get("jev_noul", 0.5) - 0.5) > 0.2]
    hits = sum(1 for r in strong if r.get("direction_correct"))
    out["jev_high_conviction"] = {"n": len(strong), "hits": hits,
                                  "hit_rate": round(hits / len(strong), 3) if strong else None}
    out["jev_total_n"] = len(jrows)
    return out


def backfill(start: str, end: str) -> dict:
    """Replay past weekdays: collect with anchored windows, then resolve.

    Window anchor = date 22:00 UTC minus 24h (≈ what a 17:00 ET daily run
    sees; off by 1h for EDT dates — immaterial over 24h). Weekends skipped.
    Idempotent upserts; safe to re-run.
    """
    from datetime import date as date_cls
    day, last = date_cls.fromisoformat(start), date_cls.fromisoformat(end)
    out = {"from": start, "to": end, "dates": []}
    closes_cache: dict = {}
    while day <= last:
        if day.weekday() < 5:  # Mon–Fri only
            ds = day.isoformat()
            anchor = datetime(day.year, day.month, day.day, 22, 0,
                              tzinfo=timezone.utc)
            c = collect(ds, since=anchor - timedelta(hours=nb.LOOKBACK_HOURS))
            r = resolve(ds, closes_cache=closes_cache)
            out["dates"].append({"date": ds, **c, **{f"resolved_{k}": v for k, v in r.items() if k != "date"}})
        day += timedelta(days=1)
    return out


def _cli() -> int:
    p = argparse.ArgumentParser(description="Jev news pre-filter shadow")
    sub = p.add_subparsers(dest="cmd", required=True)
    s_c = sub.add_parser("collect", help="Jev verdicts for covered tickers")
    s_c.add_argument("--date", default=None)
    s_r = sub.add_parser("resolve", help="Resolve matured rows vs closes")
    s_r.add_argument("--date", default=None)
    s_b = sub.add_parser("backfill", help="Replay past weekdays (collect+resolve)")
    s_b.add_argument("--from", dest="start", required=True)
    s_b.add_argument("--to", dest="end", required=True)
    sub.add_parser("compare", help="Head-to-head Jev vs LLM outcomes table")
    args = p.parse_args()
    if args.cmd == "compare":
        print(json.dumps(compare(), indent=2))
        return 0
    if args.cmd == "collect":
        date_str = args.date or datetime.now(timezone.utc).date().isoformat()
        print(json.dumps(collect(date_str), indent=2))
        return 0
    if args.cmd == "backfill":
        print(json.dumps(backfill(args.start, args.end), indent=2))
        return 0
    date_str = args.date or (datetime.now(timezone.utc) - timedelta(days=7)).date().isoformat()
    print(json.dumps(resolve(date_str), indent=2))
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    sys.exit(_cli())
