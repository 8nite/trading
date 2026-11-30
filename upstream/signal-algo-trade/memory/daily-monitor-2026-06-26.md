---
date_modified: 2026-06-26T13:00:00Z
tags: [daily-monitor, signal-algo-trade, signal-api, EA]
---

# Daily Monitor — 2026-06-26 (Fri)

## Headline

**EA has NEVER ACKed a signal — 0/50 all EXPIRED.** Signal generation and bar ingestion healthy. Store bloated at 71.4MB.

## Checks

| Check | Status | Detail |
|---|---|---|
| Signal History | FAIL | 50 total, all EXPIRED, 0 ACKED |
| Bar Ingest | PASS | signs in response, `newly_published: 0` (no new breakouts) |
| Strategy Engine | WARN | all 5 symbols processing (zones/breakouts/signals) but `published=0` — duplicates/too_old |
| EA Execution | FAIL | 0 trade messages ever, only heartbeats + config |
| Active Signal | PASS | none |
| Positions | PASS | 0 open (all CLOSED) |
| Bar Freshness | PASS | all syms < 1m |
| Pods | PASS | 1/1 Running, 0 restarts |
| Store Size | FAIL | 180K lines, 71.4MB |

## Symbols monitored

XAUUSD (M1), BTCUSD (H1), USDINDEX (M1), WTI (M1), SPX500 (M1) — all getting fresh bars.

## Key findings

1. **Root cause — EA consumption failure**: All 50 signals published expired without acknowledgement. EA came online ~08:54Z today (after last signal at 08:30Z). No new breakouts formed since.
2. **Engine healthy**: Zones detected (5-15 per symbol), breakouts found (5-58), signals generated (3-14). But `published=0` because same breakouts detected every cycle — already in store as EXPIRED.
3. **Store bloated**: 180,184 lines / 71.4MB. Compaction needed.
4. **BTCUSD on H1**: Only symbol on H1 timeframe — verify intentional.

## Action items

- **SIGNAL CONSUMPTION GAP**: 0/50 signals ACKed. Investigate EA polling config (consumer_id matching, signal TTL, poll parameters).
- **Store compaction**: 71.4MB, must preserve 1000 bars/feed + active entities + positions.
- **BTCUSD timeframe**: Verify H1 is intentional vs M1 misconfiguration.
- **Monitor next 24h**: No new signals since EA resumed. When next breakout forms, check if EA picks it up.
