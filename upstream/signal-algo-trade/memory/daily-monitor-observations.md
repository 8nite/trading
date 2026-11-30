---
tags: [monitoring, operations, signal-engine, ea-executor, bars-api, poll-contract]
date_modified: 2026-11-20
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
  for ALL symbols incl H1 strategies (observed 13:01Z). Poll without consumer_id → 400 `consumer_id-required` (expected contract).
- Trade evidence does NOT appear as "Placed/ACK/ticket" text in `SignalTrader` logs — it comes via
  `POST /api/v1/positions/sync` store records + access-log 200s. Match signal published_at ≈ position open_time.

## Logs API note (2026-08-06)

`/api/v1/logs?source=X&since=<RFC3339>` works; `from=` is rejected (400). Post-compaction
the store retains only ~1h of log entries, so `since` cannot reach pre-compaction windows —
use the pre-compaction PVC backup file instead (note: ad-hoc busybox PVC mount probes are
unreliable in this cluster — use the compactor job's own mount pattern).

## Bars/history query quoting gotcha (verified 2026-10-29)

`GET /api/v1/bars/history` with multiple query params must be URL-encoded:
a raw `&` inside a `bash -c "..."` double-quoted curl URL silently drops every
filter after the first `&` → the API returns `count: 0`, which looks like a
stale-feed event but is a shell-quoting artifact. Use curl `--data-urlencode`
per param instead of a hand-built `?...&...` string. See
[[daily-monitor-2026-10-29]] (Engine §, `SignalTrader` vs superseded
`SignalBarCollector` source note lives there too).

## Dashboard direct-GET needs auth (2026-11-12)

Direct `GET /api/mt4` from an unauthenticated host returns 307 → /login (dashboard auth);
ai-team briefs rely on precheck's cached dashboard data plus the daily-monitor run instead.
Verification gap note: Prometheus firing-alert state is not polled (no port-forward) —
kubectl restart counts are the authoritative infra check. See [[ai-team/2026-11-12-main]].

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

## H1 signals DO get acked intermittently despite the M1-only-poll pattern (2026-10-30)

The executor polls all 5 symbols on M1 only (zero EA H1 polls in pod-log samples), so H1
signals normally EXPIRE unacked — but not always: DX SHORT H1 10-06 (tkt 249905782, ~20s),
DX SHORT H1 10-30 01:00Z (tkt 250176115, ~1s), BTC SHORT H1 10-22 (~2s) were all CONSUMED.
Do NOT treat an H1 EXPIRE as proof the EA is dead, and do NOT treat a single H1 ack as proof
the pattern is fixed — both outcomes coexist. See [[daily-monitor-2026-10-30]],
[[daily-monitor-2026-10-29]] (DX 13:00Z/16:00Z dup-pairs EXPIRED same days H1s acked).

## Monitor admin-key pattern: use vault_exec, not inline kubectl extraction (verified 2026-11-06)

Direct `ADMIN_KEY=$(kubectl get secret -n algotrade signal-api-secret ... | base64 -d)` in a
shell tool call failed with an auth error on `GET /api/v1/signals/history` (key material also
lands in harness logs that way). Working pattern: load the `secure-credentials` skill, verify
with `--check-k8s algotrade/signal-api-secret/ADMIN_API_KEY`, then run all authed curls via
`vault_exec.py --k8s-secret algotrade/signal-api-secret/ADMIN_API_KEY --env-var ADMIN_KEY -- sh -c '...'`
with the inner command single-quoted so `$ADMIN_KEY` is expanded only inside the wrapper, never
in tool input/output. Only secret NAMES/REFS enter the transcript — never values. See
[[daily-monitor-2026-11-06]].

## WTI rolling-20 bleed watch (2026-11-11 → 2026-11-19, still above floor)

Dashboard `mt4-wti-bleed`: 20% WR last-20 net −$347.53 (11-11) → **15% WR net −$494.79
(11-12)** → **20% WR net −$292.82 (11-13, improving)** → **15% WR net −$386.34
(11-19, worsened again)**. Below the 25% rolling-WR warning band but above the 10% `mt4.disable-strategy`
floor → warn only, no proposal. LATEST-SUMMARY carries a 5-red LONG streak (−289.60) and a
pending LONG-bias decision — that decision is out of ai-team allowlist scope. Revisit only
if WR < 10%. See [[ai-team/2026-11-12-main]], [[daily-monitor-2026-11-12]], [[ai-team/2026-11-13-main]], [[ai-team/2026-11-19-main]].

## In-session WTI M1 miss signature (2026-11-11 09:20Z, under investigation)

WTI LONG M1 09:20Z dup-pair (str 360 MAJOR) BOTH EXPIRED in-session — an EA miss that does
NOT fit the H1/M1-only-poll pattern (M1 signal, in-session, still unacked despite per-5s
polls). Distinct from the DX H1 EXPIRE pattern above. Carried in the 15 expired-unexecuted/7d
count (worst WTI 6). See [[daily-monitor-2026-11-11]], [[ai-team/2026-11-12-main]].

## Store breach cleared by daily compactor within a day (2026-11-12 → 2026-11-13)

STORE BREACH 59,229 lines / 20.8M (11-12, exceeded 20MB guard, manual structured
compaction queued) → 46,853 lines / 16.2M (11-13): the daily 04:00Z compactor
recovered it overnight with no manual action. Decision: a >20MB reading still queues
manual structured compaction as fallback, but confirm the next 04:00Z trim before
running it. See [[daily-monitor-2026-11-13]], [[daily-monitor-2026-11-12]].

## XAU empty-direction EXPIRED row = engine/test artifact, not social (2026-11-12)

XAU 11-12 18:45:02Z row (empty direction, str null, EXPIRED) is an engine/test row,
not a social-svc signal and not a starvation-break. Do not count it as an ackable
miss or a dup-publish fingerprint. See [[daily-monitor-2026-11-13]].

## Snapshot direction labels can conflict with live legs — trust the acked live leg (2026-11-13)

Precheck snapshot labeled the BTCUSD 0.02 leg "long" while live signal-api shows BTCUSD
SHORT 0.02 (ticket 250318603, matches the CONSUMED 04:00Z ack). Rule: quote qty from the
snapshot but take direction from the acked live leg; record the conflict in decision
errors, never average. See [[ai-team/decisions/2026-11-13]].

## Dashboard probe false-DOWN is transient until pod /healthz says otherwise (3rd occurrence 2026-11-09)

Precheck `health.json` reported mt4 DOWN on an 8s `/healthz` timeout while the signal-api pod
served `/healthz` 200 continuously across the same window (97 hits/10m) and a direct dashboard
re-fetch 2min later read mt4 ok (`stale_symbols=0`). Same pattern as 11-05. Decision:
verification only — live pod logs + dashboard re-fetch; do NOT trigger `mt4.restart-collector`
on a probe DOWN alone (no error spam, per-1s exec polls live). Close as transient once `/healthz`
200 continuity + re-fetch ok are both confirmed. See [[daily-monitor-2026-11-09]]
(ai-team brief `ai-team/2026-11-09-main.md`, anomalies + fix-attempts table).

## DX H1 OrderSend 130 invalid-stops broker reject — first occurrence (2026-11-20)

ACTIVE USDINDEX SHORT H1 14:00Z (str 69, entry 103.66, SL 103.9312, TP 103.3888)
attempted zero-latency but the broker returned error 130 (invalid stops): the
±0.2712 window is inside the broker stops-level for USDINDEX. Engine publishing
was correct (single-publish, no dup); the failure is EA/broker stops-distance.
Pending manual_only approval `mt4.stops-review-2026-11-20`: review USDINDEX H1
SL/TP distance vs broker stops-level before the next DX H1 signal. Expect such
rows to EXPIRE ~5min after publish — do not count them as EA-miss EXPIREs.
See [[daily-monitor-2026-11-20]], [[ai-team/2026-11-20-main]].

## Dashboard probe false-DOWN is transient until pod /healthz says otherwise (4th occurrence 2026-11-20)

Same pattern as the 3rd occurrence (2026-11-09): precheck reported mt4 DOWN on an
8s `/healthz` timeout while same-minute direct checks were all healthy (bars
15:00Z fresh, engine scanning all 5, EA heartbeat `/consumers` age 13s, exposure
+ quotes served). Decision unchanged: verification only, do NOT trigger
`mt4.restart-collector` on a probe DOWN alone — restarting would risk the
683-position RAM state for zero gain. Close as transient once the next precheck
passes; escalate to infra only on recurrence. See [[ai-team/2026-11-20-main]].
