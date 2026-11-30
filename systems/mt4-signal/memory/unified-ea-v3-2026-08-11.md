---
title: "Unified EA v3.0 — merged collector + executor (zero-latency via ingest response)"
date_modified: 2026-08-11
tags: [ea, architecture, merged-ea, zero-latency, ingest-response, cancel-bridge, mt4, unified]
status: active
related:
  - "[[LATEST-SUMMARY]]"
  - "[[deployment-2026-08-11-btcusd-rollback]]"
  - "[[ea-version-reporting-2026-08-06]]"
---

# Unified EA v3.0 — SignalTrader (merged collector + executor)

**Trigger:** User requested merging the collector and executor into a single EA
that both collects bars and executes orders, with backfill-on-resume. Architectural
pivot that **cancels the 3-phase WebSocket bridge** scoped earlier the same day.

## The key insight

`POST /api/v1/bars/ingest` response already includes `signals.items` at
`signal-api/internal/api/server.go:411-420`:

```go
"signals": map[string]any{
    ...
    "items": newSignals,   // the actual signal objects, returned to the POSTer
}
```

The server runs the srbreakout strategy **synchronously** during bar ingest and
returns any newly published signals in the HTTP body. The prior architecture
split collection (collector EA) from execution (executor EA), so neither side
read this field — the executor polled separately at 5s intervals.

**Merging into one EA gives direct access to this response → zero-latency signal
delivery with no polling, no WebSocket, no bridge.**

## What shipped (source complete, awaiting broker push)

`releases/mt4/unified-ea/v3.0-merged/SignalTrader.mq4` (1509 lines):
- **OnTimer (1s):** for each collected symbol, detect new M1 bar → POST
  `/bars/ingest` → parse `response.signals.items` → `ExecuteSignal()` inline.
- **Backfill:** `g_lastUploaded[idx]` tracks last-sent bar; on restart/outage,
  `UploadLatestClosedBar` uses `iBarShift` to walkback and send missing bars
  (capped at `g_cfgMaxCatchupBars=300`). Server bar upsert is idempotent.
- **CLOSE signals:** 60s lightweight poll catches manual/dashboard CLOSE only;
  strategy CLOSE signals arrive in the ingest response like OPEN signals.
- **API key:** admin (`77a72a...`) — needs both publisher + consumer perms.
- **Collection vs trade lists:** `scope=collector` (8 symbols, includes FX) for
  bar collection; `scope=live` (5 trading symbols) gates `ExecuteSignal` via
  `IsTradeable()`.
- **Dedup:** 200-slot ring buffer shared across all symbols + signal sources.

Full deploy guide + verification checklist: `v3.0-merged/RELEASE.md`.

## What was CANCELLED by this design

| Item | Status | Why |
|---|---|---|
| Phase 2: signal-api WebSocket endpoint | CANCELLED | Ingest response already provides zero-latency |
| Phase 3: Python bridge service | CANCELLED | Not needed |
| SignalExecutor v2.11 bar-event polling | SUPERSEDED | "I just sent the bar" is more natural |
| SignalExecutor v2.11 bridge fast-path | SUPERSEDED | Ingest response replaces it |
| v2.11 outage catch-up + per-symbol health | PORTED | Lives on in v3.0 (`g_consecutiveIngestFails`, etc.) |

## Two architectural evolutions on 2026-08-11 (honest accounting)

1. **Webhook bridge (Option B)** — scoped in good faith based on diagnosis that
   H1/M1 poll filter blocked BTCUSD consumption. Diagnosis was **wrong**: server
   already auto-detects H1 strategies at `server.go:700-708` and overrides the
   EA's `timeframe=M1` filter. Bridge was unnecessary for the consumption fix.
   Bridge work cancelled when the merge provided a strictly better architecture.
2. **Merged EA** — user-driven architectural improvement. Eliminates the two-EA
   coordination problem AND the bridge AND the polling latency. Net effect:
   **less** complexity than the starting point, not more.

## v3.01 bug fixes (live-deploy findings)

**Bug 1 — whitespace-sensitive JSON parsing (root cause of first deploy failure):**
The server emits **indented** JSON (`"symbols": [...]`), but the EA's
`ExtractJsonArray` (ported from old EAs) searched for compact `"symbols":[...]`.
Symptoms: `ERROR: Instrument response missing required fields` every second,
no bars ingested, 2 GET/s request storm. Fixes:
- `ExtractJsonArray` rewritten to find `"key"` then skip whitespace/colons to `[`.
- All `StringFind(x, "\"success\":true")` / `"\"found\":true"` literal checks →
  `ExtractJsonString(x, "success") == "true"` (already whitespace-tolerant).
- **Lesson (durable):** Go `json.MarshalIndent` output has `": "` after keys.
  Any MQL4 parser must skip whitespace between `:` and value/array. The old EAs
  worked only because their responses were compact or they never parsed arrays.

**Bug 2 — instrument-fetch retry storm:** failed fetch → retry every 1s timer
tick (old collector behavior). Added 30s failure backoff in
`MaybeRefreshInstruments` (`g_lastInstrumentRefresh` negative = failed state).

## v3.02 bug fix (live-deploy finding)

**Bug 3 — log timestamps 7h behind UTC → agent falsely stale.** `BufferLog` used
`TimeLocal()` (PC local, UTC-7) but the old EAs used `TimeCurrent()` (broker
server time, UTC on this broker). Server `latestLogHealth` computes age from
`logged_at` → live agent showed `healthy=False, age≈7h` while bars were fresh.
Fix: `g_logTime[slot] = TimeCurrent()` (matches old EAs). v3.02.
- **Lesson (durable):** in this codebase, ALL timestamps sent to the server
  must come from broker server time (`TimeCurrent()`/`iTime()`) or `TimeGMT()`,
  NEVER `TimeLocal()` — the PC runs UTC-7 while the broker is UTC. Bars were
  correct only because they use `iTime()`.
- **Lesson 2:** server `QueryLogs` returns newest-first; retention cutoff uses
  `ReceivedAt`, `Since` filter uses `LoggedAt` — log timestamps must be accurate
  UTC or age/health checks lie.

## Deploy boundary

SignalTrader runs on the **MT4 broker terminal** (Windows host). NOT deployed to
k8s. User compiles in MetaEditor + attaches to a single chart. No server-side
changes required — uses only existing endpoints. Rollback = detach + reattach
the two prior EAs.

## Open risks (before live deploy)

1. **MetaEditor compile unverified.** Source written from verified v2.03/v2.10
   patterns but must compile clean in strict mode. Watch for implicit type
   conversions (MQL4 strict treats some as errors).
2. **Single-chart constraint.** Attaching to multiple charts → duplicate order
   risk (dedup ring is per-instance). Documented in RELEASE.md.
3. **MT4 history depth.** Backfill capped at broker's local M1 history (~3-5
   days). Extended outage > 5d can't be fully backfilled from MT4 alone.
4. **Remove prior EAs after v3.0 verified.** If `SignalBarCollector` +
   `SignalExecutor` are still attached, both will run → duplicate collection
   (harmless) + potentially duplicate orders (harmful).

## Verification gate (before retiring v2.x EAs)

1. v3.0 compiles clean in MetaEditor strict mode
2. On attach: `v3.00` in startup log, `collect=8 trade=5` instruments loaded
3. Within 60s: bootstrap complete for all 8 collector symbols
4. Within 2min: `Ingest OK` heartbeats for tradeable symbols
5. First live signal: arrives via ingest response (NOT via poll) — EA log shows
   `Ingest for X: executed N signal(s) from response (zero-latency)`
6. Position sync advancing: `/api/v1/positions` shows fresh balance/equity
7. After 24h of clean operation: detach v2.x EAs

## Source-of-truth links

- `releases/mt4/unified-ea/v3.0-merged/SignalTrader.mq4` — the EA source
- `releases/mt4/unified-ea/v3.0-merged/RELEASE.md` — full deploy guide
- `releases/mt4/unified-ea/README.md` — track overview
- `signal-api/internal/api/server.go:411` — the ingest-response signal channel
- `signal-api/internal/api/server.go:700` — H1/M1 auto-detect (the consumption fix)
