---
title: signal-api NautilusTrader Hardening (2026-05-30)
date_modified: 2026-05-30
tags:
  - signal-api
  - architecture
  - risk-engine
  - data-integrity
  - trace-id
  - nautilus-trader
aliases:
  - NautilusTrader Lessons
  - Signal API Hardening
---

# Signal-API Hardening — NautilusTrader-Inspired Improvements

Analysis of [nautilus_trader](https://github.com/nautechsystems/nautilus_trader) (23k stars, production-grade Rust-native trading engine) produced four concrete improvements to our Go `signal-api` backend. All implemented 2026-05-30.

## Implemented Features

### 1. Data Integrity Checks at Bar Ingest
**Source:** NautilusTrader's fail-fast policy — "corrupt data is worse than no data."
- Reject NaN/Infinity in all price fields (Open, High, Low, Close, Spread, PointSize)
- Reject bars with `open_time` more than 5 minutes in the future (MT4 clock drift protection)
- All existing checks preserved: prices > 0, Low ≤ High, Open/Close within [Low, High]
- Location: `internal/store/file_store.go` `normalizeBars()`

### 2. UTC Timestamp Normalization
**Source:** NautilusTrader's nanosecond-precision UTC timestamp policy.
- Verified all timestamp paths already normalize to `.UTC()` — no code changes needed
- Added doc comment on `Bar` struct documenting UTC requirement
- Bar `open_time`, signal `signal_time`, log `logged_at` all consistently UTC

### 3. Structured Signal Event Log with Trace IDs
**Source:** NautilusTrader's structured logging with full event traceability.
- `buildTraceID()` generates unique `trace_YYYYMMDDTHHMMSS_XXXX` per ingest invocation
- All log lines in bar ingest pipeline now include `trace_id`
- Ingest response returns `trace_id` for client correlation
- Signal publication logs now include zone_low, zone_high, strength
- Signal dispatch (poll) logs now include zone_low, zone_high, strength
- Location: `internal/api/server.go`

### 4. Pre-Trade Risk Checks Layer
**Source:** NautilusTrader's `RiskEngine` — pre-trade validation before any order reaches venue.
- New package: `internal/risk/engine.go`
- Three configurable checks (each defaults to a reasonable value, zero disables):

| Check | Default | Rationale |
|-------|---------|-----------|
| `RISK_MAX_POSITIONS_PER_SYMBOL` | 1 | S&R breakout: one position per symbol |
| `RISK_MIN_SIGNAL_INTERVAL_SEC` | 120 | Prevents duplicate breakout detection (observed May 27: XAUUSD same zone re-detected every cycle) |
| `RISK_MAX_NOTIONAL_PER_SYMBOL` | 0 (disabled) | Notional depends on executor lot size config |

- Risk engine sits between signal generation and publication in `handleIngestBars()`
- Skipped signals logged with reason: `"signal skipped by risk engine"` + skip reason
- Response includes `risk_skipped` count

## Broader NautilusTrader Lessons (for future reference)

| Lesson | Priority | Effort |
|--------|----------|--------|
| Cross-validate Pine runner vs Go engine output | P0 | Medium |
| Component health endpoint with state machine | P1 | Small |
| Go typed value objects (Price as int64) | P2 | Medium |
| Alternative bar types for S&R detection | Watch | Research |

## Deployment Notes
- Risk defaults are active by default (MaxPositions=1, MinInterval=120s)
- To disable risk checks: set `RISK_MAX_POSITIONS_PER_SYMBOL=0` and `RISK_MIN_SIGNAL_INTERVAL_SEC=0`
- No K8s deployment changes required — defaults are baked into the binary
- Existing tests all pass; 6 new tests added for NaN rejection, future-time rejection, trace_id, and risk engine
