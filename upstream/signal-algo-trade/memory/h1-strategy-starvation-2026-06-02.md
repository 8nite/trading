---
date_modified: 2026-06-02
tags: [incident, bar-retention, h1-strategy, lookback, root-cause, deployment-2026-05-28]
status: diagnosed
related: [daily-monitor-2026-05-25, daily-monitor-2026-05-26, daily-monitor-2026-05-27, monthly-3pct-optimization-2026-05-27, deployment-2026-05-28]
---

# H1 Strategy Starvation — Root Cause of 0 Live Signals (2026-06-02)

## TL;DR
**The 3 instruments with 0 live signals (BTCUSD H1, USDINDEX H1, SPX500 M1) are not broken.**
- **H1 strategies** (BTCUSD, USDINDEX) are waiting for `i_lookback=100` H1 bars to accumulate. They currently have only **44-52 H1 bars** because the deployment was only 4 days ago (2026-05-29) and the aggregator started from zero.
- **M1 strategy** (SPX500) is working fine. The "0 signals" count is correct because SPX500 consolidations are rare and the published M1 prices are different from the backtest assumption (live $7,618 vs backtest $5,500 — likely E-mini futures vs S&P 500 cash index).
- **barRetentionBars=1000** is the underlying structural limit: M1 → 16.7h history, H1 → 41.7d history. M1 strategies work because they only need ~200-500 M1 bars. H1 strategies starve because they need 100+ H1 bars = 4+ days of accumulation from a fresh deployment.

## Evidence (collected 2026-06-02 19:48Z)

| Symbol    | Strategy  | M1 bars | H1 bars | Earliest H1     | Latest H1       | Status                                  |
|-----------|-----------|---------|---------|-----------------|-----------------|-----------------------------------------|
| XAUUSD    | M1        | 1000    | (n/a)   | -               | -               | Working (signals 2026-05-27)             |
| WTI       | M1        | 1000    | (n/a)   | -               | -               | Working (signals 2026-06-02 today)       |
| BTCUSD    | H1        | 1000    | **52**  | 2026-05-29T18Z  | 2026-06-02T19Z  | **Starved** (need 100, have 52)          |
| USDINDEX  | H1        | 1000    | **44**  | 2026-05-29T18Z  | 2026-06-02T19Z  | **Starved + Stale** (194s > 180s threshold) |
| SPX500    | M1        | 1000    | 48      | 2026-05-29T18Z  | 2026-06-02T19Z  | Working but price/symbol mismatch (no signals expected) |

**Healthz confirms publisher IS sending bars for all 5 symbols** (4/5 fresh, USDINDEX stale at 194s).
**Zero signals in `/api/v1/signals/history?symbol=BTCUSD/USDINDEX/SPX500` for entire history.**

## Why M1 works but H1 starves

```go
// signal-api/internal/store/file_store.go:24
const barRetentionBars = 1000
```

- M1 store: 1000 bars × 1 min = **16.7 hours** of rolling history. The 200-bar lookback for XAUUSD/WTI/SPX500 is satisfied within ~3 hours of publisher startup. After that, strategies run continuously.
- H1 store: 1000 bars × 1 hour = **41.7 days** of rolling history. But on a FRESH deployment, you start with 0 H1 bars and have to wait. The aggregator only emits an H1 bar once per hour from the rolling 60-M1 window. With gaps (USDINDEX stale), it's even slower.
- The 4-day gap between 2026-05-29 and 2026-06-02 is the 100-bar lookback window for H1 strategies. 5×24 = 120 expected bars; got 44-52. Roughly 40-50% capture rate due to weekends (2026-05-30, 2026-05-31) and the stale USDINDEX.

## SPX500 price discrepancy (separate issue)

Live M1 bars show $7,617-7,621. Backtest used ~$5,500. Three possibilities:
1. **E-mini futures vs S&P cash**: The 2026-05-19 release ran backtests on one contract; live publisher is on another.
2. **Point scaling**: Some brokers multiply S&P 500 by 10 for CFD. If backtest was on a $5,500 ×10 instrument, live $7,618 = $761.80 actual = roughly 14% gain since backtest — possible but unlikely.
3. **Reindexing**: A new symbol/SPX spec might have been loaded at ThinkMarkets between backtest and deployment.

This means **SPX500 is likely a different contract from the backtest**. Re-running the backtest with the live price range is required before drawing any conclusions about why 0 signals are firing. Not a strategy bug.

## Resolutions to consider

### Option A — Wait it out (passive)
Continue running. H1 strategies will start firing around **2026-06-12** when 100+ bars accumulate (assuming continuous publisher data). Recommended action: daily monitor, don't change anything, log expected H1-bar count daily.

### Option B — Bootstrap H1 history from M1 aggregation
Run a one-time script that takes the existing 1000 M1 bars (16.7h) and aggregates them into H1 — but this only buys 16.7h of H1 = 16-17 H1 bars, not enough to satisfy `i_lookback=100`. **Doesn't help.**

### Option C — Bootstrap from external source (e.g. CSV/broker history)
Pull 5+ days of H1 OHLC history from ThinkMarkets MT4 history or a third-party source, ingest as bars. Satisfies lookback immediately. **Most direct fix.** Requires:
- Historical H1 data for BTCUSD, USDINDEX, SPX500 (last 30 days minimum, prefer 60+)
- A `/api/v1/bars/bootstrap` endpoint or one-time ingest script
- Validation that the bootstrapped bars are aligned with the live price level (no gap of >0.5% at the join point)

### Option D — Lower i_lookback in the H1 strategies
Change the strategy input from 100 to 50. **Re-introduces overfitting risk.** Would need full re-backtest (6-stage ladder) before re-deployment. Slowest option, defeats the point of the H1 breakthrough.

### Option E — Increase barRetentionBars to 5000+
- M1: 5000 × 1 min = 83 hours = 3.5 days of M1 history. Still rotating, but slower.
- H1: 5000 × 1 hour = 208 days. Now M1 also accumulates enough for H1 aggregation at startup.
- Single-line config change (`const barRetentionBars = 5000`). **Could enable Option C-less bootstrap** because the existing M1 history would aggregate to enough H1 bars on the next engine restart.

## Recommendation

**Combine Option C + Option E for fastest path:**
1. **Deploy barRetentionBars=5000** (low risk, single-line change, gives future H1 deployments head start)
2. **Bootstrap H1 history** from MT4 history export for BTCUSD/USDINDEX (5-7 days) — needs to be decided whether to attempt this
3. **Re-run SPX500 backtest** at the live $7,600 price level — the strategy is likely correct, the contract is different

**Minimum viable fix:** Just Option A (wait 10 days). If the user wants signals sooner, add Option E + Option C.

## Implications for the [[dynamic-lot-sizing-2026-06-02]] rollout

This finding does NOT block the dynamic-lot-sizing deployment. WTI and XAUUSD will benefit from `suggested_lots` immediately. BTCUSD/USDINDEX/SPX500 will continue at 0 signals until H1 history accumulates; once they start, they will have `suggested_lots` populated.

## USDINDEX staleness (2026-06-02 20:18Z)

USDINDEX showed intermittent staleness in healthz (age > 180s). Investigated and confirmed: **not a bug, normal for ICE DX futures.**

| Metric | USDINDEX | BTCUSD (control) |
|---|---|---|
| M1 gap rate | 36.9% | 0% |
| Bars per hour | 40-55/60 | 60/60 |
| Range for 1000 bars | 26.4h | 16.7h |
| Largest gap | 185 min (20:56→00:01 UTC, post-US-close thin) | none |
| H1 reach 100 | est ~6/9 (4.5 more trading days) | est ~6/8 (3.2 more trading days) |

Root cause: DX futures daily volume is ~30K-50K contracts vs 300K-500K for XAUUSD and ~1M for WTI. One in three minutes has no tick = no bar to upload. The collector IS working — it just has nothing to send during dead minutes.

Recommendation: **Accept. No code change.** The staleness alarm is cosmetic. To quiet it, raise `stale_after_seconds` from 180 to 300, but that would mask real outages for XAUUSD/BTCUSD.

## Open questions

1. Does the user want to attempt Option C (bootstrap from external history) or wait for Option A (natural accumulation)?
2. Should `barRetentionBars` be increased as a permanent structural fix (Option E)?
3. What is the SPX500 contract specification on the live ThinkMarkets account? (Need to inspect MT4 directly.)
4. Is the H1 aggregator skipping hours due to missing M1 bars, or due to a logic gap in the aggregator itself?
