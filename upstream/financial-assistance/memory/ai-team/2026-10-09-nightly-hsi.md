---
date_modified: 2026-10-10T00:55:00Z
tags: [ai-team, daily-brief, hsi, nightly, 2026-10-09, settlement, gateway]
status: completed
related: [brief-hsi-nightly, hsi-decision-cadence, no-trade-band, fired-unfilled, push-hsi, stale-order-review, hsi-gateway-autorestart]
---

# HSI Nightly Heal Brief — 2026-10-09 (Friday live session)

Phase: nightly · System: hsi · Run ~20:50–21:00 EDT (2026-10-10T00:50–01:00Z).
Prechecks read: quality / actions / health / approvals / executions (all generated
2026-10-10T00:40Z). Daytime baseline: `brief-hsi.json` 04:37 EDT
(`status=warning`, `behavior_status=degraded`: 27/28 HOLD runs with 04:15 UTC
feed-timeout slot skip, explore PUT stop + forced CALL giveback-close, stale CALL
into expiry day, pnl undercount closed 1/-79 vs journal 2/-90) + `decision-hsi.json`
05:06 EDT. This note verifies the evening settlement against that baseline.
Brief JSON: `/home/herbert/financial-assistance/.ai-team/brief-hsi-nightly.json`

**Path note:** the task template names `memory/ai-team/2026-10-09-nightly.md`, but that
path holds the MT4 nightly record by repo convention (cf. 10-01/02/05/06/07/08,
where plain `-nightly.md` is MT4, HSI uses the `-hsi` suffix, FM uses `-nightly-fm.md`).
Per that precedent this HSI record lives at `2026-10-09-nightly-hsi.md` and
`memory_path` in the brief JSON points here — nothing was overwritten.

**Verdict: status=warning · behavior_status=degraded** — the full HKT session settled
cleanly on mechanics (27 decision rows 01:00–07:45 UTC, last journal row 07:45:32 UTC,
0 rows after, 27/27 full 11-key-signal + 10-key-weight rows, 0 band violations,
0 s1 fires, explore both legs broker-confirmed closed, book flat on journal AND
dashboard, push-hsi 03:35 landed, both daytime briefs emitted). `degraded` is carried
for three live warnings, one of them NEW: (1) Futu OpenD gateway DOWN Friday evening
(connection refused at ~20:50 EDT check; 20:30 EDT futures poll failed the whole
window, 1822 ECONNREFUSED lines; last success 08:45 UTC) — no auto-restart attempted
because `hsi-futures-cron.sh` does not source `ensure_gateway`; (2) pnl daily report
still shows closed 1 / -79 (code fix committed, live re-run blocked by the same
gateway outage); (3) the known 04:15 UTC missed slot. Resolved tonight without action:
the stale SUBMITTED CALL 8407749 (series 261009 expired today) dropped off —
dashboard open_positions 0, journal 0 open. No fix applied (nothing in the HSI
allowlist triggered); one manual_only approval proposed (gateway recovery).

## Behavior self-audit (expected vs actual, registry §hsi + nightly heal)

| Check (registry expectation) | Expected | Actual (nightly verify) | Verdict |
|---|---|---|---|
| Decision cadence (~28 runs, no missing hour) | ~28 runs 09:30–16:00 HKT | 27 decision rows 01:00–07:45 UTC; 04:15 UTC slot skipped on Futu history-kline Network interruption (exit=124), recovered 04:30. Journal 65 rows (27 decision + 26 skip + 11 monitor + 1 trade) | warn (known, daytime-owned) |
| Signal completeness (full 9-signal probs + weights) | every decision row full | 27/27 carry 11-key signals + 10-key weights (stable superset) | pass |
| No-trade band [0.47, 0.53] | every HOLD in-band | 27/27 HOLD range 0.4887–0.5170, avg 0.5058; 0 out-of-band (verified in python) | pass |
| Fired→filled | fired (unblocked) signals produce fills | 0 s1_control fires; explore forced CALL 8449322 (06:00 UTC @150) filled → monitored → giveback-close order 8449837 → broker-confirmed CLOSED 07:15 UTC (-11 HKD) | pass |
| Explore session | — | PUT 261016P23750000 stop-loss broker-confirmed 02:15 UTC (-79 HKD, -42.7%, order 8447282); CALL 261016C24300000 opened 06:00 UTC, giveback-closed 07:00/broker-confirmed 07:15 UTC (-11 HKD, -7.3%, order 8449837). Journal realized -90 (2 closes). Book flat after | pass (as designed) |
| EOD settlement (no rows after close) | session ends 07:45 UTC, weekend idle | Last journal row 07:45:32 UTC (skip/HOLD); 0 rows after; 15:45 HKT closing-auction hard block normal, next window Mon 09:35 HKT | pass |
| Stale fired-but-unfilled CALL | — | Order 8407749 (HK.HSI261009C24600000, SUBMITTED since 10-01): 0 journal mentions 10-09 (6th session); series 261009 EXPIRED today; dashboard hsi open_positions now 0 (was 1 at daytime) → expired away unfilled. Journal open 0. Flat on 2 sources | pass (resolved, no action) |
| Pnl completeness | report matches journal | Report (03:30 EDT run) still closed 1 / -79; journal has 2 broker-confirmed CLOSED rows (true -90). Code fix COMMITTED (85f62e4, CLOSE_GIVEBACK in _CLOSE_ACTIONS). Live `daily_pnl --date` re-run BLOCKED: needs FutuClient ping, opend down | warn (fix verified at logic level, live re-run carried) |
| Gateway evening health | up for weekend polls | **NEW: OpenD DOWN** — `/dev/tcp/127.0.0.1/11111` refused ~20:50 EDT; futures-poll 20:30 EDT window 100% ECONNREFUSED (1822 lines); last success 08:45 UTC. `hsi-futures-cron.sh` does NOT source `ensure_gateway` (only signal/monitor/pnl crons do) → no auto-restart attempted | fail (warning severity — no market till Monday) |
| State sidecars match journal | positions match journal | orphans `{}`; intermarket_cache fresh 03:45 UTC; explore_budget updated 13:48 UTC (max 3/day, s5_net -17/5d); only grandfathered sidecars (260629, 260821); no live-contract sidecars expected (both 261016 legs closed) | pass |
| push-hsi 03:35 landed | landed | file mtime 03:35 EDT; tail `✓ HSI pushed` runs through 3570-trade checkpoint ✓ | pass |
| Daytime briefs emitted | hsi-daily + hsi-decision | `brief-hsi.json` 04:37 EDT (warning/degraded, 10 checks) + `decision-hsi.json` 05:06 EDT present | pass |
| Log health | no new ERROR/FAIL/Traceback | Only 10-09 error line in hsi-cron.log is the known 00:20 EDT fetch FAILED (exit=124, the 04:15 UTC slot gap). No error lines post-session; monitor/pnl/signal crons all exit 0 | pass |
| Approval-executor alive today | alive, no all-day death | 04:45 EDT picked up both HSI items (`hsi.stale-call-cancel-2026-10-09`, `hsi.pnl-giveback-action-2026-10-09`) + reported ok (needs-agent no-ops); 10:15 MT4 item likewise. No `dashboard unreachable` streak (single 00:16 skip last night) | pass |
| Precheck queues | readable, nothing smuggled | quality `trusted` (all 6 incl. hsi 4/4); health `ok` (hsi 18 trades/30d, 0 open); actions 10 items (6 MT4-scope + fm-mirofish ×2 + exposure-concentration + open-price info); approvals 0; executions 0, all readable (no `error` gap) | pass |
| ai-team cron scripts | briefs emit cleanly | Same cosmetic errors as prior notes (`mt4-daily.sh:55`, `mt4-decision.sh:60`, `ai-team-common.sh:204`); all of today's briefs still emitted | warn (info severity) |

## What went wrong / anomalies vs baseline

1. **Futu OpenD gateway down Friday evening (NEW).** Up through the close
   (futures_signal 07:45 UTC, futures_polled 08:45 UTC) and the 03:45 EDT monitor
   run, dead by the 20:30 EDT futures poll (whole window ECONNREFUSED, 1822 lines)
   and still refused at the ~20:50 EDT socket check. No opend process found.
   Impact tonight is nil (no HKT sessions until Monday 09:35 HKT), but Sunday
   17–23 EDT futures polls and Monday pre-open runs will fail the same way.
   Root-cause contributor: `hsi-futures-cron.sh` never sources `hsi-gateway.sh`
   (`ensure_gateway` wired only into signal/monitor/pnl crons), so the outage
   got zero auto-restart attempts plus whatever alert cooldown state applies.
   Gateway restart is outside the HSI fix allowlist → proposed as manual_only
   (pending_approvals #1), not applied. Reference: `memory/hsi-gateway-autorestart-2026-06-17.md`
   (the 49h silent outage that motivated `ensure_gateway`).
2. **Pnl report still undercounts (fix committed, live re-run blocked).**
   The 03:30 EDT report (closed 1 / -79) predates or missed the fix commit
   85f62e4 (`CLOSE_GIVEBACK` restored to `_CLOSE_ACTIONS`). Logic-level
   verification tonight via re-implemented filter (futu module absent from
   system python, so `hsi.pnl` import not possible — pure-python replica of
   `_is_confirmed_close` + UTC-date rule): pre-fix tuple → 1 close / -79.0
   (exactly reproduces the report), post-fix tuple → 2 closes / -90.0
   (8447282 STOP + 8449837 GIVEBACK). The remaining step — live
   `daily_pnl.py --date 2026-10-09` (has `--no-telegram` safe mode) — needs
   `FutuClient.ping`, i.e. the gateway from anomaly 1. Carried, not re-proposed
   (daytime `hsi.pnl-giveback-action-2026-10-09` already approved-consumed;
   queue now empty).
3. **Stale CALL resolved by expiry (no action).** 8407749 never filled through
   6 sessions and series 261009 expired today; dashboard open_positions 0 +
   journal 0 open = flat book on two sources. The daytime manual_only approval
   (`hsi.stale-call-cancel-2026-10-09`) is therefore MOOT — not re-proposed, and
   its expiry no longer matters. Lineage closed: 10-02 → expired → 10-05 →
   expired → 10-06/07/08 needs-agent no-ops → expired unfilled 10-09.
4. **27/27 HOLD, 5th straight all-HOLD day (not degenerate).** Range
   0.4887–0.5170 (width 0.0283), avg 0.5058 — no-trade policy working on a
   no-edge day (26 NO_EDGE skips + 1 explore-trade slot). No band-nudge trigger
   (needs ≥5 degenerate sessions + backtest support; neither met).
5. **Benign knowns (no action):** Alpaca SIP denial → yfinance fallback (FM scope);
   pull-social 403 storms with all pushes succeeding; fm-mirofish forecast 502s
   (sidecar-only, out of HSI scope); ai-team cron cosmetic quoting errors.
6. **MT4/FM cross-scope (no HSI action):** MT4 SPX gate CRITICAL + WTI bleed
   (MT4 nightly owns); FM snapshot-builder scope failure 6th session (FM scope).

## Fix attempts (allowlist only — all skipped, 0 applied)

| id | risk | status | before → after / reason |
|---|---|---|---|
| hsi.executions-check | safe | skipped (verified, no-op) | approvals count=0, executions count=0, both readable (no `error` gap) → nothing APPROVED-but-unexecuted in queue; both of today's approved HSI items were executor-consumed 04:45 EDT (needs-agent), one since committed to git (pnl fix), one mooted by expiry (stale CALL) |
| hsi.rebuild-state | safe | skipped (verified, no-op) | orphans {} empty; intermarket_cache fresh; no live-contract sidecars expected (both 261016 legs closed); daytime brief already skipped on same grounds |
| hsi.repush | safe | skipped (verified, no-op) | dashboard hsi fresh (health ok, quality trusted 4/4, push-hsi 03:35 landed); daytime brief already skipped on same grounds |
| hsi.pnl-live-rerun | safe | skipped (blocked) | `daily_pnl.py --date 2026-10-09` needs FutuClient ping → opend down (see anomaly 1). Substituted logic-level verification: pre-fix filter reproduces reported 1/-79 exactly; post-fix filter yields 2/-90. No journal/config/order touched |
| hsi.band-nudge | risky | not applicable | distribution not degenerate (see anomaly 4); no backtest evidence cited |
| hsi.threshold-change | manual_only | not proposed | no change >0.02 warranted; band intact (0 violations) |

Risky-fix count this run: 0/3 (untouched). No rollback needed (nothing applied).

## Pending approvals (1 new tonight)

1. `hsi.gateway-restart-2026-10-09` (manual_only) — Futu OpenD down since
   ≤20:30 EDT Fri (socket refused, 1822-refusal poll window, no opend process);
   Sunday 17–23 EDT polls + Monday 09:35 HKT pre-open at risk. Proposed action:
   start OpenD via the documented `hsi-gateway.sh` path (same `ensure_gateway`
   routine the signal/monitor/pnl crons use), verify `:11111` bind, and consider
   wiring `ensure_gateway` into `hsi-futures-cron.sh` so the poller self-heals
   like the other crons. Impact: restores weekend polls + Monday session.
   Expires 2026-10-11T00:55Z.

## Decisions

- No autonomous order action tonight (outside allowlist; SIMULATE venue anyway).
- No gateway restart attempted (outside allowlist — proposed, not applied).
- Day settled clean mechanically: 27 HOLD in-band, explore both legs
  broker-confirmed closed (realized -90), 0 s1 fires, 0 post-session rows,
  flat book on 2 sources, pushes + briefs landed, pnl net -90 (report refresh
  pending gateway recovery).
- `behavior_status=degraded` on the gateway-down fail (warning severity) +
  pnl-report-stale + known slot-gap warns; no critical check failed.
- Weekend watch: gateway recovery (approval above); Monday pre-open confirms
  opend up; WTI/SPX items stay MT4-owned.

## Quotes (evidence)

- `journal 10-09: 65 rows (27 decision + 26 skip + 11 monitor + 1 trade); last row 07:45:32 UTC; 0 rows after`
- `decisions 27/27 HOLD range 0.4887-0.5170 avg 0.5058; 0 out-of-band; 27/27 full 11-signal + 10-weight rows`
- `CLOSED 02:15 UTC CLOSE_STOP 8447282 -79.0; CLOSED 07:15 UTC CLOSE_GIVEBACK 8449837 -11.0 (broker-confirmed, position gone)`
- `pnl filter check: pre-fix tuple → 1/-79.0 (reproduces report); post-fix tuple → 2/-90.0`
- `8407749: grep -c = 0 (6th session); series 261009 expired 10-09; dashboard hsi open_positions 0`
- `opend: /dev/tcp/127.0.0.1/11111 refused ~20:50 EDT; futures-poll 20:30 window 1822 ECONNREFUSED; last futures_polled 08:45 UTC`
- `hsi-futures-cron.sh: no ensure_gateway reference (signal/monitor/pnl crons have it)`
- `push-hsi.log mtime 03:35 EDT ✓; brief-hsi.json 04:37 + decision-hsi.json 05:06 EDT ✓`
- `prechecks 00:40Z: quality trusted, health ok (hsi 18 trades/30d, 0 open), actions 10 items, approvals 0, executions 0`
