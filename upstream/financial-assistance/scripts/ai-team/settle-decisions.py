#!/usr/bin/env python3
"""AI Team — settle past decisions vs benchmark (PR3 pilot: fund-manager only).

TradingAgents settlement.py/reflection.py pattern, minus the LLM: fetch past
decision rows from the dashboard, score each tradable call over the 5 trading
days after its date vs SPY, and write a deterministic lesson file that future
decision prompts read. HOLD-only / REVIEW-only / fallback days score nothing
and get no lesson (nothing was advised).

Idempotent (skips dates with a lesson file), read-only except the lesson dir,
and NEVER fails: any fetch/price failure logs + exits 0 so nightly-heal stays
green. Pre-deploy (no /api/ai-team/decisions yet) it just logs "unreachable".

Usage:
  settle-decisions.py --system fund-manager [--days 21]
    --dashboard https://trading-dashboard.nexvision.cc --api-key KEY
"""
import argparse
import datetime
import json
import os
import sys
import urllib.request

FM_ROOT = "/home/herbert/financial-assistance"
LESSON_DIR = os.path.join(FM_ROOT, "memory/ai-team/decisions/lessons")
BENCHMARK = "SPY"  # FM benchmark (also the dashboard marketQuotes benchmark leg)
HOLD_DAYS = 5
MIN_AGE_DAYS = 7  # date <= today-7d so the T+5 window has traded
TRADABLE = {"BUY", "SELL"}


def today():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")


def fetch_decisions(dashboard, api_key, system, days):
    url = (f"{dashboard.rstrip('/')}/api/ai-team/decisions"
           f"?system={system}&days={days}")
    req = urllib.request.Request(url, method="GET")
    req.add_header("X-API-Key", api_key or "")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp).get("decisions") or []


def eligible(decisions):
    """Decisions old enough, with ≥1 tradable call. Oldest first (stable)."""
    cutoff = (datetime.datetime.now(datetime.timezone.utc)
              - datetime.timedelta(days=MIN_AGE_DAYS)).strftime("%Y-%m-%d")
    out = []
    for d in decisions:
        if not isinstance(d, dict):
            continue
        date = str(d.get("date") or "")[:10]
        if not date or date > cutoff:
            continue
        calls = [c for c in (d.get("decisions") or [])
                 if isinstance(c, dict) and str(c.get("action") or "").upper() in TRADABLE]
        if not calls:
            continue
        if os.path.isfile(os.path.join(LESSON_DIR, f"{d.get('system')}-{date}.md")):
            continue
        out.append((date, d, calls))
    return sorted(out)


def closes(tickers, start, end):
    """Daily closes {ticker: [(date, close), ...]} via yfinance (FM venv)."""
    import yfinance as yf
    data = yf.download(" ".join(tickers), start=start, end=end,
                       auto_adjust=True, progress=False, threads=False)
    out = {}
    try:
        closes_df = data["Close"]
    except Exception:
        return out
    for t in tickers:
        try:
            col = closes_df[t] if len(tickers) > 1 else closes_df
            series = [(str(i.date()), float(v)) for i, v in col.dropna().items()]
            if series:
                out[t] = series
        except Exception:
            continue
    return out


def settle_call(action, series, bench):
    """Need t0..t5 (6 sessions). Returns (raw, alpha) or None if unsettled."""
    if len(series) < HOLD_DAYS + 1 or len(bench) < HOLD_DAYS + 1:
        return None
    c0, c5 = series[0][1], series[HOLD_DAYS][1]
    b0, b5 = bench[0][1], bench[HOLD_DAYS][1]
    if not c0 or not b0:
        return None
    raw = (c5 - c0) / c0
    return raw, raw - (b5 - b0) / b0


def lesson_text(date, system, calls, scored):
    resolved = today()
    head = [(f"---\ntitle: Settled lessons — {system} {date} "
             f"(T+{HOLD_DAYS} vs {BENCHMARK})\ndate_modified: {resolved}\n"
             f"tags: [ai-team, {system}, settled-lessons]\nresolved: {resolved}\n"
             f"status: active\nrelated: []\n---\n\n"
             f"# Settled {system} {date} — {HOLD_DAYS}d vs {BENCHMARK}\n")]
    if not scored:
        head.append("No call had a complete price window — nothing scored.\n")
        return "".join(head)
    supported = 0
    for c, raw, alpha in scored:
        ok = (alpha > 0) if c["action"] == "BUY" else (alpha < 0)
        supported += 1 if ok else 0
        head.append(
            f"- {c['symbol']} {c['action']} (conf {c['conf']}): "
            f"raw {raw:+.1%}, {BENCHMARK} {c['bench_raw']:+.1%}, "
            f"alpha {alpha:+.1%} — {'supports' if ok else 'undercuts'} the thesis.\n")
    n = len(scored)
    if supported == n:
        agg = (f"Lesson: all {n} call(s) supported — thesis filters held this day; "
               "keep the same debate-consensus bar.")
    elif supported == 0:
        agg = (f"Lesson: all {n} call(s) undercut — the day's tilt was wrong; "
               "require stronger debate consensus before sizing similar setups.")
    else:
        agg = (f"Lesson: {supported}/{n} supported — mixed day; re-check which "
               "signal leg (fund/news/tech) drove the miss before reusing it.")
    head.append(agg + "\n")
    return "".join(head)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--system", default="fund-manager")
    ap.add_argument("--days", type=int, default=21)
    ap.add_argument("--dashboard", default="https://trading-dashboard.nexvision.cc")
    ap.add_argument("--api-key", default=os.environ.get("INGEST_API_KEY", ""))
    args = ap.parse_args()

    if args.system != "fund-manager":
        print(f"[settle] pilot covers fund-manager only (asked {args.system}) — nothing to do")
        return 0
    try:
        decisions = fetch_decisions(args.dashboard, args.api_key, args.system, args.days)
    except Exception as e:
        print(f"[settle] decisions fetch failed ({e}) — skipping")
        return 0
    todo = eligible(decisions)
    if not todo:
        print("[settle] nothing to settle")
        return 0
    try:
        import yfinance  # noqa: F401 — needs the FM venv python
    except ImportError:
        print("[settle] yfinance unavailable (run with the FM venv python) — skipping")
        return 0

    os.makedirs(LESSON_DIR, exist_ok=True)
    for date, d, calls in todo:
        tickers = sorted({str(c.get("symbol") or "").upper() for c in calls} | {BENCHMARK})
        tickers = [t for t in tickers if t and len(t) <= 12]
        try:
            px = closes(tickers, date, (datetime.date.fromisoformat(date)
                                        + datetime.timedelta(days=21)).isoformat())
        except Exception as e:
            print(f"[settle] {date}: price fetch failed ({e}) — will retry tomorrow")
            continue
        bench = px.get(BENCHMARK)
        if not bench or len(bench) < HOLD_DAYS + 1:
            print(f"[settle] {date}: benchmark window incomplete — will retry tomorrow")
            continue
        scored = []
        for c in calls:
            sym = str(c.get("symbol") or "").upper()
            r = settle_call(str(c.get("action")).upper(), px.get(sym) or [], bench)
            if r is None:
                continue
            raw, alpha = r
            b0, b5 = bench[0][1], bench[HOLD_DAYS][1]
            scored.append (({"symbol": sym, "action": str(c.get("action")).upper(),
                             "conf": c.get("confidence"), "bench_raw": (b5 - b0) / b0},
                            raw, alpha))
        path = os.path.join(LESSON_DIR, f"{args.system}-{date}.md")
        try:
            with open(path, "w") as f:
                f.write(lesson_text(date, args.system, calls, scored))
            print(f"[settle] {date}: wrote {path} ({len(scored)}/{len(calls)} scored)")
        except Exception as e:
            print(f"[settle] {date}: write failed ({e})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
