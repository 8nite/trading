---
title: Paper-realism fixes 2026-09-25 (depth gate, sub-tick drop, bulk gas persist)
date_modified: 2026-09-25
tags: [paper-trading, realism, fills, depth, gas, clob]
status: active
related: [INDEX, fixes-2026-09-19, equity-audit-2026-09-22]
---

# Paper-realism fixes — 2026-09-25 (v4.20-paper-realism)

Prompted by order-history audit ("cheated or real-tradable?"): 49,604 fills
traced, ledger exact, but 3 paper gaps overstated P&L. Fixed in order:

## 1. Bulk snapshot dropped `gas_usd` (audit-trail leak)

`save_broker_snapshot` bulk INSERT omitted `gas_usd` (single-row
`record_fill` had it). In-memory ledger charged $0.006/order, but every
bulk-flushed fill persisted gas=0 — DB sums showed $0 gas, restart audit
could not reconcile per-fill costs.
Fix: `engine/storage.py` bulk INSERT now carries `gas_usd`
(9-value tuple). Test: `tests/test_paper_realism.py::TestBulkSnapshotPersistsGas`.

## 2. Sub-tick 0¢ levels → free shares

`parse_book` kept levels rounding to 0¢ (e.g. 0.004 → 0). 8 live fills at
price_cents=0 (80 shares, limit 1¢ filled at 0) — free lottery tickets.
Fix: `polymarket_fetcher/clobclient.py` drops levels with price <1, >99,
or size ≤0. Empty side → best=None → taker REJECTs (correct: no quote).
Test expectation updated: 0.995→100¢ is off-tick, dropped
(`test_market_data.py::test_extreme_decimal_prices_round_to_true_cents`).

## 3. Taker depth gate (the 1¢ lottery)

5,185 fills ≤5¢ (45k shares) all guaranteed, no depth check. Real 5m books
rarely rest 10–15 sh at 1¢.
Fix: `_default_quote_provider` now surfaces `bid_size`/`ask_size` (touch
level sizes, top-2 fallback); `PaperBroker.submit` TAKER rejects when
`size > touch depth` with REJECT tape. Missing sizes (legacy tests) =
unlimited, so old tests stay green. Resting-maker path untouched (already
conservative: fills at own limit, not touch).
Tests: `TestTakerDepthGate` (reject beyond / allow within / allow missing).

## Deploy

`v4.20-paper-realism` (`sha256:d0c42827…`): 533 passed (full suite),
yaml tag bumped + applied, rollout 1/1. Live equity preserved
($23,149, cash $23,086) — restart recovery intact.

## NOT fixed (infra, not code)

- Tick latency median 10–27s on saturated node (persist 8–12s on Vultr
  block storage). Needs node move / faster disk, not another code pass.
- Real-money CLOB executor: no wallet/keys/signer wired. Paper sizes
  (5–15 sh) and 60¢ cap are live-shaped, but do NOT point this at real
  funds without executor + depth-walk + geo-egress work.

## Follow-up 2026-09-25 (v4.21-tick-lock, v4.22-live-shadow)

- `save_broker_snapshot` held `broker._lock` across 50k+ order/fill dict
  copies → strategy tick starved for seconds. Now grabs list refs under
  lock, builds dicts outside (fills append-only = exact; order status
  races converge next drain via idempotent rewrites). `engine/storage.py`.
- `persist_mark_ms` measured from the risk timer (`_t`), double-counting
  risk_evaluate (~12s phantom). Now measured from `stage_t0`
  (`engine/appwiring.py`). Live persist_mark dropped 12s → 0.0.
- Tick throttle 1s → 5s (`ENGINE_TICK_MS=5000` in k8s yaml): maker is off,
  windows are 5m/15m, CLOB refreshes ~2s — 5x fewer strategy/match/writer
  passes. Median latency 17.6s → ~9–12s; residual is wall-clock
  descheduling on the 89%-CPU single node (this pod top consumer ~600m),
  not Python compute (strategy 0.3ms / model ≤7ms when scheduled).
  Infra move is the remaining lever — no further code pass planned.
- Live executor seam: `engine/live_exec.py` `LiveExecutor` (disabled by
  default, `send()` refuses, `shadow()` logs would-be orders, `_send`
  unimplemented). No keys/signing/network — real execution needs key
  management + depth-walk + operator approval, explicitly NOT started.
