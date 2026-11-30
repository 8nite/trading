---
date_modified: 2026-11-03
tags: [fund-manager, nightly-brief, behavior-audit, 2026-11-03]
status: durable
related: [2026-11-03-morning, 2026-11-03-main, 2026-11-03-eod, fundmanager-calibration-policy]
---

# Fund Manager nightly heal — 2026-11-03 (detail)

Tuesday full-day settlement verification. Morning (exit 0), main (exit 1,
debate model outage), and EOD (exit 0, snapshot flushed) briefs filed today
(`2026-11-03-morning.md`, `2026-11-03-main.md`, `2026-11-03-eod.md`);
decisions adjudicated in `decisions/2026-11-03.md` (Overall: HOLD, 0 signals,
no SELLs). This heal verifies the evening session (post-EOD 16:33 EST →
20:22 EST run) settled cleanly and scans for NEW failures. One NEW finding:
regulatory-shadow dashboard push 502 (scan itself completed locally).

File-note: the orchestrator-requested path `2026-11-03-nightly.md` is already
owned by tonight's MT4 heal (written 20:02, MT4 + HSI appendix). Per
no-data-loss precedence this FM heal lives at `2026-11-03-nightly-fm.md`
(the 10-28/10-29/11-02 convention) and the brief JSON `memory_path` points
here.

## Behavior self-audit (expected vs actual, registry §fund-manager nightly)

| Check | Expected | Actual | Verdict |
|---|---|---|---|
| EOD snapshot flushed | flushed | `[eod] Writing equity snapshot... Snapshot: equity=$96,734.09 daily_pnl=$-195.39`, `FUNDMANAGER EOD CRON END: 2026-11-03 16:32:59 EST` (EOD-verified) | PASS |
| regulatory-shadow 17:35 ran | ran | start 17:35:01 EST; scan completed locally (COT ok 2/2, 13D 0 filings/50 tickers, SMLR not in SEC directory); dashboard push failed HTTP 502 → `collector exited 1` 17:35:17 | WARN (push failed, local audit intact) |
| fm-research 18:05 ran | ran | evaluate + promotion-gate refresh completed 18:11:05–11 EST, `pipeline done`; gates closed (evidence-brief-v1 short: n=16<60, brier 0.2333) | PASS |
| push-stocks 19:00 landed (marketQuotes fresh) | landed | `push-stocks.log`: `✓ Stocks pushed (2026-11-03, 200 stocks)` with `marketQuotes:4`; precheck stocks `trusted`, ageHours 0 | PASS |
| 19:00 ET intraday snapshot clean | clean | `algo-trading.log` 19:00:02–14: equity $96,745.97 / day_pnl −$183.51; AUTO-EXIT FM-tracked only (INGR/NFG/UTHR, broker_matches=3), no stop-loss violations; `[SYNC] 0 reconciled/filled/rejected/cancelled/repriced/skipped/errors, 0 broker-only open`; `[IMPORT] 0/0`; `[TRAIL] broker_matches=3` | PASS |
| No runs after 19:00 ET (evening quiet) | quiet | No fm-cron lines after 16:32:59 EST EOD; no algo-trading lines after 19:00 ET run; no trading-cron runs after 13:06 EST main — expected (no evening US-session work) | PASS |
| Mongo positions == Alpaca (no drift overnight) | synced | 19:00 ET SYNC 0/0 + TRAIL broker_matches=3; precheck FM `ok` (equity 96745.97, positions 3, orders 58 — matches Mongo OPEN=3) | PASS |
| Order lifecycle (0 pending, no stuck rows) | clean | 58 orders (per morning: 48 filled, 9 canceled, 1 expired), 0 pending/open; 0 orders placed today; no `held_for_orders` skips | PASS |
| CB state clear | clear | last_action ok, drawdown ~2.04–2.16%, VIX ~20.8, manual_kill=no | PASS |
| LLM router within cap | ≤$10 | 3 llm_calls today, 0 failures, $0.00 (main-verified) | PASS |
| Sleeve attribution sane | sane | Value 1 pos $7,452.06 (−$572.11) + Untagged 2 pos $10,289.32 (+$678.71); buckets sum +$106.60 internally ✓; EOD sleeve engine COMPLETED (recovery vs 11-02 exit 124): 37 candidates, 5 aggregated orders, all DRY-RUN, 0 submitted, 0 errors | PASS |
| Infra §infra (0 unexpected restarts) | 0 new | algotrade signal-api 1/1 Running restarts 0; trading polymarket-d99869bf restarts 4 UNCHANGED since 11-02 baseline (10-31 exit 137/Error, stable 3d+, polymarket-owned); compactors Succeeded | PASS w/ note |
| TSFA guards intact | intact | ≤2 buys/day untouched, 30d cooldown respected, idempotency clean, 0 buys today | PASS |

## What went wrong (evening session: 1 NEW, rest carried)

1. **NEW tonight: regulatory-shadow dashboard push failed HTTP 502.**
   `regulatory-shadow.log` 17:35:01 start → scan OK (`COT ok 2/2; 13D error
   0 filings across 50 tickers`; `SMLR: not found in SEC ticker directory`)
   → `local audit inserted` → `dashboard push failed; local audit remains
   available: dashboard HTTP 502` (nginx Bad Gateway) → `collector exited 1`
   17:35:17. The scan result is preserved locally; only the dashboard mirror
   failed on a transient 502. No allowlist fix exists (external dashboard
   outage, not FM engine fault). Retry is the next scheduled 17:35 run.
   Severity: warning, not critical — no compliance data lost.
2. **Carried, main-phase-owned: debate chain exit=1 twice** (`Model
   unavailable: chassis-model/deepseek-v4-flash`, no persona votes today;
   signal pass `partial`, funnel data_unavailable=24/32 on news outage).
   Executor-tracked as `fm.debate-retry-2026-11-03` → needs-agent, reported
   ok 13:15 EST. NOT re-proposed (idempotency — approvals queue `[]`).
3. **Carried, EOD-owned: black-swan scan data source down** (Yahoo Finance
   outage, `black_swan_scan failed`, clean claimed on failed/partial data).
4. **Carried: news-provider outage all day** (`get_news_score failed ...
   news_provider_unavailable` on every sleeve candidate 16:30–16:32 EST;
   50 occurrences in fundmanager-cron.log). No allowlist fix.
5. **Carried: concentration INGR 52% + NFG 42%** (precheck
   `exposure-concentration` warning, 1 item tonight). No thesis-health ≤4
   trigger → report-only, no `fm.position-close` proposal.
6. **SMLR delisted theme (info):** yfinance `$SMLR: possibly delisted; no
   price data` (16:32:34) + SEC ticker directory miss in regulatory-shadow.
   Consistent across two independent sources; watchlist data-quality note
   only, no FM position involved.

## Anomalies vs baseline

- Evening session fully quiet: zero log lines after the 19:00 ET run —
  matches the Mon–Fri baseline.
- Equity $96,734.09 EOD (−$195.39) vs $96,745.97 19:00 intraday (−$183.51):
  −$11.88 post-close mark drift, noise on a 3-position book.
- Precheck health `overall:down` SOLELY on mt4 `/healthz` 8s timeout, while
  quality marks mt4 `trusted`/reachable-pass and a direct host curl to
  `/healthz` at 20:21 ET returned live JSON (risk_gate ACTIVE, trader
  healthy) — recurring transient contradiction, cross-system, MT4-owned.
  FM source itself `ok`.
- pull-social HTTP 403 retry bursts ~01:00Z (vendor rate-limit); social
  precheck still `ok` age 0.08h — cross-system info, no FM action.
- social-signals healthy (01:15 run: 16 trades, BTCUSD guard, dashboard
  state pushed ok); fm-mirofish sim ok (42/42 reconciled) — subsystem-owned,
  noted only.
- ai-team-cron.log tail is only the known script noise (`command not
  found`: mt4-decision.sh:60, mt4-daily.sh:55/64, ai-team-common.sh:204 —
  `mt4.ai-team-script-noise`, proposed 10-28/10-29, executor needs-agent).
  Today's briefs/decisions DID emit → cosmetic, carried, no re-proposal.
- approval-executor.log: alive; last run 13:15 EST executed
  `fm.debate-retry-2026-11-03` → needs-agent, reported ok. No `dashboard
  unreachable` skip streak today.

## Fix attempts (allowlist-only)

- precheck-executions.json: `{"approvals":[],"count":0,
  "generatedAt":"2026-11-04T01:20:44Z"}` readable, NOT an error gap →
  nothing APPROVED awaiting execution; no mechanical executions ran, nothing
  re-proposed.
- precheck-approvals.json: `{"approvals":[],"count":0}` readable → nothing
  pending, no stale rejections to respect.
- `fm.resync-positions` (safe): trigger not met in evening window (19:00 ET
  SYNC 0/0, precheck FM ok, no drift evidence) → skipped (EOD already ran
  dry-run verify, clean, `--apply` NOT run).
- `fm.order-lifecycle-watch` (safe): 0 broker-only open in 19:00 ET RECON,
  no `held_for_orders` skip, 0 pending → skipped, nothing to propose.
- `fm.idempotency-cleanup` (safe): 0 orders placed today, 0 dupes → skipped.
- `fm.router-failover` (safe): 0 llm_calls failures, cost $0.00 → skipped
  (deepseek outage is analytics-chain, not debate router — out of scope).
- `fm.cb-reset` / `fm.atr-nudge` (risky): CB clear, no trigger → skipped.
- `fm.position-close` / `fm.weights-change` (manual_only): no thesis ≤4, no
  overlay signal → no proposal.
- Regulatory push 502: no allowlist fix (external dashboard 502) → recorded
  as anomaly/error, retry by next scheduled run. NOT filed as pending
  approval (transient infra, self-retries; proposing human action on a 502
  would be noise).
- Risky fixes used: 0/3. Pending approvals filed: 0.

## Decisions

- behavior_status=degraded / status=warning per aggregate rule (carried
  warns: main debate outage, news outage, black-swan data failure, plus NEW
  regulatory-push 502 warn) — the evening settlement itself is fully clean
  with no new engine faults; no downgrade laundering, no upgrade either.
- No autonomous config/threshold/strategy/order changes; live verification only.
- No re-proposal of anything already applied/failed or pending elsewhere
  (debate-retry already executor-reported; script-noise already proposed
  10-28/10-29).
