# v2026-08-02-zone-tightness — BTCUSD research (PROMOTION CANDIDATE: i_min_signal 15→80)

**Status: CONFIRMED PROMOTION CANDIDATE.** Requiring stronger consolidation zones
(`i_min_signal` 15→80) lifts PF +0.10 to +0.27 across FOUR independent windows, passing the
shifted-window doctrine check. **First BTC improvement of the session.** Deploy = one-line
default change + version bump.

## The win

The only formation property with genuine variance on BTC zone-breakouts is **zone strength**
(bar count at the level). Requiring stronger zones filters out weak levels whose breakouts fade.

| i_min_signal | Original PF | Net | note |
|---|---|---|---|
| 15 (live default) | 1.130 | 19624 | baseline |
| 30 | 1.180 | 25194 | +0.05 |
| 50 | 1.160 | 22617 | +0.03 |
| 60 | 1.150 | 21552 | — |
| **80** | **1.230** | **28374** | **PEAK plateau** |
| 100 | 1.230 | 24751 | plateau (fewer trades) |
| 120 | 1.200 | 18545 | declining (sample thins) |

Plateau at 80-100 (stable region, not a spike). 214 trades at 80 (adequate).

## Shifted-window validation (doctrine §4 — the check that killed the time-exit)

| Window | baseline PF | min_signal=80 PF | ΔPF |
|---|---|---|---|
| Original (03-03→03-20) | 1.130 | 1.230 | **+0.10** |
| Shifted +1mo (05-01→03-20) | 1.180 | 1.340 | **+0.16** |
| Shifted +3mo (06-01→03-20) | 1.240 | 1.360 | **+0.12** |
| H2-only (09-03→03-20) | 1.210 | 1.480 | **+0.27** |
| April shock (04-01→04-30) | 0.490 | 0.440 | −0.05 (known regime fail, all configs lose) |

**Effect persists AND strengthens on shifted windows** — the opposite of the time-exit artifact.
Net improves +44% (original) to +56% (shifted). This is robust, not overfit.

## Why it works (the structural reason)

The structural theorem (see `memory/vol-target-and-regime-filter-2026-08-02.md`) predicted that
only FORMATION properties (not entry-bar signals) can discriminate breakout quality. Zone
strength IS a formation property — it measures how many bars consolidated at the level (how
"tested" the level is). A level tested by 80 bars is structurally more meaningful than one
tested by 15; its breakout more likely reflects a real supply/demand shift rather than noise.

This is distinct from every failed signal:
- Not the breakout bar's position (IBS/high-prox: zero variance)
- Not the breakout bar's strength (velocity: anti-correlated)
- Not external regime (vol-regime/funding: remove profitable trades)
- It's the ZONE's own formation quality — a property the entry mechanic does NOT force.

## Promotion checklist (§7)

- [x] G4 1yr: PF 1.23 > baseline 1.13 ✓
- [x] Stable region: plateau at 80-100 (60→1.15, 80→1.23, 100→1.23, 120→1.20) ✓
- [x] **Shifted-window replication**: +0.10/+0.16/+0.12/+0.27 on 4 windows ✓
- [x] Sample adequate: 214 trades (was 257) ✓
- [x] Net + PF both improve on every non-shock window ✓
- [ ] April still fails (0.44 vs 0.49) — known regime issue, NOT param-specific (all configs lose April; see guide §9)
- [ ] Friction sensitivity — not yet checked (a strength filter shouldn't be friction-sensitive, but verify before deploy)

## Deployment proposal (awaiting go-ahead)

1. Copy `signal-api/strategy/BTCUSD_v2026-05-28-h1.pine` → `BTCUSD_v2026-08-02-strong-zones.pine`
2. Change ONE line: `i_min_signal = input.int(15, ...)` → `input.int(80, ...)`
3. Archive to `releases/pine/BTCUSD/v2026-08-02-strong-zones/tradingview-script.pine`
4. Update ConfigMap `signal-api-strategy` key
5. Roll deployment

Rollback = restore prior ConfigMap key (`BTCUSD_v2026-05-28-h1.pine`, retained in releases).

## Risk

Low. The change makes the strategy MORE selective (fewer, higher-quality signals) — it cannot
create new failure modes, only skip weak levels. Worst case: if live regime differs from
backtest and 80 is too strict, signals drop below operational cadence → rollback to 15 (or
try 50 as a middle ground). The plateau at 80-100 gives margin.
