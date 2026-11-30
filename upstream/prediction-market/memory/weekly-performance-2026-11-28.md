---
title: Polymarket weekly performance snapshot — 2026-11-28 11:13 UTC
date_modified: 2026-11-28
tags: [polymarket, weekly-performance, paper-trading, equity, live-halt, gate1, read-only]
status: active
related: [INDEX, health-check-2026-11-26, real-money-pilot-checklist-2026-09-30, live-halt-and-resume-plan-2026-10-25, egress-ip-lightsail-hk-2026-10-03]
---

# Polymarket weekly performance — 2026-11-28 11:13 UTC

Read-only snapshot for **2026-11-23 00:00 UTC through 2026-11-28 11:13 UTC**.
All six observed UTC days were positive.

## Paper performance

- Start equity: **$112,845.06** (rounded). Exact reconciliation:
  `$119,599.925109` at the live 2026-11-27 00:00 UTC boundary minus
  `$6,754.87` for Nov-23→26 = **$112,845.055109**.
- Week-to-date: **+$9,768.20 (+8.6563%)**; unrounded **+$9,768.196922**.
- Current paper equity: **$122,613.252031**.
- Cumulative realized paper P&L: **$113,931.727031**; unrealized: **+$81.525**.

| UTC date | Paper equity change |
|---|---:|
| 2026-11-23 | +$114.51 |
| 2026-11-24 | +$2,697.67 |
| 2026-11-25 | +$2,150.14 |
| 2026-11-26 | +$1,792.55 |
| 2026-11-27 | +$2,379.379371 |
| 2026-11-28 (through 11:13 UTC) | +$633.947551 |
| **Total** | **+$9,768.196922** |

The Nov-27 row is the completed UTC-day delta and supersedes the earlier
partial **+$87.91** observation in
[`polymarket-advisor-sidecar-down-2026-11-27.md`](../../../memory/polymarket-advisor-sidecar-down-2026-11-27.md)
lines 13–18. Paper profit is not inferred from visible SETTLE credits; see
[[INDEX]] for the TRIM/SETTLE accounting gotcha.

## Live money — still halted

- `live_enabled=false`, `auto_pilot=false`, `total_fills=114` (frozen),
  `live_notional_today=$0`.
- Real-money P&L this week: **$0**. Last recorded live realized result remains
  **−$12.71**; no resume decision is implied. See
  [[live-halt-and-resume-plan-2026-10-25]] and
  [[real-money-pilot-checklist-2026-09-30]].

## Engine / Gate-1 latency

Engine running with **4 active windows**. Latest latency median **~152 ms**
(inside the <2 s target), p95 **~5.74 s** (**above the <5 s Gate-1 target**).
This snapshot does not reclassify restart stability or change any gate.

## Sources

- Live public `/api/engine/summary`, `/api/engine/live/status`, and
  `/api/engine/equity?limit=100000`, all read through the mandatory Hong Kong
  proxy documented in [[egress-ip-lightsail-hk-2026-10-03]].
- Existing daily deltas in the dashboard sidecar-incident note linked above;
  the Nov-27/28 observations reconcile exactly to the current equity boundary.

## Live-realism audit — 2026-11-28

- **Scope:** public `/fills` caps at 10,000 and exposes no historical CLOB depth,
  so this is not a full Mon–Sat trade-by-trade replay. Sample: 10,000 fills from
  2026-11-26 21:55:57Z–2026-11-28 11:19:42Z across 1,186 windows
  (9,215 BUY / 785 SELL).
- **Depth:** latest 106 SHADOW intents (94 TAKER BUY, 12 TRIM) from
  11:00:09Z–11:19:47Z; 94/94 TAKER BUYs had touch ask size ≥5, median ~45.77
  shares. Four active books had best-ask sizes 109–1,937 shares, but asks
  50–86c were above the live 40c cap.
- **Size/price:** 76.0% of all sampled fills were 5sh; among BUYs, 82.37% were
  5sh and max was 110sh. BUY average was 32.82c; 70.42% were ≤40c and 54.12%
  were 20–40c.
- **Static live gates:** using correct EST, 1,079/9,215 BUYs (11.71%) passed
  5sh + ≤40c + ≥$1 + 08:00–18:00 ET + >60s cutoff. Dynamic slot/daily caps
  reduce this further. Mirror ledger: 1,012 MIRROR_ACCEPT / 208,659 verdicts
  = 0.485%; main skips are size!=5, TRIM!=TAKER, and off-hours.
- **Exit mismatch:** sampled BUY notional $17,673.90 vs SELL notional $13,538.60
  (76.6% recycled). Live `_auto_pilot` is entries-only
  (`engine/live_exec.py:563-570`), so paper TRIM/SELL P&L cannot be reproduced.
- **Prior live evidence:** faithful mirror 34 accepts settled 9W/25L,
  −$12.15 (−21% ROI); real 2026-10-24 session −$12.71; the 30d cap sweep failed
  at every cap. Paper +8.66% WTD is not evidence of live edge.
- **Fidelity bug fixed in v4.54:** the audit found `engine/mirror.py` using
  fixed EDT (`UTC−4`) after the 2026-11-01 DST change while live used
  `America/New_York` (EST −5). Mirror and offline replay now share the live
  DST-safe helper and static gates. See [[paper-realism-v4.54-2026-11-28]].
- **Current gate:** p95 tick latency ~5.74s exceeds the 5s Gate-1 target;
  live remains disabled/halted.
