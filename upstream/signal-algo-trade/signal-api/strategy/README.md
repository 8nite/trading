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

**2026-09-30 USDINDEX learn mode:** `USDINDEX_v2026-06-27-h1.pine` replaced by
`USDINDEX_v2026-09-30-learn.pine` per user directive (learning volume >
selectivity after 41d starvation; 3 fills / 0 wins lifetime). Relaxed one step
each: CB 3→1, min_signal 15→5 (Weak+), min_tp 0.30→0.10, min_break 0.05→0.02,
cooldown 3→0, consol 2→1, bo_margin 0.3→0.1, RR 1.5→1.0, longs ON (1y L-PF=0.43
accepted as learning cost). Risk gate stays ON. Rollback = re-apply the 06-27
file. See `memory/usdindex-learn-mode-2026-09-30.md`.

**2026-09-30 BTCUSD learn mode:** `BTCUSD_v2026-05-28-h1.pine` replaced by
`BTCUSD_v2026-09-30-learn.pine` per user directive (learning volume >
selectivity after 7d starvation with engine br=24/sig_gen=15 but published=0 —
candidates dying in the uncounted confirmation/TP path). Relaxed one step
each: min_signal 15→5 (Weak+), min_tp 0.70→0.10, min_break 0.10→0.02,
cooldown 3→0, consol 2→1, bo_margin 0.3→0.1, RR 1.5→1.0. CB stays 3
(load-bearing per 2026-06-25 sweep — deliberately NOT relaxed). Both
directions already ON. Risk gate stays ON. Rollback = re-apply the 05-28
file (backup `/tmp/opencode/BTCUSD_v2026-05-28-h1.pine.bak`). See
`memory/btcusd-learn-mode-2026-09-30.md`.

## Active Strategies (2026-09-30)

| File | Symbol | TF | Direction | Key Params | Backtest |
|---|---|---|---|---|---|
| XAUUSD_v2026-05-22-recalibrated.pine | XAUUSD | M1 | Longs-only | FB exit=true | 3.81%/mo |
| SPX500_v2026-06-08-m1-session-fix.pine | SPX500 | M1 | Both | LB=100 | 3.62%/mo |
| BTCUSD_v2026-09-30-learn.pine | BTCUSD | H1 | Shorts-only (2026-11-14) | LB=100, CB=3 kept, AP=30%, MB=0.02%, TP=0.10%, RR=1.0, weak+ zones, $10 comm | BTC SHORT PF 1.80 (+$262/30d); BTC LONG disabled after 1/9 (-$199.53) & quarantine 1/8 (-$148.49) |
| USDINDEX_v2026-09-30-learn.pine | USDINDEX | H1 | Both (LEARN) | LB=100, CB=1, AP=30%, MB=0.02%, TP=0.10%, SL=20tk, RR=1.0, weak+ zones | unvalidated — flow over PF; review 30d |
| WTI_v2026-10-14-flip-long.pine | WTI | M1 | Longs-only (Major+ & TrendBias 11-14) | session 0300-1100ET, min_signal=150 (Major+), i_trend_bias=true (1500b/20%), FB exit=true, min_sl 600, TP 0.25%, RR 2.5 | Major >=150 is 23tr 39.1% +$496.28 PF 1.61 vs <150 10tr -$394.44 |

## H1 Bar Aggregation

BTCUSD and USDINDEX use H1 bars. The API automatically aggregates M1→H1
(see `internal/api/server.go:aggregateAndUpsertH1`). No EA changes needed.

## Target

All strategies target >3% average monthly equity gain on 1-year backtest.
Full campaign: `memory/monthly-3pct-optimization-2026-05-27.md`
Methodology: `memory/strategy-optimization-methodology.md`
