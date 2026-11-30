---
date_modified: 2026-10-28
tags: [ai-team, hsi, nightly-brief, behavior-audit]
status: durable
related: ["[[hsi-options]]"]
---

# HSI Nightly Brief — 2026-10-28 (detail)

Nightly heal run ~20:41 EDT (2026-10-29T00:41Z). Trading date Wednesday
2026-10-28 (HKT Thursday 2026-10-29 08:41 at run time — past the 16:00 HKT
close, full session settled). Registry `registry.md` read first (binding).
Prechecks generated 2026-10-29T00:40Z: quality=`trusted` all 6 sources,
health=`ok` all 7, actions=5 items (none HSI-blocking), approvals readable
count=0, executions readable count=0 — no `error` keys, so no UNKNOWN sources
and nothing APPROVED-unexecuted to run. behavior_status=**ok**.

> Path note: the registry-assigned path `2026-10-28-nightly.md` was already
> written by tonight's MT4 nightly agent (its brief JSON points there). Per the
> 2026-10-16/10-27 precedent (`-nightly-fm.md` / `-nightly-hsi.md` suffixes),
> this HSI record lives at `2026-10-28-nightly-hsi.md` so neither durable record
> is destroyed. The brief JSON `memory_path` points here.

## 1. Expected vs actual per subsystem (registry §hsi + nightly late-pipeline)

| Check | Expected | Actual | Verdict |
|---|---|---|---|
| Decision runs (~28 in 09:30–16:00 HKT) | ~28 | 28 `kind:decision` rows, 01:01:43Z→07:46:18Z (09:01→15:46 HKT, open through closing-auction block) | PASS |
| Full 9-signal probs + weights per decision | every row | 28/28 carry full signal set (sampled final row: 10 signals + combine_mode/smoothing fields, direction HOLD weak-agreement) | PASS |
| No-trade band [0.47,0.53] respected | every HOLD in-band | 28/28 HOLD, final_prob 0.4974–0.5107, 0 out-of-band; 28 `skip` rows (NO_EDGE) consistent | PASS |
| Fired-but-unfilled | none | 0 `kind:signal` rows today (s1 silent, no s5 explore fires); nothing to fill | PASS |
| Positions / book | flat or exempt carry | Overnight 23250C carry closed 02:00Z broker-confirmed; book FLAT (precheck + snapshot both 0 open) | PASS |
| push-hsi 03:35 | landed | log mtime 03:35 EDT; tail `4032 trades / 2 state / 400 iv / 400 sentiment` | PASS |
| hsi-cron exit | OK | TRADING CRON END 03:46:19 EDT `signal_exit=0`; only expected `time_window_blocked` warning at 15:46 HKT closing auction | PASS |
| hsi.log errors today | 0 | 0 lines dated 2026-10-28 matching ERROR/Traceback (203 total hits all older, e.g. 10-20 `hsi_history_stale`) | PASS |
| State sidecars | fresh vs journal | intermarket_cache + orphans refreshed 10-28 03:45–03:46 EDT; 06-11/08-17 position files are settled/expired legs, journal is source of truth | PASS |
| Dashboard quality/health (hsi) | trusted / ok | quality hsi pass (fired-filled, positions plausible, pnl finite); health ok (16 trades/30d, 0 open) | PASS |
| Infra (registry §infra) | 0 unexpected restarts | algotrade 0 restarts; trading ns `polymarket-7456856b49-nn6d6` restarts=1 lastTerm=Completed (benign completed sidecar, same as MT4 nightly noted) | PASS w/ note |
| Approval executor | alive, no skip streak | Ran 10:15 + 20:15 EDT today (`mt4.spx-rollback-2026-10-28`, `mt4.ai-team-script-noise-2026-10-28` consumed as needs-agent); no `dashboard unreachable` skip today | PASS |
| Cron harness | briefs/decisions emit | hsi decision rows + hsi-cron/pnl/monitor all OK; ai-team-cron.log chronic `command not found` lines already filed as proposal by MT4 nightly, NOT duplicated | PASS w/ note (carried proposal) |

## Late-pipeline verification (all Wed ET)

- **fund-manager**: eod snapshot flushed (equity $96,515.84 −$162.47) ✓;
  black-swan scan clean ✓; sleeve engine exited 124 non-fatal (FM-owned, in FM
  nightly scope) ✓; intraday 17:00/18:00/19:00 snapshots clean, order sync
  0/0/0, no stop violations ✓; push-stocks 19:00 landed (2026-10-28, 200
  stocks, 4 quotes) ✓.
- **mt4**: per MT4 nightly — day settled (4/4 acked, realized +113.64, 1 fresh
  OPEN), engine healthy; social-signals ECON BLACKOUT (FOMC 10-28 ±24h,
  expected idle) ✓; pull-social 403-retry noise benign ✓.
- **hsi**: push-hsi 03:35 landed ✓; 28/28 HOLD in-band ✓; fired-but-unfilled:
  none (0 signals fired) ✓; carry closed +7 HKD, book flat ✓.

## 2. What went wrong today

Nothing in HSI scope. Full-day arc:

1. **Clean HOLD session.** All 28 decisions HOLD inside the band
   (0.4974–0.5107; mild afternoon firming 0.508–0.5107 on futures prob_up
   0.60 with cash +0.31% gap — still well in-band). 28 NO_EDGE skips; system
   correctly sat out. s1_control silent (watch-explore: s1 0 fills drought
   continues); s5 fired nothing today.
2. **Overnight carry resolved profitably.** 23250C (entry 190, entered 10-27
   07:16Z post-sweep under entry-day exemption): 01:00Z monitor HOLD +7.4%,
   01:15/01:30 CLOSE_DEFERRED (pre_open illiquid — correct deferral), 01:45Z
   CLOSE_GIVEBACK order 8519297 (peak +7.4% gave back 50% ≥ 40%, price 197),
   02:00Z broker-confirmed CLOSED. Realized **+7 HKD (+3.7%)**. Book flat since.
3. **Explore budget steady.** watch-explore HOLD, budget 3→3, 5-session s5 avg
   1.00/day net +153 (n=6) — healthy, no throttle action.

## 3. Anomalies vs baseline

- Afternoon final_prob 0.508–0.5107 is firmer than yesterday's 0.4943–0.5073
  cluster but comfortably in-band — single-day shape, not degeneracy (no
  5-session pattern, no backtest support → no band action).
- Precheck `exposure-concentration` has no HSI leg today (book flat) —
  informational MT4/FM/Polymarket flags, out of HSI scope.
- ECON BLACKOUT ±24h around FOMC 10-28 14:00 ET suppressing social sentiment
  entries by design (not a pipeline failure).
- Alpaca SIP 403 → yfinance fallback lines in FM logs are steady-state
  (handled, out of HSI scope).

## 4. Fix attempts (allowlist §hsi + §infra + executions re-check)

| id | trigger | risk | action | status |
|---|---|---|---|---|
| hsi.executions-check | nightly re-check of APPROVED-but-unexecuted | safe | Read approvals + executions JSON: both readable, count=0, no `error`; nothing mechanically executable | skipped |
| hsi.rebuild-state | state stale vs journal >1 session | safe | Sidecars fresh (10-28 03:45 EDT); journal-state consistent | skipped |
| hsi.repush | dashboard hsi stale | safe | push-hsi 03:35 landed, dashboard age 12.7h, quality trusted | skipped |
| hsi.band-nudge | degenerate distribution ≥5 sessions | risky | Single full-HOLD day, in-band | skipped |
| hsi.threshold-change | weight/band change >0.02 | manual_only | No trigger; nothing proposed | skipped |
| infra.restart-forensics | new restart trading/algotrade | manual_only | algotrade 0; trading polymarket pod restart=1 lastTerm=Completed (benign, already classified by MT4 nightly) | skipped |

Risky budget used: 0/3. No state changed; no rollback needed.

## 5. Pending approvals

None. Queues readable and empty; no rejected item to avoid re-proposing.

## Bottom line

Textbook HOLD session that behaved exactly as designed: 28/28 in-band, control
silent, explore silent, yesterday's carry closed for +7 HKD via the giveback
guard, book flat, all pipes green, zero actionable restarts, executor alive,
approval queues empty.
