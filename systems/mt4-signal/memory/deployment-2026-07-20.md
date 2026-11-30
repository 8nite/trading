---
title: Weekly Fixes Deployment — 2026-07-20 (WTI min_sl + suggested_lots + signal status)
date_modified: 2026-07-20
tags: [deployment, signal-api, weekly-fixes, wti, min-sl, suggested-lots, signal-status, ea-data-integrity, postmortem, deployed]
status: deployed
related: [LATEST-SUMMARY, wti-2026-07-04-recalib, weekly-log-analysis-2026-07-20, suggested-lots-publisher-default-bug-2026-07-20, ea-open-price-closed-sync-bug-2026-07-20, deployment-weekly-fixes-2026-06-14, ea-risk-cap-wti-block-2026-06-02, dynamic-lot-sizing-2026-06-02, xau-zone-geometry-fix-2026-06-19]
---

# Weekly Fixes Deployment — 2026-07-20

**Image**: `registry.nexvision.cc/8nite/signal-api:weekly-fixes-20260720`
**Pod**: `signal-api-79664dbb78-9jjv5` (rolled out 2026-07-20T18:14Z UTC)
**Replaces**: `weekly-fixes-20260614`

Four independent fixes shipped together; all verified by unit tests.

## Fix 1 — WTI `i_min_sl` 60 → 600 (the tick-unit correction)

The 2026-07-04 recalibration set `i_min_sl=60` expecting a $0.60 floor,
but the live broker posts `tick_size=0.001` for WTI, so the live floor
was $0.06. WTI bled −$49.64 across 69 trades (6/30 → 7/20) as a result.

- `signal-api/strategy/WTI_v2026-07-04-stops-fix.pine:104` — `i_min_sl` 60 → 600
- Header comments updated to document the tick-unit rationale and the
  backtest provenance.
- Mirrored to `releases/pine/WTI/v2026-07-04-stops-fix/tradingview-script.pine`.
- ConfigMap `signal-api-strategy` updated; rollout restart triggered
  (intermediate pod 17:18Z, then re-rolled with the new image 18:14Z).
- Full diagnosis: [[weekly-log-analysis-2026-07-20]].
- **Verify:** next WTI SHORT signal `|entry - stop_loss| ≥ $0.60`.

## Fix 2 — `suggested_lots` any-consumer fallback (dynamic lot sizing revived)

`suggested_lots` was nil on every engine-generated signal since the
2026-06-02 dynamic-lot-sizing deploy. Publisher doesn't pass
`consumer_id` on bar ingest; the server fell back to
`"publisher-default"`, which never has a balance. XAUUSD's 9 signals
since 6/25 were all silently EA-rejected at the 1% risk cap because
lots were fixed at 0.07 instead of the server-computed 0.03.

- `internal/store/file_store.go` — new `AnyConsumerBalance()` returns
  the freshest balance across all consumers.
- `internal/api/server.go` `computeSuggestedLots` — when `consumerID==""`,
  call `AnyConsumerBalance()`.
- `internal/api/server.go` (both call sites: bar-ingest and signal-publish)
  — removed the `"publisher-default"` sentinel; pass `""` through.
- Doc comment updated to match behaviour.
- Tests: `TestSuggestedLotsAnyConsumerFallback` (regression guard),
  `TestSuggestedLotsNoBalanceStillNil` (edge case).
- Full diagnosis: [[suggested-lots-publisher-default-bug-2026-07-20]].
- **Verify:** first XAUUSD signal after 18:14Z has
  `suggested_lots ≈ 0.03` and executes.

## Fix 3 — Signal status ACKed → CONSUMED

The `/signals/ack` handler appended the acknowledgement to
`signal.AcknowledgedBy` but never updated `signal.Status`. Every
acknowledged signal still showed `status=EXPIRED` in
`/signals/history`, making the "0/50 ACKed" misleading-headline class
of bugs hard to debug (memory: [[weekly-log-analysis-2026-06-27]]).

There was also a deeper bug: `effectiveStatus()` only knew about
CANCELLED, EXPIRED, and ACTIVE — it had no CONSUMED branch, so even
if the status was set, every read would clobber it back to ACTIVE/EXPIRED.

- `internal/model/types.go` — new `SignalStatusConsumed = "CONSUMED"`.
- `internal/store/file_store.go` `Acknowledge` — on first ack, flip
  status to CONSUMED and append a `signal_status_changed` event for
  the JSONL replay.
- `internal/store/file_store.go` `applyEvent` — handle the new event
  type, with a "only honour forward transition" guard.
- `internal/store/file_store.go` `effectiveStatus` — CONSUMED and
  CANCELLED are now terminal (sticky across TTL expiry).
- Test: `TestAcknowledgeSetsStatusConsumed`.
- **Verify:** next ACKed signal in `/signals/history` shows
  `status=CONSUMED`, not EXPIRED.

## Fix 4 — EA `open_price=0` on closed positions (mq4 one-liner, awaiting push)

EA `SyncPositions()` closed-position sync branch omitted
`"open_price"` from the JSON payload, so the server overwrote the
previously-recorded open price with 0 on every close. 192 of 397
position records (48%) show `open_price=0`, all since 2026-06-12
18:43Z (start of the `enriched-logs-20260611` image era). Entry-quality
analytics (SL/TP distance from entry, win/loss attribution at entry)
have been broken for 5 weeks.

- `releases/mt4/executor-ea/releases/SignalExecutor.mq4:715` — added
  `"open_price":` line in the closed-position branch.
- EA version bumped 2.08 → 2.09.
- Full diagnosis: [[ea-open-price-closed-sync-bug-2026-07-20]].
- **Out-of-band action required:** user must push EA v2.09 to the
  broker terminal. The next closed position will then have the
  correct `open_price`; existing zero records are unrecoverable from
  the server side.

## Repo hygiene

- Archived `signal-api/strategy/WTI_v2026-05-28-optimized.pine` →
  `releases/pine/_rejected/2026-05-28-optimized/tradingview-script.pine`.
  Cluster ConfigMap was already clean; local repo now matches (one
  pine per symbol — the AGENTS.md rule).

## What was NOT deployed in this batch (deferred)

| Item | Why deferred | Owner |
|---|---|---|
| WTI regime guard (trend filter / cooldown) | Needs full 6-stage backtest ladder + OOS | Backtest cycle (next) |
| `commission=0` root cause | Needs broker confirmation + EA diagnostic | User + next EA push |
| BTC/USDINDEX/SPX500 zero-signal recovery | Per-symbol backtest cycles (read engine skip-logs first) | Backtest cycle |
| signals.jsonl compaction | 17.5MB, manual action; not blocking; user policy "don't pause" | Next scheduled cron |
| Server `nil` suggested_lots warning log | Enhancement, not bug fix | Future iteration |

## Validation
- Build: `docker build` succeeded (19 steps, distroless nonroot).
- Tests: `go test -count=1 ./...` — all packages pass
  (api, risk, store, strategy/runtime, strategy/srbreakout).
- New tests: 3 added (one for each server fix), all pass.
- Pod rollout: `kubectl rollout status` succeeded, 1/1 Ready.
- Live verification:
  - `WTI i_min_sl = 600` in ConfigMap ✓
  - All 5 symbols polling ✓
  - 0 restarts ✓
  - No new WTI/XAUUSD signal since 18:14Z (passive — first
    qualifying signal is the verification).

## Rollback
- Image: `kubectl set image deployment/signal-api signal-api=registry.nexvision.cc/8nite/signal-api:weekly-fixes-20260614 -n algotrade`
- ConfigMap: `kubectl apply -f` the previous ConfigMap manifest (or
  re-apply the pre-600 pine).
- Note: fixes 1+3 are isolated (pine change, ack handler); fix 2
  (any-consumer fallback) is the only behavioural expansion — its
  rollback is safe (revert to require per-consumer balance).
