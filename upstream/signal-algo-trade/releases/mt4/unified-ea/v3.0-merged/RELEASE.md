# SignalTrader v3.12 — Unified Collector + Executor EA

**Date:** 2026-09-02
**Current version:** v3.12 (bar-upload deadlock fix)
**Predecessors:** v3.11 (staleness clock-domain fix), v3.10 (drift & poll gates), v3.04 (synthesiser)

**Status:** Source complete, **awaiting MetaEditor compile + deploy on broker terminal**

## v3.12 changelog — bar-upload deadlock fix (iBars ceiling & synth-fill decoupling)

**Problem:** In v3.04–v3.11, `UploadLatestClosedBar()` checked `if (barCount > g_lastBarCount[idx])` to detect new bars. In MT4, once the chart buffer fills up to "Max bars in chart" (default 5000), `iBars()` stops increasing—new bars simply slide the history window. As a result:
1. Real closed bars were never uploaded once `iBars()` hit the ceiling (`barCount > g_lastBarCount` was false).
2. The fallback synthesiser required `latestClosed == g_lastUploaded[idx]`, which also failed because `latestClosed` had moved ahead in MT4 (`latestClosed > g_lastUploaded`).
3. Every live symbol permanently froze as soon as its chart reached max bars (XAUUSD, BTCUSD, USDINDEX, WTI, SPX500 all frozen on server).

**Fix:**
1. Check `if (latestClosed > g_lastUploaded[idx])` for the normal upload path (buffer-invariant open_time advancement).
2. Decouple synthesiser fallback so flat fills fire whenever `brokerNow >= synthAnchor + 90` without requiring strict `latestClosed == g_lastUploaded[idx]` equality.

---

## v3.04 changelog — bar-gap synthesiser

**Problem:** When MT4 receives no tick for a symbol during a minute (e.g. quiet
WTI period between trades), it doesn't generate an M1 bar for that minute at
all. The old detection `latestClosed == g_lastUploaded` treated this as "no new
bar" and skipped the minute entirely. Result: ~30% of M1 bars missing on
XAUUSD/WTI (density 66-79%), corrupting ATR calculations, price-confirmation
windows, and backtest fidelity.

**Fix:** Two-part change:
1. Added `g_lastBarCount[MAX_INSTRUMENTS]` to track `iBars()` per symbol.
   Detection now compares bar counts, not just open_times. When `iBars` has
   increased → normal upload path (with existing gap-detection backfill).
2. **Synthesiser path**: when `iBars` is stalled but broker time has advanced
   >=90s past the last uploaded bar, the EA posts **synthetic flat bars**
   (OHLC = previous bar's close, volume = 0) for each missed minute. Server
   upsert is idempotent so re-sends are safe. Strategies see a complete,
   gapless M1 series.

**Impact:** M1 bar density goes from ~70% (real ticks only) to near-100%
(synthetic fill for silent minutes). ATR and confirmation windows are no longer
corrupted by random gaps. Flat-bar minutes generate no S&R breakout signals
(no price movement → no zones formed).

## v3.03 changelog

**symbol-spec consumer_id removed.** Server uses strict JSON decoding
(DisallowUnknownFields) and 400s unknown fields, which silently broke
suggested_lots computation.

## v3.02 changelog

**Log timestamps were 7h behind UTC.** `BufferLog` used `TimeLocal()` (PC local
time, UTC-7) while the old EAs used `TimeCurrent()` (broker server time, UTC on
this broker). The server computes agent age from `logged_at`, so the live agent
showed `healthy=False` with age≈7h even though bars were fresh. Fix: use
`TimeCurrent()` like the old EAs. Server `/healthz` `runtime.agents.trader` now
reports `observed=True healthy=True`.

## v3.01 changelog (bug fixes from live deploy)

1. **Whitespace-tolerant JSON parsing.** The server emits *indented* JSON
   (`"symbols": [...]` with a space after the colon), but the parser (ported from
   the old EAs) searched for *compact* JSON (`"symbols":[...]`). Result: the
   instruments fetch failed every second ("Instrument response missing required
   fields"), no bars were ingested, and the EA hammered the server with 2 GET/s.
   Fixed `ExtractJsonArray` to skip whitespace/colons before `[`, and changed all
   `"success":true` / `"found":true` literal checks to `ExtractJsonString` calls
   (which already handles the space after the colon).

2. **Instrument-fetch failure backoff.** After a failed fetch, the EA now waits
   30s before retrying instead of retrying every second. Prevents the observed
   request storm when the response can't be parsed (or the server hiccups).

**v3.00 → v3.01:** bump `#property version` and `EA_VERSION` to `3.01`, recompile
in MetaEditor, detach + reattach the EA on the chart (MT4 does not hot-reload a
recompiled EA).

---

## What this is

A single MT4 EA that replaces both prior EAs. It collects M1 bars from MT4 and
POSTs them to signal-api; signal-api runs the strategy synchronously during
ingest and **returns any newly generated signals in the HTTP response**; the EA
parses them and executes immediately — **zero-latency signal delivery** without
any polling, WebSocket, or bridge.

## Why the merge is better than the bridge

The 2026-08-11 "push" project originally scoped a 3-phase webhook bridge
(EA hardening + Go WebSocket endpoint + Python sidecar). **Phase 2 and 3 are
cancelled** — the bar-ingest response at `signal-api/internal/api/server.go:411`
already carries `signals.items` in the HTTP body. Merging the collector into the
executor gives the EA direct access to this response. No new server endpoint,
no bridge service, no new failure point.

## Architecture

```
OnTimer (1s):
  1. Refresh instruments (5min):
     - GET /api/v1/instruments?scope=collector  → what to collect
     - GET /api/v1/instruments?scope=live       → what to trade (subset)
  2. For each collected symbol:
     a. Bootstrap historical bars on first observation (600 bars default)
     b. Detect new closed M1 bar → POST /api/v1/bars/ingest
     c. Parse response.signals.items → ExecuteSignal() (zero latency)
  3. MaybePollCloseSignals (60s) — manual/dashboard CLOSE only
  4. MaybeCloseNonManagedOrders — sweep non-magic-number positions
  5. MaybeSyncPositions (15s) — balance, equity, open/closed positions
  6. MaybeFlushLogs (30s) — buffered log upload
```

## Key design points

### Zero-latency signal channel (the core innovation)
When the EA POSTs a bar, the server:
1. Upserts the bar
2. Runs the srbreakout strategy synchronously
3. Publishes any new signals
4. **Returns the signals in `response.body.signals.items`**

The EA's `UploadBarRange()` captures this response and calls
`ParseAndExecuteSignals()`, which walks each signal object in the items array,
parses it into a `SignalPayload`, and calls `ExecuteSignal()`. No polling delay.

### Backfill on resume
`g_lastUploaded[idx]` tracks the open_time of the last successfully-sent bar
per symbol. On EA restart or after a transient outage, `UploadLatestClosedBar()`
detects the gap via `iBarShift()` and sends every missing bar (capped at
`g_cfgMaxCatchupBars = 300`). The server's bar upsert is idempotent (same
open_time → update, not duplicate), so re-sending is safe.

### CLOSE signals (the 5% case)
Most CLOSE signals come from the strategy (bar-close exit condition) → they
arrive in the ingest response like OPEN signals, zero latency. Manual/dashboard
CLOSE signals are caught by a lightweight 60s poll (`MaybePollCloseSignals`).
This poll filters `action != "CLOSE"` to ignore OPEN signals (which arrive via
ingest). Accepted trade-off: up to 60s delay on manual closes.

### API key: admin
The merged EA needs both publisher (collect bars) and consumer (execute/ack)
permissions. The admin key (`77a72a...`) has both. The EA runs on the trusted
broker host, so key exposure is unchanged from the prior two-EA setup.

### Collection vs trading lists
- `scope=collector` returns all 8 symbols (XAUUSD, BTCUSD, USDINDEX, WTI,
  SPX500, EURUSD, USDJPY, GBPUSD) — the EA collects bars for all of these.
- `scope=live` returns the 5 trading symbols — `IsTradeable()` filters signals
  so FX quote symbols never trigger order placement (they have no strategies).

## Deploy (user action required)

1. Copy `SignalTrader.mq4` to the MT4 terminal `MQL4/Experts/` directory.
2. Compile in MetaEditor (F7). **Must compile clean in strict mode.**
3. Attach to a single chart (any symbol — the EA collects all instruments
   internally, not just the chart symbol).
4. In the inputs dialog, verify:
   - `ServerBaseURL` = `https://signal-api.nexvision.cc`
   - `APIKey` = admin key (pre-filled; change only if rotated)
5. Confirm in Experts log within 60s:
   - `Starting v3.00 (unified collector+executor).`
   - `Instruments loaded: collect=8 trade=5`
   - `Bootstrap complete for <SYMBOL>` per symbol
   - `Ingest OK for <SYMBOL>` per minute (heartbeat)
6. **Remove the old two EAs** (`SignalBarCollector` + `SignalExecutor`) from
   their charts once v3.0 is verified live — otherwise both will run and
   duplicate orders.

## Verification checklist

- [ ] Compiles in MetaEditor strict mode, no warnings
- [ ] On attach: `v3.00` in startup log, instruments loaded
- [ ] Within 60s: bootstrap complete for all collector symbols
- [ ] Within 2min: `Ingest OK` heartbeats for tradeable symbols
- [ ] Bars advancing on server: `GET /api/v1/bars/history` shows fresh M1 bars
- [ ] First live signal: arrives via `Ingest for X: executed N signal(s) from
      response (zero-latency)` in EA log (NOT via poll)
- [ ] Position sync: `GET /api/v1/positions` shows fresh balance/equity
- [ ] CLOSE-signal poll: fires every 60s (check EA log for poll heartbeats)
- [ ] Manual CLOSE via dashboard: executed within 60s
- [ ] No duplicate orders (dedup ring working)

## Rollback

Detach `SignalTrader`, reattach the prior `SignalBarCollector.mq4` (v2.03) and
`SignalExecutor.mq4` (v2.10) on their original charts. No server-side changes
were required for v3.0 — it uses existing endpoints only — so rollback is
purely an EA swap.

## What was cancelled by this release

- **SignalExecutor v2.11** (bar-event + bridge fast-path): superseded. The
  bar-event concept is replaced by "I just sent the bar" (the EA is the bar
  source, so it knows the instant a bar closes). The bridge fast-path is
  unneeded (ingest response replaces it). The outage/retry/health logic was
  ported into v3.0.
- **Phase 2: signal-api WebSocket endpoint**: cancelled. Not needed.
- **Phase 3: Python bridge service**: cancelled. Not needed.

## Open items / known limitations

1. **MT4 history depth.** Backfill is capped by what MT4 has locally
   (`g_cfgBootstrapBars = 600`, `g_cfgMaxCatchupBars = 300`). If the EA is
   offline longer than MT4's M1 history (~3-5 days depending on broker), the
   gap can't be fully backfilled from MT4 alone. The server retains its own
   bar history and tolerates gaps, but strategy calibration may drift.
2. **Single chart, single EA.** Attaching the EA to multiple charts will cause
   duplicate collection (harmless — server dedups bars) but potentially
   duplicate order placement (the dedup ring is per-EA-instance). Attach to
   exactly ONE chart.
3. **No compile verification yet.** This file was written from verified source
   EAs but must be compiled in MetaEditor before live use. If strict-mode
   warnings appear (e.g. implicit type conversions), fix them before deploying —
   MQL4 strict mode treats warnings as errors in some builds.
