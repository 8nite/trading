# v2026-08-02-voltarget-regime — WTI research (inconclusive — narrow window)

**Status: INCONCLUSIVE.** WTI M1 data covers only 2026-04-01 → 2026-07-31 (4 months, N=11
shorts). Module A is PF-neutral (safe). Module B was a no-op in this window (z>2.0 never
triggered at entries). Defer conclusion until longer WTI history is available.

## Results (4mo window 2026-04-01 → 2026-07-31, WTI M1 shorts-only)

| Config | Trades | WR | Net | PF | vs baseline |
|---|---|---|---|---|---|
| Baseline (both OFF) | 11 | 36.4% | +28.95 | 1.940 | — |
| Module A (risk=0.5%) | 11 | 36.4% | +144.77 | 1.940 | PF-neutral, $ up via sizing |
| Module B (z>2.0) | 11 | 36.4% | +28.95 | 1.940 | neutral — z>2.0 never triggered |

## Caveats

- **Small sample**: N=11 over 4 months. PF 1.94 is a strong baseline but low-power.
- **No turbulent trigger**: WTI entries in this window all occurred at ATR-z ≤ 2.0, so
  Module B had nothing to filter. Not a failure — just an untested regime.
- **M1 interpreter cost**: each WTI run ≈ 4 minutes (97k M1 bars). Batch sweeps are slow;
  prefer overnight cron for WTI grid searches.

## Next action

Re-test when WTI history extends beyond 4 months. If a turbulent sub-period appears (e.g.
OPEC shock, inventory surprise), Module B is hypothesized to help here (same chop-bleed
structure as DX, where it won PF 1.20→1.27). Until then: leave as OFF-by-default research.

Module A (vol-target sizing) is PF-safe and may be adopted for cross-book risk parity
independent of the Module B question — it does not change PF, only stabilizes $-risk across
vol regimes.
