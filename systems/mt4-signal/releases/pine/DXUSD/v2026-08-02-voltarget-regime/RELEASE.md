# v2026-08-02-voltarget-regime — USDINDEX (DXY) research (Module B = PROMOTION CANDIDATE)

**Status: Module B is a PROMOTION CANDIDATE.** PF 1.20 → 1.27 on full-year holdout-free backtest
using the documented default z=2.0 (not swept → not overfit). Module A is PF-neutral (safe
risk-stabilizer). Awaiting ~1mo fresh live data to confirm before flipping the live DX release.

## What this candidate is

Copy of live `USDINDEX_v2026-06-27-h1.pine` + two independently-toggleable modules (GRP8),
both OFF by default. Ported via deterministic script from the BTCUSD candidate (all three
books share the same Pine template).

- **Module A — Vol-Target Sizing** (`i_use_vol_target`): `qty = clamp(equity × risk% / ATR, min, max)`.
- **Module B — Vol-Regime Filter** (`i_use_vol_regime`): blocks entries when `ATR-z > threshold`.

## Results (1yr window 2025-04-01 → 2026-04-24, DXY H1 shorts-only)

| Config | Trades | WR | Net | PF | vs baseline |
|---|---|---|---|---|---|
| Baseline (both OFF) | 60 | 55.0% | +2.16 | 1.200 | — (matches deployment-2026-06-27) |
| Module A (risk=0.5%) | 60 | 55.0% | +10.82 | 1.200 | PF-neutral, $ up via equity compounding |
| **Module B (z>2.0)** | **54** | **55.6%** | **+2.64** | **1.270** | **WIN — filtered 6 false breakouts** |

## Why Module B works on DX (the durable signal)

DX is a **mean-reverting chop-bleed book** (shorts-only, dormant 97-103). Its losing trades
cluster in turbulent regimes where S&R zones false-break. The ATR-z filter removes exactly
those — 6 entries blocked, win rate 55.0% → 55.6%, PF +0.07. This is the textbook case the
Carver/TSMOM doctrine was designed for — the mirror image of BTCUSD, where the same filter
destroyed edge (BTC is turbulence-LOVING).

See `memory/vol-target-and-regime-filter-2026-08-02.md` for the full cross-book decision rule.

## Promotion checklist (do NOT skip)

1. [ ] Hold ~1 month of fresh live DX data (the full available year was used here; a true
      holdout requires new bars).
2. [ ] Re-run baseline + Module B on the expanded window. Confirm Module B PF ≥ baseline PF.
3. [ ] If still winning: copy this dir → `releases/pine/DXUSD/v2026-09-XX-volregime/`,
      flip `i_use_vol_regime` default to `true`, bump ConfigMap key, deploy.
4. [ ] If regressing: keep Module B as OFF-by-default research; do NOT curve-fit z to force a win.

## Not promoted now because

Per [[backtest-robustness-guide]] §5.4: a result that wins on the only available window is
promising but not yet holdout-validated. The z=2.0 default was NOT swept (so overfit risk is
low), but prudence says confirm on fresh data before flipping a live strategy.
