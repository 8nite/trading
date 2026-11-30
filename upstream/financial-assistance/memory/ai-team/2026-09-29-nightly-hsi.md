---
date_modified: 2026-09-30T00:41:50Z
tags: [ai-team, daily-brief, hsi, nightly, 2026-09-29, settlement, no-trade-band, explore-put, expiry-settlement]
status: completed
related: [brief-hsi-nightly, hsi-decision-cadence, no-trade-band, fired-unfilled, push-hsi]
---

# HSI Nightly Heal Brief — 2026-09-29 (Tuesday)

Phase: nightly · System: hsi · Run ~20:40–20:45 EDT (2026-09-30T00:40–00:45Z).
Prechecks read: quality / actions / health / approvals / executions (all generated
2026-09-30T00:40Z). Daytime baseline: `brief-hsi.json` 04:37 EDT
(`behavior_status=ok`: 28/28 runs, 9 PUTs gated, explore PUT held flat) +
`decision-hsi.json` 05:03 EDT (HOLD, conviction gate blocks s1). This note verifies the
evening settlement against that baseline.
Brief JSON: `/home/herbert/financial-assistance/.ai-team/brief-hsi-nightly.json`

**Path note:** the task template names `memory/ai-team/2026-09-29-nightly.md`, but that
path is already the MT4 nightly record (written 00:09Z), and `2026-09-29-nightly-fm.md`
is the FM record (00:22Z). Per the established collision precedent (`-fm`/`-mt4`/`-hsi`
suffixes, same as 2026-09-28) this HSI record lives at `2026-09-29-nightly-hsi.md` and
`memory_path` in the brief JSON points here — nothing was overwritten.

**Verdict: status=ok · behavior_status=ok** — the full HKT session settled cleanly:
28/28 decision runs with zero gaps, all 19 HOLDs inside the no-trade band, 9 s1 PUT-leans
correctly gated by the conviction gate (0 naked fired-unfilled), the single s5 explore
PUT fill held flat into the close (unrealized −7 HKD), sidecars match the journal
(orphans empty), push-hsi 03:35 landed, and both daytime briefs emitted. No fix
attempted; nothing pending human approval for HSI.

## Behavior self-audit (expected vs actual, registry §hsi + nightly heal)

| Check (registry expectation) | Expected | Actual (nightly verify) | Verdict |
|---|---|---|---|
| ~28 decision runs, no missing hour | 28 slots 01:00–07:45 UTC | 28 decision rows, every 15 min 01:00–07:45 UTC (09:00–15:45 HKT); journal 61 rows = 28 decision + 27 skip + 5 monitor + 1 trade | ✅ pass |
| Every decision row carries 9-signal probs + weights | 28/28 complete | 0 rows missing probs/signals (independent recount confirms main brief) | ✅ pass |
| No-trade band: HOLD final_prob ∈ [0.45,0.55] | 0 deviations | 19 HOLDs, 0 outside band (HOLD range 0.4596–0.5013) | ✅ pass |
| Fired (trade_blocked falsy) → fills | 0 fired-but-unfilled | 9 PUT-leans all trade_blocked=False in journal BUT gated by s1 conviction gate (conf 0.045–0.061 < 0.150) per main/decision briefs — 0 naked fired-unfilled; 1 s5 explore PUT filled (order 8398399) | ✅ pass |
| State sidecars match journal (source of truth) | consistent | `HK_HSI261009P24400000.json` updated 03:45, `orphans.json` empty, matches 1 open journal position | ✅ pass |
| push-hsi 03:35 landed | log mtime 03:35 | `push-hsi.log` mtime Sep 29 03:35, last line 3229 trades pushed | ✅ pass |
| hsi-daily + hsi-decision briefs emitted | both present | `brief-hsi.json` 04:37 + `decision-hsi.json` 05:03, both behavior ok/HOLD | ✅ pass |
| Day's logs free of new failures | no ERROR/Traceback | grep of `hsi-cron.log` (today) + `hsi.log`/`hsi-monitor.log`: zero ERROR/Traceback lines | ✅ pass |
| Precheck executions: APPROVED-but-unexecuted + mechanically safe → execute | — | executions JSON count 0; approvals JSON count 0 — nothing to execute, nothing carried | ✅ pass |
| Cross-system late pipeline (context) | all landed | FM eod snapshot flushed ✅; shadow 17:35 ✅; fm-research 18:06 ✅; push-stocks 2026-09-29 w/ marketQuotes=4 ✅; social runs green thru 00:15Z ✅; approval-executor 10:15/13:15 EDT all reported ok, no unreachable streak ✅ | ✅ pass |

## What went wrong / anomalies vs baseline

1. **Nothing went wrong in HSI today.** All registry expectations met; precheck quality
   `trusted` (fired-signals-filled pass, open positions plausible), health `ok`
   (trades_30d=15, open_positions=1).
2. **Session context (expected, not anomalous):** today was HSI September-expiry
   settlement day → `economic_calendar` applied size_mult 0.5 all session, and the final
   15:45 HKT run correctly took the closing-auction hard block (HOLD, next window Wed
   09:35 HKT). Futures poll now tracks next contract HK.HSI2610 (last 24364.0, pre_open).
3. **Book state:** 1 open PUT HK.HSI261009P24400000 ×1 @204 HKD (s5 explore, filled
   06:30 UTC). Five monitor checks held it; 03:45 EDT monitor: entry=204 bid=204,
   pnl +0.0%; pnl run: realized=0, unrealized=−7 HKD, net −7. Single-lot flat hold —
   no action.
4. **Precheck concentration flag (info only):** `exposure-concentration` warns
   HK.HSI261009P24400000 = 100% of HSI Options gross. Trivially true for a 1-lot book;
   not a deviation, no allowlist action exists for it.
5. **Out-of-scope noise (other systems, no HSI action):** ai-team-cron.log stderr lines
   (`mt4-daily.sh`/`mt4-decision.sh` unquoted patterns) are cosmetic — all briefs emitted.
   FM LLM-router 100% empty_response + SMLR/NWSLL delisted 404s are FM scope (carried in
   FM briefs). No HSI allowlist item covers any of these → noted only.

## Fix attempts (allowlist only — 0 applied, cap 3 untouched)

| id | risk | status | before → after / verification |
|---|---|---|---|
| hsi.rebuild-state | safe | skipped (no-op) | sidecars consistent with journal; orphans empty; health open_positions=1 matches |
| hsi.repush | safe | skipped (no-op) | quality `trusted`, health hsi `ok`, push-hsi 03:35 landed |
| hsi.band-nudge | risky | skipped | single-day 19 HOLD / 9 PUT-lean / 0 CALL is not ≥5-session degeneracy; no backtest support cited |
| hsi.threshold-change | manual_only | not proposed | no evidence for >0.02 weight/band change |

## Pending approvals

None for HSI. Precheck approvals/executions are both empty; no rejected fix to respect,
no carryover owed.
