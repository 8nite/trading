---
title: HSI trading_window restoration — afb81c8 mis-nesting live fix
date_modified: 2026-08-24
tags: [hsi, settings-yaml, trading-window, live-runner, incident-fix, m2]
status: active
related: [hsi-baselines-1y-2026-08-24.md, mission-trading-systems-2026-08-22.md, INDEX.md]
---

# HSI trading_window restoration (2026-08-24, feature m2-hsi-trading-window-fix)

## What broke

Commit `afb81c8` (2026-08-21, exit-quality layer) inserted the top-level
`exit_quality:` section **mid-way through the `strategy:` mapping** in
`~/financial-assistance/hsi/config/settings.yaml`. Everything more-indented below the
insertion point silently re-parented under `exit_quality:`:
`stops_by_dte`, legacy stop/take, `max_hold_days`, `dte_urgency`, `run_times_hkt`,
and **`trading_window`**. `evaluate_trading_window()` (`src/hsi/time_window.py`) reads
`cfg['strategy']['trading_window']`; with an empty window list it refused EVERY entry.
Live fingerprint: blocked warnings with `"reason": "Outside permitted trading windows"`
AND `next_window: null` — impossible when windows are configured. 23 such events
2026-08-21→08-24, 11 of them INSIDE configured windows (09:35-11:00 / 14:00-15:30 HKT).
The M2 baseline worker had already diagnosed this independently (0-trade full_backtest +
runtime-injection wrapper in artifacts/backtests/m2-hsi-baseline/).

## The fix (user-approved restoration, zero value changes)

Relocated ONLY the `exit_quality:` header + its own children (enabled … giveback) to a
true top-level section after `logging:` at EOF; everything else snapped back under
`strategy:` automatically. An 8-line NOTE comment documents the incident in-file.
Proven pure by a parsed-YAML leaf diff: VALUE-CHANGED leaves NONE; exactly 50 leaves moved
`exit_quality.* → strategy.*`. Pre-existing uncommitted live deltas (combine v07y flags,
exit_quality.enabled=true) untouched and still uncommitted working-tree state.

## Verification (all captured in artifacts/backtests/m2-hsi-baseline/trading-window-fix.md)

- `load_settings()['strategy'].get('trading_window')` assertion exits 0.
- Dry check `timeout 300 uv run python scripts/run_signal.py --no-telegram` → exit 0;
  `next_window` populated ("Tue 09:35 HKT"); single time_window_blocked only for the
  genuine AHT hard block (run was 18:24 HKT, outside windows by design).
- Unwrapped `full_backtest.py --period 1y` → **108 trades / PF 1.45 / Sharpe 1.27**,
  matching the prior wrapper-injection run bit-for-bit on headline numbers;
  `CLOSE_DTE_URGENCY` exits present (proof `strategy.dte_urgency` is read again).
- Models snapshotted before + restored + sha256-verified after (6/6 OK).
- HSI pytest 36 passed / 2 failed — BOTH failures A/B-proven PRE-EXISTING (fail
  identically under the pre-fix broken file): VAL-HSI-002 seed determinism (seed PF
  divergence lost at 2-dp rounding — sliding window sensitivity) and VAL-HSI-020
  exit-quality tunability (retuned constants no longer change exit set). Neither is the
  documented known failure (VAL-HSI-005, which passed this round). Watch these two —
  they look data-date dependent, not code defects from this change.

## Gotchas for future work

- **settings.yaml edits are structurally dangerous**: this whole incident came from an
  indentation-level insertion. When adding a top-level section to that file, append it at
  EOF or verify with a parsed-diff afterwards (`yaml.safe_load` before/after compare).
- `--period 60` does NOT exist for full_backtest.py (`choices: 1y|5y|all|journal`; ≥252
  bars hard-required). Short-period trade proof must come from sim_replay; the 1y
  full_backtest is the minimum unwrapped surface.
- M4 bijection: when comparing settings.yaml vs safety-snapshots/pre, this relocation is
  its OWN documented entry (record + before/after hashes in trading-window-fix.md); don't
  fold it into other settings diffs.
- The m2 baseline runtime-injection wrapper is OBSOLETE now (its trigger condition no
  longer fires); kept for provenance only.
