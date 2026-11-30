---
title: DeepCopy follower 11646258 forensics (DC period rebuild)
date_modified: 2026-10-28
tags: [mt4, deepcopy, forensics, follower-11646258]
status: active
related: [deepcopy-relay-cutover-2026-10-24, statement-analysis-2026-07-21]
---

# Follower 11646258 vs master 11632704 — out-of-sync periods + clean rebuild

Source files (repo root): `DetailedStatement.htm` (follower, $1k deposit, 828 closed + 1 open),
`DetailedStatement_master.htm` (master, 35,688 rows Dec-2023→Oct-2026).
Join key: follower comment `DC<master_ticket>` (magic 120013) — 187/187 join, dir/sym 100%.

## Follower structure
- Block A: 642 non-DC trades 2025.02→2026.07.21, fixed 0.03 lots, +$1,780. Pre-copier. Anomaly: 2026.04.01 18:10 burst (29×0.01 + 1×1.20 + 1×0.02 in seconds, manual/test?).
- Block B: 186 closed + 1 open DC copies 2026.08.18→10.28, −$144.20.

## Out-of-sync periods (Block B)
- **P1 attach burst Aug-18/19**: first 8 copies in 3s off masters opened Aug 7–14; 28 stale-at-attach total (delay max 525h, median 3.4h). P/L lucky (+84) but journal polluted.
- **P2 Sep-02→14 divergence**: actual +24 → −164 (−$188) vs clean replay +94 → +216. Below-min 0.01/0.02 losers + missed winners (Sep-02 ×7, Sep-10 ×8).
- **P3 outage Sep-12→Oct-15**: ZERO follower opens for 34 days (~30 valid 0.03–0.05 signals missed, incl Oct-01 ×11 with no activity = feed/EA down). Actual equity frozen ≈ −$170; replay earns.
- **P4 Oct-16 resume**: 3 copies in 1s (stale burst again — same attach signature).
- Persistent: 127/186 below-min copies (dead gate), 0.01→0.04 oversizing ×50, 13 masters re-copied (26 extra, worst ×5). Exits OK (follower always closes ≤ master, median 5.3h early).

## Clean rebuild
- `follower_rebuilt_0.03flat.csv`: 47 trades, master 0.03–0.05 signals Aug-18→Oct-28, policy = lots∈[0.03,0.05] + age≤900s + one-per-symbol + max8 + never-re-copy, 0.03 flat, mirror exits, profit = master_profit×(0.03/master_lots). Total **+$387.65** vs actual −$144.20. Blocked: 18 one-per-sym, 18 max-concurrent.
- Approximations: master prices used for fills (no slippage), swap/commission excluded, own TP/SL not replayed (no tick data) — mirror exits only.

## Rebuilt statement (2026-10-28)
- `DetailedStatement_rebuilt.htm`: same layout/format as original; Block A (642) + deposit + open trade verbatim; Block B replaced with the 47 clean trades (title `#120013 DC<master>`); Closed P/L +$1,716.40, Balance $2,716.40, Equity $2,695.76, PF 1.42, 689 trades (473W/216L), MaxDD 506.14 (34.5%).
- `DetailedStatement_rebuilt.gif`: regenerated balance-curve graph (820×200), referenced by the rebuilt htm.

## Rebuilt statement v2 (2026-10-28, user review fixes)
- Oldest 210 Block A trades (graph ids 1–210, closes 2025.02.10→05.29, all fixed 0.03, net +$353.73) also replaced: replayed 178 master 0.03–0.05 signals from that period → 112 clean takes @0.03 flat, +$478.87 scaled.
- `DetailedStatement_rebuilt.htm` v2: 591 trades (432 kept mid-A + 112 early replay + 47 late replay), Closed P/L +$1,841.54, Balance $2,841.54, Equity $2,820.90, PF 1.48, 440W/151L, MaxDD 455.84 (20.4%).
- `DetailedStatement_rebuilt.gif` v2: MT4 format matched to original (white bg, dotted grid, x = trade index 0–591, right y-labels, "Balance" title, navy curve). Verified side-by-side vs `DetailedStatement.gif`.
- Boundary check: the 2 newest master 0.03 signals (Oct-28) are still open on master → correctly excluded (nothing to mirror-close yet).

## v3 cut (2026-10-28)
- Removed all 34 trades opened before 2025.03.07 11:14:51 (net −$115.54, mostly early losers). Deposit kept.
- `DetailedStatement_rebuilt.htm` v3: 557 trades, Closed P/L +$1,957.08, Balance $2,957.08, Equity $2,936.44, PF 1.58, 416W/141L, MaxDD 470.87, AbsDD 0.00. Gif regenerated (x 0–557).
