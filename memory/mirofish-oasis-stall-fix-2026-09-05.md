---
title: FM MiroFish OASIS mid-sim stall — root cause, resilience patch, verification
date_modified: 2026-09-05
tags: [mirofish, oasis, sidecar, stall, asyncio, glm, fund-manager, shadow-forecast, resilience]
status: active
related: [mirofish-fm-forecast-pilot-2026-09-03, mirofish-hsi-rehearsal-pilot-2026-08-18]
---

# FM MiroFish OASIS mid-sim stall — solved 2026-09-04 night / 2026-09-05

The first three production shadow-forecast attempts (2026-09-04, runs r3/r4/r5)
all froze 1–2 minutes into OASIS **round 1** — trace table frozen, asyncio loop
"idle", zero in-flight LLM calls, no sqlite lock, process alive. This doc records
the proven root cause, the fix, and how it was verified.

## Root cause (proven by injected-crash reproduction)

Any exception raised **outside** an OASIS action handler's internal try/except
kills the `platform.running()` task **silently** — the exception is stored on
the never-awaited task (`env.platform_task` holds the reference, so no
"exception was never retrieved" warning ever prints). After that, every agent's
`to_text_prompt` / action submission spins **forever** in
`Channel.read_from_send_queue`'s 0.1s `asyncio.sleep` poll loop waiting for a
response that will never arrive. Exact production signature:

- last gateway call = clean 200 (usage log `~/.mirofish/gateway-usage.jsonl`
  shows no error, no retry, no in-flight request at stall time),
- no more agent LLM calls, no more DB writes, loop parked in ep_poll,
- run-status stays `running` forever (flask never learns the sim died).

The exact production trigger (which glm-produced payload raised outside a
handler) was never identified — not needed: the fix makes the mechanism
impossible, and the watchdog names any future failure in 45s.

## Fixes (pinned image `mirofish-fm-shadow:20260904-r5`)

`backend/patches/apply_oasis_resilience.py` runs at docker build
(Dockerfile `RUN` after `COPY . .`; anchors pinned to oasis 0.2.5 in
`uv.lock`, build fails loudly if they drift). It surgically patches the venv's
OASIS sources:

1. **platform.py `running()`** — all four silent-death raise sites become
   logged `[PLATFORM]` error responses and the loop continues: bad message
   unpack / unknown `ActionType` value, >3-params `ValueError`, action
   execution exceptions, and unsupported-action requests.
2. **channel.py `read_from_send_queue()`** — bounded 300s wait raising
   `TimeoutError` (defense-in-depth: if the platform task dies for any OTHER
   reason, agents fail loudly instead of hanging forever).
3. **run_reddit_simulation.py** — asyncio stall watchdog (every 45s: pending
   task stacks + `env.platform_task` state/exception) prints to
   `simulation.log`, which lives on the uploads bind mount.

## Verification (offline, mock LLM — zero real tokens)

Harness kept in `~/mirofish/debug/`: `mock_llm.py` (OpenAI-compatible instant /
delayed / hostile-response server, `MOCK_DELAY`/`MOCK_BAD_AFTER` env) and
`kill_platform_sim.py` (injects an out-of-handler `refresh` crash).

- instant mock, good args → 12 rounds in 3.3s (structural paths healthy)
- injected crash, unpatched → **stall reproduced exactly** (watchdog:
  `platform_task DONE exc=RuntimeError(...)` + 5 agents parked in
  `_perform_llm_action`)
- injected crash, patched → **completes 12 rounds in 2.6s** with 22 logged
  `[PLATFORM] action refresh failed` error responses; clean sims also pass

## Related same-night fixes (see [[mirofish-fm-forecast-pilot-2026-09-03]])

- yfinance same-day NaN close → whole-SPY-series Alpaca IEX fallback
  (`fm_snapshot._spy_series_from_alpaca`, `feed=DataFeed.IEX`).
- `ZEP_API_URL` must be the BARE root — zep-cloud appends `/api/v2` itself
  (doubled prefix 404'd `graph/create`).
- Zhipu 429 (concurrency=30 burst) latched the gateway's daily HARD STOP —
  `MIROFISH_CONCURRENCY=6` now; 429 hard-stops surface `Retry-After`.
- Runbook: a killed runner leaves the flock on its orphaned
  `fm_mirofish_forecast.py` child — kill wrapper AND child before rerunning.

## State

Both cron lines REARMED (`FM_MIROFISH_ENABLED=1`; next fire Monday 2026-09-07
16:45 ET). Monday is the live gate-5 verification. Sep-4 sample lost (error
records on the dashboard ledger); Sep-7's run is the first T+1/T+5/T+20
baseline data point.
