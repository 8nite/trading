# XAUUSD Pine Releases

This folder contains Pine Script releases for `XAUUSD`.

## Layout

Each version lives in its own folder:

- `v2026-03-23-pending-test/`
- `v2026-03-24-current/`
- `v2026-03-25-best/`
- `v2026-04-19-short-dir-filter/`
- `v2026-05-22-recalibrated/` (superseded — was pre-5/26-rollback / pre-6/19-geometry config)
- `v2026-06-19-zone-fix/` (**LIVE snapshot**, matches `signal-api/strategy/XAUUSD_v2026-05-22-recalibrated.pine`)
- `v2026-08-01-tsmom/` (research — TSMOM not testable on 17mo history, N-blocked)

## Rule

When Pine logic changes for `XAUUSD`, add a new version folder here instead of overwriting an older one.
