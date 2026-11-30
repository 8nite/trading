---
title: FM2 core harness readiness — clock, fills, margin, and schema gate
date_modified: 2026-08-31
tags: [fm2, fund-manager, core-sleeve, backtest, harness, mongo-safety, core-state]
status: active
related: [fm-m3-calibration-sweeps-2026-08-27, fm2-baseline-report, mission-trading-systems-2026-08-22]
---

# FM2 core harness readiness

The bounded `fm2-core-harness-readiness` feature completed the VAL-CORE-011
feature completed the VAL-CORE-011
capability gate without launching the standard-window campaign. The final
scratch run used `mission_fm2_core_capability_12_20260831`; its JSON, Markdown,
and raw stdout/stderr are under
`artifacts/backtests/fm2/core-capability/core-capability-20260831.{json,md,raw.txt}`.
Standalone protected-sentinel snapshots are under
`artifacts/backtests/fm2/safety-snapshots/{pre,post}/core-capability-20260831.txt`.
## Harness behavior proven

- `inject.set_sim_date()` advances the simulator and freezes the execution
  modules at 13:00 ET, with DST-aware UTC conversion. Core SPX regime reads
  exclude the current incomplete session. The final smoke recorded
  `2026-09-03 13:00:00 EDT`, with current `^GSPC` close `5297.0` excluded and
  prior completed close `5296.0` used.
- Calendar inputs now resolve to explicit `{date, close}` rows. Weekends and
  US-equity full holidays are excluded, recurring early closes are 13:00 ET,
  and a bare date string passed directly to the production session normalizer
  fails closed rather than fabricating a 16:00 ET close.
- `SimulatedBroker` fills reachable next-bar limits only, applies bounded
  0.1% adverse slippage, supports additive buys, partial/cancelled/fill
  reconciliation, rejected and expired orders, cumulative stale reports,
  margin buying power, debit repayment, and 6.25% ACT/365 financing over
  calendar-day gaps including weekends and holidays.
- Scratch `core_state` validation checked every persisted document against the
  VAL-CORE-009 fields, types, enums, UTC timestamps, and nonnegative numeric
  rules. The final run reported `checked=1`, `invalid=0`; confirmed fields and
  `last_rebalance` survived deferred/degraded refreshes.

## Validation and safety

- Focused backtest capability tests: `10 passed, 2 warnings`.
- Full backtest suite: `150 passed, 4 warnings`.
- Full strict FM suite: `709 passed, 2 skipped, 7 subtests passed, 5 warnings`.
- Disabled `CORE_TARGET_PCT` metamorphic control at `0.50/0.60/0.70` produced
  identical normalized legacy outputs and zero core orders, intents, or state
  side effects.
- Protected sentinel counts stayed `753/753/753` for
  `bt_daylog/bt_checkpoint/bt_equity_curve`, `orders=1400`, and
  `signals=1805`. The default database read-only probe was unchanged and the
  artifact serialization audit is `OVERLAPS: 0`.

## Persistence compatibility note

The production core ownership upsert keeps immutable identity fields in
`$setOnInsert` and uses atomic `$max/$min` quantity updates for real Mongo.
The legacy/non-atomic fallback writes the already-reconciled resulting
quantity with `$set` under the process fill lock. This avoids Mongo
`ConflictingUpdateOperators` while preserving the monotonic atomic path; the
strict FM suite covers the fallback with mocked collections.

The capability run is readiness evidence only. No core-on full-window A/B leg,
campaign winner, live flag change, or live order was performed.
