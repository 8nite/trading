# Releases

This folder keeps versioned snapshots for the trading code instead of leaving strategy files and EA builds as loose files in the repo root.

## Naming

Use this format for every new release folder:

`vYYYY-MM-DD-short-label`

Examples:

- `v2026-03-26-initial-publisher`
- `v2026-03-27-sr-breakout-tp-fix`

## Structure

- `pine/`
  Pine Script release snapshots grouped by instrument, for example `pine/XAUUSD/...`.
- `mt4/publisher-ea/releases/`
  MT4 publisher EA releases. This EA uploads closed bar data to `signal-api` and does not calculate the strategy locally.
- `mt4/executor-ea/releases/`
  MT4 executor EA releases. This EA polls `signal-api` and places orders.

## Rule

Every release folder should contain:

- the source file(s)
- a `RELEASE.md` file with purpose, changes, status, and compatibility notes

Do not overwrite old releases. Add a new version folder every time the Pine logic or either MT4 EA changes in a meaningful way.
