# systems/ — subsystem source snapshots

Source-only copies of the live trading subsystems, imported 2026-09-10 from the
host working trees. No git history was carried over (fresh snapshot), and the
host directories remain the live working trees until migration is decided.

| System | Path | Imported from |
|---|---|---|
| HSI options | `hsi/` | `~/financial-assistance/hsi` |
| Fund manager | `fund-manager/` | `~/financial-assistance/algo-trading` |
| Fund manager backtest | `fund-manager-backtest/` | `~/financial-assistance/algo-trading-backtest` |
| MT4 signal | `mt4-signal/` | `~/signal-algo-trade` |
| TradingChart engine | `tradingchart/` | `~/tradingchart` |

## Excluded on import

Runtime state and secrets only: `.env*`, `logs/`, `output/`, `data/raw/`,
`data/processed/`, `data/state/`, `graphify-out/`, `.venv/`, `__pycache__/`,
`*.csv`, compiled Go binaries, `node_modules/`, `import/`, `dist/`,
`.mongodata/`. `systems/hsi/data/models/` is kept because the runner needs it.

## Re-sync from host

The host dirs are still canonical. Re-sync a system with rsync when promoting
changes, then review with `git status`, e.g.:

```bash
rsync -a --exclude 'logs/' --exclude '.env' --exclude '__pycache__/' \
  --exclude '.venv/' --exclude 'graphify-out/' \
  --exclude 'data/raw/' --exclude 'data/processed/' --exclude 'data/state/' \
  ~/financial-assistance/hsi/ systems/hsi/
```
