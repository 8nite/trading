---
date_modified: 2026-11-24
tags: [deployment, observability, pre-publish-drop, signal-api]
status: active
related: [LATEST-SUMMARY, profitability-overhaul-2026-11-14, signals-jsonl-compaction-procedure-2026-06-15]
---

# Deployment — stale_skipped observability (`signal-api:mt4-stale-skipped-20261124-v2`) — 2026-11-24

## Problem (root-caused, not guessed)

Since ~10-01 the daily monitor flagged a "pre-publish drop": engine scan showed
`breakouts_detected` 40–90 (BTC/DX H1) with `signals=0 published=0` and **all**
skip counters 0, while fresh signals intermittently DID publish. DAY ~50 open item.

Root cause: `GenerateSignals` rescans full bar history on every M1 ingest, so it
re-emits every historical breakout. `server.go` then drops any signal whose
`signal_time` predates the 5-min `DefaultSignalTTL` at DEBUG level with **no
counter**. Correct behavior (EA can't act on stale entries), zero observability —
scan-level `signals_generated=55` vs ingest-level `signals=0` looked like a drop.

WTI `session_skipped=100%` readings at ~07:00Z are the same class of non-bug:
the `0300-1100` session is evaluated in **America/New_York**, so 07:01Z = 02:01 ET
is out-of-session by design.

## Change (minimal, observability-only — no strategy math touched)

`signal-api/internal/api/server.go`:
- Count TTL-stale drops as `skippedStale`.
- Emit on three surfaces: `bar ingest` stdout (`signals_stale_skipped`),
  `api-strategy-engine` log-line message (`stale_skipped=%d`), ingest JSON
  response (`signals.stale_skipped`).

`signal-api/internal/api/server_test.go`:
- `TestEngineLogLineExposesAllSkipCounters` now also requires `stale_skipped=`.

`prompts/daily-trade-monitor-prompt.txt`:
- Step 3 flag order updated: check `stale_skipped` before crying pre-publish
  drop; WTI session is ET-note added.

## Deploy

- `go build ./...`, `go vet ./...`, full `go test ./...` green (incl. updated test).
- Image `registry.nexvision.cc/8nite/signal-api:mt4-stale-skipped-20261124-v2`
  (`sha256:c304ceb7cf2c8aecb9649e0e8e887aa19adecdca839461ff37f17a4f756d3e7f`).
  NOTE: first tag `-20261124` (no suffix) was built from a racy context and
  verified (local run) to lack the change — abandoned, never use it.
- `kubectl set image` + rollout clean, pod 1/1 restarts 0, store intact
  (707 positions, no wipe — PVC survived Recreate).

## Live proof (first scans after deploy)

| Symbol | breakouts | stale_skipped | verdict |
|---|---|---|---|
| USDINDEX H1 | 91 | 55 | historical re-emissions, correctly dropped |
| BTCUSD H1 | 43 | 15 | same |
| SPX500 M1 | 4 | 1 | same |

Pre-publish-drop item CLOSED. Future monitor rule: only flag when
`signals=0 AND stale_skipped=0 AND all other counters 0`.

## Health at deploy time (2026-11-24 ~07:12Z)

- TODAY 2 signals, both CONSUMED + closed green (BTC +50.88, SPX +42.92).
- 50-window: 40 CONSUMED / 10 EXPIRED, 0 dup fingerprints, no starvation.
- 1 OPEN (BTC SHORT 250423360) matches ack, no orphans. EA alive age 12s v3.17.
- M1 fresh all 5 (~1min, 4/5 flat SYNTH — MT4-side, unchanged); H1 current-hour all 5.
- STORE 20,250 lines / 7.0M healthy (compactor working); /data 141.5M/1Gi.
- Known gaps unchanged (MT4-terminal-side): synth feed, SignalExecutor /logs empty.
