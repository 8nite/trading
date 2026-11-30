---
date_modified: 2026-09-26T00:45Z
tags: [ai-team, hsi, nightly, daily-brief, 2026-09-25, settled-clean, take-profit-204, iv-gated-puts, cadence-26of28, memory-path-collision-resolved]
status: degraded
related:
  - 2026-09-24-nightly.md
  - 2026-09-25-nightly.md
  - 2026-09-25-nightly-fm.md
  - registry
---

# HSI nightly brief — 2026-09-25 (generated 2026-09-26T00:45Z)

Nightly heal run for trading day 09-25 (Fri). Headline: the day **settled
cleanly — monitor banked +HKD 204 (+151.1%) on a broker-confirmed CLOSE_TAKE,
book flat (0 open) into the weekend, 26/26 decisions carry full 9-signal
probs + weights, 10/10 HOLDs inside the no-trade band, 0 naked
fired-but-unfilled** — with one carried warning: **2 decision slots
(03:30+03:45 UTC) lost to a one-off exit=124 pipeline stall**, self-recovered,
already documented in the daytime brief. 0 autonomous fixes applied; 0 risky
(0/3 cap); 0 pending approvals.

Memory-path note: the task text names `2026-09-25-nightly.md`, but that path
already holds tonight's MT4 nightly record (written 00:05Z). Per the 09-23 /
09-24 collision resolution (HSI owned `2026-09-24-nightly.md`; MT4 `-mt4`, FM
`-fm`), this run takes the `-hsi` suffix — this file is
`2026-09-25-nightly-hsi.md` and the brief JSON points here. No data
overwritten.

## Behavior self-audit (expected vs actual, registry §hsi)

| Subsystem | Expected | Actual | Verdict |
|---|---|---|---|
| Decision cadence | ~28 runs covering HKT 09:30–16:00 | **26 runs**, 01:00–07:45 UTC; slots 03:30+03:45 UTC missing (23:30 EDT signal run hung post-prediction, exit=124, held the slot so 23:45 never started; self-recovered 00:00 EDT) | ⚠ warn (carried from daytime brief) |
| Signal completeness | every kind:decision row carries full 9-signal probs + weights | **26/26 carry 9+ signals + 9 weights** (model/ta/macro/fundamental/volatility/flow/news/intermarket/intraday/futures + econ_events) | ✅ pass |
| No-trade band | every HOLD final_prob inside [0.45, 0.55] | **10/10 HOLDs inside** (range 0.4868–0.4952) | ✅ pass |
| Fired-filled | fired CALL/PUT (trade_blocked falsy) produce fills | **0 naked fired-but-unfilled**: 16 PUTs all paired with IV_EXTREME skips; 10 HOLDs with NO_EDGE skips; dashboard detector "fired signals filled" pass | ✅ pass |
| Position state | sidecars match journal (source of truth) | **flat**: orphans.json `{}` empty, 0 open positions (precheck + pnl `open_n: 0`), sidecars = 2 historical + intermarket cache only | ✅ pass |
| Monitor closes | close in liquid sessions, broker-confirmed | **CLOSE_TAKE order 8380584, broker-confirmed +HKD 204 (+151.1%)** on HK.HSI260929P24600000; pre-open defers (SESSION_CLOSED ×2) + bid=0 NO_QUOTE correctly handled first | ✅ pass |
| push-hsi 03:35 | landed | **landed**: log mtime Sep 25 03:35, last line "3137 trades … 65 skipped (checkpoint)" | ✅ pass |
| hsi-daily brief | emitted live | **brief-hsi.json 2026-09-25 08:36Z** (warning, live) | ✅ pass |
| hsi-decision brief | emitted live | **decision-hsi.json 2026-09-25 09:05Z, overall HOLD** (model-only, band, conviction rules checked) | ✅ pass |
| Dashboard detectors | hsi health ok + quality trusted | health **ok** (trades_30d 13, 0 open, ageHours 12.67); quality **trusted** (fired-filled pass, positions plausible) | ✅ pass |
| Approvals/executions prechecks | respected | both **empty** (count 0) — nothing approved-but-unexecuted to run | ✅ pass |
| ai-team-cron.log | briefs/decisions emit | only known cosmetic shell noise (mt4-daily.sh:55 `published: command not found`, mt4-decision.sh:60 word-splitting — exit 0, briefs live per MT4/FM nightlies) | ✅ pass (ambient) |
| Approval-executor | alive, no unreachable streak | **alive today** (13:15 + 17:00 EDT runs per FM nightly); 0 "dashboard unreachable" today | ✅ pass (ambient) |
| Late: FM eod snapshot | flushed 16:30 | equity **$95,653.68**, pnl +$57.69; black-swan clean (per FM nightly) | ✅ pass (ambient) |
| Late: push-stocks 19:00 | landed | asOf **2026-09-25**, 200 stocks, marketQuotes=4 | ✅ pass (ambient) |
| Late: social-signals | runs every 30m | through **00:15Z**, dashboard state pushed (12 trades, dryrun=False = LIVE), 0 open social trades | ✅ pass (ambient) |

## What went wrong / anomalies vs baseline

1. **2 decision slots lost to an exit=124 stall (carried, warn).** The 23:30
   EDT signal run hung post-prediction and timed out, holding the slot so the
   23:45 run never started; pipeline self-recovered at 00:00 EDT. First
   occurrence seen this week; single data point, no trend. No allowlisted fix
   maps to a transient cron stall → watch only, no proposal. If it recurs,
   propose a watchdog/timeout investigation.
2. **First PUT-heavy day after two 100% HOLD sessions (info, not a
   deviation).** 16/26 PUT-lean (avg final_prob 0.4692) vs 09-24 and 09-23
   both 28/28 HOLD. All 16 triple-gated (conviction dist < 0.03, conf <
   0.70, IV 0.81–0.93 ≥ 0.75 veto) → zero new exposure. Day 1 of any
   distribution shift — the `hsi.band-nudge` gate needs ≥5 degenerate
   sessions + backtest support, so no action. Watch the PUT share over the
   next sessions.
3. **11 of 16 PUT rows sit inside the [0.45, 0.55] band (info).** The
   registry band rule constrains HOLDs only (all compliant); PUT-lean rows
   inside the band were vetoed downstream by conviction + IV gates anyway.
   No deviation, noted for the record.
4. **hsi-monitor.log contains 5 Tracebacks — all stale (2026-08-27).**
   `client.positions()` failures in `position_monitor.py:474`, five
   consecutive 15-min slots on 08-27. Zero ERROR/Traceback lines dated
   2026-09-25 in hsi.log, hsi-cron.log, or hsi-monitor.log. No action.
5. **Ambient (context, not HSI):** FM LLM layer dark day 3 (approved binary
   fix awaiting human hands, FM scope); FM sleeve engine exit 124 ×4 (FM
   proposal tonight); Alpaca SIP 403s → yfinance fallback (benign); MT4
   SPX500 rollback gate tripped tonight (MT4 scope, not re-litigated here).

## Approvals status (prior decisions, respected — NOT re-proposed)

- Precheck approvals + executions both empty — no prior HSI approvals pending,
  nothing approved-but-unexecuted to run. The daytime hsi-daily proposed
  nothing (pending_approvals: []), so there is nothing to carry.

## Fix attempts (this run)

| id | trigger | risk | status | before → after | verify |
|---|---|---|---|---|---|
| hsi.rebuild-state | state missing/stale vs journal (>1 session) | safe | **skipped** | orphans {} empty, 0 open, journal matches health — consistent, no rebuild needed | positions match journal |
| hsi.repush | dashboard hsi data stale | safe | **skipped** | push-hsi 03:35 landed; health ageHours fresh, quality trusted | /api/health hsi fresh |
| hsi.band-nudge | degenerate distribution ≥5 sessions + backtest | risky | **skipped** | PUT-heavy day 1 only; gate needs ≥5 sessions | next-day distribution |
| hsi.threshold-change | weight/band change >0.02 | manual_only | **not proposed** | no evidence warranting a change; IV veto working as designed | — |

Executions precheck: **empty** — no approved-but-unexecuted items to run.
Blast radius: 0 risky fixes applied (0/3 cap).

## Decisions

- 0 allowlist triggers met → 0 autonomous fixes. Journal, state, and
  dashboard untouched and healthy.
- Day closed flat with +HKD 204 realized; no new exposure was the correct
  outcome (IV veto + conviction gates all held).
- Missing-slots stall recorded as watch-only; escalation only on recurrence.
- PUT-share shift recorded as day 1; band-nudge gate not met.
- Stale 08-27 monitor tracebacks declared historical, not re-proposed.

## Pending approvals (new)

None. No manual_only trigger met tonight.

## Notes for next run

- First check: Monday 09:35 HKT window opens normally (weekend idle
  expected — 0 runs Sat/Sun is normal, not an anomaly); PUT share (day 2+ of
  shift?); any recurrence of the exit=124 stall; any new executable signal
  vs continued IV veto.
- Do NOT re-propose anything from the MT4/FM nightlies (SPX500 rollback,
  real-tick restore, sleeve timeout, LLM binary) — different scopes, already
  filed under their own ids.
