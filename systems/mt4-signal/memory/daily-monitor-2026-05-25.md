---
date_modified: 2026-05-25T13:01:35Z
tags: [monitor, daily, signal, alarms]
---

# Daily Trade Monitor — 2026-05-25

## Summary
Healthy system with 4 escalating issues. System online, bars streaming, EA polling. Signal generation only happening for WTI (SHORT only). Store needs compaction.

## Checks

| Check | Status | Detail |
|---|---|---|
| Signal History | WARN | 50 sigs: WTI 47 SHORT, XAUUSD 3 LONG. BTCUSD/USDINDEX/SPX500 = 0 ever |
| Engine Logs | INFO | No separate SignalEngine source — engine embedded in API |
| Bar Ingest | WARN | WTI: 8 gen/ingest (all dupes). Others: 0 gen |
| EA Execution | PASS | Polling 5x5s. All 50 sigs ACKed |
| Active Signal | PASS | None |
| Positions | PASS | All closed |
| Bar Freshness | PASS | All ≤2m old at 13:00Z |
| Pods | PASS | 1/1 Running, 0 restarts |
| Store | **FAIL** | 39.7MB / 110,391 lines |

## Critical Actions
1. **Store compaction**: 39.7MB signals.jsonl must be compacted preserving 1000+ bars/feed + active sigs + ack + positions. No raw tail.
2. **Signal starvation (BTCUSD/USDINDEX/SPX500)**: Strategy files exist but 0 signals ever. Investigate params.
3. **XAUUSD stall**: Last signal 3d ago (May 22). New recalibrated .pine not producing.
4. **WTI direction bias**: 100% SHORT. Verify if intentional.

## Signal flow
MT4 publisher → signal-api bars/ingest → sr-breakout engine → signals store → MT4 executor polls → places trade → ACKs
