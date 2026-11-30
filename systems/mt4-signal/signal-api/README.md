# signal-api

`signal-api` is the central strategy engine in the MT4 workflow:

1. A lightweight MT4 collector EA uploads closed bars.
2. `signal-api` stores bars, scans `signal-api/strategy/` for one Pine file per symbol, maps the selected Pine inputs into the backend S&R breakout engine, and emits signals.
3. An MT4 executor EA polls signals, places or closes the order locally, and acknowledges consumption.

The API never executes trades itself. It only publishes `OPEN` or `CLOSE` instructions for the MT4 executor to act on.

## Flow

```text
MT4 bar collector -> signal-api strategy engine -> MT4 executor
```

## Endpoints

All protected endpoints require `X-API-Key`.

### `POST /api/v1/bars/ingest`

Publisher-only. Stores closed bars and runs the strategy engine on the uploaded series.
`feed_id` is accepted as metadata, but bar storage and strategy calculation are keyed by `symbol + timeframe`.

If a symbol is enabled only for collector ingest (via `COLLECTOR_INSTRUMENTS`) and not in live `INSTRUMENTS`, bars are stored but strategy signal generation is skipped (`live_strategy_enabled=false` in response). This keeps backtest/chart data flowing without enabling live trading on that symbol.

Example body:

```json
{
  "strategy_id": "sr-breakout-v1",
  "feed_id": "demo-server-xauusd",
  "collector_id": "xauusd-collector-01",
  "symbol": "XAUUSD",
  "timeframe": "M1",
  "point_size": 0.01,
  "digits": 2,
  "bars": [
    {
      "open_time": "2026-03-26T13:35:00Z",
      "open": 3020.10,
      "high": 3020.40,
      "low": 3019.90,
      "close": 3020.25,
      "volume": 123
    }
  ]
}
```

Response shape:

```json
{
  "success": true,
  "ingested": {
    "received": 1,
    "inserted": 1,
    "updated": 0
  },
  "signals": {
    "live_strategy_enabled": true,
    "generated_total": 4,
    "newly_published": 1,
    "duplicate_skipped": 3,
    "items": []
  }
}
```

`generated_total` is the number of strategy signals found when rescanning the uploaded series.
`newly_published` is the number of brand-new signals created in this request after deduplication.

### `GET /api/v1/bars/history`

Publisher/admin debug endpoint for recent stored bars.

Example:

```text
GET /api/v1/bars/history?symbol=XAUUSD&timeframe=M1&limit=50
```

### `GET /api/v1/instruments`

Role-aware instrument list used by MT4 EAs.

- Publisher key default scope: `collector`
- Consumer key default scope: `live`
- Optional query: `scope=collector|live`

Example:

```text
GET /api/v1/instruments?scope=collector
```

### `GET /api/v1/signals/poll`

Consumer-only. Returns the latest unacknowledged, non-expired signal that matches the filters.

Example:

```text
GET /api/v1/signals/poll?consumer_id=executor-live-01&symbol=XAUUSD&timeframe=M1&strategy_id=sr-breakout-v1&max_age_seconds=300
```

Response when a signal is available:

```json
{
  "success": true,
  "found": true,
  "signal": {
    "id": "sig_20260326T133600_abc123",
    "strategy_id": "sr-breakout-v1",
    "source": "api-strategy-engine",
    "action": "OPEN",
    "symbol": "XAUUSD",
    "timeframe": "M1",
    "direction": "LONG",
    "entry_price": 3020.5,
    "stop_loss": 3018.5,
    "take_profit": 3025.5
  }
}
```

Response when nothing matches:

```json
{
  "success": true,
  "found": false,
  "signal": null
}
```

### `POST /api/v1/signals/ack`

Consumer-only. Marks a signal as consumed for one executor.

```json
{
  "signal_id": "sig_20260326T133600_abc123",
  "consumer_id": "executor-live-01",
  "order_ticket": "123456",
  "note": "placed successfully"
}
```

### `POST /api/v1/positions/sync`

Consumer-only. Syncs MT4 executor position state back into `signal-api`.

```json
{
  "consumer_id": "executor-live-01",
  "positions": [
    {
      "ticket": "123456",
      "symbol": "XAUUSD",
      "direction": "LONG",
      "open_time": "2026-03-26T13:36:00Z",
      "open_price": 3020.5,
      "stop_loss": 3018.5,
      "take_profit": 3025.5,
      "lots": 0.01,
      "profit": 0,
      "commission": 0,
      "swap": 0,
      "status": "OPEN"
    }
  ]
}
```

### `GET /api/v1/positions`

Publisher/admin debug endpoint for latest executor position snapshots.

### `POST /api/v1/signals/cancel`

Publisher-only. Cancels a signal before the executor uses it.

```json
{
  "signal_id": "sig_20260326T133600_abc123",
  "reason": "false breakout"
}
```

### `GET /api/v1/signals/history`

Publisher/admin debug endpoint for recent signal history.
Supports `status=ACTIVE`, `status=EXPIRED`, or `status=CANCELLED`.

### `POST /api/v1/signals`

Still supported for manual or fallback direct signal publishing, but no longer the preferred producer flow.

`action` defaults to `OPEN`.

Use `OPEN` to instruct the executor to place a new trade:

```json
{
  "strategy_id": "sr-breakout-v1",
  "source": "manual-live-test",
  "action": "OPEN",
  "symbol": "XAUUSD",
  "timeframe": "M1",
  "direction": "LONG",
  "signal_time": "2026-04-07T00:35:11Z",
  "entry_price": 4661.10,
  "stop_loss": 4650.00,
  "take_profit": 4670.00
}
```

Use `CLOSE` to instruct the executor to close managed positions for one instrument. `direction` is optional; omit it to close all managed positions for that symbol, or set `LONG` / `SHORT` to close only one side.

```json
{
  "strategy_id": "sr-breakout-v1",
  "source": "manual-live-test",
  "action": "CLOSE",
  "symbol": "XAUUSD",
  "timeframe": "M1",
  "signal_time": "2026-04-07T00:45:00Z",
  "direction": "LONG"
}
```

### `GET /healthz` and `GET /readyz`

Unauthenticated health endpoints for Kubernetes probes.
`/healthz` store stats report unexpired signals as `signals_active` and expose expired-but-unconsumed signals as `signals_expired`.
It also exposes runtime observability for MT4 operations:

- latest stored `M1` bar time per symbol
- per-symbol bar staleness in seconds
- latest collector log heartbeat
- latest executor log heartbeat

That makes it possible to tell from the API side whether:

- the bar collector is still feeding fresh market data
- the executor is still polling normally
- the system is up but unable to trade because the bar feed is stale

## Strategy Engine

`signal-api` now loads its runtime strategy settings from the flat strategy directory:

- [strategy/BTCUSD_v2026-03-28-momentum-regime.pine](/home/herbert/signal-algo-trade/signal-api/strategy/BTCUSD_v2026-03-28-momentum-regime.pine)
- [strategy/USDINDEX_v2026-03-29-close-acceptance.pine](/home/herbert/signal-algo-trade/signal-api/strategy/USDINDEX_v2026-03-29-close-acceptance.pine)
- [strategy/WTI_v2026-04-02-placeholder.pine](/home/herbert/signal-algo-trade/signal-api/strategy/WTI_v2026-04-02-placeholder.pine)
- [strategy/XAUUSD_v2026-03-25-best.pine](/home/herbert/signal-algo-trade/signal-api/strategy/XAUUSD_v2026-03-25-best.pine)

`BTCUSD` is included in the local strategy set for end-to-end system testing. Strategy regime gating and production promotion remain a separate decision.
`WTI` and `USDINDEX` are currently placeholder-backed entries for system validation, so their live signal quality is not yet the promotion target.

Filename rule:

- one `.pine` file per symbol in `signal-api/strategy/`
- format: `SYMBOL_vYYYY-MM-DD-label.pine`
- the suffix is only for human version tracking
- runtime selection uses the `SYMBOL` prefix
- if more than one file matches `SYMBOL*.pine`, `signal-api` logs a warning and uses the lexicographically last filename

The backend engine uses the selected Pine release as the strategy artifact for signal generation from ingested MT4 bar data. The Go engine currently applies the Pine inputs for:

- time-weighted zone detection from recent `M1` bars
- breakout only on close outside the zone
- confirmation-bar counting
- breakout margin clearance in bucket units
- fakeout cooldown by overlapping zone
- optional retest entry
- stop loss on the opposite side of the broken zone
- TP from the next qualifying zone or minimum risk/reward fallback
- session, breakout-distance, entry-gap, and stop-width filters

The executor EA does not calculate the strategy. It only polls for active signals and executes orders when `signal-api` has published one.

## Local run

```bash
cd signal-api
export PUBLISHER_API_KEY=publisher-dev-key
export CONSUMER_API_KEY=consumer-dev-key
export STRATEGY_DIR=strategy
export INSTRUMENTS=XAUUSD
export COLLECTOR_INSTRUMENTS=XAUUSD,BTCUSD,USDINDEX,US50,WTI
go run ./cmd/signal-api
```

## Persistence

Bars and signals are stored in one append-only JSONL file. The Kubernetes deployment mounts `/data` on a PVC, so the service can restart without losing bar history, generated signals, or acknowledgements.

## Recent changes

### 2026-08-21: pre-trade risk gate (`internal/riskgate`)

New Go package implementing a pre-trade risk gate on published signals:

- 7 checks producing 9 denial codes.
- `TradingState` of `ACTIVE` / `REDUCING` / `HALTED` with hot-reload; HALTED denies new entries and allows closes only.
- `CLOSE` signals are exempt from rate / daily / duplicate checks so positions can always be reduced.
- Gated by `RISK_GATE_ENABLED` (default **OFF**); when off the gate is not invoked and behavior is unchanged.
- `/healthz` now surfaces `trading_state`.

Deployed as image tag `signal-api:mt4-riskgate-20260821` in namespace `algotrade`, with the gate OFF.

Tests: `go test ./internal/riskgate/` (30+ tests).
