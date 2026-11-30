"""Self-tests for the long-history harness (TDD core per mt4-worker skill).

Run:
  /home/herbert/trading-dashboard/.venv/bin/python \
      /home/herbert/signal-algo-trade/scripts/long_history/test_harness.py

Tests (no network; deterministic synthetic data):
  - determinism: same input -> identical trades across runs
  - prefix-truncation invariance: trades <= cut identical between full & truncated
  - no-lookahead spot check: earliest trade after the warm-up window
  - zone detection sanity: a synthetic consolidation+breakout produces a trade
  - failure handling: simulated 429 + renamed symbol -> actionable error,
    non-zero, cache untouched (no partial overwrite)
  - offline re-run reproduces the online summary (VAL-MT4-015)
"""

from __future__ import annotations
import os
import sys
import math
import shutil
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))

from strategies import STRATEGIES, SYMBOL_ORDER, StrategyConfig  # noqa: E402
import data  # noqa: E402
import evaluator  # noqa: E402
import metrics  # noqa: E402

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def synthetic_series(n=2000, seed=1, base=100.0, drift=0.0002, vol=0.012):
    """Deterministic OHLC daily series with consolidation + breakouts."""
    rng = np.random.default_rng(seed)
    closes = [base]
    for _ in range(n - 1):
        # Periods of consolidation (small vol) alternate with trend (drift).
        closes.append(closes[-1] * (1 + drift + rng.normal(0, vol)))
    c = np.array(closes)
    op = c * (1 + rng.normal(0, vol * 0.3, n))
    cl = c
    hi = np.maximum(op, cl) * (1 + np.abs(rng.normal(0, vol * 0.4, n)))
    lo = np.minimum(op, cl) * (1 - np.abs(rng.normal(0, vol * 0.4, n)))
    dates = pd.date_range("2010-01-04", periods=n, freq="B")
    return pd.DataFrame({"Date": dates, "Open": op, "High": hi, "Low": lo, "Close": cl})


def test_config():
    cfg = StrategyConfig(
        symbol="SYN", yfinance_ticker="SYN", yfinance_fallback=None,
        source_pine="synthetic", lookback=100, buckets=80, merge=1,
        active_pct=30.0, max_zone_w=7, min_signal=10, min_consol=1,
        confirm_bars=1, bo_margin=0.3, min_break_pct=0.05, cooldown=3,
        trade_long=True, trade_short=True, min_tp_pct=0.20, use_fb=True,
        fb_bars=3, min_sl_ticks=0, min_rr=1.5, session="",
        commission_type="cash_per_contract", commission_value=1.0, tick_size=0.01)
    return cfg


def test_determinism():
    print("test: determinism (same input -> identical trades)")
    cfg = test_config()
    df = synthetic_series()
    t1 = evaluator.evaluate(df, cfg)
    t2 = evaluator.evaluate(df, cfg)
    check("two runs produce same trade count", len(t1) == len(t2),
          f"{len(t1)} vs {len(t2)}")
    same = len(t1) == len(t2) and all(
        a.entry_date == b.entry_date and a.exit_date == b.exit_date
        and a.direction == b.direction
        and abs(a.entry_price - b.entry_price) < 1e-9
        and abs(a.exit_price - b.exit_price) < 1e-9
        and a.exit_reason == b.exit_reason
        for a, b in zip(t1, t2))
    check("two runs produce identical trade lists", same)
    check("produces a non-trivial number of trades", len(t1) > 5, f"got {len(t1)}")


def _completed_by(trades, cut):
    """Trades that genuinely COMPLETED by `cut` (exit_date <= cut, non-EOD).
    EOD closes are truncation/end-of-data artifacts, not lookahead evidence."""
    return [t for t in trades if t.exit_date <= cut and t.exit_reason != "EOD"]


def test_prefix_truncation():
    print("test: prefix-truncation invariance (no lookahead)")
    cfg = test_config()
    df = synthetic_series()
    full = evaluator.evaluate(df, cfg)
    for frac in (0.30, 0.55, 0.80):
        cut = df["Date"].iloc[int(len(df) * frac)]
        trunc = df[df["Date"] <= cut]
        sub = evaluator.evaluate(trunc, cfg)
        full_le = _completed_by(full, cut)
        sub_c = _completed_by(sub, cut)
        ok = len(full_le) == len(sub_c) and all(
            a.entry_date == b.entry_date and a.exit_date == b.exit_date
            and a.direction == b.direction
            and abs(a.entry_price - b.entry_price) < 1e-9
            and abs(a.exit_price - b.exit_price) < 1e-9
            and a.exit_reason == b.exit_reason
            and abs(a.net_pnl - b.net_pnl) < 1e-9
            for a, b in zip(full_le, sub_c))
        check(f"cut {frac:.2f} ({cut.date()}): completed-by-cut identical",
              ok, f"full_completed={len(full_le)} truncated_completed={len(sub_c)}")


def test_no_lookahead_warmup():
    print("test: no-lookahead spot check (earliest trade after warm-up)")
    cfg = test_config()
    df = synthetic_series()
    trades = evaluator.evaluate(df, cfg)
    if not trades:
        check("trades produced", False, "no trades")
        return
    first_entry = trades[0].entry_date
    warmup_end = df["Date"].iloc[cfg.lookback + cfg.confirm_bars]
    check("earliest trade entry is after warm-up window",
          first_entry >= warmup_end, f"first={first_entry.date()} warmup_end={warmup_end.date()}")
    # No trade references a date beyond its entry (entry uses <= entry bar).
    last_bar = df["Date"].iloc[-1]
    check("no trade entry dated after last bar",
          all(t.entry_date <= last_bar for t in trades))


def test_zone_detection():
    print("test: zone detection sanity (consolidation -> breakout trade)")
    cfg = test_config()
    # Build a series: flat consolidation then a breakout up.
    n = 400
    dates = pd.date_range("2010-01-04", periods=n, freq="B")
    base = 100.0
    c = np.full(n, base, dtype=float)
    # First 250 bars: tight consolidation around 100 with tiny noise.
    rng = np.random.default_rng(7)
    c[:250] = base + rng.normal(0, 0.01, 250)  # tight: well below min_break_pct
    # Then a breakout: ramp up.
    for i in range(250, n):
        c[i] = c[i - 1] * 1.005
    op = c.copy(); cl = c.copy()
    hi = np.maximum(op, cl) + 0.02
    lo = np.minimum(op, cl) - 0.02
    df = pd.DataFrame({"Date": dates, "Open": op, "High": hi, "Low": lo, "Close": cl})
    trades = evaluator.evaluate(df, cfg)
    check("consolidation+breakout produces >=1 trade", len(trades) >= 1, f"got {len(trades)}")
    if trades:
        check("first trade is a long (broke up)", trades[0].direction == 1,
              f"dir={trades[0].direction}")
        warmup = dates[cfg.lookback + cfg.confirm_bars]
        check("first trade entry after warm-up window",
              trades[0].entry_date >= warmup, f"entry={trades[0].entry_date.date()}")


def test_failure_429():
    print("test: simulated 429 -> backoff retry, actionable error, non-zero, cache intact")
    tmp = Path(tempfile.mkdtemp(prefix="lh-cache-"))
    orig = data.CACHE_DIR
    orig_backoff = data.BACKOFF_SCHEDULE
    data.CACHE_DIR = tmp
    data.BACKOFF_SCHEDULE = (0.05, 0.1, 0.2)  # fast backoff for tests
    try:
        before = data.cache_checksums()
        cfg = STRATEGIES["BTCUSD"]
        raised = False
        err = None
        try:
            data.get_or_fetch("BTCUSD", cfg.yfinance_ticker, cfg.yfinance_fallback,
                              years=5, offline=False, simulate="429")
        except data.FetchError as e:
            raised = True
            err = str(e)
        after = data.cache_checksums()
        check("429 raised FetchError", raised)
        check("429 error names the ticker", err and "429" in err, err or "")
        check("429 error is actionable (names symbol)", err and "BTC-USD" in err, err or "")
        check("cache untouched after 429 failure", before == after,
              f"before={before} after={after}")
        check("no partial artifact written", not (tmp / "BTCUSD.csv").exists()
              and not (tmp / "BTCUSD.csv.tmp").exists())
    finally:
        data.CACHE_DIR = orig
        data.BACKOFF_SCHEDULE = orig_backoff
        shutil.rmtree(tmp, ignore_errors=True)


def test_failure_renamed():
    print("test: simulated renamed symbol -> actionable error, non-zero, cache intact")
    tmp = Path(tempfile.mkdtemp(prefix="lh-cache-"))
    orig = data.CACHE_DIR
    data.CACHE_DIR = tmp
    try:
        before = data.cache_checksums()
        cfg = STRATEGIES["WTI"]
        raised = False
        err = None
        try:
            data.get_or_fetch("WTI", cfg.yfinance_ticker, cfg.yfinance_fallback,
                              years=5, offline=False, simulate="renamed")
        except data.FetchError as e:
            raised = True
            err = str(e)
        after = data.cache_checksums()
        check("renamed raised FetchError", raised)
        check("renamed error is actionable (mentions renamed/unknown)",
              err and ("renamed" in err or "unknown" in err), err or "")
        check("cache untouched after renamed failure", before == after)
        check("no partial artifact written", not (tmp / "WTI.csv").exists())
    finally:
        data.CACHE_DIR = orig
        shutil.rmtree(tmp, ignore_errors=True)


def test_fallback_ticker_on_primary_failure():
    """Primary ticker failure falls through to the fallback ticker.

    Regression for the blocking mt4-milestone2-fixes bug: last_err was not
    reset between candidate iterations, so a primary (^GSPC) failure left
    last_err set and the fallback (ES=F) success branch was skipped by the
    `if last_err is not None: continue` guard -> 'all fetch attempts failed'
    even though the fallback would have succeeded. With the fix, last_err
    is reset to None at the start of each candidate iteration, so the
    fallback's successful fetch is honored. (VAL-MT4-020 failure path.)
    """
    print("test: primary ticker failure -> fallback ticker used (VAL-MT4-020)")
    tmp = Path(tempfile.mkdtemp(prefix="lh-cache-"))
    orig_cache = data.CACHE_DIR
    orig_do_fetch = data._do_fetch
    data.CACHE_DIR = tmp
    try:
        df_synthetic = synthetic_series(n=500, seed=42)

        def fake_do_fetch(ticker, start, end, simulate):
            if ticker == "^GSPC":
                raise data.FetchError(
                    "^GSPC: no data returned — symbol may be delisted, "
                    "renamed, or unknown")
            if ticker == "ES=F":
                return df_synthetic.copy()
            raise AssertionError(f"unexpected ticker requested: {ticker}")

        data._do_fetch = fake_do_fetch

        raised = False
        err = None
        df = None
        try:
            df = data.fetch_symbol("SPX500", "^GSPC", "ES=F",
                                   years=2, simulate="")
        except data.FetchError as e:
            raised = True
            err = str(e)

        check("primary-failure did NOT raise (fallback used)", not raised,
              err or "")
        check("fallback returned a non-empty frame",
              df is not None and len(df) > 0, f"df is None or empty")
        check("returned frame matches synthetic fallback data",
              df is not None and len(df) == len(df_synthetic),
              f"got {len(df) if df is not None else 0} "
              f"vs synthetic {len(df_synthetic)}")
        # Negative control: when there is no fallback, primary failure raises.
        raised_nofb = False
        try:
            data.fetch_symbol("SPX500", "^GSPC", None, years=2, simulate="")
        except data.FetchError:
            raised_nofb = True
        check("primary-failure with no fallback raises (sanity)",
              raised_nofb)
    finally:
        data.CACHE_DIR = orig_cache
        data._do_fetch = orig_do_fetch
        shutil.rmtree(tmp, ignore_errors=True)


def test_offline_reproducibility():
    print("test: offline re-run reproduces online summary (VAL-MT4-015)")
    # Use synthetic cached data so this is network-free.
    tmp = Path(tempfile.mkdtemp(prefix="lh-cache-"))
    orig = data.CACHE_DIR
    data.CACHE_DIR = tmp
    try:
        df = synthetic_series(n=1500, seed=11)
        df.to_csv(tmp / "SYN.csv", index=False)
        cfg = test_config()
        # Online (cache hit) and offline both serve from cache.
        online = data.get_or_fetch("SYN", "SYN", None, offline=False)
        offline = data.get_or_fetch("SYN", "SYN", None, offline=True)
        check("offline returns same row count", len(online) == len(offline))
        t1 = evaluator.evaluate(online, cfg)
        t2 = evaluator.evaluate(offline, cfg)
        check("evaluator identical online vs offline", len(t1) == len(t2) and all(
            a.entry_date == b.entry_date and a.exit_date == b.exit_date
            and abs(a.net_pnl - b.net_pnl) < 1e-9 for a, b in zip(t1, t2)))
    finally:
        data.CACHE_DIR = orig
        shutil.rmtree(tmp, ignore_errors=True)


def test_metrics():
    print("test: metrics computation")
    cfg = test_config()
    df = synthetic_series()
    trades = evaluator.evaluate(df, cfg)
    m = metrics.compute_metrics(trades)
    check("metrics has trades count", m["trades"] == len(trades))
    if m["trades"] > 0:
        check("PF is finite or inf (no NaN)", not math.isnan(m["PF"]),
              f"PF={m['PF']}")
        check("win_rate in [0,100]", 0.0 <= m["win_rate"] <= 100.0)
        check("max_dd <= 0", m["max_dd"] <= 0.0, f"max_dd={m['max_dd']}")


def main():
    print("=" * 70)
    print("long-history harness self-tests")
    print("=" * 70)
    test_determinism()
    test_prefix_truncation()
    test_no_lookahead_warmup()
    test_zone_detection()
    test_failure_429()
    test_failure_renamed()
    test_fallback_ticker_on_primary_failure()
    test_offline_reproducibility()
    test_metrics()
    print("-" * 70)
    print(f"RESULT: {PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
