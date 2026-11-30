---
title: MT4 Executor EA (SignalExecutor)
date_modified: 2026-06-02
tags:
  - mt4
  - live-ops
  - architecture
  - executor
aliases:
  - SignalExecutor EA
  - MT4 Executor
---

# MT4 Executor EA (SignalExecutor)

The `SignalExecutor.mq4` EA is the live trade placement component. It does **not** calculate strategy logic locally — all decisions come from `signal-api`.

> [!info] Source file
> `releases/mt4/executor-ea/releases/SignalExecutor.mq4`
> Current version: **2.08** (2026-06-02)

## Execution Loop

1. On init: call `GET /api/v1/config` to load EA parameters (lots, slippage, magic number, intervals)
2. On init and on every instrument refresh: `PostAllSymbolSpecs()` — POSTs each symbol's contract spec (tick_size, tick_value, min_lot, max_lot, lot_step) to `POST /api/v1/symbol-spec`
3. On every `OnTimer` tick:
   - Call `GET /api/v1/signals/poll?consumer_id=<ea_id>&symbol=<symbol>`
   - If `found=true`: place MT4 market order at `signal.entry_price` with `signal.suggested_lots` (if set) or `cfg.lots` (fallback)
   - After order placement: call `POST /api/v1/signals/ack` with `signal_id` + `consumer_id`
4. Periodically: call `POST /api/v1/positions/sync` (now always includes `balance` + `equity`) to keep broker state current in `signal-api`

## Lot Sizing (v2.08+)

- EA **prefers** `signal.suggested_lots` (server-computed, risk-based) over `cfg.lots` (legacy fixed).
- Server computes `suggested_lots = (balance * 1%) / risk_per_lot`, clamped to broker min/max/step.
- Falls back to `cfg.lots` (current default 0.07) when signal has no `suggested_lots` (e.g. balance/specs unavailable, or pre-v2.08 signal).
- No defense in depth — the server is the single source of truth. The server uses the same `AccountBalance()` figure the EA uses (it syncs from the same `/api/v1/positions/sync` call).
- Server logs a warning when consumer balance is older than 5 minutes (stale-but-usable policy).

## Key Parameters (from `/api/v1/config`)

| Field | Default | Notes |
|---|---|---|
| `lots` | 0.01 | Fallback lot size (used when `signal.suggested_lots` is null) |
| `slippage` | 10 | MT4 slippage ticks |
| `magic_number` | 26032601 | Identifies EA-managed orders |
| `one_trade_at_a_time` | true | Blocks new signal if position open |
| `max_risk_pct_of_balance` | 1.0% | Position size cap (re-applied client-side as belt-and-suspenders; server already enforces) |
| `poll_interval_seconds` | 5 | Signal polling cadence |
| `sync_interval_seconds` | 15 | Position sync cadence (always sends balance/equity, even with 0 positions) |
| `close_non_managed_orders` | true | Auto-close non-magic orders |

## Lot Sizing Incidents

### 2026-04-10 — Placeholder WTI at broker min lot

> [!warning]
> Placeholder WTI strategy generated a real signal. MT4 placed ticket `246816450` for WTI long at **lot 0.10** (broker minimum), not the configured `0.01`. Root cause: placeholder symbols were in `INSTRUMENTS`. Fix: `INSTRUMENTS=XAUUSD` locked, WTI/BTCUSD/USDINDEX excluded from live scope.

### 2026-06-01 — 0.10 lots blocked WTI under 1% risk cap

> [!warning]
> After `cfg.lots=0.10` was active since 2026-05-01, the account balance ($6,498) was no longer large enough to support 0.10 lots on WTI under the 1% risk cap (risk_per_lot=$87.70 > 1% cap=$64.98). All WTI signals since ~2026-05-25 were silently rejected. **Immediate fix (2026-06-01):** `cfg.lots=0.07` (70% of original). **Long-term fix (2026-06-02):** server-computed `suggested_lots` per [[ea-risk-cap-wti-block-2026-06-02]].

## Authentication

- Uses **Consumer API Key** (`X-API-Key` header) for all poll/ack/sync/symbol-spec calls
- Config endpoint also accepts consumer key

## Health Signal

`GET /healthz` on `signal-api` includes:
```json
"agents": {
  "executor": { "source": "SignalExecutor", "healthy": true/false, "age_seconds": N }
}
```
Staleness threshold is 15 minutes. If executor hasn't logged in 15min, health check flags it.

## Related Notes

- [[Algo-Trading-Architecture]] — full system overview
- [[SignalExecutor-Workflow]] — live ops and incident record
- [[Troubleshooting-and-Known-Issues]] — known bugs and fixes
- [[ea-risk-cap-wti-block-2026-06-02]] — 2026-06-01 incident and server-side fix
- [[dynamic-lot-sizing-2026-06-02]] — design doc for `suggested_lots` + `symbol_spec` (TBD: write after deploy)
