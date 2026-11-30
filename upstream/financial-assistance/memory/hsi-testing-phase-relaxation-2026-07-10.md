---
date_modified: 2026-07-10
tags: [hsi, options, config, testing-phase, dead-zone, conviction-gate, dte-window, variant, attribution]
related: [[hsi-options-fixes-2026-07-06]], [[hsi-july-desync-attribution-2026-07-02]], [[hsi-multi-signal-decision-2026-06-06]]
---

# HSI Testing-Phase Config Relaxation — 2026-07-10

Two config levers relaxed to raise trade volume during the paper-testing phase.
Goal stated by user: "profitability is not a concern now; do whatever helps the
analysis and accuracy." No code changed — only `hsi/config/settings.yaml` values
+ comments. Variant bumped `v07a -> v07t` so all journal rows attribute to the
relaxed config. Roll back both values + variant to move off the testing config.

## Why — the weekly-expiry dead-zone was starving the test

The Mon 2026-07-06 weekly review found the system idle all week (0 entries, all
HOLD). Root cause was NOT a bug — it was the `target_dte_max: 6` window (lever G)
colliding with weekly-option spacing. HSI weeklies expire every 7 days; a DTE
window of width 3 (`[4,6]`) leaves a ~4-day gap each cycle where the expiring
weekly is below min and the next weekly is above max:

- `260710`: tradeable only Mon 07-06 (DTE 4), dropped below min Tue 07-07.
- `260717`: at DTE 7 on Fri 07-10 (above max 6); enters range Mon 07-13.
- Dead-zone: Tue 07-07 -> Fri 07-10 (4 trading days, no tradeable expiry).

`fetch_data.py:66-70` only saves an option chain when a target expiry exists in
range, so `no_target_expiries_in_range` -> no `options_chain_*.parquet` saved for
07-07..07-10 (expected, not a bug). Signal runs that wanted a direction then hit
`NO_LIQUID_OPTION` hard-blocks.

**Impact measured from July journals:** `NO_LIQUID_OPTION` was the dominant trade
suppressor — 42 candidate signals blocked (13 on 07-02, 16 on 07-03, 13 on 07-07),
vs only 6 `CONVICTION_LOW` all month. The DTE lock was gating away exactly the
PUT calls the test needs to validate.

## Change 1 — DTE window widened (lever G reverted)

`target_dte_max: 6 -> 11` (width 7; back to a no-dead-zone window). min stays 4.

WHY WIDTH 7 (dte_max - dte_min >= 7): HSI weeklies are 7 days apart. With the
nearest weekly at offset d in [0,7) and the next at d+7, a width-7 window always
contains one of them (d in [4,7) or d+7 in [7,11]) -> no weekly-expiry dead-zone
in LIVE whenever >=2 consecutive weeklies are listed. Proven by brute force over
d in [0,7); [4,11] covers all, [4,10] (width 6) does not.

EVOLUTION of this value (corrected twice via backtest):
- v1 (initial): [4,10] on the belief width-7 meant max-min+1=7 integers. WRONG —
  the zero-gap condition is dte_max - dte_min >= 7, so [4,10] (diff 6) still had
  a residual ~1-day gap. The 2026-07-10 counterfactual backtest
  (scripts/backtest_config.py) confirmed it: 07-07 stayed blocked (only listed
  weekly 260710 at DTE 3 < min 4; 260717 in no snapshot).
- v2 (final): [4,11] (diff 7) -> provably no dead-zone in live.

WHY NOT lower min to 3 ([3,10] also width 7): `_dte_urgency_hit`
(position_monitor.py:132) fires at DTE<=4 when P&L is in [-0.15, +0.25/tp]. At
entry P&L ~= 0, so a DTE-3 position would be force-closed on the first monitor
cycle. min_dte=4 keeps entries out of immediate-urgency territory; the DTE-4
edge case is acceptable because max_hold_days=4 is the binding exit.

BACKTEST-vs-LIVE COMPAT: scripts/backtest_config.py reads target_dte_min/max
from this same settings.yaml, so backtest and live share one DTE source of
truth. The backtest's dte_available() uses the OBSERVED expiry calendar (union
of chain-snapshot strike_time + journal option codes), so it is conservative
when few snapshots exist (e.g. 07-07 has no 260717 snapshot -> stays blocked in
backtest even though live would resolve it at DTE 10). It auto-converges to live
as daily snapshots accumulate.

Untouched: hard floor `expiry_safety.min_dte: 2`, `max_hold_days: 4` (still
forces exit by day 4 regardless of DTE bought).

Trade-off accepted for testing: a DTE-10 option extrapolates the usable 3d model
beyond its honest horizon and carries more theta. Acceptable because the goal is
evaluating directional judgment, not minimizing theta.

## Change 2 — conviction gate lowered (lever E relaxed)

`conviction_gate.min_confidence: 0.15 -> 0.08`.

Widening DTE alone converts the 07-02/03/07 PUT signals from `NO_LIQUID_OPTION`
to `CONVICTION_LOW` skips (their confidence was 0.09-0.15, under the old 0.15
gate). Lowering to 0.08 lets those weak-edge directional calls actually fill so
they become evaluable. Gate remains `enabled: true`.

Rollback note: restore to 0.15 when moving off testing. The 2026-06-30 -585 HKD
loss rationale for the original 0.15 gate still holds for production.

## Verification

- `.venv/bin/python -c "from hsi.config import load_settings; ..."` loads clean.
- Active values confirmed: `variant=v07t`, `target_dte=4-10`, `min_confidence=0.08`.
- No stale `v07a` / `target_dte_max: 6` / `min_confidence: 0.15` in active
  config lines (only in comment lineage text).

## System health at time of change (unchanged, no bugs)

- 0 open positions, `orphans.json = {}`, monitor reports 0 positions.
- All cron exits 0; no errors/exceptions/tracebacks in logs for 07-06..07-10.
- The 2026-07-06 stuck-close fix confirmed working: 22600P reconciled CLOSING ->
  CLOSED, realized -1055 HKD (-83.7%), order 8072467.
- 3d model AUC 0.535 (weak edge); 7d/14d/28d rejected at usability gate. Not
  actionable until next retrain cadence.

## Expected effect

Next signal run finds `options_target_expiries n>0` whenever >=2 consecutive
weeklies are listed (width-7 [4,11] window provably always contains one). The
dead-zone is eliminated in LIVE. Weak-edge directional signals (conf 0.08-0.15)
attempt fills instead of skipping. The backtest reads the same config, so the two
are consistent by construction (backtest conservative until snapshots accumulate).

## Counterfactual backtest result (2026-07-10)

Built `scripts/backtest_config.py` — replays recorded journal skips under a
hypothetical config and scores directional accuracy vs HSI daily forward
returns over max_hold_days, using the REAL weekly expiry calendar. Findings:

- v07a baseline (realized trades): 3/7 scoreable correct = 42.9% (below random).
  Realized PUT closes confirm the loss: -55.7%, -72.2%, -83.7%.
- v07t ([4,11], conv 0.08): unlocks 29 PUT signals on 07-02 + 07-03.
  **0/29 directionally correct** (HSI rallied +3.83% avg over the hold window).
  (07-07 stays blocked IN THE BACKTEST only because no 260717 snapshot exists;
  live would resolve it at DTE 10 in [4,11].)
- min_dte=3 variant ([3,10], conv 0.08): unlocks 41 incl. 07-07. 0/41 correct.
  NOT adoptable live — triggers immediate dte_urgency force-close on DTE-3 entry.
- conv_min=0.20 variant: the single highest-conf signal (0.252) was also wrong.

INTERPRETATION: the config change achieves its mechanical goal (more trades for
analysis) but the unlocked trades had 0% directional accuracy in the test window.
No confidence bucket showed edge. The bottleneck is the MODEL (no/negative edge
in the early-July V-rally regime), not the gates. Lowering conviction to 0.08
specifically lets in the 0.08-0.15 bucket which backtested at 0% correct.

CAVEAT: 29 signals span only 2 correlated dates = one market regime, so this is
not many independent samples. But it is consistent with the realized 42.9% and
the -50%+ PUT closes. Real accuracy gains require model work (features/retrain/
regime detection), not gate relaxation. Revisit the gate values once the model
shows walk-forward edge (the model-only backtest currently shows 3d AUC ~0.535).

## Minor open item (not addressed)

`data/state/HK_HSI260629C24800000.json` is stale cruft from a June-29 CALL that
expired 11 days ago (orphans empty, no broker position). Harmless dead state;
can be deleted as housekeeping.
