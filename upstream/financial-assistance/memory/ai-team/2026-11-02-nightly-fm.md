---
date_modified: 2026-11-02
tags: [fund-manager, nightly-brief, behavior-audit, 2026-11-02]
status: durable
related: [2026-11-02-morning, 2026-11-02-main, 2026-11-02-eod, fundmanager-calibration-policy]
---

# Fund Manager nightly heal — 2026-11-02 (detail)

Monday full-day settlement verification. Morning (exit 0), main (exit 1, 6th
consecutive partial-gate day), and EOD (exit 0, snapshot flushed 21:33:39Z)
briefs filed today (`2026-11-02-morning.md`, `2026-11-02-main.md`,
`2026-11-02-eod.md`); decisions adjudicated in `decisions/2026-11-02.md`
(Overall: HOLD, both BUY candidates debate-vetoed, no SELLs). This heal
verifies the evening session (post-EOD 16:33 EST → 20:22 EST run) settled
cleanly and scans for NEW failures. No new faults found.

File-note: the orchestrator-requested path `2026-11-02-nightly.md` is already
owned by tonight's MT4 heal (written 20:05). Per no-data-loss precedence this
FM heal lives at `2026-11-02-nightly-fm.md` (the 10-28/10-29 convention) and
the brief JSON `memory_path` points here.

## Behavior self-audit (expected vs actual, registry §fund-manager nightly)

| Check | Expected | Actual | Verdict |
|---|---|---|---|
| EOD snapshot flushed to `risk_snapshots` | flushed | Flushed 21:33:39Z (`source=eod`): equity $96,929.48, day_pnl +$135.08 (+0.139%), positions_value $17,936.77, cash $78,992.71, BP $366,193.78 (EOD-verified) | PASS |
| regulatory-shadow 17:35 ran | ran | `regulatory-shadow.log`: start 17:35:01 EST → completed 17:35:31 EST | PASS |
| fm-research 18:05 ran | ran | `fm-research-cron.log`: evaluate + promotion-gate refresh completed 18:10:42–47 EST, pipeline done | PASS |
| push-stocks 19:00 landed (marketQuotes fresh) | landed | `push-stocks.log`: 11-02 pushed ✓ (200 stocks, 4 quotes); precheck stocks `trusted`, ageHours 0 | PASS |
| 19:00 ET intraday snapshot clean | clean | `algo-trading.log` 19:00:01–13: equity $96,929.48 / +$135.08; AUTO-EXIT scan FM-tracked only (INGR/NFG/UTHR, broker_matches=3), no stop-loss violations; `[SYNC] 0 reconciled/filled/rejected/cancelled/repriced/skipped/errors, 0 broker-only open`; `[IMPORT] 0/0`; `[TRAIL] broker_matches=3` | PASS |
| No runs after 19:00 ET (evening quiet) | quiet | No trading-cron runs after 13:06 EST main; no fm-cron lines after 16:33 EST EOD; no algo-trading lines after 19:00 ET run — expected (no evening US session work) | PASS |
| Mongo positions == Alpaca (no drift overnight) | synced | 19:00 ET SYNC 0/0 + TRAIL broker_matches=3; precheck FM `ok` (equity 96929.48, positions 3, orders 58 — matches Mongo OPEN=3); dashboard snapshot positions INGR 77.0 / NFG 62.18 / UTHR 9.0 | PASS |
| Order lifecycle (0 pending, no stuck rows) | clean | 58 orders (48 filled, 9 canceled, 1 expired per EOD); 0 pending/open; 0 orders placed today; no `held_for_orders` skips | PASS |
| CB state clear | clear | last_action ok, drawdown ~2.07–2.16%, VIX 21.1, manual_kill=false | PASS |
| LLM router within cap | ≤$10 | 7 llm_calls today, 0 failures, $0.00 (EOD-verified) | PASS |
| Sleeve attribution sane | sane | $17,937 deployed ≈ snapshot $17,936.77 (diff $0.23); sum ≈ portfolio move | PASS |
| Infra §infra (0 unexpected restarts) | 0 new | algotrade signal-api Running restarts 0; trading polymarket pod restartCount=4 UNCHANGED since morning (last death 10-31 exit 137/Error, stable 60h+); all completed jobs Succeeded | PASS w/ note (stale, polymarket-owned) |
| TSFA guards intact | intact | ≤2 buys/day untouched, 30d cooldown respected (NVDA excluded), idempotency clean | PASS |

## What went wrong (evening session: nothing new)

No NEW failures since EOD. Carried knowns (all main/EOD-owned, none
nightly-actionable):

1. **Sleeve engine exited 124 — 7th consecutive session-day** (EOD-owned,
   open proposal 2026-10-15). Evening adds no new evidence; attribution,
   snapshot, and black-swan all completed before the kill. No allowlist fix.
2. **Main-phase `partial` streak — 6th consecutive exit=1 day** (main-owned,
   strict partial-gate `signals/engine.py:989`; code ticket needed, out of
   allowlist). Decisions complete, zero undispositioned candidates.
3. **Analytics-chain model outage `chassis-model/deepseek-v4-flash` — 11th
   session-day** (main-owned; debate router healthy on llm provider, so
   `fm.router-failover` does not apply). Graphify index lags (112 files).
4. **Concentration INGR 52% + NFG 42% of FM gross** — pre-existing since
   10-30, precheck `exposure-concentration` warning; no thesis-health ≤4
   trigger → report-only, no `fm.position-close` proposal.

## Anomalies vs baseline

- Evening session is fully quiet: zero log lines after the 19:00 ET run
  across fm-cron / trading-cron / algo-trading — matches the Mon–Fri baseline
  (no evening US-session work exists in this system).
- Day PnL +$135.08 (+0.139%); equity $96,929.48 (up from $96,794.40 Fri).
- Alpaca SIP 403 on 100% of tickers persists (steady-state entitlement gap);
  yfinance fallback held (45 1d intraday bars). Benign known, not an anomaly.
- Precheck health overall `down` SOLELY on mt4 `/healthz` 8s timeout while
  quality marks mt4 reachable-pass and tonight's MT4 heal verified live reads
  OK — recurring transient contradiction, cross-system, not FM-scoped.
- pull-social HTTP 403 retry bursts ~01:00Z (vendor rate-limit); social
  precheck still `ok` age 0.13h — cross-system info, no FM action.
- fm-mirofish forecast run failed (no qualifying entities) — FM-subsystem
  sidecar, out of brief-agent allowlist scope; resolver still reconciled
  42/42 outcomes. Noted, not acted on.
- ai-team-cron.log tail is only the known script noise (78 `command not
  found` lines: mt4-decision.sh:60, mt4-daily.sh:55/64, ai-team-common.sh:204
  — `mt4.ai-team-script-noise`, proposed 10-28/10-29, executor needs-agent).
  Today's briefs/decisions DID emit (prompt-*/snapshot-* 20:01/20:20, memory
  briefs, decisions/2026-11-02.md) → cosmetic, carried, no re-proposal.
- approval-executor.log: alive; last run 10:15 EST executed
  `mt4.spx-sizing-eval-2026-11-02` → needs-agent, reported ok. No `dashboard
  unreachable` skip streak today (last 10-28).

## Fix attempts (allowlist-only)

- precheck-executions.json: `{"approvals":[],"count":0,"generatedAt":"2026-11-03T01:20:42Z"}`
  readable, NOT an error gap → nothing APPROVED awaiting execution; no
  mechanical executions ran, nothing re-proposed.
- precheck-approvals.json: `{"approvals":[],"count":0}` readable → nothing
  pending, no stale rejections to respect.
- `fm.resync-positions` (safe): trigger not met in evening window (19:00 ET
  SYNC 0/0, precheck FM ok, no drift evidence) → skipped (EOD already ran
  dry-run verify 21:35 UTC, clean, `--apply` NOT run).
- `fm.order-lifecycle-watch` (safe): 0 broker-only open in 19:00 ET RECON, no
  `held_for_orders` skip, 0 pending → skipped, nothing to propose.
- `fm.idempotency-cleanup` (safe): 0 orders placed today, 0 dupes → skipped.
- `fm.router-failover` (safe): 0 llm_calls failures, cost $0.00 → skipped
  (deepseek outage is analytics-chain, not debate router — explicitly out of
  this fix's scope).
- `fm.cb-reset` / `fm.atr-nudge` (risky): CB clear, no trigger → skipped.
- `fm.position-close` / `fm.weights-change` (manual_only): no thesis ≤4, no
  overlay signal → no proposal.
- Risky fixes used: 0/3. Pending approvals filed: 0.

## Decisions

- behavior_status=degraded / status=warning per aggregate rule (carried warns:
  sleeve-timeout streak, main partial-gate streak) — the evening settlement
  itself is fully clean with zero new faults; no downgrade laundering, no
  upgrade either.
- No autonomous config/threshold/strategy/order changes; live verification only.
- No re-proposal of anything already applied/failed or pending elsewhere
  (sizing-eval is MT4-owned; script-noise already proposed 10-28/10-29).
