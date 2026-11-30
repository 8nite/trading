---
date_modified: 2026-09-29T00:45:00Z
tags: [ai-team, daily-brief, hsi, nightly, 2026-09-28, settlement, no-trade-band, explore-put]
status: completed
related: [brief-hsi-nightly, hsi-decision-cadence, no-trade-band, fired-unfilled, push-hsi]
---

# HSI Nightly Heal Brief — 2026-09-28 (Monday)

Phase: nightly · System: hsi · Run ~20:40–20:45 EDT (2026-09-29T00:40–00:45Z).
Prechecks read: quality / actions / health / approvals / executions (all generated
2026-09-29T00:40Z) + exposure / market. Daytime baseline: `brief-hsi.json` 04:37 EDT
(`behavior_status=ok`) + `decision-hsi.json` 05:03 EDT (HOLD). This note verifies the
evening settlement against that baseline.
Brief JSON: `/home/herbert/financial-assistance/.ai-team/brief-hsi-nightly.json`

**Path note:** the task template names `memory/ai-team/2026-09-28-nightly.md`, but that
path is already the MT4 nightly record (written 00:04Z), and `2026-09-28-nightly-fm.md`
is the FM record (00:23Z). Per the established collision precedent (`-fm`/`-mt4`
suffixes) this HSI record lives at `2026-09-28-nightly-hsi.md` and `memory_path`
points here — no file was overwritten.

**Verdict: status=ok · behavior_status=ok** — the full HSI trading day settled cleanly:
28/28 decision runs, 26/26 HOLDs inside the no-trade band, signal completeness 28/28,
0 open positions, orphans empty, explore PUT filled then broker-closed (-HKD 16),
push-hsi landed, both daytime briefs emitted, all cross-system late-pipeline jobs
landed, executor alive. No fix triggers fired; no pending approvals.

## Behavior self-audit (expected vs actual, registry §hsi + nightly heal)

| Check (registry expectation) | Expected | Actual (nightly verify) | Verdict |
|---|---|---|---|
| ~28 decision runs in HKT hours; 0 on weekends | 28 slots, Mon session | 28 decisions 01:00:34Z→07:45:28Z (HKT 09:00–15:45), zero gaps; journal 58 rows (28 decision + 27 skip + 2 monitor + 1 trade) | ✅ pass |
| Every decision row carries 9-signal probs + weights | 28/28 complete | 28/28 carry signals dict (11 keys: model/ta/macro/fundamental/volatility/flow/news/intermarket/intraday/futures/econ_events) + weights — recomputed tonight, 0 incomplete | ✅ pass |
| No-trade band: every HOLD final_prob in [0.45, 0.55] | 26/26 in band | 26/26 HOLDs in band (overall range 0.4679–0.5048); recomputed tonight, 0 out-of-band | ✅ pass |
| Fired CALL/PUT (trade_blocked falsy) produce fills | fills match fired | 2 s1_control PUTs (01:00Z conf 0.0513, 01:15Z conf 0.0453, blocked=False) produced no fills — but both were downstream-gated (NO_LIQUID_OPTION then CONVICTION_LOW, conf < 0.150 gate), per morning brief + decision doc; quality detector `fired signals filled: pass`; 0 naked fired-unfilled rows | ✅ pass (gated, not fired) |
| Journal is source of truth; state sidecars consistent | match | orphans `{}` empty; 0 open positions (exposure precheck: HSI openCount 0); pnl log agrees (realized -16, unrealized 0, net -16); intermarket_cache fresh 03:45 | ✅ pass |
| push-hsi 03:35 landed | mtime 03:35, all ✓ | push-hsi.log mtime 03:35:18 EDT, tail all `✓ HSI pushed` (latest 1 day, 3188 trades, 64 skipped checkpoint) | ✅ pass |
| hsi-daily + hsi-decision briefs emitted today | both present | brief-hsi.json 04:37 EDT (ok) + decision-hsi.json 05:03 EDT (HOLD) | ✅ pass |
| Day's logs clean (ERROR/FAIL/Traceback/unreachable) | no new failures | hsi-cron.log: 0 ERROR/Traceback lines for 09-28, ends `TRADING CRON END ... signal_exit=0`, `[signal] OK`, `[pnl] OK`; hsi-monitor.log: 5 Tracebacks total, ALL dated 2026-08-27 (`client.positions()` in position_monitor.py) — 0 today; futures-poll healthy thru 20:30 EDT (pre_open capture ok) | ✅ pass |
| Late pipeline landed (Mon–Fri) | all jobs green | FM EOD snapshot $95,709.76 flushed; regulatory-shadow 17:35 completed; fm-research 18:06 pipeline done; push-stocks 19:00 w/ marketQuotes=4; social-signals thru 00:15Z ok; EA consumers fresh (executor-11646892 6s); MT4 healthz ok, stale_symbols=0, 0 dangling signals (per MT4/FM nightly verifies — not re-verified here) | ✅ pass |
| Executor alive (no unreachable streak) | heartbeats today | approval-executor ran 10:15/13:15/16:45 EDT, all reported ok; no `dashboard unreachable` skips | ✅ pass |
| Approvals/executions respected | nothing open | Both prechecks empty (`count: 0`) — no APPROVED-but-unexecuted items, nothing to execute, nothing to re-propose | ✅ pass |

## What went wrong / anomalies vs baseline

1. **Nothing new went wrong for HSI today.** All daytime findings held through settlement:
   the 2 early PUT leans stayed gated (no fills, correct), the s5_explore forced PUT
   (`HK.HSI261002P24550000`, filled 06:00Z, est cost 127) was broker-confirmed closed
   via CLOSE_DTE_URGENCY at 127→111, realized **-HKD 16 (-12.6%)** — closed history,
   book flat. Day net -HKD 16 is a normal paper-trade outcome, not an anomaly.
2. **hsi-monitor.log Tracebacks are 08-27 vintage only** (position_monitor
   `client.positions()` failure cluster 21:30–23:00Z). Zero today; today's 2 monitor
   rows (06:15Z, 06:30Z) exist in the journal. Old, out of HSI allowlist scope
   (no entry covers the monitor client path) → info only, no action. Never break a
   working pipeline to fix a month-old cosmetic log scar.
3. **ai-team-cron.log is 31 lines of pure stderr** (`mt4-daily.sh: line 55: published:
   command not found`, `mt4-decision.sh: line 60: SignalTrader/api-strategy-engine:
   command not found` — unquoted grep patterns). Cosmetic: all briefs/decisions
   still emitted today (HSI pair included). Out of HSI allowlist scope → noted only.
4. **Out-of-scope carries (other systems' briefs own them, not re-proposed here):**
   MT4 SPX500 rollback gate tripped (critical action item, human-approved rollback
   unexecuted), WTI 25% WR warn edge, FM sleeve-engine exit=124 ×3, FM LLM router
   dark (16/16 failed), FM main exit=1. HSI quality/health prechecks flag none of
   these as HSI-severity (actions items are all MT4-scope + concentration + info).
5. Dashboard HSI `ageHours` 12.67 at precheck time is post-close staleness (last
   decision run 07:45Z, market shut HKT 15:45) — expected overnight, quality still
   `trusted`, reachable pass. No repush warranted (repushing identical data would
   not add information; trigger "dashboard stale" means unreachable/failing, not
   post-close age).

## Fix attempts (allowlist only — 0 risky applied, cap 3 untouched)

| id | risk | status | before → after / verification |
|---|---|---|---|
| hsi.rebuild-state | safe | skipped (no-op, verified) 00:44Z | before: orphans `{}` empty, 0 open positions, journal (58 rows) matches health + pnl log. No missing/stale state → no rebuild |
| hsi.repush | safe | skipped (no-op, verified) 00:44Z | before: dashboard hsi reachable, quality `trusted`, push-hsi landed 03:35 (3188 trades). Post-close age 12.67h is expected, not a staleness failure → no repush |
| hsi.band-nudge | risky | skipped | trigger needs degenerate distribution ≥5 sessions + backtest support; today 26 HOLD / 2 gated PUT with full band compliance — not degenerate |
| hsi.threshold-change | manual_only | not triggered | no change proposed or warranted (band respected 26/26) |

## Pending approvals

None. No HSI trigger fired; precheck approvals/executions both empty; other systems'
carryovers belong to their own briefs and are not re-proposed here.

## Verdict

- status: **ok** · behavior_status: **ok** — every HSI check passes, settlement fully
  verified (cadence, band, completeness, fills-match-gated, journal/state match,
  push landed, briefs emitted, logs clean, late pipeline green, executor alive).
- Book flat (0 open, orphans empty); day closed -HKD 16 on the explore sleeve;
  next window Tue 09:35 HKT (time-window hard block active at close).
