---
date_modified: 2026-11-04
tags: [fund-manager, nightly-brief, behavior-audit, 2026-11-04]
status: durable
related: [2026-11-04-morning, 2026-11-04-main, 2026-11-04-eod, 2026-11-04-nightly, fundmanager-calibration-policy]
---

# Fund Manager nightly heal — 2026-11-04 (detail)

Wednesday full-day settlement verification. Morning (exit 0), main (exit 1,
debate model outage, 2nd consecutive day), and EOD (exit 0, snapshot flushed)
briefs filed today; decisions adjudicated in `decisions/2026-11-04.md`
(Overall: HOLD, 0 signals, no SELLs). This heal verifies the evening session
(post-EOD 16:32 EST → 20:21 EST run) settled cleanly and scans for NEW
failures. One NEW positive vs yesterday: **regulatory-shadow dashboard push
recovered** (11-03 HTTP 502 → 11-04 push ok). No NEW engine faults tonight.

File-note: the orchestrator-requested path `2026-11-04-nightly.md` is already
owned by tonight's MT4 heal (written 20:03, MT4 + HSI appendix). Per
no-data-loss precedence this FM heal lives at `2026-11-04-nightly-fm.md`
(the 10-28/11-02/11-03 convention) and the brief JSON `memory_path` points
here.

## Behavior self-audit (expected vs actual, registry §fund-manager nightly)

| Check | Expected | Actual | Verdict |
|---|---|---|---|
| EOD snapshot flushed | flushed | `[eod] Writing equity snapshot... Snapshot: equity=$96,682.85 daily_pnl=$-63.12`, `FUNDMANAGER EOD CRON END: 2026-11-04 16:32:39 EST` | PASS |
| regulatory-shadow 17:35 ran | ran | start 17:35:01 EST; `COT ok 2/2; 13D error 0 filings across 50 tickers`; `local audit inserted`; `dashboard push: {'ok': True, ...}` → `regulatory-shadow: completed` 17:35:26 | PASS (recovered from 11-03 502) |
| fm-research 18:05 ran | ran | evaluate + promotion-gate refresh completed, `fm-research: pipeline done` 18:10:25 EST; gates closed (evidence-brief-v1 short: n=16<60, brier 0.2333) | PASS |
| push-stocks 19:00 landed (marketQuotes fresh) | landed | `push-stocks.log`: `✓ Stocks pushed (2026-11-04, 200 stocks)` with `marketQuotes:4`; precheck stocks `trusted`, ageHours 0 | PASS |
| 19:00 ET intraday snapshot clean | clean | `algo-trading.log` 19:00:02–12: equity $96,725.20 / day_pnl −$20.77; AUTO-EXIT FM-tracked only (INGR/NFG/UTHR, broker_matches=3), no stop-loss violations; `[SYNC] 0 reconciled/filled/rejected/cancelled/repriced/skipped/errors, 0 broker-only open`; `[IMPORT] 0/0`; `[TRAIL] broker_matches=3`; SIP 403 → yfinance fallback on all 3 tracked | PASS |
| No runs after 19:00 ET (evening quiet) | quiet | No fm-cron lines after 16:32:39 EST EOD; no algo-trading lines after 19:00 ET run; no trading-cron runs after 13:03 EST main — expected | PASS |
| Mongo positions == Alpaca (no drift overnight) | synced | Tonight dry-run 01:21Z: `broker_snapshot_ok=true`, `missing_at_broker=[]`, `broker_only=[]`, `closed=[]` (3 OPEN: INGR/UTHR/NFG); precheck FM `ok` (equity 96725.20, positions 3, orders 58) | PASS |
| risk_snapshots flushed | flushed | eod row 21:32:35Z (`source=eod`, equity 96682.85) + hourly intraday rows through 2026-11-05 00:00:08Z (equity 96725.20, day_pnl −20.77, `positions_value_source=ok`) | PASS |
| Order lifecycle (0 pending, no stuck rows) | clean | 58 orders (48 filled, 9 canceled, 1 expired), 0 pending/open; 0 orders placed today; no `held_for_orders` skips; no `[RECON]` broker-only warnings | PASS |
| CB state clear | clear | last_action ok, drawdown ~1.97–2.14%, VIX ~16.6–17.0, manual_kill=no | PASS |
| LLM router within cap | ≤$10 | 0 `llm_calls` rows dated 11-04 in `llm_calls` (main brief counted 5 same-day provider-`llm` successes, $0.00 — no failures either way) | PASS |
| Sleeve attribution sane | sane | Untagged 2 pos $10,235.77 (+$625.16) + Value 1 pos $7,454.37 (−$569.80) = $17,690.14 = snapshot `positions_value` ✓; EOD sleeve engine COMPLETED: 37 candidates, 5 aggregated DRY-RUN orders, 0 submitted, 0 errors | PASS |
| Infra §infra (0 unexpected restarts) | 0 new | algotrade `signal-api` 1/1 Running restarts 0; trading `polymarket-d99869bf` restarts 4 UNCHANGED since 11-02 baseline (10-31 exit 137, stable, polymarket-owned); compactors Succeeded | PASS w/ note |
| TSFA guards intact | intact | ≤2 buys/day untouched, 30d cooldown respected, idempotency clean, 0 buys today | PASS |

## What went wrong (evening session: 0 NEW faults; 1 NEW recovery; rest carried)

1. **NEW tonight (positive): regulatory-shadow push recovered.** 11-03's
   dashboard HTTP 502 is gone: 11-04 run completed 17:35:26 EST with local
   audit inserted AND dashboard push `{'ok': True}`. No action needed; noted
   so tomorrow's heal has the recovery on record.
2. **Carried, main-phase-owned: debate chain exit=1 twice** (`Model
   unavailable: chassis-model/deepseek-v4-flash`, 2nd consecutive day; signal
   pass `partial`, funnel data_unavailable=25/32 on news outage).
   Executor-tracked as `fm.debate-rerun-2026-11-04` → needs-agent, reported
   ok 13:15 EST. Main brief already recorded it as pending_approvals
   (manual_only). NOT re-proposed here (idempotency).
3. **Carried, EOD-owned: black-swan scan data source down** (Yahoo Finance
   outage, `black_swan_scan failed` 16:30:34, clean claimed on failed data —
   verdict unknown, not clean). No allowlist fix.
4. **Carried: news-provider outage all day** (`get_news_score failed ...
   news_provider_unavailable` on every sleeve candidate; dashboard `news`
   52h stale, `dq-news` quality item firing). Tracked in `proposals.md`
   (2026-11-04 whole-class failure, status open). No allowlist fix.
5. **Carried: concentration INGR 52% + NFG 42%** (precheck
   `exposure-concentration` warning). No thesis-health ≤4 trigger →
   report-only, no `fm.position-close` proposal.
6. **Carried info: SMLR/NWSLL delisted theme** (yfinance no-price-data +
   SEC ticker-directory miss). No FM position involved.
7. **Carried info: Alpaca SIP bar-fetch 403s** (chronic subscription limit;
   yfinance fallback healthy every intraday hour, incl. 19:00 ET).

## Anomalies vs baseline

- Evening session fully quiet: zero FM log lines after the 19:00 ET run —
  matches the Mon–Fri baseline.
- Equity $96,682.85 EOD (−$63.12) vs $96,725.20 19:00 intraday (−$20.77):
  +$42 post-close mark drift on a 3-position book; noise, not an anomaly.
- Precheck health `overall:down` SOLELY on mt4 `/healthz` 8s timeout at
  01:20Z, while a live dashboard `/api/health` read minutes later shows mt4
  `ok` (5 strategies, 201 active, 0 stale) — recurring transient fetch
  contradiction, cross-system, MT4-owned. FM source itself `ok`.
- Precheck quality `degraded` SOLELY on news staleness (FM + stocks + hsi +
  social all pass). FM-owned impact is the news-leg outage (already tracked).
- ai-team-cron.log tail is only the known script noise (`command not
  found`: mt4-decision.sh:60, mt4-daily.sh:55/64, ai-team-common.sh:204 —
  `mt4.ai-team-script-noise`, proposed 10-28/10-29, executor needs-agent).
  Today's FM briefs (morning/main/eod) + MT4 nightly + decisions DID emit →
  cosmetic, carried, no re-proposal.
- approval-executor.log: alive; last run 13:15 EST executed
  `fm.debate-rerun-2026-11-04` → needs-agent, reported ok. No `dashboard
  unreachable` skip streak today.
- social-signals healthy (01:18Z run: 16 trades, BTCUSD guard, dashboard
  state pushed ok despite Stooq HTTP 403 retry bursts); fm-mirofish sim ok
  (44/44 reconciled, 2 newly resolved) — subsystem-owned, noted only.

## Fix attempts (allowlist-only)

- precheck-executions.json: `{"approvals":[],"count":0,
  "generatedAt":"2026-11-05T01:20:41Z"}` readable, NOT an error gap →
  nothing APPROVED awaiting execution; no mechanical executions ran, nothing
  re-proposed.
- precheck-approvals.json: `{"approvals":[],"count":0}` readable → nothing
  pending, no stale rejections to respect. (Main brief's debate-retry
  proposal lives in the dashboard-ingested brief JSON, not this queue —
  no duplication.)
- `fm.resync-positions` (safe): dry-run 01:21Z clean (ownership match,
  `missing/broker_only/closed` all empty) → `--apply` skipped per allowlist
  (nothing to write; EOD already refreshed the 3 stale marks at 21:36Z).
  Verified Mongo == Alpaca.
- `fm.order-lifecycle-watch` (safe): 0 broker-only open in 19:00 ET RECON,
  no `held_for_orders` skip, 0 pending → skipped, nothing to propose.
- `fm.idempotency-cleanup` (safe): 0 orders placed today, 0 dupes → skipped.
- `fm.router-failover` (safe): 0 LLM-router failures, cost $0.00 → skipped
  (deepseek outage is the agent-runner model, not the debate router).
- `fm.cb-reset` / `fm.atr-nudge` (risky): CB clear, no backtest evidence →
  skipped.
- `fm.position-close` / `fm.weights-change` (manual_only): no thesis ≤4, no
  overlay signal → no proposal.
- Risky fixes used: 0/3. Pending approvals filed: 0.

## Decisions

- behavior_status=degraded / status=warning per aggregate rule (carried
  warns: main debate outage day 2, news whole-class outage, black-swan
  unknown) — the evening settlement itself is fully clean with no new
  engine faults; no downgrade laundering, no upgrade either.
- No autonomous config/threshold/strategy/order changes; live verification only.
- No re-proposal of anything already applied/failed or pending elsewhere
  (debate-rerun already executor-reported + main-proposed; script-noise
  already proposed 10-28/10-29; news-outage proposal already open).
