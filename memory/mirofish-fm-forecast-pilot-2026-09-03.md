---
title: FM MiroFish shadow forecast pilot — gateway, runner, resolver, dashboard
date_modified: 2026-09-04
tags: [mirofish, fund-manager, shadow-forecast, glm, zai, gateway, sidecar, advisory, sop]
status: active
related: [mirofish-hsi-rehearsal-pilot-2026-08-18, fm2-core-harness-readiness-2026-08-31, ai-team-llm-decisions-2026-08-08]
---

# FM MiroFish shadow forecast pilot (2026-09-03)

Implementation of the consolidated plan: **`MIROFISH-FM-PLAN.md`** (repo root — the
working contract, checklist, deviations log). Read it first; this doc records what
shipped and the operational gotchas.

## What was built

| Piece | Where | Notes |
|---|---|---|
| GLM gateway | `~/mirofish/glm_gateway/` (`glm_gateway.py`, `test_glm_gateway.py`, `run-gateway.sh`) | stdlib-only enforcing proxy → Z.AI Coding Plan endpoint. Aliases `glm-5.3-low/high/max` → `glm-5.3` + explicit `reasoning_effort`. Daily caps (1M in / 1M out / 250 req, NY-day state on disk, output reservation), hard-stop on 401/403/429/code-1113 (never retried), exactly 1 retry for 5xx/network. JSONL usage log (no prompts/auth). Binds `172.17.0.1:8488` (docker bridge — sidecar-reachable, not LAN-exposed); `GLM_GATEWAY_HOST=127.0.0.1` for tests. Token: only the gateway reads `~/z.ai_token` (mode 0600). **14/14 pytest PASS + live smoke PASS** (1 tiny request, usage accounted). |
| MiroFish knobs | `~/mirofish/backend/scripts/run_parallel_simulation.py`, `backend/app/services/report_agent.py` | `MIROFISH_CONCURRENCY` (was hardcoded semaphore=30 ×2), `MIROFISH_SEED` (module-level `random.seed`), `MIROFISH_REPORT_MAX_TOOL_CALLS/MAX_ITERATIONS/MIN_TOOL_CALLS`. Behavior identical when unset. |
| Snapshot builder | `~/financial-assistance/scripts/mirofish/fm_snapshot.py` | Frozen point-in-time market state (SPY+VIX+DXY+US10Y daily bars, derived returns/vol/VIX, scheduled macro events via `macro.events.get_upcoming_events`), canonical-JSON sha256, written to `~/.mirofish/fm/snapshots/<date>.json`(+`.sha256`). Strict cutoff 16:30 ET; **fails closed** when the source hasn't published the session close. |
| Shadow runner | `.../fm_mirofish_forecast.py` | Guarded `FM_MIROFISH_ENABLED` + DRYRUN. MiroFish flow (multipart ontology → graph → reddit-only create/prepare → start(max_rounds) → report) then **runner-side final forecast via gateway `glm-5.3-max`** with the strict JSON contract (`fm-mirofish-forecast/v1`). Validation: prob_up∈[0,1], p10≤p50≤p90, finite, per-horizon bps bounds (±1000/1500/2500, tails ×2), driver-id regex, snapshot-hash binding. Invalid → `quarantined` (never repaired/published as valid). Local truth: `~/.mirofish/fm/forecasts.jsonl`. Pushes `/api/ingest/fm-mirofish` + decision-trace (`mirofish-fm`). |
| Resolver + evaluator | `.../fm_mirofish_resolver.py`, `.../fm_mirofish_evaluate.py` | Resolver labels matured t1/t5/t20 vs official close-to-close (yfinance 2y bars), computes **frozen baselines from the forecast's own snapshot series** (zero/up-rate, prev-dir, trend5 — hard preds capped 0.99/0.01), appends `~/.mirofish/fm/outcomes.jsonl`, pushes `/api/ingest/fm-mirofish-outcome`. Idempotent by (forecast_id, horizon). Evaluator: Brier (model + baselines), dir-hit, expected-bps MAE, calibration error, interval coverage, block-bootstrap skill CI → `evaluation-latest.json`. |
| Dashboard | `app/api/ingest/[type]/route.ts`, `lib/fm-mirofish.ts`, `app/fund-manager/page.tsx` | Collections `fm_mirofish_runs` (`date:run_id`), `fm_mirofish_forecasts` (**immutable** — `$setOnInsert`, tampered-replay proven), `fm_mirofish_outcomes` (`forecast_id:horizon`). Usage embedded in run docs (no separate usage collection). FM page: "MiroFish Crowd Forecast (SPY, after close)" panel with **SHADOW ONLY — NOT USED FOR TRADING** banner, horizon cards, per-horizon Brier vs zero-baseline table. Additive edits only on the dirty page. |
| Cron | crontab (backups: `~/cron-backups/crontab-backup-20260904-pre-fix.txt`, `/tmp/crontab-backup-20260903`) | 16:45 forecast (`fm-mirofish-cron.sh` wrapper: gateway+zep start → forecast → resolver; non-zero exit on any failure) + 18:00 resolver + `*/5` standalone heartbeat. Guard history: armed `=1` 2026-09-04 morning → **disarmed `=0` same day for the audit-repair session** (rearm only after the post-close manual run passes — see repair section below). Wrapper sources FA .env for INGEST_API_KEY. Logs → `trading-dashboard/logs/fm-mirofish*.log`. |

## Call-count / cost correction
OASIS `SocialAgent` defaults `max_iteration=1` → ONE model request per active-agent
action. Pilot run (≤12 rounds × ≤6 active + profiles + report) is tens to low hundreds
of calls; reasoning tokens are the cost driver. The old "thousands of calls per sim"
note in [[mirofish-hsi-rehearsal-pilot-2026-08-18]] is corrected.

## Routing deviation (recorded in plan §4 + Deviations)
MiroFish has ONE process-level model env → sidecar runs `glm-5.3-low` for everything;
the final forecast is a runner-side gateway call at `glm-5.3-max`. Flip sidecar
`LLM_MODEL_NAME=glm-5.3-high` if report quality disappoints (visible in gateway telemetry).

## Gotchas found during implementation
- **yfinance same-day daily close can be NaN late in the session** (22:25 ET on
  2026-09-03): the bar exists with Volume but `Close=NaN` → snapshot fails closed.
  If this persists past ~17:00 ET, switch the snapshot to a feed that publishes
  same-day closes (Alpaca IEX bars are already used for entry pricing).
- MiroFish ontology endpoint is multipart-only (JSON body silently fails) — the HSI
  driver's multipart pattern is load-bearing.
- Sourcing `.env.local` in bash mangles values (quotes/$-expansion); parse env files
  in Python with `shlex` instead.
- Gateway state file (`~/.mirofish/gateway-state.json`) keys hard-stop by NY calendar
  day — restarts never reset caps mid-day; a hard-stop clears automatically next day.
- Local e2e wrote test docs to the shared in-cluster Mongo (dev server + port-forward
  target the SAME database as prod) — cleaned to 0 counts after verification. Remember
  this whenever testing ingest locally.

## Activation checklist (user steps, plan §11)
1. ~~Supply `ZEP_API_KEY`~~ **REMOVED 2026-09-04** — the graph stage now runs on
   local memory (zep_local shim), no Zep Cloud account needed.
2. Fill `~/mirofish/.env`: `LLM_BASE_URL=http://172.17.0.1:8488/v1`,
   `LLM_MODEL_NAME=glm-5.3-low`, `LLM_API_KEY=<any non-empty string>`,
   `MIROFISH_CONCURRENCY=3`, `MIROFISH_SEED=42`,
   `ZEP_API_URL=http://172.17.0.1:8490/api/v2`, `ZEP_API_KEY=local-memory`;
   restart sidecar.
3. `~/mirofish/glm_gateway/run-gateway.sh start` (or let the cron wrapper start it)
   — the cron wrapper also starts `zep_local/run-zep-local.sh`.
4. Set `FM_MIROFISH_ENABLED=1` on the 16:45 cron line. First 5 sessions:
   instrumentation only — check token burn vs caps, runtime, schema validity.

## Phase 7 — zep_local: local memory for the graph stage (2026-09-04)
`~/mirofish/zep_local/` — a Zep-API-v2-compatible shim (SQLite + FTS5/BM25) so the
MiroFish ontology→graph stage runs WITHOUT Zep Cloud. Extraction of entities/relations
runs locally via the GLM gateway (`glm-5.3-high`, ontology-constrained JSON prompt,
per-episode, 1 retry); each finished build exports a graphify-style
`exports/<graph_id>.json` + self-contained HTML viewer. `backend/app/utils/zep.py`
now honors `ZEP_API_URL` (was a hard ValueError); unset keeps Zep Cloud byte-identical.
Contract-proven against the REAL `zep-cloud==3.25.0` SDK (2/2 tests in
`test_zep_local_contract.py`, scratch venv). SDK wire quirks to remember:
`graph.create` requires a client-supplied `graph_id`; `delete` must return 200+JSON
(not 204); every model aliases `uuid`→`uuid_`; ids are arbitrary strings.
Gateway→shim division of labor: gateway owns the token + daily caps; zep_local owns
graph memory + extraction; both bind the docker bridge (172.17.0.1) so the sidecar
reaches them while the LAN cannot.

## SOP — operations runbook

### Services (all bind 172.17.0.1 = docker bridge; sidecar-reachable, LAN-safe)

| Service | Control | Health | State |
|---|---|---|---|
| GLM gateway (:8488) | `~/mirofish/glm_gateway/run-gateway.sh start\|stop\|status` | `curl 172.17.0.1:8488/healthz` (`/usage` for caps; **never 127.0.0.1** — loopback is not bound and once masked zep-local via a stale process) | `~/.mirofish/gateway-state.json` + `gateway-usage.jsonl`; token `~/z.ai_token` (0600, auto-reload on rotation) |
| zep_local (:8490) | `~/mirofish/zep_local/run-zep-local.sh start\|stop\|status` | `curl 172.17.0.1:8490/healthz` | `~/.mirofish/zep-local/memory.db` + `exports/<graph_id>.html/.json` |
| MiroFish sidecar (:5001 API, :3900 UI) | `~/mirofish/run-sidecar.sh start\|stop\|status` (plain `docker run` — classic compose 1.29 is incompatible with the current engine: `KeyError: 'ContainerConfig'`) | `curl 127.0.0.1:5001/api/simulation/list` | pinned image `mirofish-fm-shadow:20260904-r1` (built from patched source; no file mounts), `~/mirofish/.env` (restart to re-read) |

Start order: gateway → zep_local → sidecar. The 16:45 cron wrapper auto-starts the
two host services if down; the sidecar is `restart: unless-stopped`.

### Daily flow (NYSE day, America/New_York)

13:00 / 13:15 / 16:30 existing FM crons (UNTOUCHED) → **16:45** `fm-mirofish-cron.sh`
(guarded `FM_MIROFISH_ENABLED=1` when live): gateway+zep_local up → snapshot
(fail-closed cutoff 16:30) → MiroFish run → glm-5.3-max forecast → validate → ingest →
**18:00** resolver (labels matured T+1/T+5/T+20, pushes outcomes). Evaluator anytime:
`.../fm_mirofish_evaluate.py` → `~/.mirofish/fm/evaluation-latest.json`.

### Verification ladder (activation day)

1. Both healthz UP + sidecar reachable.
2. Gateway smoke: one tiny chat completion via `172.17.0.1:8488` (see glm_gateway tests).
3. Runner wiring without sidecar: `FM_MIROFISH_DRYRUN=1 fm_mirofish_forecast.py` →
   local `~/.mirofish/fm/forecasts.jsonl` + dashboard push (status dryrun).
4. First live run: watch `logs/fm-mirofish.log` + `gateway-usage.jsonl` delta vs caps.

### Kill switches / rollback (all reversible)

- **Cron guard**: `FM_MIROFISH_ENABLED=0` (installed default) → cron lines no-op.
- **Gateway hard-stop**: on 401/403/429/quota-1113 the gateway self-disables for the
  NY calendar day (no retries, no fallback to the unfunded general endpoint); clears
  automatically next day.
- **Back to Zep Cloud**: unset `ZEP_API_URL` in `~/mirofish/.env` + restart sidecar
  (shim stays installed but unused; `app/utils/zep.py` default path unchanged).
- Local truth (`~/.mirofish/fm/`) survives everything; Mongo copies are display-only.

### Troubleshooting quick hits

- `503 gateway-hard-stop` → quota/throttle; check `/usage` + Z.AI console; no action
  clears it same-day (by design).
- `SNAPSHOT REJECTED ... CLOSE IS NOT PUBLISHED` → yfinance same-day daily close still
  NaN (documented gotcha); retry after ~17:00 ET or investigate feed; `--allow-stale`
  is for wiring tests ONLY (never cron).
- Graph build stuck/`partial` batch → check `logs/zep-local.log` for extraction errors;
  failed items carry `extraction_error` on the episode row; run exits non-zero and FM
  continues unaffected.
- Quarantined forecast on the FM panel = schema validation failure; see
  `validation_errors` in the run doc — never manually "fix" the forecast, fix the prompt/
  validator and let the next run regenerate.

## 2026-09-04 audit + repair session (first real run never happened)

A parallel read-only audit found 20+ confirmed defects on paths DRYRUN never
exercised. All repaired 2026-09-04 (cron disarmed during repairs; rearm gated on
the post-close manual run). Key fixes, by file:

- `fm_mirofish_forecast.py`: gateway default → `172.17.0.1:8488`; poll
  `runner_status` (was empty `status` → run never completed within budget); final
  gateway call handles the JSON dict + HTTPError (was `ValueError` on every
  success); report read from `markdown_content` (was metadata JSON fallback);
  `--session-date` honored; per-session flock; deterministic
  `forecast_id = uuid5(schema:target:session)`; valid-forecast dedupe skips the
  expensive rerun; snapshot-hash + session binding validated.
- `fm_snapshot.py`: cached snapshots fail-closed revalidated (schema / session /
  SPY bar date / sha256 — the 2026-09-03 snapshot with a 09-02 bar is rejected);
  `--allow-stale` builds go to `~/.mirofish/fm/snapshots-test/` (production runs
  can never see them); historical sessions refuse to build.
- `fm-mirofish-cron.sh`: non-zero exit on service-start/forecast/resolver failure;
  resolver still runs after a failed forecast.
- `glm_gateway.py`: output reservations are PERSISTED pre-dispatch
  (`reserved_output_tokens` in state) and reconciled on success/failure —
  concurrent requests can no longer overrun the daily output cap (concurrency
  regression test added). 15/15 pytest.
- `zep_local_server.py`: default extraction URL → bridge gateway (loopback was
  unreachable → empty graphs); batch stays `processing` until EVERY episode is
  processed; `failed_items` counts only real failures; `completed_at` only on
  terminal. Real-SDK contract tests 4/4.
- Sidecar: `run_reddit_simulation.py` (the script the pilot actually executes) now
  honors `MIROFISH_SEED`/`MIROFISH_CONCURRENCY` + hard-clamps active agents to
  3–6 (was up to ~29/round); parallel runner got the same clamp. Pinned image
  `mirofish-fm-shadow:20260904-r1` built from source (`.dockerignore` excludes
  `.env*`), compose no longer needs the zep.py mount.
- Resolver: baselines are horizon-specific (n-session up-rate / n-session
  prev-dir / fixed 5d trend — the same 1-session priors were attached to t5/t20);
  ALL local outcomes replay to the dashboard each run in idempotent chunks (a
  transient push failure no longer loses outcomes forever).
- Evaluator: bootstrap CI now uses the true 95% interval (p2.5/p97.5 — 5/95 was a
  90% CI that could pass the promotion gate too easily).
- Dashboard: `fm_mirofish_runs` insert-only (immutable audit); canonical forecasts
  keyed by `(target, session_date, schema_version)` — identical replay idempotent,
  conflicting content → 409; FM panel renders the forecast from the canonical
  collection, not the run-embedded copy; service badges render STALE (not green)
  when the heartbeat is >15 min old.
- Heartbeat: `*/5` standalone cron (self-sources FA .env via shlex); guard badge
  reads the INSTALLED crontab, so arming/disarming is reflected automatically.

Remaining after repairs: post-close manual production run (16:30+ ET), then rearm
both cron lines to `FM_MIROFISH_ENABLED=1`. Dashboard image with the ingest/UI
fixes: `mirofish-fixes-20260904` (deployed 2026-09-04; rollback =
`mission-20260822`).

## 2026-09-04 evening — first production attempt (gate 5): Sep-4 sample missed

Four runs (r3–r6), 124 req / 390,717 in / 77,646 out tokens, **no forecast**.
Two real bugs found and fixed live, one unresolved, one hard-stop:

- **Alpaca IEX same-day-close fallback** (`fm_snapshot._spy_series_from_alpaca`):
  yfinance's 20:09 ET SPY close was still NaN. Whole-SPY-series swap on
  weekday evenings post-cutoff; provenance in `sources.spy_provider` + note.
  Creds `APCA_*` (FA root .env) or `ALPACA_*`; `feed=DataFeed.IEX` (SIP
  blocked), `Adjustment.SPLIT`. Tests 22/22.
- **ZEP_API_URL must be the BARE root**: zep-cloud 3.25.0 appends `/api/v2`
  itself — a suffixed value double-prefixed every path (404 `graph/create`).
  Sidecar `.env` fixed; `zep.py` normalizes; zep-local router collapses
  repeated prefixes. Backend 7/7, contract 4/4. Sidecar image now
  `mirofish-fm-shadow:20260904-r3` (adds an asyncio stall watchdog).
- **UNRESOLVED → RESOLVED (late evening)**: root cause PROVEN by injected-crash
  repro — an exception outside an OASIS action handler's internal try/except
  kills the platform task silently (exception stored on the never-awaited
  task) and every agent spins forever in `Channel.read_from_send_queue`'s
  0.1s poll. Gateway usage log confirmed each stall followed a clean 200.
  Pinned image `mirofish-fm-shadow:20260904-r5` bakes the fix
  (`backend/patches/apply_oasis_resilience.py` at build, anchors pinned to
  oasis 0.2.5): platform dispatch per-message fault-tolerant (any raise →
  logged `[PLATFORM]` error response, loop survives), channel reads bounded
  (300s TimeoutError), stall watchdog retained. Verified offline: the same
  injected crash hung the unpatched sim forever and completes 12 rounds in
  2.6s on r5. Debug harness kept in `~/mirofish/debug/`.
- **Zhipu 429 → daily HARD STOP** (21:11:59 ET, concurrency=30 burst): the
  gateway latched `until 23:59:59` (restart-persistent, by design; auto-clears
  on the ET date roll). `MIROFISH_CONCURRENCY=6` now; gateway 429 hard-stop
  surfaces `Retry-After` so Monday's log shows whether 429s are transient.
- Runbook: a killed runner leaves the flock on its orphaned python child —
  kill wrapper AND child before rerunning.
- Cron REARMED (`FM_MIROFISH_ENABLED=1` on both lines, next fire Monday
  2026-09-07 16:45 ET) — Monday is the live gate-5 verification (3–6 agents,
  report usage, valid forecast, dashboard identity, cap burn).
