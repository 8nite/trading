<div align="center">

# trading

### Full-stack systematic trading, with receipts.

*Live signal engines, the backtest rigs that vet them, and one dashboard watching it all —
MT4 CFDs · HSI index options · US equities · Polymarket prediction markets · swarm advisors.*

[![Dashboard](https://img.shields.io/badge/dashboard-Next.js_14-black?logo=next.js&logoColor=white)](#dashboard--oversight-ui)
[![TypeScript](https://img.shields.io/badge/TypeScript-strict-blue?logo=typescript&logoColor=white)](https://www.typescriptlang.org/)
[![Go](https://img.shields.io/badge/signal--api-Go-00ADD8?logo=go&logoColor=white)](upstream/signal-algo-trade/signal-api/README.md)
[![Python](https://img.shields.io/badge/engines-Python-3776AB?logo=python&logoColor=white)](#trading-systems)
[![MongoDB](https://img.shields.io/badge/state-MongoDB-47A248?logo=mongodb&logoColor=white)](https://www.mongodb.com/)
[![k8s](https://img.shields.io/badge/deploys_to-Kubernetes-326CE5?logo=kubernetes&logoColor=white)](#deploy)

**[Live Dashboard](https://trading-dashboard.nexvision.cc)** &nbsp;·&nbsp;
[Systems](#trading-systems) &nbsp;·&nbsp;
[Dashboard](#dashboard--oversight-ui) &nbsp;·&nbsp;
[Evidence](#evidence-not-claims) &nbsp;·&nbsp;
[Setup](#setup) &nbsp;·&nbsp;
[Knowledge base](#knowledge-base)

</div>

---

> Most trading repos show you a strategy. This one ships the whole loop: **engines that trade,
backtest rigs that vet them, and an oversight UI that tells you whether to trust them** —
stale-data badges, risk-gate denials, paper-vs-live parity, and an explicit "not connected"
wherever coverage is missing. The dashboard never places a trade. The engines do.

## What's inside

<p align="center">
  <img src="docs/img/system-map.png" alt="System map: engines that trade, rigs that vet, one dashboard that watches" width="900">
</p>

| System | Path | Status |
|---|---|---|
| MT4 CFD signals — S&R-breakout Pine strategies, Go `signal-api`, MT4 executor EAs | [`upstream/signal-algo-trade/`](upstream/signal-algo-trade/signal-api/README.md) | Live signals, risk-gated |
| HSI index options — direction model plus HKEX paper runner | [`upstream/financial-assistance/hsi/`](upstream/financial-assistance/hsi/README.md) | Paper trading |
| Fund Manager — US equities, daily ETL, multi-model debate, paper execution | [`upstream/financial-assistance/algo-trading/`](upstream/financial-assistance/algo-trading/README.md) | Paper trading |
| Fund Manager backtest rig — frozen copy with dedicated backtest harness | `upstream/financial-assistance/algo-trading-backtest/` | Research only |
| Stocks analyst — price data factory feeding Fund Manager ETL | `upstream/financial-assistance/stockAnalyst/` | Data pipeline |
| Polymarket engine — BTC/ETH Up/Down, paper engine plus live pilot | [`upstream/prediction-market/`](upstream/prediction-market/README.md) | Paper trading · live pilot halted |
| TradingChart — Pine backtest and charting engine, strategy vetting ladder | [`upstream/tradingchart/`](upstream/tradingchart/README.md) | Tooling · never trades |
| MiroFish — swarm-intelligence forecast sidecar, bounded advisory tilts | [`upstream/mirofish/PILOT.md`](upstream/mirofish/PILOT.md) | Advisory sidecar |
| DeepCopy relay — grid-master mirror with server-side policy and thin EA | `upstream/mt4-safe-algo/` ([memory](upstream/mt4-safe-algo/memory/MEMORY.md)) | Runner |
| Homelab ops — k3s cluster, Mongo admin, mail (not trading) | `upstream/work-assistance/` | Ops docs |
| **Dashboard** — unified oversight UI over all of the above | [`app/`](app/page.tsx) · [`lib/`](lib/health.ts) | [Live](https://trading-dashboard.nexvision.cc) |
| Backtest evidence and calibration reports | [`artifacts/backtests/`](artifacts/backtests/calibration/final-report.md) | Receipts |

`systems/` holds source-only snapshots of the five systems the dashboard reads; the host
directories remain canonical. See [`systems/README.md`](systems/README.md) for exclusions
and the re-sync command.

## Trading systems

**MT4 signals.** Pure price-action S&R-breakout Pine strategies, one per symbol. The Go
`signal-api` stores bars and publishes OPEN/CLOSE signals; MT4 publisher and executor EAs
place and acknowledge orders. Risk gates — cooldowns, quarantine lane, publish-failure
detection — surface next to fills instead of hiding in logs.
Start at [`upstream/signal-algo-trade/signal-api/README.md`](upstream/signal-algo-trade/signal-api/README.md).

**HSI options lab.** A gradient-boosting direction model over RSI/MACD/MA, volatility and
regime features feeds `strategy.py`, which selects expiry, strike and size; `execution.py`
runs against a paper account with Telegram notification. Every run writes full nine-signal
decision rows, so "why no trade today" always has an answer.
Start at [`upstream/financial-assistance/hsi/README.md`](upstream/financial-assistance/hsi/README.md).

**Fund Manager.** Daily ETL over StockAnalyst prices, candidate screening, multi-model debate
across value/growth/macro styles, scored signals, and broker-accepted-only entries with
deterministic client order IDs. Funnel accounting, replay harnesses and frozen research
snapshots live alongside the runner.
Start at [`upstream/financial-assistance/algo-trading/README.md`](upstream/financial-assistance/algo-trading/README.md).

**Polymarket engine.** BTC/ETH 5-minute and 15-minute Up/Down markets: fetcher (Gamma plus
CLOB via the Hong Kong egress proxy), strategy layer, and a paper engine running in unified
parity mode — live fee model, TWAP benchmark, mirror lane. The live pilot is halted;
outcome counts stay visible while reconciliation owns dollar-truth.
Start at [`upstream/prediction-market/README.md`](upstream/prediction-market/README.md).

**Advisors, not deciders.** MiroFish swarm forecasts tilt paper inputs within hard bounds
(Fund Manager ≤ 0.02 score / ≤ 10% size, HSI risk-off gate, Polymarket ≤ 3¢), fail neutral,
and ship with kill switches. See [`upstream/mirofish/PILOT.md`](upstream/mirofish/PILOT.md).

**Vetting before promotion.** TradingChart runs the Pine backtest ladder — strategies are
promoted only on passing grades, never on chart intuition. Verdicts and the cross-system
calibration report live under [`artifacts/`](artifacts/backtests/calibration/final-report.md).

<p align="center">
  <img src="docs/img/trust-loop.png" alt="How a strategy earns trust: signal, backtest, paper, oversight, alert" width="900">
</p>

## Dashboard — oversight UI

A thin Next.js 14 and TypeScript proxy over engine state (MongoDB, SQLite, REST, JSONL).
It aggregates. It never executes.

| Tab | Route | What it answers |
|---|---|---|
| Overview | `/` | Anything on fire? Health, P&L rollup, exposure concentration |
| MT4 Signals | `/mt4-signals` | Signals, denials, quarantine lane, EA status |
| HSI Options | `/hsi-options` · `/hsi-options/decisions` | Prediction pipeline, and why each day traded or didn't |
| Fund Manager | `/fund-manager` · `/news-impact` · `/research` · `/regulatory-data` | Positions, calibration, news attribution, shadow research |
| Polymarket | `/polymarket` | Paper engine, mirror shadow, live pilot outcome counts |
| Stocks · News · Social | `/stocks` · `/news` · `/social` | Snapshots, scored articles, signal gates |
| MiroFish | `/mirofish` | Gateway heartbeat and per-engine advisory status |
| AI Team | `/ai-team` | Daily briefs, decision journal, approvals |

The health badge polls every 60 seconds (SWR). `/api/quality` grades every source
`trusted | stale | degraded | down` — the worst of health versus schema/plausibility checks wins.

<details>
<summary><b>Data flow</b></summary>

```mermaid
flowchart LR
    subgraph engines["trading engines (trade)"]
        MT4[MT4 signal-api + EAs]
        HSI[HSI runner]
        FM[Fund Manager]
        PM[Polymarket engine]
        SA[Stocks analyst]
    end
    subgraph push["host crons"]
        P1[push-hsi.py]
        P2[push-stocks.sh]
        P3[social + regulatory]
    end
    subgraph store["state"]
        MG[(MongoDB)]
        API[signal-api REST]
    end
    subgraph dash["dashboard (watches)"]
        OV[/overview/]
        TABS[MT4 · HSI · FM · Polymarket · Stocks · News · MiroFish · AI Team]
    end
    engines --> push --> MG
    MT4 --> API
    MG --> dash
    API --> dash
    dash --> TG[Telegram alerts]
```

</details>

## Repository layout

Two trees with distinct jobs:

- **`upstream/`** — canonical subsystem working trees. Edit engines here.
- **`systems/`** — source-only snapshots of the five systems the dashboard reads.

| Subsystem | `upstream/` path |
|---|---|
| HSI options lab | `upstream/financial-assistance/hsi/` |
| Fund manager | `upstream/financial-assistance/algo-trading/` |
| Fund manager backtest | `upstream/financial-assistance/algo-trading-backtest/` |
| Stocks analyst | `upstream/financial-assistance/stockAnalyst/` |
| MT4 signal stack | `upstream/signal-algo-trade/` |
| MT4 safe executor (DeepCopy relay) | `upstream/mt4-safe-algo/` |
| Polymarket terminal | `upstream/prediction-market/` |
| TradingChart engine | `upstream/tradingchart/` |
| MiroFish simulation | `upstream/mirofish/` |
| Work assistance / ops | `upstream/work-assistance/` |

Not published:

- `**/k8s/` — deploy manifests are machine-local and gitignored. Apply them from the
  operator checkout, never from a clone.
- `.env*`, credentials, keys, logs, datasets, `node_modules/`, build output.
- Scrubbed secrets are checked in as `REPLACE_ME` placeholders — re-inject real values
  before applying.

## Evidence, not claims

- [`artifacts/backtests/calibration/final-report.md`](artifacts/backtests/calibration/final-report.md) —
  one-year multi-system backtest and calibration final report: MT4 CFD, HSI options lab,
  Fund Manager, serialization intervals, P&L outlook, verified rollback runbook.
- [`ANALYSIS.md`](ANALYSIS.md) — grid/martingale master-account forensics across 12,002
  trades: what actually drove profit.
- [`COPY-PLAN.md`](COPY-PLAN.md) — DeepCopy EA specification: copy deep rungs only, own risk.
- [`PLAN.md`](PLAN.md) — original dashboard architecture plan.

## Stack

- **Dashboard** — Next.js 14 (App Router), TypeScript strict, SWR, dependency-free SVG
  sparklines, AntV Infographic donut for the portfolio pie.
- **Engines** — Go (`signal-api`), Python (HSI / Fund Manager / Polymarket), Pine
  (strategies), MQL4 (MetaTrader EAs).
- **State** — MongoDB (k8s port-forward or `MONGO_URI`), SQLite (stocks), signal-api REST.
- **Tests** — Vitest for TypeScript, pytest for Python.

## Setup

Dashboard — the sixty-second path:

```bash
npm install
cp .env.example .env.local   # fill in the keys below
npm run dev                  # next dev -p 3010 --hostname 0.0.0.0
```

| Key | Required | Notes |
|-----|----------|-------|
| `DASHBOARD_PASSWORD` | yes | Dashboard login |
| `INGEST_API_KEY` | yes | Host-push ingest auth |
| `SIGNAL_API_BASE_URL` | yes | e.g. `https://signal-api.nexvision.cc` |
| `SIGNAL_API_KEY` | if gated | signal-api admin key |
| `MONGO_URI` | no | Defaults to k8s port-forward; set for a direct connection |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | no | Alert delivery |
| `ALERTS_API_KEY` | no | CronJob authorization for `/api/alerts/evaluate` |

Engines carry their own setup — start from the READMEs linked in
[What's inside](#whats-inside), not from here.

Other dashboard scripts: `npm run build`, `npm run start`, `npm run lint`, `npm run typecheck`.

## Tests

```bash
npm test                          # vitest run
.venv/bin/python -m pytest        # python-side tests
```

`tests/test_social_signals.py` must run disarmed:

```bash
SOCIAL_TRADING_DRYRUN=1 .venv/bin/python -m pytest tests/test_social_signals.py
```

Engine suites live with their trees (e.g. `upstream/prediction-market/tests/`, Fund Manager pytest).

## Deploy

`k8s/` is gitignored — deploy the dashboard from the operator checkout holding the manifests:

```bash
npm run build
docker build -t registry.nexvision.cc/8nite/trading-dashboard:<tag> .
docker push registry.nexvision.cc/8nite/trading-dashboard:<tag>
# edit k8s/deployment.yaml image tag to <tag>
kubectl apply -f k8s/deployment.yaml
curl -sf https://trading-dashboard.nexvision.cc/api/health
```

> **Currently deployed:** `polymarket-parity-20261129` — live `TRIM SELL` P&L,
> unified parity v4, R1 floor captions.

Engines deploy separately under their own docs (signal-api, Polymarket engine, HSI/FM crons).

## Knowledge base

- [`memory/INDEX.md`](memory/INDEX.md) — architecture, gotchas, data sources, deploy
  history. Read it before changing anything: 15+ documented footguns live there.
- [`memory/mission-trading-systems-2026-08-22.md`](memory/mission-trading-systems-2026-08-22.md) —
  feature-flag inventory and rollback runbook.
- [`memory/m4-final-report-and-memory-2026-08-27.md`](memory/m4-final-report-and-memory-2026-08-27.md) —
  M4 cross-system promotion and calibration wrap-up.
