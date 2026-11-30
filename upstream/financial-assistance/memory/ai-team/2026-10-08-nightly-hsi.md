---
date_modified: 2026-10-09T00:45:00Z
tags: [ai-team, daily-brief, hsi, nightly, 2026-10-08, settlement, stale-order]
status: completed
related: [brief-hsi-nightly, hsi-decision-cadence, no-trade-band, fired-unfilled, push-hsi, stale-order-review]
---

# HSI Nightly Heal Brief — 2026-10-08 (Thursday live session)

Phase: nightly · System: hsi · Run ~20:40–20:50 EDT (2026-10-09T00:40–00:50Z).
Prechecks read: quality / actions / health / approvals / executions (all generated
2026-10-09T00:40Z). Daytime baseline: `brief-hsi.json` 04:36 EDT
(`status=warning`, `behavior_status=degraded`: 27/28 HOLD runs with one
feed-timeout slot skip, explore PUT rotation — trail close +2 HKD + fresh forced
PUT opened-and-filled, stale CALL carried into 5th live session) + `decision-hsi.json`
05:02 EDT. This note verifies the evening settlement against that baseline.
Brief JSON: `/home/herbert/financial-assistance/.ai-team/brief-hsi-nightly.json`

**Path note:** the task template names `memory/ai-team/2026-10-08-nightly.md`, but that
path holds the MT4 nightly record by repo convention (cf. 10-01/02/05/06/07,
where plain `-nightly.md` is MT4, HSI uses the `-hsi` suffix, FM uses `-nightly-fm.md`).
Per that precedent this HSI record lives at `2026-10-08-nightly-hsi.md` and
`memory_path` in the brief JSON points here — nothing was overwritten.

**Verdict: status=warning · behavior_status=degraded** — the full HKT session settled
cleanly on mechanics (27 decision runs 01:00–07:45 UTC with the single known 02:00
feed-timeout gap, 27/27 full 11-key-signal + 10-key-weight rows, 0 band violations,
0 s1 fires / 0 fired-but-unfilled, explore rotation closed-and-reopened as designed,
sidecars match journal, pnl realized +2 / unrealized +37 / net +39, push-hsi 03:35
landed, both daytime briefs emitted). `degraded` is carried for exactly two live
warnings: the stale explore CALL order 8407749 (SUBMITTED 10-01, zero journal
mentions again today) enters expiry-eve Friday with 261009 series expiry 10-09,
and the single missed 02:00 UTC slot. No fix applied (nothing in the HSI allowlist
triggered); the daytime manual_only approval (`hsi.appr-stale-call-2026-10-08`,
expires 2026-10-09T08:36:22Z) was consumed by the executor as a needs-agent no-op
with no evidenced human action and is still live — NOT re-proposed (no duplicate;
lapse ≠ rejection, and it has not lapsed).

## Behavior self-audit (expected vs actual, registry §hsi + nightly heal)

| Check (registry expectation) | Expected | Actual (nightly verify) | Verdict |
|---|---|---|---|
| Decision cadence (~28 runs, no missing hour) | ~28 runs 09:30–16:00 HKT | 27 decision rows 01:00–07:45 UTC; 02:00 UTC slot skipped on option-chain fetch timeout (NN_ProtoRet_TimeOut, exit=124), self-recovered 02:15 UTC. Journal 66 rows (27 decision + 26 skip + 12 monitor + 1 trade) | warn (known, daytime-owned) |
| Signal completeness (full 9-signal probs + weights) | every decision row full | 27/27 carry 11-key signals + 10-key weights (stable superset; registry 9-signal wording stale, noted before) | pass |
| No-trade band [0.47, 0.53] | every HOLD in-band | 27/27 HOLD range 0.4800–0.4949, avg 0.4887; 0 out-of-band | pass |
| Fired→filled | fired (unblocked) signals produce fills | 0 s1_control fires (27 HOLD, 0 non-HOLD unblocked); explore forced PUT 8443080 SUBMITTED then monitored (filled); dashboard `fired signals filled` = pass | pass |
| Explore rotation (daytime) | — | Trail CLOSE P24000000 broker-confirmed +2 HKD (+1.0%, 206→208, win 1/1); forced PUT P23750000 ×1 @185 (order 8443080) opened, filled, 12 monitor legs (9 HOLD + CLOSE_DEFERRED + 2 CLOSE_TRAIL), sidecar peak 241 (+30.3% trailing, updated 07:45 UTC) | pass (as designed) |
| Fired-but-unfilled, carried | — | s5 explore CALL 8407749 (SUBMITTED 10-01 06:00 UTC) still open: `grep -c C24600000\|8407749` on today's journal = 0 (rc=1), no fill/cancel row, no monitor leg, no CALL sidecar — unfilled through a 5th live session, expiry 10-09 | warn (carried, approval still live) |
| State sidecars match journal | positions match journal | P23750000 sidecar peak 241.0 / high_water 241.0, trail+giveback armed, updated 07:45 UTC; P24000000 sidecar retired on confirmed close; orphans `{}`; CALL correctly has no sidecar; intermarket_cache fresh 03:45 | pass |
| push-hsi 03:35 landed | landed | file mtime 03:35 EDT; tail `✓ HSI pushed (…3522 trades, 3 state files, 400 iv/sentiment, 63 skipped (checkpoint))` ✓ | pass |
| Daytime briefs emitted | hsi-daily + hsi-decision | `brief-hsi.json` 04:36 EDT (warning/degraded, 8 checks) + `decision-hsi.json` 05:02 EDT present | pass |
| Log health | no new ERROR/FAIL/Traceback | 0 error-level lines dated 10-08 across hsi-cron/hsi/monitor (grep empty); the single 02:00 `options_fetch_failed` error line is the known daytime slot-skip, no new failures after; signal crons all exit 0; monitor/pnl crons exit 0 | pass |
| Dashboard prechecks (00:40Z) | — | quality `trusted` (all 6 incl. hsi 4/4, ageHours 12.7); health `ok` (hsi 18 trades/30d, 2 open journal-view); actions 6 items (4 MT4-scope + exposure-concentration info + open-price info — HSI cited only inside concentration: C24600000 50% / P23750000 50% of HSI gross, watch only); approvals 0; executions 0, all readable | pass |
| Open P&L | sane | pnl run 07:30 UTC: realized +2 (1 close, 100% win), unrealized +37 (PUT P23750000 entry 185 bid 222, +20.0%), net +39, open_n=1; broker-confirmed open = 1 (PUT); dashboard open_positions=2 is journal-view (includes SUBMITTED CALL) | pass with stale-CALL warn |
| Approval-executor alive today | alive, no all-day death | 04:45 EDT run picked up `hsi.appr-stale-call-2026-10-08` + reported ok (needs-agent); 10:15 run likewise for MT4 item. No `dashboard unreachable` streak | pass |
| Late pipeline (adjacent) | eod/shadow/research/pushes/social land | FM EOD settled clean per FM nightly (snapshot flushed $96,053.67, no backfill needed); push-stocks 19:00 (`2026-10-08`, 200 + marketQuotes 4) ✓; social-signals healthy thru 00:15Z (one 502 retry recovered, 0 open social trades) ✓; pull-social HTTP 403 storms benign, pushes ok ✓; futures-poll 20:30 live (HK.HSI2610 23802.0 pre_open) ✓ | pass |
| MT4 cross-check | healthy | per 10-08 MT4 nightly: day settled (poll empty), store durability RESOLVED, SPX gate CRITICAL (MT4 scope, cross-note only) | pass with cross-note |
| ai-team cron scripts | briefs emit cleanly | Same cosmetic errors as prior notes (`mt4-daily.sh:55`, `mt4-decision.sh:60`, `ai-team-common.sh:204` unquoted expansions); `ai-team-cron.log` has zero 10-08 dated lines (logging gap); all of today's briefs still emitted | warn (info severity) |

## What went wrong / anomalies vs baseline

1. **Stale fired-but-unfilled CALL into expiry-eve (carried, NOT re-proposed):** order
   8407749 (HK.HSI261009C24600000 ×1, est 190 HKD) SUBMITTED since 2026-10-01 06:00 UTC —
   placed into the closed holiday market, then untouched through five full live
   sessions (0 journal mentions on 10-02, 10-05, 10-06, 10-07, and again 10-08; no fill,
   no cancel, no monitor leg). Dashboard `open_positions=2` is journal-view (includes the
   SUBMITTED CALL); broker-confirmed open is 1 (PUT). Series 261009 expires 10-09
   (tomorrow) — a Friday-open fill could land far from the stale 190 HKD ask, though
   time decay now bounds the tail. The daytime `hsi.appr-stale-call-2026-10-08` was
   approved-consumed by the executor at 04:45 EDT and reported `executed:true`, but the
   executor result was `needs-agent` (no mechanical mapping, no order-state change
   evidenced, no human decision recorded). The approval is still live until
   2026-10-09T08:36:22Z (~8h) → re-proposing tonight would be duplicate spam, so it is
   carried by reference only. Nothing auto-cancelled: order lifecycle is outside the
   HSI fix allowlist.
2. **Explore rotation settled as designed (no action):** yesterday's PUT P24000000 was
   trail-closed +2 HKD (+1.0%, broker-confirmed, 206→208) and replaced same session by
   forced PUT P23750000 @185 (order 8443080), which printed 9 HOLD + 1 CLOSE_DEFERRED +
   2 CLOSE_TRAIL monitor legs with sidecar peak 241 (+30.3% trailing, trail + giveback
   armed). This is the explore sleeve working, not a fault.
3. **27/27 HOLD, day-lean PUT (not degenerate):** range 0.4800–0.4949 (width 0.0149),
   avg 0.4887 — the no-trade policy working on a no-edge day (26 NO_EDGE skips), not a
   funnel failure. No band-nudge trigger (needs ≥5 degenerate sessions + backtest
   support; neither met).
4. **Benign knowns (no action):** Alpaca SIP denial → yfinance fallback (FM scope);
   pull-social 403 storms with all pushes succeeding; fm-mirofish forecast 502s
   (sidecar-only, out of HSI scope); ai-team cron cosmetic quoting errors + logging gap
   (briefs still emitted).
5. **MT4/FM cross-scope (no HSI action):** MT4 SPX gate CRITICAL + WTI bleed (MT4
   nightly owns); FM sleeve-124 chronic (FM nightly owns).

## Fix attempts (allowlist only — all skipped, 0 applied)

| id | risk | status | before → after / reason |
|---|---|---|---|
| hsi.rebuild-state | safe | skipped (verified, no-op) | sidecars consistent with journal (P23750000 peak 241.0 = trailing high-water; P24000000 retired on confirmed close; orphans {} empty; intermarket_cache fresh); daytime brief already skipped on same grounds |
| hsi.repush | safe | skipped (verified, no-op) | dashboard hsi fresh (health ok, quality trusted 4/4, push-hsi 03:35 landed with 3522-trade tail); daytime brief already skipped on same grounds |
| executions-precheck | safe | skipped (no-op) | approvals count=0, executions count=0, both readable (no `error` gap) → nothing APPROVED-but-unexecuted in queue; the one approved item arrived via executor log (04:45 needs-agent, still live till 08:36Z) — not executable by agent, not re-proposed |
| hsi.band-nudge | risky | not applicable | distribution not degenerate (see anomaly 3); no backtest evidence cited |
| hsi.threshold-change | manual_only | not proposed | no change >0.02 warranted; band intact |

Risky-fix count this run: 0/3 (untouched). No rollback needed (nothing applied).

## Pending approvals (new tonight)

None. The single live item (`hsi.appr-stale-call-2026-10-08`, manual_only, expires
2026-10-09T08:36:22Z) was filed by the daytime brief and is still unexpired —
re-proposing it here would duplicate an open human task. Lineage: 10-02 proposal →
expired 10-03 undecided → 10-05 proposal → expired 10-06 undecided → 10-06 daytime →
executor-consumed needs-agent → 10-06 nightly re-proposal → expired undecided →
10-07 daytime proposal → executor-consumed 04:45 EDT needs-agent → 10-07 nightly
carried → 10-08 daytime proposal → executor-consumed 04:45 EDT needs-agent → live now.

## Decisions

- No autonomous order action tonight (outside allowlist; SIMULATE venue anyway).
- Day settled clean mechanically: 27 HOLD in-band, explore rotation closed-and-reopened
  as designed, 0 band violations, 0 s1 fires, 0 new error lines, all crons exit 0,
  pushes + briefs landed, pnl net +39 HKD.
- `behavior_status=degraded` carried on the stale-CALL warn (expiry-eve) + the known
  missed 02:00 slot (registry aggregate rule — not downgraded for familiarity).
- Tomorrow (Fri 10-09 HKT): the stale CALL either fills, is human-cancelled, or
  expires naturally with series 261009; watch fresh PUT P23750000 (+30.3% trailing
  at sidecar close) for trail/quote behavior at the Friday open.

## Quotes (evidence)

- `journal 10-08: 66 rows (27 decision + 26 skip + 12 monitor + 1 trade); decisions 01:00–07:45 UTC, all HOLD 0.4800–0.4949 avg 0.4887`
- `trade: s5_explore PUT HK.HSI261016P23750000 x1 order 8443080 SUBMITTED [forced]`
- `monitor close: 9 HOLD + 1 CLOSE_DEFERRED + 2 CLOSE_TRAIL; sidecar peak 241.0 high_water 241.0 (+30.3%), updated 07:45 UTC`
- `grep -c 'C24600000\|8407749' trades-2026-10-08.jsonl → 0 (rc=1)`
- `pnl 07:30Z: realized +2 (1 close 100%), unrealized +37 (bid 222 vs 185, +20.0%), net +39, open_n=1`
- `push-hsi mtime 03:35 EDT; tail: 3522 trades, 3 state files, 400 iv/sentiment, 63 skipped (checkpoint)`
- `brief-hsi.json 04:36 EDT (warning/degraded) + decision-hsi.json 05:02 EDT present`
- `grep ERROR|Traceback hsi-cron/hsi logs dated 10-08 → empty except known 02:00 options_fetch_failed; signal crons all exit 0`
- `futures-poll 20:30: HK.HSI2610 23802.0 pre_open`
- `prechecks 00:40Z: quality trusted, health ok, actions 6 items (MT4/concentration), approvals 0, executions 0`
- `executor 04:45: executing hsi.appr-stale-call-2026-10-08 → needs-agent → reported ok`
