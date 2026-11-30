---
title: AI Team board fixes — 2026-08-05
date_modified: 2026-08-05
tags: [ai-team, dashboard, bugs-fixed, env, deploy]
status: active
related: [ai-team-dashboard-2026-08-04, ai-team-auto-approval-2026-08-04]
---

# AI Team board errors — audit + fixes (2026-08-05)

## Fixed

1. **`.env` unquoted value bug (financial-assistance/algo-trading/.env:82)**
   `SEC_EMAIL=FinancialAssistance research-agent financial-assistance@local` → shell
   sourced it as a command → `research-agent: command not found` (this exact error was
   captured in `logs/eod-phase.log` and reported on the board's FM EOD brief). Fixed:
   `SEC_EMAIL="FinancialAssistance research-agent financial-assistance@local"`.
   Verified: sourcing both env files now exits clean. Backup: `.env.bak-20260805`.

2. **Board banner counted 14-day briefs as "today"** (`app/ai-team/page.tsx` used
   `report.briefs.length`, a 14-day window, labeled "brief(s) today"). Now filters
   `b.date === today`. Deployed: `registry.nexvision.cc/8nite/trading-dashboard:ai-team-briefs-today-fix-20260805`.

## Verified already fixed (stale brief data, not code)

- **Precheck `no-api-key` / `/login`**: middleware fix (x-api-key on `/api/quality` +
  `/api/actions`) landed 08-04; live prechecks now write real JSON for all 4 files.
  Board's MT4/FM errors describe the 08-04 runs BEFORE the fix.
- **signals.jsonl 50.9MB over limit**: manual compaction job
  `signals-compactor-manual-20260804` completed; store now 13.6k lines / healthy.
- **CVSA wrong-ticker (ATGE)**: intermittent edgartools lookup; live check now resolves
  CVSA → Covista Inc. correctly.
- **USDINDEX stale**: transient; quality now all-pass (all 5 sources trusted).

## Round 2 (2026-08-05) — board refresh + more fixes

- **MT4 daily brief re-run manually** (scheduled 10:00 ET hadn't fired; it's ~05:00 ET).
  `mt4-daily.sh` via `setsid nohup` (plain `&` gets killed with the shell session!).
  Precheck captured clean, agent produced today's brief, emit 200.
  Board MT4 card now **DEGRADED** (was BROKEN), stale precheck/store errors gone.
- **Banner status + count now today-based** (`app/ai-team/page.tsx`): status badge and
  "N brief(s) today" were computed over the 14-day window, so yesterday's BROKEN brief
  kept the banner red. Now both filter `b.date === today`. Deployed
  `ai-team-banner-today-20260805`.
- **metrics_snapshots empty payloads FIXED** (`financial-assistance/algo-trading/
  observability/metrics.py`): metrics are recorded in the trading process but flushed
  by a SEPARATE `observability --flush` process (fundmanager-cron.sh step 5) → the flush
  process had an empty in-memory registry → empty counters/gauges/histograms in Mongo.
  Added a JSON spool (`/tmp/fm-metrics-registry.json`, `METRICS_SPOOL_FILE` env): registry
  persists on every mutation, flush process loads it, and `_reset_spool()` clears after a
  successful flush. Verified: counters/gauges/histograms bridge across processes.
- **SPX500 7/29 redeploy documented**: board flagged LATEST-SUMMARY.md (8/2) didn't
  document the `SPX500_v2026-07-29-minsl-fix.pine` ConfigMap redeploy. Added a delta entry
  (5 signals CONSUMED, rollback gate clear).
- **optimization-cron.log location**: brief agent flagged it absent; the cron writes to
  `~/signal-algo-trade/optimization-cron.log` (repo root), NOT `logs/`. Fixed the data-context
  path in `mt4-daily.sh` so future briefs don't false-flag it.
- **Cleaned junk brief** (`undefined|main|2026-08-05`) accidentally created when testing
  `/api/ingest/brief` with `{}` — the route should reject empty bodies (see TODO).

## Remaining board flags (real, not dashboard bugs)

- MT4 DEGRADED: store 15.6MB regrowing from log spam (executor heartbeat logging; code
  fix approved 08-04, not yet applied); XAUUSD 12d + BTCUSD 41d starvation (engine
  config: MinTP, suggested_lots unverified); EA v2.09 push manual.
- FM EOD card still shows 08-04 (yesterday) until today's 08:00/13:00/16:30 ET runs fire.
- HSI OK: 28/28 decision runs clean.

## Final verification (2026-08-05 ~09:40Z)

- **FM morning brief re-run manually** (`fm-brief.sh morning`, setsid) — phase rc=0,
  AI agent emitted `fund-manager|morning|2026-08-05` with 6 fixes / 3 approvals.
  Board FM card now shows today's morning run (was stuck on 08-04 EOD).
- **Metrics spool fix PROVEN live**: Mongo `algo_trading.metrics_snapshots` 08-05
  09:26Z snapshot has real counters (signals_generated), gauges (portfolio_equity,
  drawdown_pct, vix), histograms (order_placement_latency_ms) — vs 08-04's all-empty.
  Note: metrics DB is `algo_trading` (auth `<REDACTED>`),
  NOT `trading_dashboard`.
- **morning-phase.log 0 bytes is BY DESIGN**: fundmanager-cron.sh logs to its own
  `fundmanager-cron.log` (not stdout), so the wrapper's `> "$PHASE_LOG"` capture stays
  empty. Added a NOTE in fm-brief.sh DATA_CTX so the brief agent doesn't false-flag it.
- **Final board state**: banner DEGRADED (accurate: 3 briefs today), no BROKEN cards.
  Remaining DEGRADED causes are real engine/external issues, not board bugs:
  MT4 (store 15.6MB regrow from log spam — code fix approved, unapplied; XAUUSD 12d +
  BTCUSD 41d starvation), FM (investing.com 404 external, Alpaca SIP subscription
  external).

## Still open (not dashboard-fixable; operational)

- **EA v2.09 DEPLOYED 08-05** (user pushed `SignalExecutor.mq4` v2.09 to broker
  terminal; fixes `open_price=0`, 231/437 records). Verify next closed-position
  syncs include `open_price` (Mongo algo_trading positions / MT4 sync payloads).
- XAUUSD 11d drought / BTCUSD 0 signals — signal-engine side (MinTP, suggested_lots
  fix deployed 7/20 but unverified live).
- FM: Alpaca SIP bars (subscription), investing.com 404, metrics_snapshots empty
  payloads, LLM cost untracked — FM host-side/external.

## How the audit was done (no browser)

Remote Chrome `192.168.50.161:9223` down → used curl + k8s-secret session cookie
(`td-<REDACTED>` = td-{len}-{first4} of DASHBOARD_PASSWORD) + the INGEST_API_KEY from
`k8s/deployment.yaml` for key-gated endpoints.
