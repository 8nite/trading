---
title: Phase 2 honest baseline replay (fills-based, corrected sizing)
date_modified: 2026-09-06
tags: [baseline, replay, sizing, phase2]
status: active
related: [ea-v314-exec-queue-2026-09-05.md]
---

# Phase 2 baseline replay — corrected sizing on 472 fills

## Method

For each CLOSED position: join signal_id → signal entry/SL, recompute lots with
the corrected math (effective tick = tick_size x contract_size, 1% of $6,514.04,
min-lot budget reject), scale broker PnL linearly: corrected = PnL x new/old lots.
Broker fills already include spread; commission reported as 0 on all fills.
Signals without entry/SL (6) keep actual PnL. No prices needed for scaling.

## Result (balance $6,514, 1% risk)

| Symbol | n | Actual | Corrected | PF | WR% |
|---|---|---|---|---|---|
| WTI | 369 | -125.49 | -3,293.16 | 0.83 | 26.0 |
| BTCUSD | 66 | -141.45 | -3,136.94 | 0.27 | 22.7 |
| SPX500 | 27 | +78.19 | +337.58 | 1.36 | 48.1 |
| XAUUSD | 7 | +76.26 | -55.99 | 0.82 | 28.6 |
| USDINDEX | 3 | -2.60 | -363.94 | 0.00 | 0.0 |
| TOTAL | 472 | -115.09 | -6,512.45 | 0.74 | 26.7 |

Max drawdown (corrected, close-time order): **$6,790.82** (~104% of balance = ruin).
466/472 fills engine-sourced; 6 unknown kept actual.

## Sensitivity

| Balance | Corrected net | Corrected maxDD | Old-tickvalue net |
|---|---|---|---|
| $6,514 | -6,512 | 6,791 | -13,124 |
| $3,000 | -3,014 | 3,132 | -12,205 |
| $1,000 | -1,009 | 1,037 | -5,640 |

Conclusion holds at every balance: corrected sizing loses ~1x balance.
The tick fix roughly halves the damage vs old math (SPX old lots were 10x over).
Budget rejects bind only at tiny balances (0 rejects at $6.5k/$3k, 2 at $1k).

## Why: tiny stops x correct sizing

Median corrected size is 2.17 lots (max 16.2) vs actual 0.07/0.10 fallback lots.
Signal stops are centimeters wide (e.g. WTI $0.085-0.17), so 1% risk = multi-lot
positions. At 23-28% win rates that is ruinous. The old nil-lot fallback was
accidentally protective: it under-risked every trade 10-100x, which is the ONLY
reason actual losses are -$115 instead of -$6,500.

## What this replay does NOT cover

- Signal-set change from the 1f parity fix (phantom cap/gap removal adds
  candidates). Retained bars are too shallow (M1 ~1-2d, H1 ~10-24d) for a full
  engine-regeneration replay; the effect is forward-looking — monitor new flow.
- Balance fixed at $6,514 for all history (account was near this recently:
  $6,498-$6,514 in tests; sensitivity shows the conclusion is balance-proof).
- Commission assumed as reported (0). +20% stress belongs to Phase 4 gates.

## Gate for Phase 3

Any experiment must beat: total PF 0.74 / net -$6,512 / maxDD $6,791 on this
resized history. Per-symbol bars: SPX500 is the only positive (PF 1.36, n=27);
BTCUSD (PF 0.27) and WTI (PF 0.83, n=369) carry the loss. XAUUSD n=7 too thin.
