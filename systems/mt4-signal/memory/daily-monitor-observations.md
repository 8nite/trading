---
tags: [monitoring, operations, signal-engine, ea-executor]
date_modified: 2026-06-09
---

# Daily Trade Monitor Observations

## Log Source Naming
- The strategy engine logs are under source=`api-strategy-engine`, NOT `SignalEngine` as originally documented
- `SignalBarCollector` — MT4 bar upload logs
- `SignalExecutor` — EA polling/execution logs
- `api-strategy-engine` — S&R breakout calculation logs

## Zero Publication Pattern (2026-06-09)
On 2026-06-09, the strategy engine generated signals across all 5 symbols but **published 0**:
| Symbol | Generated/cycle | Published | Duplicate_Skipped | Expired_Skipped |
|--------|----------------|-----------|-------------------|-----------------|
| WTI | 20 | 0 | 3 | 3 |
| BTCUSD | 8 | 0 | 0 | 0 |
| USDINDEX | 6 | 0 | 0 | 0 |
| XAUUSD | 1 | 0 | 0 | 0 |
| SPX500 | 1 | 0 | 0 | 0 |

Root cause unknown at this time. Possible causes:
1. All generated signals are fingerprint duplicates against the 164K-line signals.jsonl store
2. Market consolidation — zones form but price doesn't break out
3. Signals expire within same-bar cycle before publish

## signals.jsonl Growth
- **60.4MB, 164,812 lines** as of 2026-06-09
- Exceeds 20MB threshold by 3×
- Previous compaction (pvc-compact pod) ran 18d ago but size has regrown
- **Do NOT use raw `tail -5000`** — must preserve bar warmup data for 500-bar strategies
- Need structured compaction tool

## EA Executor Status (2026-06-09)
- Executor ID: `executor-11646892`
- Config: Lots=0.07, Magic=26032601, Poll=5s, CloseNonManaged=true
- Symbols monitored: XAUUSD, BTCUSD, USDINDEX, WTI, SPX500
- Active polling every 5 seconds, config reload every ~5 minutes
- No trades executed today due to zero signal publication

## Live Instruments (verified 2026-06-09)
`GET /api/v1/instruments?scope=live` returns:
- XAUUSD, BTCUSD, USDINDEX, WTI, SPX500
- bootstrap_bars: 600
- strategy_id: sr-breakout-v1

## Timeframe Mismatch: H1 strategies vs M1 executor polls (2026-08-05)
Executor `executor-11646892` polls `/signals/poll` with `timeframe=M1` for ALL symbols
(visible in signal-api access logs as `query=...symbol=USDINDEX&timeframe=M1&...`).

But the strategy engine runs H1 for two symbols:
- `USDINDEX_v2026-06-27-h1.pine` — H1
- `BTCUSD_v2026-08-02-strong-zones.pine` — H1

Published H1 signals never match the executor's M1 poll → they expire unconsumed.
Observed: USDINDEX 4 signals 2026-08-05 (14:14–14:16Z) all EXPIRED/CANCELLED; same
pattern noted 2026-07-07 (CANCELLED at 14:00Z). BTCUSD will hit the same wall once
it emits its first signal.

Fix: executor/server symbol spec must poll `timeframe=H1` for USDINDEX and BTCUSD.
Action item (manual — MT4 EA config). Still open as of 2026-08-06 (13:07Z USDINDEX generated=1 published=0).

## Store growth rate: ~1.5MB/hr — weekly compactor cadence insufficient (2026-08-06)
Compactd to 7.8MB at 13:04Z (manual job 20260806); at 13:01Z, ~16h after the 08-05
compaction, the file was already 23.3MB / 61,394 lines. Growth ≈ 2,650 lines/hr ≈ 1.5MB/hr
(SOP 06-15 baseline of 1.2MB/day is stale). Drivers: executor heartbeat log entries
(~5s poll × 5 symbols → ~86k/day) + bar ingests (10 symbols × 1440/day). The
`signals-compactor` cronjob is weekly (Sun 04:00Z) → file exceeds the 20MB flag within
~16h of any compaction. ACTION: change cron to daily (04:00Z) or cut EA heartbeat logging.

## Store growth 2026-08-20: ~0.42–1.0MB/hr, daily 04:00Z compactor now active
signals.jsonl trajectory on 08-20: 13:02Z 40,159 lines/14.1MB → 14:02Z 43,132/14.5MB →
17:03Z 52,342/17.6MB. Growth rate varies intra-day (~0.42MB/hr early, ~1.0MB/hr 14:00-17:00Z;
driven by EA heartbeat + bar ingest log entries). Compactor cron is now daily (0 4 * * *, ran
08-20T04:00Z, backup 20.4MB pre-compaction). At 1.0MB/hr the 20MB flag can breach pre-04:00Z
even with daily cadence — mid-day manual compaction is the fallback if >20MB.

## API log source note (2026-08-20)
`/api/v1/logs?source=SignalExecutor` returns empty ({success:true, logs:[]}) — the executor
does NOT log under that source. Real evidence is in pod logs: `bar ingest` lines (bars_received/
inserted/signals_generated per symbol, HTTP 201), `srbreakout scan summary` lines (per-symbol
zones/breakouts/signals_generated/skipped_no_session), `positions/sync` POSTs, and access-log
`GET /api/v1/signals/poll` 200s. `SignalTrader` source still has EA messages incl "Synth fill".

## EA overnight offline pattern (2026-08-06)
XAUUSD 4 signals (00:37–01:52Z, strengths 160–370, 3× above the ≥170 ack threshold)
all EXPIRED unconsumed → EA was not polling during 00:37–01:57Z. EA config reloads at
08:52Z/08:57Z. Same failure signature as xauusd-signal-ack-gap-2026-06-15 (still open):
overnight signals die unacked. MT4 terminal connectivity is the suspect — MANUAL action.

## History API cap + executor poll params (verified 2026-08-17)
- `/api/v1/signals/history` returns max 100 signals regardless of limit → cannot paginate to full total;
  "total" is null. For per-symbol coverage beyond 100, use pod logs / engine scan summaries.
- Executor polls `GET /api/v1/signals/poll?consumer_id=executor-11646892&symbol=<S>&timeframe=M1&strategy_id=sr-breakout-v1&max_age_seconds=300`
  for ALL symbols incl H1 strategies (observed 13:01Z). Poll without consumer_id → 400 error.
- Trade evidence does NOT appear as "Placed/ACK/ticket" text in `SignalTrader` logs — it comes via
  `POST /api/v1/positions/sync` store records + access-log 200s. Match signal published_at ≈ position open_time.

## Logs API note (2026-08-06)
`/api/v1/logs?source=X&since=<RFC3339>` works; `from=` is rejected (400). Post-compaction
the store retains only ~1h of log entries, so `since` cannot reach pre-compaction windows —
use the pre-compaction PVC backup file instead (note: ad-hoc busybox PVC mount probes are
unreliable in this cluster — use the compactor job's own mount pattern).

## social-svc signals are NOT poll-deliverable (2026-08-18)
WTI LONG @84.056 published 01:45Z 08-18 with `source: social-svc` (social sentiment engine
svc-v1: polarity, volume_ratio, msgs in metadata) stayed ACTIVE 15h+ and returned null from
`/signals/poll` both with and without `consumer_id=executor-11646892`. Poll path only
delivers strategy-engine signals; social-svc signals have no known consumer (or none yet).
If social-svc signals are meant to trade, the executor's poll filters (symbol/timeframe/
strategy_id=sr-breakout-v1/max_age_seconds=300) must be extended — MANUAL, unverified.

## Exec-queue route prefix + executor liveness probe (verified 2026-09-10)
Exec-queue endpoints live under `/api/v1`, NOT bare `/exec`:
- `GET /api/v1/exec/commands/poll?consumer_id=executor-11646892` (consumer/admin role)
- `POST /api/v1/exec/results`, `GET /api/v1/exec/commands`
Bare `/exec/commands/poll` → 404. Several monitor notes cited the bare path — use the `/api/v1` form.
Executor liveness signal = continuous 200s on `/api/v1/exec/commands/poll` (~1s) plus
`POST /api/v1/positions/sync` (~15s) in the signal-api pod access logs
(`kubectl logs -n algotrade <pod> --since=10m | grep exec/commands/poll`). Since the
`source=SignalExecutor` log-shipping gap (~2026-08) API/access-log probing is the ONLY liveness proof.
