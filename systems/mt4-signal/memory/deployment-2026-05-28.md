---
title: "Deployment — 2026-05-29 (All 5 Instruments)"
date_created: 2026-05-28
date_updated: 2026-05-29
tags:
  - deployment
  - rollout
  - production
---

# Strategy Deployment — 2026-05-29 (Complete)

## Changes Made

### strategy/ Pine Files

| File | Change | Reason |
|---|---|---|
| `XAUUSD_v2026-05-22-recalibrated.pine` | `i_use_fb=true`, `i_debug=false` | FB exit improves net from $57→$59/contract |
| `SPX500_v2026-05-11-shorts-only.pine` | `i_lookback=100`, `i_debug=false` | LB=100 prevents start-date anchoring |
| `BTCUSD_v2026-05-28-h1.pine` | NEW — H1 strategy | H1 breakthrough; LB=100, $10 cash comm |
| `USDINDEX_v2026-05-28-h1.pine` | NEW — H1 strategy | LB=100, AP=30%, shorts, 0.04% comm |
| `WTI_v2026-05-28-optimized.pine` | NEW — optimized M1 | LB=500, AP=30%, RR=2.5, FB, shorts |

### internal/api/server.go

| Change | Purpose |
|---|---|
| `aggregateAndUpsertH1()` | Aggregates M1 bars → H1 candles |
| `strategyTimeframe()` | Detects "TIMEFRAME: H1" in Pine headers |
| Poll auto-detection | Executor polls M1, API auto-converts to H1 |

### Performance Summary (All 5/5)

| Instrument | Timeframe | Monthly % | Qty | Capital | Key Config |
|---|---|---|---|---|---|
| XAUUSD | M1 | 3.81% | 80 lots | $10,000 | FB exit, longs-only |
| SPX500 | M1 | 3.62% | 136 lots | $10,000 | LB=100, both directions |
| BTCUSD | H1 | 17.4% | 1 lot | $10,000 | LB=100, both, $10 comm |
| USDINDEX | H1 | 3.73% | 1,500 lots | $10,000 | LB=100, AP=30%, shorts |
| WTI | M1 | 3.00% | 2,095 lots | $10,000 | LB=500, RR=2.5, FB, shorts |

### Note on WTI Data
WTI backtests must use `US_Light_Crude_Oil_GMT+0_NO-DST_M1.csv` (14+ months),
NOT `WTI_GMT+0_NO-DST_M1.csv` (only 2 months — that's the live publisher file).
