---
title: MT4 symbol starvation detector + USDINDEX learn mode 2026-09-30
date_modified: 2026-09-30
tags: [mt4, starvation, detector, learn-mode, ai-team, usdindex]
status: active
related: [mt4-signal-fix-2026-08-21]
---

# MT4 symbol starvation detector + USDINDEX learn mode (2026-09-30)

User directive: trade volume beats silence for learning — small losses acceptable,
starvation is not. Applied to USDINDEX (41d starved) first.

## Dashboard (`lib/actions.ts`)

- New detector `mt4-symbol-starvation`: per live symbol (XAUUSD/BTCUSD/USDINDEX/WTI/
  SPX500), latest signal in the last-100 window. No signal ≥7d → warning, ≥21d or
  absent from window → critical. Detail names the starved symbols + points the AI
  team at registry fix `mt4.starvation-loosen`.
- Constants: `MT4_LIVE_SYMBOLS`, `STARVATION_WARN_DAYS=7`, `STARVATION_CRIT_DAYS=21`.
- Verified: `npx tsc --noEmit` clean + node logic test (USDINDEX-absent + BTCUSD-7d
  → critical, correct).

## Strategy (canonical: `~/signal-algo-trade`, NOT `systems/`)

- `USDINDEX_v2026-09-30-learn.pine` replaces the 06-27 validated file (one rung of
  the learn ladder: CB 3→1, min_signal 15→5, min_tp 0.30→0.10, min_break 0.05→0.02,
  cooldown 3→0, consol 2→1, bo_margin 0.3→0.1, RR 1.5→1.0, longs ON).
- Deployed via ConfigMap full-replace + explicit patch-remove of the renamed old key
  (`kubectl apply` never deletes absent keys — caused a `multiple strategy files`
  warning until patched) + rollout restart. healthz warnings clear; engine
  USDINDEX breakouts 7→47, signals pending H1-close confirmation.
- Record: `~/signal-algo-trade/memory/usdindex-learn-mode-2026-09-30.md` (rollback =
  re-apply 06-27 file; review 2026-10-30).

## AI team (`~/financial-assistance/scripts/ai-team/`)

- `registry.md` §mt4: starvation expectation (>7d warn / >21d critical, filter-bound
  = breakouts>0 + signals=0) + standing volume-over-selectivity directive (risk gate
  and lot caps explicitly excluded from loosening).
- New allowlist entry (risky): `mt4.starvation-loosen` — one ladder rung at a time,
  versioned Pine + ConfigMap swap + README, verify = signals in 7d or wider
  breakouts, rollback recorded.
- `mt4-daily.sh` DATA_CTX: starvation watch instruction pointing at the detector +
  the fix id. `bash -n` clean. Next daily run (10:00 ET) picks this up automatically.
