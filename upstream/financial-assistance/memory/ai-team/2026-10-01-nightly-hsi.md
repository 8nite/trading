---
date_modified: 2026-10-02T00:50:00Z
tags: [ai-team, daily-brief, hsi, nightly, 2026-10-01, settlement, no-trade-band, holiday-tape, fired-unfilled]
status: completed
related: [brief-hsi-nightly, hsi-decision-cadence, no-trade-band, fired-unfilled, push-hsi]
---

# HSI Nightly Heal Brief — 2026-10-01 (Thursday, HK National Day holiday)

Phase: nightly · System: hsi · Run ~20:40–20:50 EDT (2026-10-02T00:40–00:50Z).
Prechecks read: quality / actions / health / approvals / executions (all generated
2026-10-02T00:40Z). Daytime baseline: `brief-hsi.json` 04:38 EDT
(`behavior_status=degraded`: 28/28 runs, holiday-frozen feed, explore CALL unfilled) +
`decision-hsi.json` 05:03 EDT (overall HOLD across control / PUT / CALL legs).
This note verifies the evening settlement against that baseline.
Brief JSON: `/home/herbert/financial-assistance/.ai-team/brief-hsi-nightly.json`

**Path note:** the task template names `memory/ai-team/2026-10-01-nightly.md`, but that
path is already the Fund Manager nightly record (written 20:25 EDT). Per the established
collision precedent (`-fm`/`-mt4`/`-hsi` suffixes, same as 2026-09-25/28/29/30) this HSI
record lives at `2026-10-01-nightly-hsi.md` and `memory_path` in the brief JSON points
here — nothing was overwritten.

**Verdict: status=warning · behavior_status=degraded** — the full HKT session settled
cleanly on mechanics (28/28 decision runs, zero gaps, all HOLDs in-band, sidecars match
journal, push-hsi landed, both daytime briefs emitted, zero log errors), but the
`degraded` grade is carried, not new: HK National Day closed the market so the feed was
frozen all session (final_prob pinned 0.5005–0.5022, quotes 0.0/0.0), and the s5 explore
forced CALL (order 8407749) placed into the closed market remains SUBMITTED-unfilled at
the close. Both items were already flagged in the daytime briefs; no new breakage found
tonight. No fix applied; nothing pending human approval for HSI.

## Behavior self-audit (expected vs actual, registry §hsi + nightly heal)

| Check (registry expectation) | Expected | Actual (nightly verify) | Verdict |
|---|---|---|---|
| Decision cadence (~28 runs, no missing hour) | ~28 runs 09:30–16:00 HKT | 28 decision rows 01:00–07:45 UTC every 15 min, zero gaps; journal 84 rows (28 decision + 27 skip + 28 monitor + 1 trade) | pass |
| Signal completeness (full 9-signal probs + weights) | every decision row full | 28/28 carry signals (11 keys) + weights (10 keys); 0 missing | pass |
| No-trade band [0.45, 0.55] | every HOLD in-band | 28/28 HOLD, final_prob 0.5005–0.5022, avg 0.5010; 0 out-of-band, 0 non-HOLD decisions | pass (holiday pin, see anomalies) |
| Fired→filled | fired (unblocked) signals produce fills | 0 unblocked non-HOLD decisions; s5 explore forced CALL 8407749 (SUBMITTED 06:00 UTC, est 190 HKD) unfilled at close — closed-market artifact, carried from daytime | warn (carried) |
| State sidecars match journal | positions match journal | PUT sidecar (peak 202.0, giveback armed) matches journal; orphans `{}`; CALL correctly has no sidecar (no broker position) | pass |
| push-hsi 03:35 landed | landed | mtime Oct 1 03:35 EDT; log `3311 trades, 3 state files, 400 iv/sentiment` ✓ | pass |
| Daytime briefs emitted | hsi-daily + hsi-decision | `brief-hsi.json` 04:39 EDT (degraded) + `decision-hsi.json` 05:03 EDT (overall HOLD) present | pass |
| Log health | no new ERROR/FAIL/Traceback | hsi-cron `signal_exit=0`, monitor OK, pnl OK; zero ERROR/failed lines in hsi-cron/monitor/pnl logs today | pass |
| Dashboard prechecks (00:40Z) | — | quality `trusted` (all 6 incl. hsi); health `ok` (hsi 17 trades/30d, 2 open journal-view); actions 7 items, none HSI-scoped; approvals 0; executions 0 | pass |
| Open P&L | sane | pnl log: realized +0, unrealized +20 (PUT +11.0% frozen), net +20 HKD; broker-confirmed open = 1 (PUT) | pass |

## What went wrong / anomalies vs baseline

1. **HK National Day holiday froze the tape (carried, expected on holiday):** futures
   `fut_last 24422.0` / cash `24613.27` byte-identical all 28 runs, monitor bid/ask
   `0.0` ×28, PUT P&L frozen at +11.0%, final_prob range only 0.0017 wide (tightest
   no-edge pin in window). All 27 s1 skips `NO_EDGE`, peak conf 0.0033 far below the
   0.70 floor. System behaved exactly as designed — refused to invent edge.
2. **Fired-but-unfilled explore CALL (carried):** s5 `day_lean=CALL` forced order
   `HK.HSI261009C24600000 ×1 @190 est` (order 8407749, delta 0.54) SUBMITTED 06:00 UTC
   into the closed market; no fill row, no monitor leg, no state file at close.
   Dashboard `open_positions=2` is journal-view (includes SUBMITTED CALL);
   broker-confirmed open is 1 (PUT). Exposure-concentration CALL 50%/PUT 50% is
   report-only. **Watch item Fri 2026-10-02 open:** order 8407749 may fill far from the
   stale 190 HKD ask — confirm fill-or-cancel + fill price in the next brief. Owned by
   the live Friday session, not a nightly fix.
3. **No new deviations:** every other check green; nothing diverged from the daytime
   baseline after 07:45 UTC close (closing-auction hard block at 15:45 HKT normal EOD).
4. **Benign knowns (no action):** ai-team-cron.log `mt4-daily.sh:55 / mt4-decision.sh:60`
   unquoted-variable errors are MT4-brief-script scope, not in HSI allowlist → untouched,
   flagged for the mt4 nightly owner. Approval-executor alive today (10:15/13:15/13:45
   runs picked up + reported; one 13:15 `report failed: HTTP 502` retried clean at 13:45).
   fm-mirofish forecast 502s and pull-social HTTP 403 retries are out-of-system shadows
   with working fallbacks.

## Fix attempts (allowlist only — 0 applied, cap 3 untouched)

| id | risk | status | before → after / verification |
|---|---|---|---|
| hsi.rebuild-state | safe | skipped (no-op, verified) | before: sidecars consistent with journal (PUT sidecar matches, orphans `{}`). after: unchanged. verification: positions match journal |
| hsi.repush | safe | skipped (no-op, verified) | before: dashboard hsi fresh (quality trusted, health ok, today pushed 3311). after: unchanged. verification: /api/health hsi fresh |
| hsi.band-nudge | risky | not triggered | distribution is 28/28 HOLD by holiday design, not ≥5-session degeneracy with backtest support → no nudge |
| executions precheck | — | nothing to execute | approvals count=0, executions count=0 (00:40Z) |

## Pending approvals

None for HSI. The Friday-open fill-or-cancel watch on order 8407749 is owned by the
live session (it will resolve mechanically at the open); no threshold/band change is
proposed, so `hsi.threshold-change` (manual_only) is not triggered.

## Verdict

- status: **warning** · behavior_status: **degraded** — mechanics fully settled (28/28
  runs, in-band HOLDs, sidecars match, push landed, logs clean); the grade reflects the
  two carried daytime items (holiday-frozen tape + SUBMITTED-unfilled explore CALL),
  both already flagged with a Friday-open watch item. No capital risked after hours
  (broker open = 1 PUT, +20 HKD unrealized). No fixes applied; nothing APPROVED awaiting
  execution.
