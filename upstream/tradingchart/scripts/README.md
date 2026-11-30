## Script Layout

- `api/`: HTTP helpers for exercising the local `tradingchart` API.
- `backtests/`: repeatable backtest runners for XAUUSD, BTC, DX, and USA500.
- `research/`: parameter sweeps, zone inspection, and cross-instrument experiments.
- `debug/`: one-off diagnostics kept for reference instead of cluttering the project root.

Run them from the workspace root, for example:

```bash
node scripts/backtests/run-csv-backtest.mjs --last 10000
node scripts/research/sweep-csv.mjs
node scripts/debug/run-debug.mjs
node scripts/api/test-pine-api.mjs --list-instruments
```
