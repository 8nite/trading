---
title: daily monitor crash — signals.jsonl 177MB OOM kills pod
date_modified: 2026-07-23
tags: [daily-monitor, outage, oom, compaction, crash, signal-api]
related: [LATEST-SUMMARY, signals-jsonl-compaction-procedure-2026-06-15, btcusd-usdindex-h1-zero-signal-diagnosis-2026-07-20]
---

# 2026-07-23: signal-api DOWN — signals.jsonl OOM at 177.6MB

## What happened

signal-api pod in CrashLoopBackOff since ~06:36 UTC. Container exit code 2,
no logs emitted. Liveness/readiness probes fail — port 8080 never available.

Root cause: signals.jsonl grew from 4.0MB after 7/20 compaction to **177.6MB
(461,272 lines)** in under 3 days. Container has 256Mi memory limit. Loading a
177MB file into memory requires >256Mi → OOM on startup.

## Line type breakdown

```
435,500 log_entry (94.4%)   — dominated by SPX500 "no strategy configured" errors
 21,966 bar_upserted
  1,487 position_upserted
    456 signal_published
    398 signal_acknowledged
    738 consumer_balance
    725 symbol_spec
      2 signal_status_changed
```

## Root causes of the 3-day explosion

1. **SPX500 bar ingest errors flooding logs.** SPX500 .pine removed from
   ConfigMap on 7/20, but `COLLECTOR_INSTRUMENTS` still includes SPX500.
   Every bar upload fails with HTTP 400 "no strategy configured" — hundreds
   of log entries per minute. This generates >90% of the log volume.

2. **1-hour log retention is not enforced during non-compaction.** Logs
   accumulate unbounded between compaction runs. At 94.4% of the file, this
   overwhelms the store in days.

3. **Next scheduled compaction: Sun 2026-07-26 04:00 UTC** — 3 days away.
   File is already 177MB and growing. Pod won't survive until then.

## Signal generation status

- **WTI**: ONLY symbol ever generating signals (456 total). Latest: SHORT
  at 04:28 UTC today. Strategy engine shows 20 breakouts per cycle, all
  risk_skipped (max_positions_per_symbol=1, position already open).
- **XAUUSD**: 5 breakouts/cycle, 0 signals EVER (even before the crash).
  risk_skipped=0 — breakouts filtered by non-risk parameters.
- **BTCUSD**: 46 breakouts/cycle, 0 signals. Same as 7/20 diagnosis.
- **USDINDEX**: 24 breakouts/cycle, 0 signals. Same as 7/20 diagnosis.
- **SPX500**: No strategy configured (ConfigMap removed 7/20).

## Current position

- WTI SHORT ticket 248855778, entry 87.368, SL 87.976, TP 85.813, P&L −$0.97
  (at 06:35 UTC). EA placed this from the 04:28 signal, working normally.

## Actions taken

- [x] kubectl delete pod signal-api (auto-fix): 3 restarts, still CrashLoopBackOff.
- [ ] **MANUAL: Signal compaction REQUIRED IMMEDIATELY.**
- [ ] **MANUAL: Remove SPX500 from COLLECTOR_INSTRUMENTS env var** (or add strategy back).
- [ ] **MANUAL: Investigate why signals.jsonl grew 177MB in 3 days** — confirms
  the 1h log retention only runs during compaction, not continuously.
