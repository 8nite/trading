<div align="center">

# trading — one dashboard to watch every bot

*Public monorepo for the trading stack: a **Next.js 14 oversight dashboard** plus every subsystem it watches — HSI options lab, MT4 CFD signals, Fund Manager, Polymarket paper engine, stocks analyst, and the backtest engines underneath it all.*

[![Next.js](https://img.shields.io/badge/Next.js-14-black?logo=next.js&logoColor=white)](https://nextjs.org/)
[![TypeScript](https://img.shields.io/badge/TypeScript-strict-blue?logo=typescript&logoColor=white)](https://www.typescriptlang.org/)
[![MongoDB](https://img.shields.io/badge/MongoDB-backed-47A248?logo=mongodb&logoColor=white)](https://www.mongodb.com/)
[![Vitest](https://img.shields.io/badge/tested_with-Vitest-6E9F18?logo=vitest&logoColor=white)](#tests)
[![pytest](https://img.shields.io/badge/tested_with-pytest-0A9EDC?logo=pytest&logoColor=white)](#tests)
[![Docker](https://img.shields.io/badge/deployed_with-Docker_+_k8s-2496ED?logo=kubernetes&logoColor=white)](#deploy)

**[Live Dashboard](https://trading-dashboard.nexvision.cc)** ·
[Tab tour](#tour-the-tabs) ·
[60-second setup](#setup-in-60-seconds) ·
[Deploy](#deploy) ·
[Knowledge base](#knowledge-base--backtests)

</div>

> Most trading repos show you a strategy. This one shows you **whether to trust it** — live health, stale-data badges, risk-gate denials, paper-vs-live parity, and an explicit "not connected" wherever coverage is missing.

<p align="center">
  <a href="https://github.com/8nite/trading">8nite/trading</a>
</p>

## ✨ What you get

- **One glance, five systems** — overview opens with a market grid (Crypto / FX / Commodities / Indices / Stocks), then per-system P&L, health, and action items.
- **"Why no trade today?"** — HSI decisions and FM news-impact tabs show the actual blend (`final = 0.50·fund + 0.20·news + 0.30·tech`), signal-by-signal, day-by-day. No silent inaction.
- **Denials are first-class** — MT4 risk-gate blocks, quarantine-lane routing, cooldowns, and publish failures surface next to fills, not buried in logs.
- **Paper honesty** — Polymarket paper engine runs in unified parity mode (live fee model + TWAP benchmark + mirror), with TRIM/sell-vs-settle called out so a `$0` settle after an exit never reads as a loss.
- **Shadow-only by default** — regulatory data (CFTC COT, SEC 13D) and research tracks are labelled shadow and never wired into sizing.

## 🗺️ Tour the tabs

| Tab | Route | Answers |
|---|---|---|
| Overview | `/` | Anything on fire? Health + P&L rollup + exposure concentration |
| MT4 Signals | `/mt4-signals` | Signals, denials, quarantine lane, EA status |
| HSI Options | `/hsi-options`, `/hsi-options/decisions` | Prediction pipeline + why each day traded or didn't |
| Fund Manager | `/fund-manager`, `/fund-manager/news-impact`, `/fund-manager/research`, `/fund-manager/regulatory-data` | Positions, calibration, news attribution, shadow research |
| Polymarket | `/polymarket` | Paper engine, mirror shadow, live pilot outcome counts (recon owns dollar-truth) |
| Stocks | `/stocks` | US snapshot + quotes |
| News | `/news` | Scored articles feeding decisions |
| MiroFish | `/mirofish` | Forecast gateway heartbeat + per-engine advisory status |
| AI Team | `/ai-team` | Daily briefs, decision journal, approvals |

Health badge polls every 60s (SWR). Data-quality panel (`/api/quality`) grades every source `trusted | stale | degraded | down` — worst of health vs. schema/plausibility checks wins.

<details>
<summary><b>How data flows (click to expand)</b></summary>

```mermaid
flowchart LR
    subgraph upstream["upstream/ — canonical systems"]
        HSI[HSI options lab]
        FM[Fund Manager]
        MT4[MT4 signal-api + EAs]
        PM[Polymarket engine]
        SA[Stocks analyst]
    end
    subgraph push["host crons"]
        P1[push-hsi.py]
        P2[push-stocks.sh]
        P3[social + regulatory]
    end
    subgraph store["data layer"]
        MG[(MongoDB)]
        API[signal-api REST]
    end
    subgraph dash["dashboard"]
        OV[/overview/]
        TABS[MT4 · HSI · FM · Polymarket · Stocks · News · MiroFish · AI Team]
    end
    upstream --> push --> MG
    MT4 --> API
    MG --> dash
    API --> dash
    dash --> TG[Telegram alerts]
```

</details>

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

## 🧱 Stack

- Next.js 14 (App Router), TypeScript strict
- MongoDB — via k8s port-forward or `MONGO_URI` / `DASHBOARD_MONGO_URI`
- signal-api via `SIGNAL_API_BASE_URL`
- Dependency-free SVG sparklines + AntV Infographic donut for the portfolio pie
- Vitest for the TypeScript suite; pytest for Python-side tests

## ⚡ Setup in 60 seconds

```bash
npm install
cp .env.example .env.local   # then fill in the keys below
npm run dev                  # next dev -p 3010 --hostname 0.0.0.0
```

| Key | Required | Notes |
|-----|----------|-------|
| `DASHBOARD_PASSWORD` | yes | Dashboard login |
| `INGEST_API_KEY` | yes | Host-push ingest auth |
| `SIGNAL_API_BASE_URL` | yes | e.g. `https://signal-api.nexvision.cc` |
| `SIGNAL_API_KEY` | if gated | signal-api admin key |
| `MONGO_URI` | no | Defaults to k8s port-forward; set to connect directly |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | no | Alert delivery |
| `ALERTS_API_KEY` | no | CronJob → `/api/alerts/evaluate` auth |

Other scripts: `npm run build`, `npm run start`, `npm run lint`, `npm run typecheck`.

## ✅ Tests

```bash
npm test                          # vitest run
.venv/bin/python -m pytest        # python-side tests
```

`tests/test_social_signals.py` must run disarmed:

```bash
SOCIAL_TRADING_DRYRUN=1 .venv/bin/python -m pytest tests/test_social_signals.py
```

## 🚀 Deploy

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

> **Deployed:** `polymarket-parity-20261129`
> (live `TRIM SELL` P&L + unified parity v4 + R1 floor captions).

## 📚 Knowledge base & backtests

- [`artifacts/backtests/calibration/final-report.md`](artifacts/backtests/calibration/final-report.md) — 1-year multi-system backtest & calibration final report (MT4 CFD, HSI options lab, Fund Manager, serialization intervals, P&L outlook, verified rollback runbook).
- [`memory/INDEX.md`](memory/INDEX.md) — project knowledge base (architecture, gotchas, data sources, deploy history). **Read it before changing anything** — 15+ documented footguns live there.
- [`memory/mission-trading-systems-2026-08-22.md`](memory/mission-trading-systems-2026-08-22.md) — feature-flag inventory and rollback runbook.
- [`memory/m4-final-report-and-memory-2026-08-27.md`](memory/m4-final-report-and-memory-2026-08-27.md) — M4 cross-system promotion and calibration wrap-up.
