---
title: AI Team dashboard data bugs — FM exposure qty + SPY/QQQ marketQuotes
date_modified: 2026-09-09
tags: [ai-team, exposure, market, stocks, ingest, bugs-fixed, deploy]
status: active
related: [ai-team-dashboard-2026-08-04, ai-team-board-fixes-2026-08-05, market-overview-glance-2026-08-04, k8s-deploy-2026-07-22]
---

# AI Team page data bugs fixed — 2026-09-09

User reported "many issues" on https://trading-dashboard.nexvision.cc/ai-team.
Audit of the server-rendered page + live APIs showed most red items were real
host-side operational states (already tracked by briefs/decisions), but two
dashboard-side bugs were flagged DAILY by every system's prechecks and were
actually dashboard bugs:

## Bug 1 — FM exposure `openCount: 0` ("known shares-vs-qty bug")

- Symptom: `/api/exposure` Fund Manager `openCount: 0` while Mongo has 9 OPEN
  positions; FM/MT4 briefs + decisions flagged it every day since ≥08-31
  (an 08-31 approval claimed a fix, but it never landed correctly).
- Root cause: FM ownership ledger (`core_sleeve.py`) writes positions with
  field **`qty`** (its own readers do `doc.get("qty", doc.get("shares"))`).
  Dashboard `getFundPositions()` read only `r.shares` → 0 → row dropped.
  Also `status` filter missed `ACTIVE` variants (working tree already had
  that half from in-progress fm2 work).
- Verified against real data: all 9 OPEN docs have `qty`, none have `shares`.
  Note: docs also have no `price`/`avg_price` → FM notional stays honestly
  undefined (exposure counts shares only).
- Fix: `lib/mongo.ts` `getFundPositions` projects `qty` and reads
  `Number(r.qty ?? r.shares ?? 0)`. Live after deploy: `openCount: 9`,
  `grossQty: 588.18`.

## Bug 2 — SPY/QQQ market quotes null since 08-04 ("no sqlite")

- Symptom: `/api/market` equity group `SPY/QQQ available:false reason:"no
  sqlite"` on k8s for weeks; flagged daily by prechecks ("SPY/QQQ quotes null").
- Root cause was TWO-layered:
  1. `app/api/ingest/[type]/route.ts` stocks branch persisted `summary`,
     `topStocks`, `quotes` but **silently dropped `body.marketQuotes`** — so
     the snapshot never had the key and `lib/stocks.ts` fell through to the
     SQLite fallback (absent on k8s).
  2. Even with (1) fixed, `scripts/push-stocks.sh` reads benchmark closes
     from the stockAnalyst SQLite — which has **zero price rows for
     SPY/QQQ/IWM/GLD** (analysis universe excludes benchmark ETFs). The
     08-04 rewrite assumed they'd be there; they never were.
- Fix: (1) ingest route persists `marketQuotes` (+ returns count in the
  response for log visibility); (2) `push-stocks.sh` falls back to yfinance
  (FM venv `~/financial-assistance/algo-trading/.venv/bin/python3`, override
  with `PUSH_PYTHON`) for symbols sqlite lacks; absent symbols stay absent
  (honest gap).
- Backfill: ran push-stocks.sh against prod right after deploy →
  `marketQuotes: 4`; live breadth `unavailable: 2 → 0`, SPY/QQQ priced.

## Gotchas for next time

- **Ingest routes must persist every payload key a reader consumes** — the
  drop was invisible because the POST returned 200 and the push log said ✓.
  The `marketQuotes` count in the response now makes missing data visible.
- **stockAnalyst SQLite is an analysis universe, not a market-data feed** —
  benchmark ETFs will never appear there; yfinance fallback is the source.
- `stocks_snapshots` docs dated BEFORE 2026-09-09 have no `marketQuotes`
  key; `/api/market` falls back to sqlite → "no sqlite" until the next
  daily push replaces the latest doc. Only the newest `_id` doc is read.
- Pre-existing staged deletion `memory/.graphify_python` was unstaged to
  keep commit `12911e0` fix-only (re-stage if still wanted).

## Round 2 (same day) — quality naming + page collapse + mt4 consumers precheck

1. **Quality "down with all checks pass:true, no failing check named" — fixed**
   (`lib/dataquality.ts`): the health verdict now surfaces as a named
   `source status` check. Root cause of the mystery: `lib/health.ts` has an
   intentional 4s compute-deadline liveness fallback (added 2026-08-21 after
   the slow→killed 503 loop) that reports overall `down`; quality inherits
   that level from health while every schema check passes, and nothing named
   the deadline. Now the check detail carries status + reason. Latency
   profile when healthy: health 0.2–0.3s, quality 2–3.6s, actions up to
   ~8.8s (precheck curl budget is 20s — fine, not tuned).
2. **/ai-team decisions collapse** (`app/ai-team/page.tsx`): decisions older
   than 3 days render inside a closed `<details>` ("Older decisions — N
   card(s)"). Live: 20 older cards across 7 days collapsed, 9 recent inline.
   HTML size stays similar BY DESIGN (data preserved, clutter reduced).
   Also fixed `SystemSection` empty-state checking global `briefs` instead
   of the system's own.
3. **MT4 consumers precheck (host side)** — the mt4 decision job's DATA_CTX
   told the agent to curl `/api/v1/consumers` "with ADMIN key from
   signal-algo-trade env", but that env doesn't exist → daily "no ADMIN key
   in env" / login-redirect noise. Actual auth: `X-API-Key: $SIGNAL_API_KEY`
   (the same key the dashboard uses; verified 200). Fixes in
   `~/financial-assistance/scripts/ai-team/`: `ai_load_env` now pulls
   `SIGNAL_API_KEY` from `trading-dashboard/.env.local` (grep-single-var, no
   full-file source), `ai_precheck` fetches `precheck-mt4-consumers.json`
   for mt4 deterministically, and mt4-decision.sh DATA_CTX points at that
   file. Verified live: executor-11646892, ea_version **3.14**.
4. **Carried MT4 tick-feed CRITICAL is RESOLVED on live**: `/healthz`
   (unauthenticated, root path — NOT `/api/v1/healthz`, which 404s) shows
   `all_symbols_fresh: true`, 5/5 fresh M1 symbols, `stale_symbols: []`,
   trader agent EA v3.14, trading_state ACTIVE. No action needed.

Deploy: `ai-team-fixes-20260909-r2`, commit `208ad66`.
Tests: 103 vitest pass, build pass.

## Round 3 (same day) — actions cache + as_of passthrough + stale-knowledge fixes

1. **/api/actions 5–9s → 30s TTL cache** (`app/api/actions/route.ts`): the
   detector fan-out re-paid upstream latency (signal-api signals/positions,
   quality, Mongo) on every call — worst measured 8.85s, the precheck
   deadline-trip risk. Route-level cache mirrors the lib/health.ts pattern
   (`ACTIONS_CACHE_TTL_MS`, default 30s, single-flight, `cached:true` marker,
   `generatedAt` = computation time). Live: cold 5.3s → warm 0.28s.
2. **Ingest `as_of` passthrough** (`app/api/ingest/[type]/route.ts`):
   `decision-trace` now persists `t.as_of` (emitted by social-signals.py on
   EVERY trace, design principle 6) and `social-trades` keeps `body.as_of`
   alongside `asOf` — the "known friction" from [[social-gates-v3-2026-08-22]]
   is closed. Tests: `tests/ingest-asof.test.ts` (suite now 105).
3. **"SignalExecutor logs returns 0" was stale knowledge**: the EA source was
   RENAMED SignalExecutor→SignalTrader at v3.04 (per signal-algo-trade
   LATEST-SUMMARY). Live store: SignalTrader INFO 572 + api-strategy-engine
   427 rows (1000-row cap prunes old INFO first). mt4-decision.sh DATA_CTX now
   states the rename + row-cap semantics so agents stop flagging a phantom
   observability gap.
4. **"Mongo unreachable from host / risk_snapshots stale" — TRANSIENT**:
   verified healthy now (DNS `mongodb-0.nexvision.cc` → 172.93.53.224,
   risk_snapshots fresh to the hour, 9 open positions). The 09-04 DNS
   failure and 09-07 stale reads were one-off agent-side flakiness.

Deploy: `ai-team-fixes-20260909-r3`, commit `a2bd4f4`.
Still open (engine-side, needs backtest evidence per repo rules):
XAUUSD/BTCUSD/USDINDEX signal starvation, WTI 10% WR review, Alpaca SIP
entitlement (account-level, user action).
