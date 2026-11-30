---
title: FM MiroFish Shadow Forecast — SOP
date_modified: 2026-09-04
tags: [fund-manager, mirofish, shadow-forecast, sop, cron, glm, advisory]
status: active
related: [fundmanager-calibration-policy, fundmanager-architecture-v2-2026-06-14, fm-trail-loop-scope-2026-08-28]
---

# FM MiroFish Shadow Forecast — SOP

After-close SHADOW forecast sidecar for the Fund Manager: one MiroFish crowd
simulation per trading day on GLM-5.3, producing a validated SPY forecast at
T+1/T+5/T+20. **Advisory only — never feeds FM scoring, debate, or orders.**
Full contract: `~/trading-dashboard/MIROFISH-FM-PLAN.md`. Infra SOP (gateway +
local graph memory): `~/mirofish/ZEP-LOCAL.md`. Dashboard memory:
`~/trading-dashboard/memory/mirofish-fm-forecast-pilot-2026-09-03.md`.

## Scripts (this repo, `scripts/mirofish/`)

| Script | Role |
|---|---|
| `fm-mirofish-cron.sh` | 16:45 ET cron wrapper: sources FA `.env` (INGEST_API_KEY), starts gateway + zep_local if down, runs forecast then resolver |
| `fm_snapshot.py` | Frozen 16:30-cutoff SPY market snapshot (+VIX/DXY/US10Y, macro events) → `~/.mirofish/fm/snapshots/<date>.json` + sha256; FAILS CLOSED if the source hasn't published the session close |
| `fm_mirofish_forecast.py` | Orchestrator: snapshot → MiroFish (reddit-only, ≤12 rounds) → final forecast via gateway `glm-5.3-max` → strict schema validation → local jsonl + dashboard ingest + decision trace. Guard: `FM_MIROFISH_ENABLED`; `FM_MIROFISH_DRYRUN=1` for wiring tests |
| `fm_mirofish_status.py` | Host heartbeat: probes gateway/zep_local/sidecar/snapshot state → `POST /api/ingest/fm-mirofish-status` (k8s pod can't probe host services). Runs inside the cron wrapper (even when guarded OFF) or manually |
| `fm_mirofish_resolver.py` | 18:00 ET: labels matured forecasts vs official close-to-close + frozen baselines; idempotent by (forecast_id, horizon) |
| `fm_mirofish_evaluate.py` | Brier/dir-hit/MAE/calibration/coverage vs baselines with block-bootstrap skill CI → `~/.mirofish/fm/evaluation-latest.json` |

Runs with `algo-trading/.venv/bin/python` (yfinance + pymongo not required by the
runner itself — only snapshot/evaluator import yfinance).

## Cron (DISARMED 2026-09-04 for the audit-repair session — rearm after the post-close manual run)

```
45 16 * * 1-5 FM_MIROFISH_ENABLED=0 /bin/bash .../fm-mirofish-cron.sh >> .../logs/fm-mirofish.log 2>&1
 0 18 * * 1-5 FM_MIROFISH_ENABLED=0 .../fm_mirofish_resolver.py >> .../logs/fm-mirofish-resolver.log 2>&1
*/5 * * * * .../fm_mirofish_status.py >> .../logs/fm-mirofish-heartbeat.log 2>&1   # standalone heartbeat (no guard)
```

History: armed 2026-09-04 morning; a parallel read-only audit then found 20+
confirmed defects on paths DRYRUN never exercised (runner gateway address,
`runner_status` polling, final-call handling, report field, snapshot cache reuse,
zep batch accounting, gateway reservations, the reddit runner's missing patches in
the image, dashboard forecast immutability, horizon baselines, CI width). Cron was
disarmed the same morning; all fixes are applied and tested — **rearm
(`FM_MIROFISH_ENABLED=1` on both lines) ONLY after the manual post-close run
passes.** The stack guard badge auto-reads the installed crontab, so arming shows
on the next heartbeat without extra config. Crontab backups:
`~/cron-backups/crontab-backup-20260904-pre-fix.txt` (pre-repair) and
`/tmp/crontab-backup-20260903` (pre-activation).

Flip to `FM_MIROFISH_ENABLED=1` only after activation (see MIROFISH-FM-PLAN.md
§11). Crontab backup: `/tmp/crontab-backup-20260903` (reinstall promptly if
needed — /tmp is wiped on reboot).

## Data flow / where truth lives

- Local truth: `~/.mirofish/fm/{snapshots,forecasts.jsonl,outcomes.jsonl}` +
  `evaluation-latest.json` — survives dashboard/Mongo issues.
- Dashboard (display only): `POST /api/ingest/fm-mirofish` → Mongo
  `fm_mirofish_runs` + immutable `fm_mirofish_forecasts`; `/api/ingest/fm-mirofish-outcome`
  → `fm_mirofish_outcomes`. FM page → "MiroFish Crowd Forecast (SPY)" panel,
  SHADOW ONLY banner.
- Every run also lands in `decision_traces` (system `mirofish-fm`).

## Troubleshooting gotchas (learned 2026-09-04 live demo)

- Service scripts bind the docker-bridge IP (172.17.0.1), NOT 127.0.0.1 — health
  checks must target the bind address (`run-gateway.sh`/`run-zep-local.sh` fixed;
  status script defaults fixed). A probe to 127.0.0.1:8490 can be answered by a
  DIFFERENT stale process, making `start` report "already up" wrongly.
- Smoke tests must kill by port (`ss -ltnp`) or pkill pattern, not `$!` inside
  `cd X && nohup ... &` compounds — a leftover gateway on 127.0.0.1:8490 masked
  zep_local for a full demo run.
- Sidecar DOWN on the dashboard badge usually means the docker container isn't
  started (`~/mirofish/run-sidecar.sh start` — plain `docker run`; classic compose
  1.29 is incompatible with the current engine).
- **GHCR image does NOT contain the ZEP_API_URL patch** — `docker-compose.pilot.yml`
  mounts the patched `backend/app/utils/zep.py` read-only into the container
  (verified: `grep ZEP_API_URL` inside the image = 2). If the upstream image is
  ever re-pinned, re-check the mount.
- Sidecar boot takes ~10-20s after `up -d`; `/api/simulation/list` returns
  `{"count":0,...}` when ready.

## Kill switches

1. `FM_MIROFISH_ENABLED=0` (cron env) — everything no-ops; FM untouched.
2. Gateway hard-stops itself on quota/throttle (no retry, no fallback); clears
   next NY day. Usage: `curl 172.17.0.1:8488/usage` (bridge bind — never 127.0.0.1).
3. Resolver and evaluator are read-only w.r.t. trading state — they only write
   outcome/eval files and ingest docs.

## Boundaries (do not cross)

- The runner must never read FM positions/orders/candidates — snapshot is
  market-data-only (double-counting + point-in-time integrity).
- Promotion to any trading influence requires the gates in
  MIROFISH-FM-PLAN.md §9 (≥126 shadow sessions, Brier skill vs baselines,
  human approval). First permitted influence is a capped ≤10% size REDUCTION.
- Backtest-first discipline ([[fundmanager-calibration-policy]]) applies: no
  sizing/exit param may be tuned off MiroFish output without the frozen-param
  registry process.

## Repair-session contracts (2026-09-04 — know these before touching the pipeline)

- **One immutable forecast per session**: the forecast id is
  `uuid5(fm-mirofish-forecast/v1:SPY:<session>)`; the runner skips the expensive
  simulation when a valid forecast already exists, and the dashboard keys
  `fm_mirofish_forecasts` by `(target, session_date, schema_version)` — identical
  replay is a no-op, conflicting content gets HTTP 409. Retries after errors or
  quarantine are allowed (only `ok` blocks).
- **Snapshot cache is fail-closed revalidated** (schema, session date, SPY bar
  date, sha256). `--allow-stale` writes to `~/.mirofish/fm/snapshots-test/` and is
  wiring-tests-only; historical sessions refuse to build.
- **Gateway caps are concurrency-safe**: `reserved_output_tokens` is persisted
  pre-dispatch and reconciled after; overlapping requests can't overrun the daily
  output cap.
- **Baselines are horizon-specific** (n-session up-rate, n-session prev-direction,
  fixed 5d trend) and the skill CI is a true 95% (p2.5/p97.5).
- **Sidecar**: pinned image `mirofish-fm-shadow:20260904-r1` (built from patched
  source, `.env*` excluded); reddit + parallel runners both honor
  `MIROFISH_SEED`/`MIROFISH_CONCURRENCY` and hard-clamp active agents to 3–6.
- **Outcomes replay**: the resolver re-pushes ALL local outcomes (100/req,
  idempotent) every run — a transient dashboard outage can't lose outcomes.

## First production attempt — 2026-09-04 evening (gate 5, manual run)

Four runs fired (r3–r6). **No forecast produced; the Sep-4 sample was missed.**
Spend: 124 requests / 390,717 in / 77,646 out tokens. Honest error records on
the dashboard (`manual-r3-killed`, `manual-r4-killed`, plus r6's 502 record).

- **FIXED — yfinance same-day close gotcha**: at 20:09 ET the SPY bar existed
  with Close=NaN. `fm_snapshot.fetch_series()` now swaps the WHOLE SPY series to
  **Alpaca IEX** (`_spy_series_from_alpaca`, `feed=DataFeed.IEX`,
  `Adjustment.SPLIT`, creds `ALPACA_API_KEY/SECRET_KEY` or the FA root `.env`'s
  `APCA_*`) when, after the 16:30 ET weekday cutoff, yfinance's close is NaN or
  the bar is missing. Provenance lands in `sources.spy_provider` + a note.
  Context series stay yfinance. Tests: 22/22 (`test_fm_shadow_fixes.py`).
- **FIXED — ZEP_API_URL contract**: zep-cloud 3.25.0 appends `/api/v2` to
  `ZEP_API_URL` itself; the sidecar `.env` had the suffix → doubled prefix →
  404 on `graph/create`. Sidecar `.env` now uses the BARE root
  (`http://172.17.0.1:8490`); `backend/app/utils/zep.py` normalizes a suffixed
  env value; zep-local's router collapses repeated prefixes. Backend 7/7,
  zep-local contract 4/4.
- **UNRESOLVED → RESOLVED (2026-09-04 late evening) — mid-sim async stall**:
  r3/r4/r5 all stalled 1–2 min into OASIS round 1 (trace frozen, loop idle,
  zero in-flight LLM). Root cause PROVEN by injected-crash repro: any exception
  raised OUTSIDE an action handler's internal try/except (dispatcher unpack,
  `ActionType()` conversion, unsupported action, out-of-try handler lines)
  kills the `platform.running()` task silently — its exception is stored on
  the never-awaited task — after which every agent spins FOREVER in
  `Channel.read_from_send_queue`'s 0.1s poll loop. Gateway usage log confirmed
  each stall followed a clean 200 with no error/retry. Fix (image
  `mirofish-fm-shadow:20260904-r5`, via `backend/patches/apply_oasis_resilience.py`
  applied at build, anchors pinned to oasis 0.2.5):
  (1) platform dispatch is per-message fault-tolerant — every raise site
  becomes a logged `[PLATFORM]` error response and the loop survives;
  (2) `read_from_send_queue` is bounded (300s TimeoutError) so a dead platform
  fails loudly instead of hanging; (3) the asyncio stall watchdog stays in
  `run_reddit_simulation.py`. Verified offline: injected crash hung the
  unpatched sim forever (watchdog showed platform_task DONE + 5 parked
  agents); the same crash on r5 completes 12 rounds in 2.6s with 22 logged
  error responses. Clean sims also complete. Debug harness kept in
  `~/mirofish/debug/` (mock_llm.py, kill_platform_sim.py).
- **Gateway HARD STOP worked as designed**: the concurrency=30 burst tripped a
  Zhipu **HTTP 429** at 21:11:59 ET; the gateway latched a daily stop
  (`until 23:59:59`, restart-persistent; auto-clears on the ET date roll).
  This locked out r6 and ended the Sep-4 window. `MIROFISH_CONCURRENCY=6`
  now (matches the 3–6 agent clamp); the gateway logs `Retry-After` in the
  429 hard-stop reason so Monday's log tells us whether Zhipu 429s are
  transient RPM blips or sustained (decide backoff-retry vs latch then).
- **Runbook note**: killing a runner leaves the flock held by its orphaned
  `fm_mirofish_forecast.py` child — kill BOTH the wrapper and the python child
  before rerunning, else the next run refuses on "another run holds the lock".
- **State (2026-09-04 ~23:45 ET)**: stall FIXED and verified offline; cron
  REARMED (`FM_MIROFISH_ENABLED=1` on 16:45 wrapper + 18:00 resolver; next
  fire Monday 2026-09-07 16:45 ET). Monday is the first live gate-5 run:
  verify 3–6 agents, report usage, valid forecast, dashboard identity match,
  cap burn; the watchdog + `[PLATFORM]` lines make any residual stall
  self-diagnosing in `simulation.log`.
