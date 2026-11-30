---
title: System workflows and pipelines audit 2026-09-19
date_modified: 2026-09-19
tags: [workflows, pipelines, mt4-signal, fund-manager, hsi, social, regulatory-shadow, mirofish, ai-team, k8s, ingest]
status: active
related: [build-2026-07-20, k8s-deploy-2026-07-22, monorepo-restructure-2026-09-10, fm-funnel-news-research-2026-09-18, regulatory-shadow-data-2026-09-06, mirofish-top-layer-2026-09-09]
---

# System workflows and pipelines audit — 2026-09-19

Full-repo audit of dashboard + vendored subsystems. Verified live state 2026-09-19.

## 1. Dashboard (trading-dashboard, Next.js 14, `dynamic="force-dynamic"`)

**Pages** (`app/`): `/` overview (health+actions+P&L+5 cards+MarketGlance SWR 30s),
`/mt4-signals`, `/hsi-options` + `decisions/`, `/stocks`, `/fund-manager` +
`research/` + `news-impact/` + `regulatory-data/`, `/news`, `/social`,
`/ai-team`, `/mirofish` (review-only opportunities), `/login`.

**API** (`app/api/`): `/api/health` (SWR stale-while-revalidate, 4s deadline),
`/api/actions` (detectors), `/api/pnl`, `/api/quality` (30s TTL cache),
`/api/exposure`, `/api/market` (MT4 M1 bars + `stocks_snapshots.marketQuotes`),
`/api/mt4`, `/api/mt4/decisions`, `/api/social/summary`, `/api/opportunities`,
`/api/alerts/evaluate` (Telegram, `ALERTS_API_KEY`), `/api/ea` (serves
`ea/SignalTrader.mq4`, accepts `SIGNAL_API_KEY` or `INGEST_API_KEY`),
`/api/login`, `/api/ai-team/*`, `/api/ingest/[type]` (`INGEST_API_KEY`).

**lib/**: `health.ts` (unified ok/warn/stale/down), `actions.ts`
(`STUCK_PENDING_HOURS=24`, exec-gap/stuck-pending/publish-failure/EA-silent/
WTI-WR/CB/HSI-limbo/exposure/social-staleness/FM-day-trade), `pnl.ts`
(cross-system realized), `alerts.ts` (Telegram dedup 6h/1h-critical),
`dataquality.ts` (schema+plausibility), `exposure.ts` (MT4+HSI+FM opens),
`fm-oversight.ts` (reads upstream `algo_trading.fm_calibration_report`),
`fm-research.ts`/`fm-guards.ts`/`fm-mirofish.ts`, `market.ts`, `mt4.ts`
(signal-api client + denial classifier + recon), `hsi.ts`/`stocks.ts`/
`social.ts`/`hsi-social.ts`, `mirofish.ts`/`mirofish-top.ts` (adapters +
ingest validation/dedupe/expiry), `ai-team.ts`, `regulatory-shadow.ts`
(COT/13D normalize, immutable insert-or-conflict), `mongo.ts`
(`trading_dashboard` RW + `algo_trading`/`HSIFuture` R), `cache.ts`
(React `cache()` memo, overview 5.8s→2.1s).

## 2. k8s deploy (verified `k8s/deployment.yaml`)

Image `registry.nexvision.cc/8nite/trading-dashboard:ea-key-20260916`, ns
`trading`, Recreate ×1, port 3010, `envFrom: dashboard-secret`, 10m/64Mi→
500m/512Mi. Probes relaxed 2026-09-16 (readiness 5s/10s/15s×6, liveness
120s/30s/20s×3 — saturated-node cold start, do not tighten). Service
ClusterIP 80→3010 + Ingress `trading-dashboard.nexvision.cc`
(letsencrypt-production). CronJob `dashboard-alerts` `*/5 * * * *` →
`/api/alerts/evaluate`.

## 3. Host→dashboard ingest crons

| Script | Cron | Pushes to |
|---|---|---|
| `scripts/push-hsi.py` | `35 3 * * 1-5` | `hsi_trades/_state/_iv/_sentiment` |
| `scripts/push-stocks.sh` | `0 19 * * *` | `stocks_snapshots` (+`marketQuotes` SPY/QQQ/IWM/GLD) |
| `scripts/pull_social.py` | `*/30 13-22 * * 1-5` | `social_snapshot/_daily/_messages` |
| `scripts/pull-hsi-social.py` | `*/30 1-8 * * 1-5` | `hsi_social_*` |
| `scripts/social-signals.py` | `15,45 13-22 * * 1-5`, **LIVE** `SOCIAL_TRADING_DRYRUN=0` | signal-api + `social_trades` + `decision_traces` |
| regulatory-shadow cron | `35 17 * * 1-5` ET | `regulatory_shadow_*` (**SHADOW ONLY**) |

## 4. MT4 signal-api (`~/signal-algo-trade`, vendored `systems/mt4-signal/`)

Go `signal-api/cmd/signal-api/main.go` → `internal/api/server.go::Handler()`.
Pine strategies XAUUSD/BTCUSD/USDINDEX/WTI/SPX500. Flow: EA collector bars
`POST /api/v1/bars/ingest` → srbreakout engine → risk gate → `/data/signals.jsonl`
→ EA `GET /api/v1/signals/poll` → `POST /ack` → `POST /positions/sync`.
Dashboard polls live `signal-api.nexvision.cc` (no Mongo copy). Crons ET M–F:
09:00+13:00 monitor, 10:00 brief, 10:15 decision.

## 5. EA pipeline (`ea/`, verified v3.14)

`ea/SignalTrader.mq4` `#property version "3.14"` — unified
Collector+Executor. `OnTimer 1s`: bar ingest POST → parse
`response.signals.items` → `ExecuteSignal` (SL/stale/magic/same-dir/managed
guards, `OrderSend`, `AckSignal`); `MaybePollCloseSignals 60s`. Reports
`ea_version` on every message (surfaced `/healthz runtime.agents`).
`ea/Watch-SignalTrader.ps1` polls `GET /api/ea`, recompiles+deploys on sha
change; `Install-EaWatcher.ps1` installs Scheduled Task `EA-SignalTrader-Watch`
(10 min).

## 6. Fund Manager (`~/financial-assistance/algo-trading`, vendored `systems/fund-manager/`)

`main.py run` = `cmd_etl()` + `cmd_signals()`. `etl/candidates.py` →
`signals/engine.py` (5-persona debate) → `signals/workflow.py` (durable funnel,
`fm_workflow_sessions` lease, `fm_funnel` outcomes, `fm_entry_intents`
broker-accepted-only) → `execution/orders.py` (ATR brackets, deterministic
`client_order_id`, fresh-quote gate, ≤10% MiroFish BUY reduction) →
`execution/risk.py`. Crons ET M–F: 08:00 morning brief, 13:00 main
(ETL+debate), 13:15 decision, 14:45 legacy run, 13–19h hourly intraday
snapshots, 16:30 EOD, `:15` approvals. Mongo `algo_trading`: `candidates,
signals, positions, orders, run_logs, fm_workflow_sessions, risk_snapshots,
circuit_breaker_state, strategy_versions, llm_calls`. News: free
yfinance+VADER (real scores on held tickers since 2026-09-03); regime cash
buffer + SPY-short hedge; futures MES blocked (SDK path + size).

## 7. HSI options (`~/financial-assistance/hsi`, vendored `systems/hsi/`)

`scripts/run_signal.py` (`--execute` only if `HSI_LIVE=1`);
`src/hsi/decision.py::decide()`, `execution.py`, `journal.py`. Flow:
`hsi-cron.sh` ensure_gateway (Futu OpenD) → `fetch_data.py` → 10-signal blend
(weights `config/settings.yaml:decision`, band CALL>0.53/PUT<0.47, =v07y
combine→relative+smoothing) → `trading_window` 09:35–11:00/14:00–15:30 HKT →
journal → Telegram. Crons: `*/15` HKT signal+monitor, 03:30 EDT PnL, 03:35
push-hsi, 04:35 ET brief, 05:00 ET decision. Outputs
`memory/trades/trades-*.jsonl` (decision/skip/monitor/trade/close, s1/s2/s4/
s5_explore) → dashboard `hsi_trades/_state/_iv/_sentiment` via ingest.

## 8. Social trading (LIVE)

Collector: StockTwits SVC (no auth) + guba HK lexicon (Xueqiu 403-abandoned).
Engine `social-signals.py` LIVE since 2026-08-13: ATR SL/TP, time/momentum
stops, FOMC/CPI blackout, gates v3 (contrarian z-gate + band hysteresis +
`as_of` stamps). CLOSE 409 `UNKNOWN_POSITION` = terminal orphan-close
(2026-08-24 fix). Mongo: `social_*`, `hsi_social_*`, `social_trades`,
`decision_traces`.

## 9. MiroFish + AI-team

- **FM live pilot** (paper-only): sidecar `mirofish-fm-live:20260908-r6`;
  cron 16:45 ET snapshot+forecast → `fm_mirofish_*` (immutable) → resolver
  18:00 outcomes; ≤10% BUY reduction, kill `FM_MIROFISH_SIZING_ENABLED=0`.
  First valid forecast 2026-09-08 (t1 p_up 0.48, −8bps); zero attributed orders.
- **HSI rehearsal**: `mirofish-rehearsal.py` (guarded `MIROFISH_ENABLED=0`,
  pilot off) → `mirofish_runs/_snapshot`.
- **Top layer** (`lib/mirofish-top.ts`, `/mirofish`, `/api/opportunities`):
  review-only hooks, not deployed as of 2026-09-09.
- **AI-team**: wrappers `fm-brief.sh`/`mt4-daily.sh`/`hsi-daily.sh`/
  `*-decision.sh`/`approval-executor.sh` + `registry.md` + `decision-rules.md`;
  order 08:00 FM-morn → 10:00 MT4 → 10:15 MT4-dec → 13:00 FM-main → 13:15
  FM-dec → 16:30 FM-eod → 04:35 ET HSI → 05:00 ET HSI-dec → `:15` approvals.
  Advisory-only; risky ≤3/run else 24h-expiry approvals. Mongo: `ai_briefs`,
  `ai_decisions`, `ai_approvals`, `ai_fix_audit`/`executions`.

## 10. Regulatory shadow (SHADOW ONLY)

Collector `regulatory-shadow-cron.sh` 17:35 ET M–F → CFTC COT (gold/WTI) +
SEC 13D metadata → ingest `regulatory-shadow` → immutable runs+observations,
replaceable `regulatory_shadow_status:latest`. No score/debate/order/risk
integration. See [[regulatory-shadow-data-2026-09-06]].

## 11. Vendored snapshots (`systems/`, 2026-09-10, source-only, no history)

`hsi/` ← `~/financial-assistance/hsi`, `fund-manager/` ← `~/.../algo-trading`,
`fund-manager-backtest/` ← `~/.../algo-trading-backtest`, `mt4-signal/` ←
`~/signal-algo-trade`, `tradingchart/` ← `~/tradingchart` (Node Pine engine).
Host dirs canonical; re-sync via rsync (see `systems/README.md`).
Excluded: `.env*`, logs, raw/processed/state data, csv, node_modules, venv.

## Deltas vs INDEX.md 2026-09-18

- EA unified version now **3.14** (INDEX history stopped at v3.12 note).
- Deployed image confirmed `ea-key-20260916` (SIGNAL_API_KEY accepted on
  `/api/ea`, terminal watcher needs no new secret).
- `/mirofish` + `/api/opportunities` + FM Research & Workflow tab
  (`app/fund-manager/research/`, `lib/fm-research.ts`) confirmed live in tree.
- No pipeline topology changes; all crons/schedules match INDEX.
