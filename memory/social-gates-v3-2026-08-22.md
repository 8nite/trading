---
title: Social Engine Gates v3 — contrarian z-gate, band hysteresis, as_of
date_modified: 2026-08-22
tags: [social, gates, contrarian, hysteresis, as_of, dryrun, kill-switch]
status: active
related: [social-v2-hsi-traces-fm-mt4-2026-08-14, profitability-impl-round2-2026-08-14]
---

# Social Engine Gates v3

Architecture D1 implementation in `scripts/social-signals.py`. Gates v2
(price confirmation, cost floor, econ blackout) are preserved unmodified; v3
adds three new mechanisms behind env kill switches that default ON.

## What changed

### 1. Contrarian z-gate (SOCIAL_CONTRARIAN_GATE, default 1)

Blocks fade entries when **both** volume z-score AND sentiment polarity
z-score are extreme (|z| ≥ `SOCIAL_CONTRARIAN_Z_THRESHOLD`, default 2.0).
Z-scores are computed from a rolling per-symbol history (last 30 readings,
stored in the state file under `history.<symbol>.{vol_ratios,polarities}`).

- **Reason precedence**: the contrarian gate sits *before* price-confirmation
  in the entry chain. When both would fire, only the contrarian reason
  (`contrarian-crowding-block`) is emitted — exactly ONE trace reason.
- **No quota consumption**: blocked candidates `continue` before the publish
  step, so `SOCIAL_MAX_DAILY` is not incremented and no cooldown/hold is set.
- Pure functions: `compute_zscore(value, history)`, `contrarian_gate(vol_z, pol_z)`.
- Kill switch: `SOCIAL_CONTRARIAN_GATE=0` disables the gate entirely.

### 2. Bearish-tilt weighting — NOT WIRED (removed 2026-08-22)

A `bearish_tilt_weighted()` function (2× weight on negative scores, env
`SOCIAL_BEARISH_TILT`) shipped in the initial gates-v3 pass but was **never
wired into any code path**: guba sentiment scores feed HSI options sentiment
via `scripts/pull-hsi-social.py`, and never flow through
`scripts/social-signals.py`, which is StockTwits/MT4-only. Documenting an
env flag with no live branch violated the "every documented switch must be
traceable to a branch in the live path" rule, so the function, the
`SOCIAL_BEARISH_TILT` env var, and their tests were removed on 2026-08-22.
The guba bearish-tilt research remains valid for the HSI side only.

### 3. Band hysteresis (SOCIAL_HYSTERESIS, default 1)

`BandHysteresis` class: alert/state changes fire on band **transitions**,
not level crossings. Suppresses repeated alerts when the SVC oscillates
within the same band (plateau).

- Bands: bearish (SVC < −SVC_ENTRY), neutral (|SVC| ≤ SVC_ENTRY), bullish
  (SVC > SVC_ENTRY).
- First evaluation (band_state is None) always alerts.
- State persisted in `state["bands"][symbol]` as `{"band": <name>,
  "as_of": <ISO-8601>}`; `_load_band()`/the constructor tolerate legacy
  bare-string rows for backward compatibility.
- Kill switch: `SOCIAL_HYSTERESIS=0` → existing behavior (every evaluation
  proceeds regardless of prior band).

### 4. as_of stamps (architectural, not gated)
Every emitted trace row carries `as_of: <ISO-8601>` alongside the existing
`ts` field. Trade entries (state rows) also carry `as_of`. The dashboard
state push body includes `as_of` alongside the existing `asOf`.

## New env vars

| Env var | Default | Purpose |
|---|---|---|
| `SOCIAL_CONTRARIAN_GATE` | `1` (ON) | Kill switch for contrarian z-gate |
| `SOCIAL_CONTRARIAN_Z_THRESHOLD` | `2.0` | \|z\| threshold for "extreme" |
| `SOCIAL_HYSTERESIS` | `1` (ON) | Kill switch for band hysteresis |
| `SOCIAL_HISTORY_WINDOW` | `30` | Rolling history size for z-score computation |

(`SOCIAL_BEARISH_TILT` was removed from this table on 2026-08-22 — the
bearish-tilt mechanism was never wired; see section 2.)

## Rollback

- **Disable all v3 gates**: `SOCIAL_CONTRARIAN_GATE=0 SOCIAL_HYSTERESIS=0` in the cron env. This restores gates v2 behavior bit-for-bit (the v3 checks are all gated behind env flags; v2 gates are unconditional).
- **Disable contrarian only**: `SOCIAL_CONTRARIAN_GATE=0`
- **Disable hysteresis only**: `SOCIAL_HYSTERESIS=0`
- **Revert code**: the changes are in `scripts/social-signals.py` only. Revert the file to restore pre-v3 behavior.

## Test coverage (VAL-SOC-001..009)

25 pytest cases in `tests/test_social_signals.py`. All run with
`SOCIAL_TRADING_DRYRUN=1`.

| Assertion | Test(s) |
|---|---|
| VAL-SOC-001 | `test_contrarian_gate_blocks_crowded_spike`, `test_contrarian_gate_blocks_crowded_spike_integration` |
| VAL-SOC-002 | `test_normal_spike_passes_contrarian_gate`, `test_normal_spike_passes_contrarian_integration` |
| VAL-SOC-003 | *(removed from the contract on 2026-08-22 — bearish tilt was never wired; no test)* |
| VAL-SOC-004 | `test_band_hysteresis_suppresses_plateau`, `test_band_hysteresis_first_eval_always_alerts`, `test_band_hysteresis_persistence` (also pins the `{band, as_of}` persisted-row shape) |
| VAL-SOC-005 | `test_as_of_stamps_on_traces`, `test_as_of_stamps_on_state_rows` |
| VAL-SOC-006 | `test_dryrun_zero_publishes_with_control` (DRYRUN=1 → 0 publishes; DRYRUN=0 control → ≥1) |
| VAL-SOC-007 | Existing tests pass unmodified |
| VAL-SOC-008 | `test_gate_kill_switches_default_on`, `test_contrarian_kill_switch_disables_gate`, `test_hysteresis_kill_switch_disables_gate` |
| VAL-SOC-009 | `test_contrarian_block_no_quota_no_cooldown`, `test_contrarian_precedence_over_price_confirmation`, `test_contrarian_precedence_documented` |

## Safety

- All tests run with `SOCIAL_TRADING_DRYRUN=1` — zero publish calls to
  signal-api under DRYRUN (proven by the non-vacuous control arm test).
- The live cron (`SOCIAL_TRADING_DRYRUN=0`) accumulates history in the state
  file for z-score computation; the contrarian gate is active in live mode.
- No changes to the live cron env — gates default ON (matching architecture
  D1: "defaults ON for pure-risk additions").
- DRYRUN state initialization includes empty `history` and `bands` dicts for
  consistency.

## Go-live verification (2026-08-22)

User-approved go-live check. The schedule was already armed
(`SOCIAL_TRADING_DRYRUN=0`, crontab line since 2026-08-13), so the work was
verify-not-flip: confirmed no wrapper/systemd timer overrides the crontab,
kill switches left at defaults, then ONE supervised run executed with the
exact cron env string extracted programmatically from `crontab -l`
(secrets never printed) at 2026-08-22T22:33:55Z — exit 0. Log:
`logs/social-signals-supervised-golive.log`.

- Verdict: legitimate zero-publish run — all 4 symbols spike=True,
  crowd=False, but band hysteresis held each at its Friday-close plateau
  (`hold / hysteresis-plateau`). Gates evaluated; no publish attempted.
- Verified in Mongo `trading_dashboard.decision_traces` (4 rows for the
  run; embedded config proves CONTRARIAN_GATE=true, HYSTERESIS=true,
  DRYRUN=false) and `social_trades` state doc (asOf stamped, dryrun:false,
  2 open BTCUSD trades intact). Dashboard `/api/health` mt4 source: ok.
- Historical note: the uncommitted v3 working tree was ALREADY executing
  under cron on Fri 2026-08-21 evening runs (02:45Z Sat run shows
  hysteresis-plateau traces predating the 125864c commit).
- Contrarian gate is armed but never yet exercised in production
  (countDocuments(reason='contrarian-crowding-block') == 0); first real
  exercise needs a band transition with vol_z AND pol_z both ≥ |2|.
- State-file band rows remain legacy bare strings until the next band
  TRANSITION rewrites them as `{band, as_of}` — plateau-holds skip the
  rewrite by design (both shapes tolerated on load).
- FRICTION (not fixed): `/api/ingest/decision-trace` and
  `/api/ingest/social-trades` drop the script's emitted `as_of` fields —
  decision_traces rows persist `ts`/`pushedAt` only; social_trades persists
  `asOf` only. Harmless duplication today (ts == as_of at emit time); wire
  the fields through in the route if point-in-time stamps ever diverge.
