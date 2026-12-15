---
date_modified: 2026-12-15
tags: [hsi, bugs, fixes, health-check]
status: active
related: ["[[MEMORY]]", "[[hsi-health-check-2026-12-10]]", "[[hsi-construction-routing-2026-12-13]]", "[[sleeve-registry]]"]
---

# HSI health check + fix batch — 2026-12-15

Health at check time: live, crons green (signal/monitor/pnl/futures-poll
exit 0, zero error-level lines in cron/monitor/futures logs, OpenD +
SIMULATE account 9080221 reachable). 1 open position: s5 PUT
HK.HSI261224P22050000 x1 entry 188, bid 204 (+8.5%, giveback armed).
Dashboard `open_positions: 0 / age 19h` is expected lag (push-hsi runs
15:35 HKT; today's PUT opened 14:00 HKT, not yet pushed), not a fault.
Lifetime journal P&L (59 closes with realized): −10,953 HKD
(s5 −8,868/48, s1 +205/2). December alone −9,181, dominated by the
2026-12-11 identity-clobber CALL (−6,650, fixed 12-13) and a −41.8%
STOP fill (−3,050, slippage tail already quantified 12-13). Full suite
after fixes: 155 passed.

## Fixed

- `watch_explore.decide()`: bleed guard (the 12-14 watcher smell,
  [[hsi-construction-routing-2026-12-13]]). Window s5 net < 0 with
  n≥3 closes now steps budget DOWN 1/day before any step-up is
  considered; step-up therefore requires net ≥ 0. Previously budget
  pinned at 3 through a −9,181 HKD December window with the −20,000
  floor as the only brake. Regression test
  `test_negative_window_steps_down_never_up`.
- `watch_explore.main()`: `--apply` now refreshes `explore_budget.json`
  metrics even on HOLD. The file had sat at 2026-11-20 metrics
  (s5_net +259) for 25 days while the real window ran −5,750 — stale
  state masquerading as current. Verified live: file now carries
  2026-12-15 metrics (net −5,750, n=2 — thin-evidence guard correctly
  does not step down yet).
- `run_signal.py` skip taxonomy: `MIROFISH_BLOCK` now requires
  `direction != "HOLD"`. HOLD (no-edge) runs on risk-off rehearsal days
  were labeled MIROFISH_BLOCK ahead of the NO_EDGE branch — 79
  mislabels since 2026-11-15, inflating gate statistics (the 12-13
  gate audit's "30% blocked" includes no-edge rows at decision level;
  directional rows there were unaffected). Event-block precedence
  preserved (`trade_blocked` + non-MiroFish reason still wins over
  NO_EDGE for event-forced HOLDs). History immutable by design.
- Two wall-clock time-bomb tests pinned: `test_underlying_stop_shadow`
  now passes `today=date(2026,12,14)` (DTE-urgency read the real
  calendar and fired from 12-15 on; passed on 12-13 only because real
  DTE was still 5), and VAL-HSI-018 pins `now_hkt`/`today` to
  2026-09-22 10:00 HKT (a 15:xx HKT suite run hit CLOSE_EOD). Live
  monitor behavior was correct in both cases; only the tests were
  wrong. Suite is now green at any time of day.

## Judged, deliberately not changed

- **Conviction gate 0.15 stays.** s1 fired only twice lifetime
  (2026-11-04/05, conf 0.18/0.20, both won +205 HKD); the August
  conf≈0.04–0.07 fills (weighted mode) went 0/4. Relative+smoothing
  compresses final_prob (sd ≈0.02), so 0.15 correctly restricts s1 to
  aligned-regime days (~3 fire-days since Nov 1, matching the
  full_backtest relative rate). Lowering the gate to manufacture s1
  volume would trade the control arm's discipline for unproven weak
  signals; s5 already provides the learning flow. Revisit only with
  new backtest evidence at the live config (relative + smoothing —
  the 12-13 A/B backtest had no smoothing, a known live/backtest gap).
- **Model 28d AUC 0.492 "usable":** feeds only unscheduled s2/s4
  sleeves. Watch, not a fix (unchanged from 12-10).
- **Retrain cadence healthy:** weekly cron SKIPs inside the 14-day
  gate (2026-12-13 SKIP 6d); next retrain Sun 2026-12-20.

Rollback: revert the `decide()` bleed branch + HOLD-refresh in
`watch_explore.py`, the direction guard in `run_signal.py`, and the
two test pins — all single-hunk, no state migration (budget file
regenerates daily).
