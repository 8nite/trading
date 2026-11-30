# Trading Dashboard — Discovery & Plan

> Generated 2026-07-20. Living doc — update as we build.

## 1. Discovery Summary

Two upstream systems + one live signal API. `~/trading-dashboard/` is empty (just an empty `readme` file).

### 1.1 `~/financial-assistance/` (3 sub-systems)

| Sub-system | Path | Purpose | Data surface | HTTP? |
|---|---|---|---|---|
| **Fund Manager** | `algo-trading/` | Multi-agent paper trading (Buffett/Graham/Citadel/Renaissance), Alpaca, debate pipeline, risk/sleeves | MongoDB (`mongo.py`) + JSONL trades/orders | No (CLI/cron) |
| **HSI Options** | `hsi/` | Hang Seng call/put prediction, Futu paper account | `memory/trades/trades-*.jsonl`, `data/state/HK_HSI*.json`, `data/processed/{iv_history,news_sentiment}.jsonl` | No (Futu OpenD) |
| **Stock Analyst** | `stockAnalyst/` | US stock scoring (8,800+ tickers), Next.js web | `data/stock-analyst.sqlite` + `data/stocks.db` | No (not running locally) |

**Active crons (fundmanager)**: market-learning, adaptive-trading, fundamentals-refresh, factor-research (Sat 10:00 ET), thesis-review (Fri 18:00 ET).

**HSI trade history**: 23+ daily files since 2026-06-05, daily cadence.

### 1.2 `~/signal-algo-trade/` (MT4 signal-api)

- Go service live at `https://signal-api.nexvision.cc` (k8s, namespace `algotrade`)
- **4 active strategies**: XAUUSD, BTCUSD, USDINDEX, WTI (SPX500 removed 2026-07-20)
- S&R breakout (Pine-script-driven), bar publisher → signal-api → EA executor
- **Auth**: `X-API-Key` header (admin/consumer/publisher scopes)
- **Key endpoints** (all `/api/v1/...`):
  - `GET /healthz` — no auth, runtime/agents/bars/strategies/store
  - `GET /signals/poll?symbol=&strategy_id=&consumer_id=`
  - `GET /signals/history?status=&limit=`
  - `GET /bars/history?symbol=&timeframe=&limit=`
  - `GET /positions?consumer_id=`
  - `GET /instruments?scope=`
  - `GET /symbol-spec?symbol=`
  - `GET /runtime/logs?level=&since=`
- **Current state** (from `memory/LATEST-SUMMARY.md`): WTI bleeding 17% WR, XAUUSD execution broken, EA v2.09 pending push.

## 2. Section Map (the 5 pillars)

| Section | Source | Read mechanism | Refresh |
|---|---|---|---|
| **News** | fundmanager `signals/news.py` (yfinance + VADER, MongoDB) | Mongo `news` collection via Python sidecar or JSONL cache | 5 min |
| **Stocks** | Stock Analyst SQLite | `better-sqlite3` direct read | 1 min |
| **Fund Manager** | MongoDB (candidates, signals, orders, positions, pnl) + journal files | PyMongo sidecar, or read Mongo via tunneled process | 30 s |
| **HSI Options** | `hsi/memory/trades/*.jsonl` + `hsi/data/state/HK_HSI*.json` + `data/processed/*` | File watcher, parse JSONL | 1 min |
| **MT4 Signal Strategies** | `signal-api.nexvision.cc` REST | HTTPS GET, cache to disk | 10 s (poll) |

## 3. Proposed Architecture

**Stack**: Next.js 14 (App Router) + TypeScript + Tailwind + SWR. Matches the Stock Analyst stack so the two can later share components. Deployed locally only (no public auth).

**Data access pattern**: **thin server-side route handlers** that proxy to each upstream. No client-side secrets.

```
~/trading-dashboard/
  app/
    page.tsx                # Overview (5 cards)
    news/page.tsx
    stocks/page.tsx
    fund-manager/page.tsx
    hsi-options/page.tsx
    mt4-signals/page.tsx
    api/
      mt4/[...path]/route.ts      # proxy to signal-api.nexvision.cc
      hsi/trades/route.ts          # read JSONL files
      hsi/state/route.ts
      fund-manager/[...]/route.ts  # MongoDB read (Py sidecar or mongosh)
      stocks/[...]/route.ts        # SQLite read
      news/route.ts                # MongoDB news collection
  lib/
    mt4-client.ts
    hsi-fs.ts
    stocks-sqlite.ts
    fund-mongo.ts
  components/...
  package.json
  PLAN.md (this file)
```

**Why Next.js**: file-based API routes give us a single deploy; SWR gives us 5–30s auto-refresh; the same project can later embed the Stock Analyst UI.

**Why not pure HTML+vanilla**: we'd duplicate the proxy logic per widget, lose type-safety, lose caching. Next.js costs ~200ms cold start, irrelevant on a localhost dashboard.

## 4. Build Order (proposed)

1. **Scaffold** (Next.js 14, TS, Tailwind) + nav layout
2. **MT4 signals** (real-time, easiest — just HTTPS)
3. **HSI options** (file-based, second easiest)
4. **Stocks** (SQLite, one query, one table)
5. **Fund Manager** (Mongo, needs to confirm DB/connection)
6. **News** (shares infra with fund-manager)

Each section gets a 1-page test before moving on.

## 5. Decisions (locked 2026-07-20)

| Q | Answer |
|---|---|
| Stack | **Next.js 14 + TypeScript + Tailwind + SWR** (App Router) |
| Auth/secrets | **`~/trading-dashboard/.env.local`** (server-side only, `.env.example` checked in) |
| MongoDB | **New user + db on k8s mongo** — see §6 below |
| Visual density | **Data-dense (TradingView/IBKR)** — small font, tables dominate, scan-friendly |
| Scope | **Standalone dashboard** (not embedding stockAnalyst web) |

## 6. MongoDB Provisioning (k8s) — DONE

Existing cluster:
- Namespace: `mongodb`
- Service: `mongodb-service:27017` (ClusterIP, replica set)
- Admin secret: `mongodb-new-admin-credentials` (decoded: `admin` / `<REDACTED>`)`
- Existing user pattern from `~/financial-assistance/algo-trading/db/mongo.py`: `MONGO_URI` env, `MONGO_DB` env (default `algo_trading`)

**Done**:
1. User `dashboard` (pw: `<REDACTED>`) with roles: read on `algo_trading`, read on `HSIFuture`, readWrite on `trading_dashboard`
2. `trading_dashboard` holds: `hsi_trades`, `hsi_state`, `stocks_snapshots`, `alerts_sent`, `action_items` (cached views from host push + alert dedup)
3. Source data still lives in each upstream — this is a read mirror
4. In-cluster URI: MONGO_URI=<set from local secret store>
5. Local dev URI: `mongodb://<user>:<password>@localhost:27017/?authSource=trading_dashboard` (via port-forward)

## 7. k8s Deployment — DONE (2026-07-22)

Dashboard deployed to k8s ns `trading` at `https://trading-dashboard.nexvision.cc` (TLS via cert-manager/letsencrypt-production).

See `memory/k8s-deploy-2026-07-22.md` for full details. Key:
- Image: `registry.nexvision.cc/8nite/trading-dashboard:oversight-20260722`
- Manifests: `k8s/deployment.yaml`
- Host→k8s sync: `scripts/push-hsi.py` + `scripts/push-stocks.sh` (crontab)
- Auth: `DASHBOARD_PASSWORD` env → middleware cookie session
