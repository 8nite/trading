#!/usr/bin/env python3
"""FM MiroFish outcome resolver — labels matured forecasts vs official closes.

Reads ~/.mirofish/fm/forecasts.jsonl, resolves horizon outcomes for every VALID
forecast whose T+n sessions have elapsed, computes the frozen baselines from the
forecast's own snapshot series (point-in-time correct), appends to
~/.mirofish/fm/outcomes.jsonl and pushes to the dashboard ingest API.

Idempotent: (forecast_id, horizon) pairs already resolved are skipped.
Env: DASHBOARD_URL / INGEST_API_KEY / FM_MIROFISH_TARGET=SPY
"""
from __future__ import annotations

import json
import os
import sys

import fm_snapshot  # for NY tz + state paths

TARGET = os.environ.get("FM_MIROFISH_TARGET", "SPY")
HORIZON_N = {"t1": 1, "t5": 5, "t20": 20}
BOUNDS_BPS = {"t1": 1000, "t5": 1500, "t20": 2500}  # only to sanity-label outliers
FM_STATE = os.path.expanduser("~/.mirofish/fm")
FORECASTS = os.path.join(FM_STATE, "forecasts.jsonl")
OUTCOMES = os.path.join(FM_STATE, "outcomes.jsonl")

DASH = os.environ.get("DASHBOARD_URL", "https://trading-dashboard.nexvision.cc")
KEY = os.environ.get("INGEST_API_KEY", "")


def log(msg):
    print(msg, flush=True)


def read_jsonl(path):
    if not os.path.exists(path):
        return []
    out = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return out


def fetch_bars():
    """SPY daily closes (2y lookback covers every unresolved horizon)."""
    import yfinance as yf
    df = yf.Ticker(TARGET).history(period="2y", interval="1d", auto_adjust=True).dropna(subset=["Close"])
    return [str(d.date()) for d in df.index], [float(x) for x in df["Close"]]


def baselines_from_snapshot(snapshot, horizon_n: int):
    """Frozen-at-forecast-time baseline probabilities for ONE horizon.

    Returns {zero: p, prev_dir: p, trend5: p} — probability that the session
    `horizon_n` sessions after session_date closes up, computed ONLY from the
    snapshot's own point-in-time frozen SPY closes:
      zero     historical up-rate of n-session close-to-close returns
      prev_dir direction of the last n-session move (persistence prior)
      trend5   direction of the trailing 5-session move (fixed signal)
    """
    closes = snapshot["series"]["SPY"]["closes"]
    n = int(horizon_n)
    pairs = [closes[i + n] > closes[i] for i in range(len(closes) - n)]
    zero = round(sum(1 for up in pairs if up) / len(pairs), 4) if pairs else None
    prev_up = len(closes) > n and closes[-1] > closes[-1 - n]
    trend_up = len(closes) >= 6 and closes[-1] > closes[-6]
    cap = lambda b: 0.99 if b else 0.01  # hard predictions, capped for log-loss safety
    return {"zero": zero,
            "prev_dir": cap(prev_up) if len(closes) > n else None,
            "trend5": cap(trend_up)}


def resolve_all():
    forecasts = [r for r in read_jsonl(FORECASTS)
                 if r.get("status") == "ok" and (r.get("forecast") or {}).get("horizons")]
    done = {(o["forecast_id"], o["horizon"]) for o in read_jsonl(OUTCOMES)}
    dates, closes = fetch_bars()
    idx = {d: i for i, d in enumerate(dates)}

    pushed = 0
    for rec in forecasts:
        fc = rec["forecast"]
        sid = fc.get("session_date")
        if sid not in idx:
            continue  # session not in the bar series (holiday naming or too old) — skip
        i0 = idx[sid]
        snap_path = os.path.join(fm_snapshot.SNAP_DIR, f"{sid}.json")
        snap = None
        try:
            with open(snap_path) as f:
                snap = json.load(f)
        except (OSError, KeyError, json.JSONDecodeError):
            snap = None

        for h, n in HORIZON_N.items():
            if (fc["forecast_id"], h) in done:
                continue
            if i0 + n >= len(dates):
                continue  # not matured yet
            # baselines are horizon-specific: n-session history, frozen at forecast time
            base = None
            if snap is not None:
                try:
                    base = baselines_from_snapshot(snap, n)
                except (KeyError, TypeError, ZeroDivisionError):
                    base = None
            if base is None:
                base = {"zero": None, "prev_dir": None, "trend5": None}
            ret_bps = (closes[i0 + n] / closes[i0] - 1) * 10000
            outcome = {
                "id": f"{fc['forecast_id']}:{h}",
                "forecast_id": fc["forecast_id"], "run_id": fc.get("run_id"),
                "target": TARGET, "horizon": h,
                "session_date": sid,
                "resolved_for_session": dates[i0 + n],
                "realized_return_bps": round(ret_bps, 1),
                "realized_up": bool(ret_bps > 0),
                "prob_up": fc["horizons"][h].get("prob_up"),
                "expected_return_bps": fc["horizons"][h].get("expected_return_bps"),
                "p10_return_bps": fc["horizons"][h].get("p10_return_bps"),
                "p90_return_bps": fc["horizons"][h].get("p90_return_bps"),
                "baselines": base,
                "resolved_at": fm_snapshot._iso(fm_snapshot.ny_now()),
            }
            with open(OUTCOMES, "a") as f:
                f.write(json.dumps(outcome, ensure_ascii=False) + "\n")
            done.add((fc["forecast_id"], h))
            log(f" ✓ resolved {fc['forecast_id'][:8]}… {h}: {outcome['realized_return_bps']}bps "
                f"({'up' if ret_bps > 0 else 'down'})")
            pushed += 1

    if KEY:
        # Replay ALL local outcomes every run in idempotent chunks — a transient
        # dashboard outage must never permanently lose an already-resolved outcome.
        rows = read_jsonl(OUTCOMES)
        import urllib.request
        pushed_ok = 0
        for i in range(0, len(rows), 100):
            chunk = rows[i:i + 100]
            req = urllib.request.Request(
                f"{DASH}/api/ingest/fm-mirofish-outcome",
                data=json.dumps({"outcomes": chunk}).encode(),
                headers={"Content-Type": "application/json", "X-API-Key": KEY},
                method="POST")
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    resp.read()
                pushed_ok += len(chunk)
            except Exception as e:
                log(f" ✗ outcome push failed (chunk {i // 100}): {e}")
        if pushed:
            log(f" ✓ resolved {pushed} new outcome(s)")
        if rows:
            log(f" ✓ reconciled {pushed_ok}/{len(rows)} outcome(s) to dashboard")
    return pushed


def main():
    n = resolve_all()
    log(f"resolver done — {n} newly resolved")
    return 0


if __name__ == "__main__":
    sys.exit(main())
