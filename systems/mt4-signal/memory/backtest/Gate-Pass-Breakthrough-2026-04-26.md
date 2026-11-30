---
title: Gate-Pass Breakthrough — ConfirmBars + ActivePct (2026-04-26)
date_created: 2026-04-26
date_modified: 2026-04-26
tags:
  - breakthrough
  - confirm-bars
  - active-pct
  - gate-pass
  - calibration
  - s-and-r-breakout
  - lessons-learned
---

# Gate-Pass Breakthrough — ConfirmBars + ActivePct

## The Universal Formula

After testing 20+ strategy variants (alternative strategies, H1, ATR gates, momentum, mean reversion, NR7, pivot flip, volume filters — all failed), the breakthrough was deceptively simple:

**ConfirmBars = 3 + ActivePct = 50-70%**

This parameter combination passed all 3 gates (exploratory, confirmation, expansion1) for all 3 previously-dormant instruments.

## Per-Instrument Configurations

| Instrument | LB | CB | AP (%) | MB (%) | MinTP (%) | Direction | Notes |
|---|---|---|---|---|---|---|---|
| BTCUSD | 100 | 3 | 60 | 0.10 | 0.70 | Longs | MinTP=0.70% required to cover 0.2% RT BTC commission |
| DXUSD | 500 | 3 | 60 | 0.05 | 0.10 | Shorts | Low N but high PF |
| WTI | 500 | 3 | 50 | 0.07 | 0.10 | Shorts | Most trades, widest edge |

## Why It Works

### ConfirmBars=3
- Single-bar confirmation (default CB=1) allows too many fakeouts
- 3-bar confirmation requires the breakout to be SUSTAINED, filtering wick breakouts and stop hunts
- Trade-off: fewer entries, but higher win rate and PF

### ActivePct=50-70%
- Zone Active Threshold determines which price buckets count as "active" zones
- Default 40% allows too many weak zones → noise trades
- 50-70% only keeps the strongest clusters of consolidation
- Fewer zones = higher quality signals = better PF

### Why NOT other adjustments
- Higher MinBreak (MB) — works for XAUUSD/US50 but kills trade count for BTC/WTI/DX
- Lower MinBreak — adds losing trades, reduces PF
- Shorter/longer LB — degrades PF for all dormant instruments
- Session filters — killed trades without improving PF
- Retest entry — killed BTCDX signals entirely

## Calibration Process for New Instruments

1. Start with **both directions**, **CB=1**, **AP=40%** (baseline)
2. Test on shock week — determine which direction has edge
3. Switch to **CB=3**, sweep AP 50-70%
4. Sweep MB to find sweet spot
5. Set MinTP to 2-3× round-trip commission
6. Verify all 3 gates

## Files Created
- `releases/pine/BTCUSD/v2026-04-26-gate-pass/tradingview-script.pine`
- `releases/pine/WTI/v2026-04-26-gate-pass/tradingview-script.pine`
- `releases/pine/DXUSD/v2026-04-26-gate-pass/tradingview-script.pine`
- `signal-api/strategy/BTCUSD_v2026-04-26-gate-pass.pine`
- `signal-api/strategy/WTI_v2026-04-26-gate-pass.pine`
- `signal-api/strategy/USDINDEX_v2026-04-26-gate-pass.pine`

## Related Notes
- [[BTCUSD-DXUSD-Stalling-Investigation-2026-04-25]]
- [[sr-breakout-strategy]]
- [[backtesting-routine]]
