---
title: HSI profitability review 2026-10-19 — PUT-only drought, STOP bleed, s1 still dead
date_modified: 2026-10-19
tags: [hsi, profitability, s5-explore, put-only, stop-bleed, s1-starvation, mirofish]
status: active
related: [hsi-profitability-review-2026-10-13, hsi-explore-scaleup-2026-10-09, hsi-multi-strategy-plan-2026-08-17, mirofish-hsi-rehearsal-pilot-2026-08-18]
---

# HSI profitability review (2026-10-19, journal replay, no simulator)

Update to the 10-13 review. 30 all-time closes (dedup code+order_id, earliest wins).

## Realized history

| Sleeve | n | Net (HKD) | avg/fill |
|---|---|---|---|
| pre-attribution (s1 predecessor, all PUT) | 8 | −2,045 | −256 |
| s5_explore PUT | 13 | **+448** | **+34** |
| s5_explore CALL | 9 | −309 | −34 |
| s5 total (22 closes) | 22 | +139 (was +209 on 10-13; 10-13 PUT entry STOPped −70 on 10-14) | +6 |
| TOTAL realized | 30 | −1,906 (+2 Jun CALLs expired ≈ −2,300 → true ≈ −4,200) | — |

## PUT-only side effect (new finding)

`explore_fill_direction_blocked` fired every afternoon run 10-14pm → 10-16:
day-lean was CALL, gate allows PUT only → **0 fills in 3 sessions**.
Day-lean last 30d: PUT 17 / CALL 13 → PUT-only blocks ~43% of days entirely.
Watcher sits at cap 3 but delivers 0.4/day. The drought SAVES money
(blocked CALLs avg −34/fill), but starves experience flow the budget exists for.

## Exits (unchanged ranking, STOP is the bleed)

TAKE 3/+436 (avg +145) · TRAIL 4/+149 (avg +37) · DTE-urgency 6/−18 (scratch)
· GIVEBACK 3/−3 (scratch) · **STOP 6/−425 (avg −71)**. STOP wipes TAKE+TRAIL.

## s1 still dead

Last 795 decisions: mean 0.4959, sd 0.0171, max conf 0.098 < 0.15 gate →
0 unblocked fires. HOLD 690 / PUT 78 / CALL 27 (all gated).

## MiroFish (checked, no action)

Sidecar UP (127.0.0.1:5001). HSI rehearsal: 0 live runs ever (2 dryruns Aug-18),
cron guarded `MIROFISH_ENABLED=0`. Book flat since 10-14 → nothing to gate.
FM pilot is the active budget user; keep it that way.

## Implementation (2026-10-19, user-approved)

Upstream (`~/financial-assistance/hsi`, live on next HKT cron — runs from working tree):
- `src/hsi/position_monitor.py`: `CLOSE_EOD` intraday-only CALL flatten —
  naked long CALLs (s1/s5 only) flatten at the last afternoon run (≥15:15 HKT,
  inside the liquid session gate); bypasses min-hold/noise-band throttles by
  design, full Phase-2 execution guards (bid/two-sided/spread) still apply.
  Entry-day DTE-urgency exemption (DTE-4 fills no longer insta-close).
  Generic confirm/journal paths handle CLOSE_EOD with no extra code.
- `config/settings.yaml`: `eod_flatten_calls: {enabled:true, from_hkt:"15:15"}`.
  No variant bump (resolves v07y via combine flags; split pre/post by date).
- `tests/test_eod_flatten.py`: 4 pytest, pass. Related suites pass (12 total).
- Counterfactual on journal bids: EOD exits −68 vs actual −276 → +208;
  CALL book −309 → −101, s5 +139 → +347.
- Dashboard (this repo): `HSIStrategyPnL.exitMix` + per-sleeve exit-mix line
  in `StrategyPnlCard` (makes CLOSE_EOD visible). 9 vitest pass, `tsc` clean.

## Levers (ranked, smallest first) — status 2026-10-19

1. **Keep PUT-only** — +34 vs −34/fill stands. Fix the watcher, not the gate:
   drought alarm should count PUT-lean sessions only (else it screams at savings).
2. **Second PUT window** (~11:30 HKT lunch + 14:00): restores ~2 fills/day under
   PUT-only without touching CALL. Small config change, needs lunch-slot safety check.
3. **STOP bleed → spread construction**: s2 (30–45 DTE 20–30Δ debit spread) cuts
   debit 40–60% with defined risk; needs its own 20-trade window per registry kill
   rules (M4 no-promotion was directional, not construction — separate question).
   Alt: stop on underlying (−0.7× expected move / −1.5× ATR), not premium %.
4. **s1 variance repair** (Oct-13 rec #4, still undone): per-signal sd/corr audit,
   drop >0.8 pairs, log-odds sum, rolling top-decile gate + temperature scaling.
   Only path to real (non-explore) flow without lowering 0.15 into noise.
5. **VHSI spike veto** (1 line, backtest on journal IV first): veto new longs 1–2d
   after spike >25. Complements (not dupes) the existing iv_gate block-0.75.
6. **MiroFish**: one-off manual rehearsal on next open position as context only;
   cron re-arm + gate trust only after approval + 2–4wk shadow.
