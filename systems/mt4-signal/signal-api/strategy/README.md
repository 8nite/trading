# Strategy Files

**One `.pine` file per symbol. Exactly one. No exceptions.**

Signal-api loads all files at startup and maps by symbol prefix (e.g.
`XAUUSD_*.pine` → XAUUSD). If more than one file matches, the loader picks
the **alphabetically-last** file
(`internal/strategy/runtime/runtime.go:90`) and emits a warning.

That behavior is dangerous: silently replacing production config on next
deploy. **Always keep exactly one file per symbol in this directory.**

**2026-06-14 incident:** three files (`BTCUSD_v2026-06-08-m1-relaxed.pine`,
`SPX500_v2026-06-08-m1-session-fix.pine`, `USDINDEX_v2026-06-08-m1-relaxed.pine`)
were added here without backtest evidence. Archived to
`releases/pine/_rejected/2026-06-08-m1-relaxed-attempt/`. See that folder's
README for the proper workflow before re-attempting M1 relaxations.

**2026-06-25 BTCUSD restoration:** the rejected `BTCUSD_v2026-06-08-m1-relaxed.pine`
was removed and the validated `BTCUSD_v2026-05-28-h1.pine` was restored with
corrected params (MB=0.10%, CB=3, AP=30%, both directions). Validated: N=192,
PF=1.24 on H1 full-year. See `memory/btcusd-config-regression-fix-2026-06-25.md`.

**2026-06-27 USDINDEX restoration:** the rejected `USDINDEX_v2026-06-08-m1-relaxed.pine`
was removed and the validated `USDINDEX_v2026-06-27-h1.pine` was deployed following
the same H1 pattern as BTC. Validated: N=60, PF=1.20 full year; OOS PF=1.55, N=27
(better than in-sample, no overfit). See
`memory/backtest/USDINDEX/usdindex-h1-validated-2026-06-27.md` and
`memory/deployment-2026-06-27.md`.

## Active Strategies (2026-06-27)

| File | Symbol | TF | Direction | Key Params | Backtest |
|---|---|---|---|---|---|
| XAUUSD_v2026-05-22-recalibrated.pine | XAUUSD | M1 | Longs-only | FB exit=true | 3.81%/mo |
| SPX500_v2026-06-08-m1-session-fix.pine | SPX500 | M1 | Both | LB=100 | 3.62%/mo |
| BTCUSD_v2026-05-28-h1.pine | BTCUSD | H1 | Both | LB=100, CB=3, AP=30%, $10 comm | 17.4%/mo, PF=1.24 |
| USDINDEX_v2026-06-27-h1.pine | USDINDEX | H1 | Shorts-only | LB=100, CB=3, AP=30%, MB=0.05%, TP=0.30%, SL=20tk, RR=1.5 | PF=1.20 full year, OOS PF=1.55 |
| WTI_v2026-05-28-optimized.pine | WTI | M1 | Shorts | (calibration in progress) | — |

## H1 Bar Aggregation

BTCUSD and USDINDEX use H1 bars. The API automatically aggregates M1→H1
(see `internal/api/server.go:aggregateAndUpsertH1`). No EA changes needed.

## Target

All strategies target >3% average monthly equity gain on 1-year backtest.
Full campaign: `memory/monthly-3pct-optimization-2026-05-27.md`
Methodology: `memory/strategy-optimization-methodology.md`
