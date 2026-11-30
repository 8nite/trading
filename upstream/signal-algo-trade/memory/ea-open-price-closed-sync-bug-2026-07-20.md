---
title: EA open_price=0 on closed positions (open since 2026-06-12)
date_modified: 2026-07-20
tags: [bug, mt4, ea, data-integrity, open-price, postmortem, fixed-code-pending-push]
status: fixed-code-pending-push
related: [LATEST-SUMMARY, deployment-2026-07-20, weekly-log-analysis-2026-07-20, MT4-Executor-EA, deployment-weekly-fixes-2026-06-14, weekly-log-analysis-2026-06-27]
---

# EA `open_price=0` on closed positions (2026-06-12 → 2026-07-20)

Shipped in the same batch as [[deployment-2026-07-20]]; root-cause context in
[[weekly-log-analysis-2026-07-20]].

# EA `open_price=0` on closed positions (2026-06-12 → 2026-07-20)

## Symptom
`open_price=0` on **192 of 397** position records (48%), all since
**2026-06-12 18:43Z**. Affects every symbol, every direction. Entry
analytics (SL/TP distance from entry, entry-quality attribution)
broken for 5+ weeks.

## Root cause
In `releases/mt4/executor-ea/releases/SignalExecutor.mq4`, the
`SyncPositions()` function builds the JSON payload for each position.
The **open-positions** branch (line 685) correctly includes
`"open_price":<OrderOpenPrice()>`. The **closed-positions** branch
(line 710-724) **omits** `"open_price"` entirely.

On the server side, `internal/store/file_store.go` `UpsertPositions`
replaces the whole record on each sync (`upsertPositionInMemory`).
So when a position transitions OPEN → CLOSED, the next sync upserts
it without `open_price`, overwriting the previously-recorded good
value with 0.

## Why it started 2026-06-12 18:43Z
Coincides with the 6/12 outage + `enriched-logs-20260611` image
restart. The MT4 terminal was likely restarted/reloaded at that time
(re-syncing positions after the EA reconnected post-outage). The
existing v2.08 mq4 code already had the bug; the restart just
exposed it (positions that were OPEN before 6/12 18:43 with a valid
`open_price` had already been upserted, then on close the bad sync
zeroed them out — and the 6/12 restart cleared the in-memory
deduplication state). After 6/12 18:43, every newly-closed position
hit the bug on its first closed sync.

## Why it wasn't caught sooner
- The `profit` field is correctly populated, so weekly PnL totals
  are still correct. The "missing" field is invisible in the weekly
  log analyses (which read `profit`, not `open_price`).
- The daily-trade-monitor only checks `open_price` indirectly
  (through the engine trace, not the position record).
- No regression test covers the EA → server position payload shape
  (the mq4 is out-of-band, not unit-tested).

## Fix (code shipped, push pending)

### Code change
`releases/mt4/executor-ea/releases/SignalExecutor.mq4:715` — added
the `open_price` line to the closed-positions branch:
```mql4
positionsJson += "\"open_price\":" + DoubleToString(OrderOpenPrice(), MarketInfo(OrderSymbol(), MODE_DIGITS)) + ",";
```
EA version bumped 2.08 → 2.09.

### Push (out-of-band)
User must recompile and push EA v2.09 to the broker terminal. No
server-side change needed (the server already accepts and stores
`open_price` correctly — it was just receiving empty values).

### Verification
- After push: the next closed WTI/XAUUSD/etc. position should have
  `open_price` matching the entry price (within 0.01 for WTI,
  0.001 for XAUUSD).
- Existing zero records are **not recoverable from the server** —
  the data is gone. Acceptable: forward-only fix; the PnL totals
  remain correct.

## Compensating controls (so this class of bug doesn't recur)
- Server-side: the `positionsEqual()` dedup check (line 457 in
  `file_store.go`) should be expanded to flag `open_price=0` on a
  non-zero ticket as a mismatch and **not** overwrite. (Follow-up
  enhancement — out of scope for this fix.)
- EA-side: any future "I forgot a field" bug will be caught the
  same way this one was caught: by the weekly PnL analysis noticing
  something off. Consider adding a position-payload unit test in
  the Go server that round-trips a representative EA payload and
  asserts every field is present.
