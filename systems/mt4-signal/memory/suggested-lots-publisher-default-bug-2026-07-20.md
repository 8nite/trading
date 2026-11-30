---
title: suggested_lots was always nil — publisher-default lookup bug
date_modified: 2026-07-20
tags: [bug, server, suggested-lots, dynamic-lot-sizing, root-cause, fixed, ingestion]
status: fixed
related: [LATEST-SUMMARY, deployment-2026-07-20, weekly-log-analysis-2026-07-20, ea-risk-cap-wti-block-2026-06-02, dynamic-lot-sizing-2026-06-02, xau-zone-geometry-fix-2026-06-19]
---

# `suggested_lots` was always nil on engine-generated signals (2026-07-20)

## Symptom
Every live signal since the 2026-06-02 dynamic-lot-sizing deploy had
`suggested_lots=nil`. The EA always fell back to fixed `cfg.lots=0.07`.
Diagnosed on 2026-07-20 via the position-sync + signal-trace investigation
in [[weekly-log-analysis-2026-07-20]].

## Root cause
Two stacked bugs, both around the publisher-vs-consumer identity at ingest.

### Bug 1 — publisher doesn't pass `consumer_id` on bar ingest
`releases/mt4/publisher-ea/releases/SignalBarCollector.mq4:370` POSTs to
`/api/v1/bars/ingest` **without** a `consumer_id` query parameter. The
publisher genuinely doesn't know which EA (consumer) will eventually pick
up the signal — the engine scans bars and emits a signal that any
consumer may consume.

### Bug 2 — server fell back to `"publisher-default"`, not the documented any-consumer fallback
`signal-api/internal/api/server.go:296-298` (ingest path) and
`server.go:625-628` (publish path) did:
```go
consumerID := r.URL.Query().Get("consumer_id")
if consumerID == "" {
    consumerID = "publisher-default"   // ← bug
}
```
`computeSuggestedLots(consumerID, ...)` then called
`store.GetConsumerBalance("publisher-default")` which always returned
`(0, 0, 0, false)` because the publisher never syncs a balance under
that key. Result: `suggested_lots = nil` for every engine-generated
signal.

The function's doc comment (`server.go:419-433`) advertised:
> "pass `\"\"` to use any consumer's latest known balance as a fallback"

…but the call sites never passed `""`. The fallback was unreachable.

## Why this was hard to catch
- The `TestSuggestedLotsComputedAtPublish` test passes `consumer_id` in
  the query, so it never exercised the fallback path. The bug lived in
  the **production** code path that no test covered.
- The EA doesn't log a warning when it falls back to `cfg.lots`, so the
  failure was silent.
- The `engine.is_broker_agnostic` design comment ("the engine can only
  set lots if it has balance/spec context, which it doesn't") made the
  `nil` look intentional rather than bugged.

## Downstream impact
1. **XAUUSD signals silently rejected by the EA's 1% risk cap.** The
   2026-06-19 XAUUSD zone-geometry fix widened SL from $2 to $20-22.
   At 0.07 lots that's $140-154 risk > 1% cap (~$65). 9 of 9 XAUUSD
   signals since 6/25 fired, 0 executed. Live was effectively single-
   instrument.
2. **WTI ran at 0.07 lots for every signal since 6/2** instead of the
   0.03-0.04 lots the risk math would have produced. With the tight
   pre-7/4 12-tick SL that mostly fit under the cap, so it was hidden;
   after the 7/4 60-tick SL, the cap still passed (risk $5-40) so still
   hidden. No observable failure of the lot sizing itself — just the
   XAUUSD side.

## Fix (deployed 2026-07-20 18:14Z, image `weekly-fixes-20260720`)

### Code changes
- `internal/store/file_store.go` — new `AnyConsumerBalance()` method
  that returns the freshest balance across all consumers.
- `internal/api/server.go` `computeSuggestedLots` — when `consumerID==""`
  call `AnyConsumerBalance()` instead of returning "no balance recorded".
- `internal/api/server.go` (both call sites: bar-ingest and signal-publish)
  — pass the empty `consumerID` through; removed the `"publisher-default"`
  sentinel entirely.
- Updated the function's doc comment to match actual behaviour.

### Tests added (`internal/api/server_test.go`)
- `TestSuggestedLotsAnyConsumerFallback` — publisher ingests a signal
  with no `consumer_id`; the server must compute `suggested_lots` from
  the freshest known consumer balance. **Regression guard for this bug.**
- `TestSuggestedLotsNoBalanceStillNil` — when no consumer has ever
  synced, `suggested_lots` remains nil (not a crash, not invented).
- `TestAcknowledgeSetsStatusConsumed` — see
  [[ea-open-price-closed-sync-bug-2026-07-20]] companion fix; this also
  exercises the new CONSUMED status flow.

## Verification
- Unit tests: all pass (`go test -count=1 ./...`).
- Live: the first WTI signal after 18:14Z (ConfigMap + image deployed)
  should show `suggested_lots > 0`. The first XAUUSD signal should now
  have `suggested_lots ~ 0.03` (XAUUSD SL $20+ at 1% of $6,500 = $65
  cap → lots = $65 / ($21/0.01 × $1) = 0.03) and execute.
- Operational: `daily-trade-monitor` will surface the next XAUUSD
  signal's execution (no more 0/9). Watch 7/20 evening and 7/21.

## Lessons
1. **A doc comment that describes behaviour the code doesn't implement
   is worse than no comment** — it suppresses suspicion. The fix is
   the code AND the comment; keep them in lockstep.
2. **Test the production path, not the convenient path.** The existing
   test passed `consumer_id` in the query because it was easier to
   write. The MT4 publisher never does. Always mirror the real call
   shape in at least one test per code path.
3. **The EA's silent fallback to fixed `cfg.lots` masked the bug for 6
   weeks.** The server should treat `nil` `suggested_lots` as a
   **warning**, not silent success — log a `"suggested_lots=nil;
   EA will use fallback cfg.lots=N"` info line. (Tracked as a
   follow-up enhancement, not a blocker.)
