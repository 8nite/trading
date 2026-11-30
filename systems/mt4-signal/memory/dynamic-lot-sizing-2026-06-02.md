---
title: Dynamic Lot Sizing (suggested_lots + symbol_spec)
date_modified: 2026-06-02
tags:
  - architecture
  - algo-trading
  - live-ops
  - risk
  - mt4
aliases:
  - Dynamic Lot Sizing
  - suggested_lots
  - symbol_spec
  - Dynamic Risk Sizing
---

# Dynamic Lot Sizing (2026-06-02)

Replaces the EA's fixed `cfg.lots` with a **server-computed** lot size that respects the 1% risk cap relative to the live account balance. Implemented as a single source of truth on `signal-api`; the EA trusts the server and uses the value verbatim (clamped only to broker min/max/step for safety).

## Why

The EA was rejecting WTI signals because `cfg.lots=0.10` × WTI risk_per_lot ($87.70) > 1% cap of balance ($64.98). Lowering `cfg.lots` to a flat 0.07 fixed the immediate blocker but kept the brittleness: any time the broker minimum lot, the symbol, or the SL distance changes, the EA has to be re-tuned.

Dynamic sizing makes the broker/symbol/balance triangle invisible to the EA. The server has all the inputs (balance from `/positions/sync`, contract spec from `/symbol-spec`, SL from the signal) and computes the right number once, per signal, at publish time.

## Design Decisions (2026-06-01)

| Decision | Choice | Rationale |
|---|---|---|
| Contract specs source | **New endpoint `POST /api/v1/symbol-spec`** (EA posts broker-supplied tick_size/tick_value/min_lot/max_lot/lot_step) | Real-time per-broker accuracy; no drift from hardcoded tables; same broker can have different specs across account types |
| Stale balance | **Use last known balance, log warning when > 5 min** | Pragmatic; most staleness is benign (just delayed `/positions/sync`); rejecting on staleness would block more signals than it would protect |
| Defense in depth | **No — EA trusts server's `suggested_lots`** | Server has same `AccountBalance()` data (it's the EA's own `/positions/sync`); redundant check would only re-reject what the server already sized |
| Where to compute | **At signal publish time** (in `handlePublishSignal` + `handleIngestBars`) | Engine knows SL/entry; poll-time would lose broker specs (EA hasn't POSTed yet) |
| Lot-step rounding | **Floor (never round up)** | Rounding up could push risk over cap by a fraction of a tick |
| EA fallback | **`cfg.lots` used only when `signal.suggested_lots` is null/zero** | Preserves behavior for legacy signals; lets us ship the server side first without breaking the EA |
| Min-lot clamp | **Clamp to broker min (not zero)** | If suggested < min, use min — broker would reject zero lots anyway |
| Precision | **8 decimal places** | Enough for all lot steps; strips FP noise |

## Math

```
risk_cap       = balance * max_risk_pct / 100     (e.g. 6498 * 1.0 / 100 = 64.98)
sl_distance    = |entry - stop_loss|              (e.g. |91.601 - 92.478| = 0.877)
risk_per_lot   = (sl_distance / tick_size) * tick_value   (e.g. 0.877/0.01 * 1.0 = 87.70)
suggested_raw  = risk_cap / risk_per_lot          (e.g. 64.98 / 87.70 = 0.7410)
suggested      = clamp(suggested_raw, min_lot, max_lot)   (e.g. min(0.7410, 10) = 0.7410)
suggested      = floor((suggested - min_lot) / lot_step) * lot_step + min_lot   (0.74)
```

## Architecture

```
┌──────────────┐  POST /api/v1/positions/sync  ┌──────────────┐
│ MT4 Executor │  ─────────────────────────► │              │
│  SignalExec  │                              │              │
│              │  POST /api/v1/symbol-spec    │              │
│  (v2.08)     │  ─────────────────────────► │  signal-api  │
│              │                              │              │
│              │  GET /api/v1/signals/poll    │              │
│              │  ◄───────── suggested_lots   │              │
└──────────────┘                              └──────────────┘
                                                       ▲
                                                       │ Sends bars
                                                ┌──────────────┐
                                                │ MT4 Publisher│
                                                └──────────────┘
```

## Server Flow

1. **EA OnInit / 5min refresh:** `POST /api/v1/symbol-spec` for each instrument (WTI: tick_size=0.01, tick_value=$1.00, min_lot=0.01, max_lot=10.0, lot_step=0.01).
2. **EA every 15s:** `POST /api/v1/positions/sync` with `balance` + `equity` + positions array. Server stores in `consumerBalance[consumer_id]`.
3. **Engine / publisher:** New signal lands in `handlePublishSignal` or `handleIngestBars`.
4. **Server:** `computeSuggestedLots(consumer_id, symbol, entry, sl)` reads:
   - `GetSymbolSpec(symbol)` → contract spec
   - `GetConsumerBalance(consumer_id)` → latest balance (warns if > 5min old)
5. **Server:** Sets `Signal.SuggestedLots` to clamped/floored value, then publishes.
6. **EA:** `GET /api/v1/signals/poll` returns signal with `suggested_lots` field. EA uses it directly in `ResolveOrderLots`, falling back to `cfg.lots` only if absent.

## Failure Modes

| Condition | Server behavior | EA behavior |
|---|---|---|
| No `symbol_spec` for symbol | `suggested_lots` left nil; signal still published | Uses `cfg.lots` (0.07) — same as today |
| Stale balance (> 5 min) | Uses last known balance, logs warning | Unchanged |
| `risk_per_lot` = 0 (bad tick spec) | `suggested_lots` left nil | Uses `cfg.lots` (0.07) |
| Suggested < `min_lot` | Clamps up to `min_lot` | EA re-clamps to broker min via existing logic |
| Suggested > `max_lot` | Clamps down to `max_lot` | EA re-clamps to broker max |
| Zero balance in sync | Doesn't clobber existing balance in store | Server still computes against last known good balance |
| EA's `AccountBalance()` differs from server's last-sync'd balance by a lot | Server uses the synced value | EA's own risk check (`g_cfgMaxRiskPct`) re-validates as belt-and-suspenders (was already there pre-change) |

## Tests

8 new tests in `internal/api/server_test.go`:

- `TestSymbolSpecEndpointAcceptsValidPayload` — 201 on valid spec
- `TestSymbolSpecEndpointRejectsZeroTickSize` — 400 on `tick_size=0`
- `TestPositionSyncCapturesBalance` — balance is stored
- `TestPositionSyncZeroBalanceDoesNotClobberExisting` — zero doesn't clobber
- `TestSuggestedLotsComputedAtPublish` — publisher API: $6498 balance, WTI spec, SL $0.877 → 0.74 lots
- `TestSuggestedLotsClampedToMinLot` — tiny balance: raw=0.001, clamps to 0.01
- `TestSuggestedLotsSkippedWhenNoSymbolSpec` — no spec → nil
- `TestSuggestedLotsPublisherOverride` — publisher sets `suggested_lots` directly → server respects it

Also fixed 3 pre-existing test failures in `internal/strategy/runtime/runtime_test.go` that pinned outdated strategy filenames (`XAUUSD_v2026-03-25-best.pine` → `XAUUSD_v2026-05-22-recalibrated.pine`; `BTCUSD_v2026-04-26-gate-pass.pine` → `BTCUSD_v2026-05-28-h1.pine`; BTC test now allows `TradeShorts=true` per new strategy).

**All packages green:** `internal/api`, `internal/risk`, `internal/store`, `internal/strategy/runtime`, `internal/strategy/srbreakout`.

## Rollout

1. **Immediate fix (DONE 2026-06-01):** `kubectl set env deployment/signal-api -n algotrade EA_LOTS=0.07`. Unblocks WTI trading.
2. **Server-side dynamic sizing (DONE 2026-06-02):** `signal-api` with new `suggested_lots` field, `symbol-spec` endpoint, balance capture in `/positions/sync`. No MT4 changes required for the server to start computing.
3. **EA v2.08 (DONE source, PENDING MT4 deploy):** `SignalExecutor.mq4` updated to post `symbol_spec`, send `balance`+`equity`, and prefer `signal.suggested_lots`. Must be manually recompiled in the MT4 terminal — out of band from this machine.
4. **Verification:** Next WTI signal after EA v2.08 deploy should:
   - Show `suggested_lots` in `/api/v1/signals/poll` response
   - Show EA log line "PostSymbolSpec ok: WTI ..." in the daily trade monitor
   - Show EA placing ticket at server's lot, not 0.07

## Rollback

If anything goes wrong:
1. **Revert server image** to `registry.nexvision.cc/8nite/signal-api:20260519-engine-log-compact` (pre-change). All `suggested_lots` fields will go away; EA's `cfg.lots=0.07` is the immediate fallback.
2. **Don't push EA v2.08** to MT4 — leave the existing v2.07 running. The server's new fields are backward-compatible (null in old responses).
3. **If EA v2.08 is the failure:** revert to v2.07 in MT4.

## Related Notes

- [[ea-risk-cap-wti-block-2026-06-02]] — the immediate incident and `cfg.lots=0.07` fix
- [[MT4-Executor-EA]] — EA architecture, v2.08 changes
- [[Algo-Trading-Architecture]] — system overview
- [[SignalExecutor-Workflow]] — live ops
