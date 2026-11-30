# trading

Public monorepo for the trading stack: a Next.js 14 dashboard plus every
subsystem it oversees (HSI options, MT4 signals, fund manager, Polymarket,
stocks analyst, backtest engines).

<https://github.com/8nite/trading>

The dashboard provides unified oversight of:

- HSI options lab (prediction + paper trading pipeline)
- MT4 CFD signals, including risk-gate denials surfaced from signal-api
- Fund Manager calibration and journaling
- AI-team decision journal
- Social-signal gates

## Monorepo layout

Two trees:

- **`upstream/`** — canonical subsystem working trees. Edit these.
- **`systems/`** — source-only snapshots of the five systems the dashboard reads.

### `upstream/` — canonical subsystems

| Subsystem | Path |
|---|---|
| HSI options lab | `upstream/financial-assistance/hsi/` |
| Fund manager | `upstream/financial-assistance/algo-trading/` |
| Fund manager backtest | `upstream/financial-assistance/algo-trading-backtest/` |
| Stocks analyst | `upstream/financial-assistance/stockAnalyst/` |
| MT4 signal stack (signal-api, EAs, releases) | `upstream/signal-algo-trade/` |
| MT4 safe executor | `upstream/mt4-safe-algo/` |
| Polymarket paper-trading terminal | `upstream/prediction-market/` |
| TradingChart backtest/charting engine | `upstream/tradingchart/` |
| MiroFish simulation | `upstream/mirofish/` |
| Work assistance / ops tooling | `upstream/work-assistance/` |

### `systems/` — dashboard snapshots

| System | Path | Host source |
|---|---|---|
| HSI options | `systems/hsi/` | `~/financial-assistance/hsi` |
| Fund manager | `systems/fund-manager/` | `~/financial-assistance/algo-trading` |
| Fund manager backtest | `systems/fund-manager-backtest/` | `~/financial-assistance/algo-trading-backtest` |
| MT4 signal | `systems/mt4-signal/` | `~/signal-algo-trade` |
| TradingChart engine | `systems/tradingchart/` | `~/tradingchart` |

The host dirs remain the live working trees; see
[`systems/README.md`](systems/README.md) for exclusions and the re-sync command.

### Not published

- `**/k8s/` — deploy manifests are machine-local and gitignored; apply them
  from the operator checkout, not from a clone.
- `.env*`, credentials, keys, logs, datasets, `node_modules/`, build output.
- Manifests on disk that previously held credentials now contain `REPLACE_ME`
  placeholders. Re-inject real values before applying.

## Stack

- Next.js 14 (App Router), TypeScript strict
- MongoDB — reached via a k8s port-forward or directly with `DASHBOARD_MONGO_URI`
- signal-api integration via `SIGNAL_API_BASE_URL`
- Vitest for the TypeScript test suite; pytest for Python-side tests

## Setup

Copy `.env.example` to `.env.local` and fill in:

| Key | Required | Notes |
|-----|----------|-------|
| `DASHBOARD_PASSWORD` | yes | Dashboard login |
| `INGEST_API_KEY` | yes | Ingest endpoint auth |
| `SIGNAL_API_BASE_URL` | yes | e.g. `https://signal-api.nexvision.cc` |
| `HEALTH_DEADLINE_MS` | no | Health-check deadline, default `4000` |

MongoDB is reached via a k8s port-forward by default, or set `DASHBOARD_MONGO_URI` to connect directly.

## Run

```bash
npm install
npm run dev        # next dev -p 3010 --hostname 0.0.0.0
```

Other scripts: `npm run build`, `npm run start`, `npm run lint`, `npm run typecheck`.

## Tests

```bash
npm test                          # vitest run — 46 tests
.venv/bin/python -m pytest        # 79 tests
```

Python tests include `tests/test_social_signals.py`, which must be run with:

```bash
SOCIAL_TRADING_DRYRUN=1 .venv/bin/python -m pytest tests/test_social_signals.py
```

## Deploy

`k8s/` is gitignored, so run this from the operator checkout that holds the
manifests (not from a fresh clone):

```bash
npm run build
docker build -t registry.nexvision.cc/8nite/trading-dashboard:<tag> .
docker push registry.nexvision.cc/8nite/trading-dashboard:<tag>
# edit k8s/deployment.yaml image tag to <tag>
kubectl apply -f k8s/deployment.yaml
curl -sf https://trading-dashboard.nexvision.cc/api/health
```

Current deployed image tag: `mission-20260822`.

## Knowledge base & Backtests

- [`artifacts/backtests/calibration/final-report.md`](artifacts/backtests/calibration/final-report.md) — 1-Year Multi-System Backtest & Calibration Final Report (MT4 CFD, HSI Options Lab, Fund Manager, 221 serialization intervals, P&L outlook, and verified rollback runbook).
- [`memory/INDEX.md`](memory/INDEX.md) — project knowledge base (architecture, gotchas, data sources, deploy history). Read it before changing anything.
- [`memory/mission-trading-systems-2026-08-22.md`](memory/mission-trading-systems-2026-08-22.md) — feature-flag inventory and 20-row rollback runbook.
- [`memory/m4-final-report-and-memory-2026-08-27.md`](memory/m4-final-report-and-memory-2026-08-27.md) — M4 cross-system promotion and calibration wrap-up record.
