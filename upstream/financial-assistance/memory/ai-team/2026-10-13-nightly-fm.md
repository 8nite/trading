---
date_modified: 2026-10-14T00:30:00Z
tags: [ai-team, fund-manager, nightly, 2026-10-13]
status: final
related: ["[[2026-10-13-eod]]", "[[2026-10-13-main]]", "[[2026-10-13-morning]]", "[[2026-10-12-nightly-fm]]", "[[fundmanager-calibration-policy]]"]
---

# Fund Manager Nightly Heal — 2026-10-13 (detail record)

Trading date Tue 2026-10-13 (ET). Run ~20:25–20:35 EDT (00:25–00:35Z 10-14),
after all late pipelines settled (EOD 16:30 EDT, regulatory-shadow 17:35,
fm-mirofish shadow 16:45 + resolver 18:00, fm-research 18:05, push-stocks 19:00
EDT, social-signals 00:15Z).
Binding: `scripts/ai-team/registry.md` (§fund-manager, §global). Phase
`nightly`: verify the full trading day settled cleanly, scan logs for new
failures, fix ONLY via the allowlist.
NOTE on filename: the task text named `2026-10-13-nightly.md`, but that path
already holds tonight's MT4 nightly record (written ~00:05Z). Overwriting it
would destroy another system's durable record, so this FM record follows the
established per-system convention (`2026-10-12-nightly-fm.md` precedent) and
the brief's `memory_path` points here instead. Deviation is filename-only.

Precheck inputs (all readable, no `{"error":...}` gaps): quality `trusted` on
all 6 sources (FM age 1.33h, equity $96,459.25, 4 positions, 57 orders),
health `ok` (cached, `stale:true`), actions 8 items (1 FM-scoped:
`fm-mirofish-heartbeat` warn; 5 MT4, 1 HSI concentration, 1 info),
approvals count=0, executions count=0 → nothing APPROVED-but-unexecuted to run.
Daytime state carried by today's FM morning/main/eod briefs, re-verified live
tonight where possible (resync dry-run, log tails, cron log greps). Direct
Mongo reads from this shell failed with `Unauthorized` (no auth env in this
context); the engine's own `resync_positions.py` (reads creds from app `.env`)
served as the live positions source instead.

## Behavior self-audit (expected vs actual, registry §fund-manager)

| Check | Expected | Actual (with source) | Verdict |
|---|---|---|---|
| EOD snapshot flushed | risk_snapshots row today | EOD brief verified 20:34:16 UTC row: equity $96,457.58, daily_pnl +$149.28, positions_value $21,313.03, cash $75,144.55, buying_power $360,254.69. Evening intraday snaps confirm continuity: 18:00 $96,481.55 (+$173.25), 19:00 $96,458.40 (+$150.10) | pass |
| regulatory-shadow 17:35 | ran + dashboard push ok | Ran 17:35:01 (COT ok 2/2; 13D partial 2 filings; SMLR-not-found benign). Dashboard push FAILED again (HTTP 400 `schedule13d.first_seen_at must not precede acceptance_at`), collector exit 1. **6th consecutive day** (10-08→10-13; EOD brief counted 5th). Local audit intact (`runs.jsonl`) | FAIL (known, warn severity — shadow-only, no trading impact) |
| fm-research 18:05 | ran, pipeline done | `fm-research-cron.log`: 18:05:02 collect → 18:12:14 evaluate → 18:12:32 refresh/promotion gates → "pipeline done". All 3 steps completed | pass |
| push-stocks 19:00 | landed, marketQuotes fresh | `{"ok":true,"asOf":"2026-10-13","topStocks":200,"marketQuotes":3}` ✓. `marketQuotes` 3 vs usual 4 — `$SPY: possibly delisted` warning, data-shape minor, 2nd day | pass (minor noted) |
| Positions sync (Mongo==Alpaca) | in sync or resync via engine | Fresh dry-run tonight 00:21:12Z: `missing_at_broker=[]`, `broker_only=[]`, 4 OPEN (INGR/NFG/NVDA/UTHR). All evening `[TRAIL]` scans `broker_matches=4`; all `[SYNC]` 0s; `[IMPORT]` 0/1-tracked | pass |
| Order lifecycle | clean sync, 0 broker-only | 18:00 + 19:00 snaps: 0 reconciled/filled/rejected/cancelled/repriced, 0 broker-only open, no stop-loss violations, no `held_for_orders`, no `[RECON]` warnings. 0 orders created all day | pass |
| Circuit breaker | checked, not tripped | EOD: `ok — all checks passed`, drawdown 4.04% (warn@5%), VIX 15.3, manual_kill=no. No evening halt evidence | pass |
| Sleeve attribution | sane (sum ≈ portfolio P&L) | EOD-verified: Momentum +$585.74 / Untagged +$322.27 / Value −$535.15, sum $372.86 ≈ snapshot unrealized (1¢ rounding) ✓ | pass |
| Sleeve engine refresh (evening) | clean or self-heals | EOD 16:34:12 **exit 124 (timeout), non-fatal** — first seen today. Attribution read earlier unaffected; no retagging happened. Evening intraday runs don't invoke sleeve engine; next morning run re-covers | warn |
| Debate / signals | 5/5 votes; signal or explicit none | Carried from main: run1 rule-based fallback (2 BUY, blocked_data) → run2 real LLM (2 SELL-vetoed STRONG_DISAGREEMENT, blocked_debate) → run3 0 (duplicates). 0 fills — correct, vetoes held | pass |
| LLM router | within cap, no sustained failure | No NEW failures after the 13:00–13:04 UTC `empty_response` burst (10 fails, recovered 13:15 UTC via structured ladder after out-of-band env fix). Evening logs: zero `llm_router` ERROR lines. Cost $0.00 | pass (recovered transient) |
| EDGAR fetcher | working | Still broken 2nd day (`NoneType has no attribute download`, CRS+TILE). Guards behaved correctly (blocked_data → debate veto). No allowlisted fix — code ticket needed | warn (carried) |
| Mirofish heartbeat | fresh (<24h) | Dashboard `fm-mirofish-heartbeat` warn: no heartbeat for **4h** (improved from 21h at main — a heartbeat emitted late afternoon, then stopped). NEW evidence tonight: `fm-mirofish-heartbeat.log` shows stack-watch.sh alive every 5 min but `watch held — skipping` continuously 19:45→20:20. The guard is held, so no heartbeat emits. FM shadow 16:45 + resolver 18:00 crons still armed; `fm-mirofish.log` shows healthy resolver run (25/25 outcomes reconciled, 2 newly resolved) | warn |
| run_logs freshness | today's runs logged | Carried from EOD: latest row 20260917; today's 3 main runs absent. Read-only gap, no allowlist fix | warn (info) |
| Approval executor | alive today | Alive: ran 04:45, 10:15, 14:00, 14:15, 16:45 (all needs-agent no-ops reported ok; one 14:00 report SSL-timeout then success 14:15). Single 08:30 "dashboard unreachable — skip", not a streak | pass |
| ai-team cron scripts | briefs emit cleanly | All today's FM briefs emitted (morning/main/eod). `ai-team-cron.log` cosmetic quoting errors persist (mt4-daily.sh:55/64, mt4-decision.sh:60, ai-team-common.sh:204). FM-nightly log itself captured this run's resync output. No allowlist entry → anomaly only | warn (info, MT4-script scope) |
| Adjacent pipelines | pushes/social land | push-hsi continuous ✓; social-signals thru 00:15Z ✓ (0 open, ECON BLACKOUT ±24h CPI — no entries by design); pull-social 403-retry storms benign, 96 tickers pushed ✓ | pass |

## What went wrong / anomalies vs baseline

1. **Regulatory-shadow dashboard push failed 6th day (exit 1, HTTP 400).**
   Same payload-shape bug (`first_seen_at` precedes `acceptance_at`).
   Yesterday's approval `fm.appr-regshadow-payload-20261009n` EXPIRED
   unacted at 2026-10-14T00:24:20Z (queue now empty). Re-filed below with a
   fresh id — not a duplicate proposal, the prior one lapsed.
2. **Sleeve engine exit 124 (timeout) at EOD refresh — new today.**
   Non-fatal; attribution unaffected. Watch tomorrow morning's run for
   self-heal; if it repeats 2+ days it needs a code ticket (no allowlist fix).
3. **Mirofish heartbeat stale again (4h) with new root-cause evidence.**
   EOD's `fm.mirofish-heartbeat-2026-10-13` approval was picked up and
   reported ok at 16:45 (needs-agent no-op — executor has no mechanical
   mapping for cron inspection). Tonight: stack-watch.sh is alive but
   `watch held — skipping` every 5 min, so the held guard suppresses the
   heartbeat. Filed below as a fresh manual_only approval citing this cause.
4. **EDGAR fetcher broken 2nd day.** No order risk (guards vetoed). Needs a
   code fix outside the allowlist — carried as anomaly, no approval spammed
   (same condition as main brief; owner awareness assumed).
5. **`run_logs` writer stale since 2026-09-17.** Read-only gap, carried.
6. **Benign knowns (no action):** Alpaca SIP 403 → yfinance fallback held all
   evening (all bars resolved 45/53); yfinance `.news` empty → search-API
   fallback held; push-stocks marketQuotes 3 vs 4 ($SPY delisted warning);
   TSFA "excluded 4" lists 5 (cosmetic, 3rd sighting); ai-team-cron quoting
   errors cosmetic (briefs emit); ECON BLACKOUT suppressing social entries by
   design.
7. **Out-of-band engine env fix (from main brief) still uncommitted.**
   EOD's `fm.engine-env-override-review-2026-10-13` approval was picked up +
   reported ok (needs-agent). Worktree state unverified tonight (no git probe
   from this run) — carried as context, not re-proposed (queue empty, human
   review pending, no new evidence either way).

## Fix attempts (allowlist only — 1 applied, rest skipped with cause)

| id | risk | status | before → after / reason |
|---|---|---|---|
| fm.executions-check | safe | skipped (no-op) | approvals count=0, executions count=0, both readable → nothing APPROVED-but-unexecuted to run |
| fm.resync-positions | safe | **applied** 2026-10-14T00:21:12Z | dry-run only, no `--apply`, no collection mutation. Before: 4 OPEN rows (last_resync 10-12). After/verification: `missing_at_broker=[]`, `broker_only=[]`, `dry_run=true`; UTHR requoted 545.1/MV 4905.9. Rollback: n/a (read-only) |
| fm.idempotency-cleanup | safe | skipped | 0 orders created today, no duplicate idempotency keys |
| fm.order-lifecycle-watch | safe | skipped | no `[RECON]` broker-only-open warning, no `held_for_orders` skip all day |
| fm.router-failover | safe | skipped | no sustained provider failure (burst recovered 13:15 UTC; evening zero ERROR) |
| fm.cb-reset / fm.atr-nudge | risky | skipped | CB not tripped; no backtest-validated ATR change |
| fm.position-close / fm.weights-change | manual_only | skipped | no thesis-health ≤4 evidence; concentration (INGR 47%/NFG 38%) is report-only per policy |

Risky-fix count: 0/3. No rollback needed (only read-only fix applied).

## Pending approvals (2 — 1 re-filed after expiry, 1 fresh with new evidence)

1. `fm.appr-regshadow-payload-20261013n` (manual_only) — fix
   `schedule13d.first_seen_at` preceding `schedule13d.acceptance_at` in the
   regulatory-shadow collector payload (clamp/order the dates or skip the
   offending filing), re-run the 17:35 collector, verify dashboard push ok.
   Impact: restores dashboard observations (local audit intact 6 days
   running); no trading behavior change. Prior id
   `fm.appr-regshadow-payload-20261009n` expired 2026-10-14T00:24:20Z unacted.
   Expires 2026-10-15T00:30:00Z.
2. `fm.mirofish-heartbeat-20261013n` (manual_only) — inspect why
   `stack-watch.sh` reports `watch held — skipping` every 5 min
   (19:45→20:20 observed) and whether the hold is intended; un-hold or repair
   the 5-min heartbeat so the dashboard guard clears. Impact: clears stale
   dashboard warning; no trading behavior change (shadow-only sidecar).
   Supersedes EOD's `fm.mirofish-heartbeat-2026-10-13` (executor no-op'd)
   with new root-cause evidence. Expires 2026-10-15T00:30:00Z.

## Decisions

- Day settled clean mechanically: EOD snapshot $96,457.58 / +$149.28;
  evening intraday runs green (18:00 +$173.25, 19:00 +$150.10); positions
  match broker (fresh dry-run 00:21Z); SYNC 0 broker-only clean; CB clear;
  0 fills (CRS/TILE correctly vetoed — gate did its job).
- behavior_status `degraded` (regulatory-shadow push fail 6th day + sleeve
  exit-124 new + heartbeat stale; no critical FM check fails, no trading
  impact — not `broken` per registry aggregate rule).
- Cash-heavy posture continues (~$75.1k cash, ~$21.3k deployed) into CPI
  Wed 10-14 / PPI Thu / FOMC Oct 28–29.
- Tomorrow's watch (Wednesday): sleeve-engine morning run (does exit-124
  repeat?), regshadow approval response, heartbeat un-hold, EDGAR code fix,
  CPI-day aftermath.

## Quotes (evidence)

- `resync 00:21:12Z: missing_at_broker=[] broker_only=[] dry_run=true (4 OPEN)`
- `EOD 16:34:19: equity=$96,457.58 daily_pnl=$+149.28; sleeve engine exited 124 (non-fatal)`
- `intraday 18:00 $96,481.55/+$173.25, 19:00 $96,458.40/+$150.10; SYNC all-0s; TRAIL broker_matches=4`
- `regulatory-shadow 17:35:19: collector exited 1 (HTTP 400 first_seen_at, 6th day)`
- `fm-research 18:05:02→18:12:32: collect/evaluate/refresh all completed, pipeline done`
- `push-stocks: asOf 2026-10-13 topStocks 200 marketQuotes 3 ($SPY delisted note)`
- `heartbeat log 19:45→20:20: 'watch held — skipping' every 5 min`
- `executor: alive thru 16:45; single 08:30 unreachable skip; 14:00 report SSL-timeout→14:15 ok`
- `algo-trading.log 10-13 post-13:05Z: zero non-SIP ERROR/FAIL/Traceback`
- `prechecks 00:20Z: quality trusted, health ok, actions 8 (1 FM warn), approvals 0, executions 0`
