---
title: MiroFish extractor and simulation handoff repairs
date_modified: 2026-09-08
tags: [fund-manager, mirofish, glm, zep-local, extractor, verification, live-pilot]
status: active
related: [mirofish-fm-live-verification-2026-09-08, mirofish-fm-live-pilot-2026-09-08, mirofish-fm-forecast-pilot-2026-09-03]
---

# Outcome

Extractor and ontology fixes are live and verified by real successful graph
builds. The sidecar handoff repair (r6 image) is live and verified by a real
12-round completed simulation with database-matching telemetry. The final
synthesis repair is live and verified by a **successful synthesis-only
recovery**: the first genuine Fund Manager forecast is delivered, immutable in
the dashboard's canonical collection, and eligible for the bounded paper-only
influence from the next session. The paper-only exception in
`MIROFISH-FM-PLAN.md` §9a is unchanged.

## September 8 scheduled failure

The 16:45 ET run loaded the frozen snapshot, then failed its graph build before
simulation. Local and dashboard error records agree:

- Run: `5378ab32-8b2a-4fa5-8095-4803a5749c15`
- Project: `proj_fa40323121fb`
- Graph: `mirofish_8a15ded9310b4fe0`
- Batch: `a7514de7-16d0-57df-841d-c931c3d6f0fe`
- Failed episode: `1479f11a-7f9a-5f85-b04c-94734012ea25`
- Three successful episodes, one failed episode, batch `partial`; no forecast.
- Six real provider calls: one low and five high; 4,217 input / 12,245 output
  tokens. Gateway remained ready, with no hard stop or outstanding reservation.

The failed 419-character episode failed JSON parsing on both attempts. Both
problematic completions used exactly 3,000 output tokens. This supports output
truncation as a contributor, but the historical `finish_reason` was not recorded,
so truncation is not directly proven.

## Defects repaired

1. Prompt type placeholders put `>` outside the JSON string, making the example
   itself invalid JSON.
2. The 3,000-token per-call allowance included reasoning. It is now 8,192, while
   the high alias and all daily gateway caps remain unchanged.
3. The extractor ignored completion status, salvaged a brace substring, and
   could treat a response with no JSON as successful. It now requires a stopped,
   non-refused completion, parses the entire object, and validates the complete
   graph before writes.
4. Retry remains bounded to one fresh extraction with a smaller requested graph.
   No model-content repair, placeholder data, HTTP retry, or quota bypass.
5. Failed batch items now carry structured extraction errors readable through
   the real SDK and the backend's existing failure handling.
6. The real SDK sends `entity_types`/`edge_types` arrays. The old ontology handler
   read `entities`/`edges`, so even the failed live graph had empty definitions.
   The handler now validates the arrays and indexes definitions by name. Old
   graphs are preserved, not silently migrated.

## Offline verification

| Check | Result |
|---|---|
| Extractor regression tests | 22 passed |
| Real zep-cloud 3.25.0 SDK contract tests against isolated services | 4 passed |
| Runner, snapshot, resolver, sizing, heartbeat, and gateway under `TZ=UTC` | 82 passed after handoff repair |
| Complete backend suite, isolated container with no external network | 137 passed |
| Same backend suite inside the actual replacement image | 137 passed |

The new regressions first failed against the old behavior. The initial combined
SDK run then exposed two ontology-related failures; both pass after correcting
the wire fields and asserting persisted type names. Upstream checks report one
existing `websockets.legacy` deprecation warning. No real provider calls or
production writes were made by the test suites.

The backend test runs have six existing Zep dependency escape-sequence warnings.
The new real-OASIS test first needed a public tokenizer cache that was absent
from the isolated image. A checksum-verified copy was mounted read-only, rather
than allowing test network access. A test assertion was corrected to read the
serialized `total_actions_count` field. Both complete backend runs then passed.
The final distinct test count across the three suites is **245**.

Test interpreter for the shim:
`/home/herbert/zep-extractor-fix-ie789icy/test-venv/bin/python`
(pytest 8.4.2, zep-cloud 3.25.0). Upstream tests use
`/home/herbert/financial-assistance/algo-trading/.venv/bin/python`.

No dashboard code or image changed in this repair. Its 96-test suite and build
were not rerun; the earlier rollout's evidence remains in
[[mirofish-fm-live-verification-2026-09-08]].

## Activation and state preservation

- Source backups: `/home/herbert/zep-extractor-fix-ie789icy/`.
- Consistent SQLite backup, verified with `PRAGMA quick_check`:
  `memory-before-restart-20260908T232943Z.db` in that private directory.
- Preflight: no active forecast/simulation processes, zero unprocessed episodes,
  zero gateway reservations. Existing batch was terminal `partial`.
- Only verified graph PID `2360226` was stopped. New graph PID `2819827` listens
  on the unchanged `172.17.0.1:8490` and passes `/healthz`.
- Gateway was not restarted or reset. Counters and caps were unchanged:
  6 requests / 4,217 input / 12,245 output, daily caps 250 / 1M / 1M.
- Frozen snapshot:
  `/home/herbert/.mirofish/fm/snapshots/2026-09-08.json`
- SHA256:
  `3571ebdb21587ea7835a714d67babd44a612db80e01eb5313c431a1e9bf31666`
- Retry uses `--session-date 2026-09-08`, no `--allow-stale`, no dry run, no
  forced trade. Existing one-valid-forecast dedupe and delivery checks remain.

## First controlled retry and newly discovered blocker

Started around 19:30 ET (23:30 UTC). Background PID `2820366`; progress log:
`/tmp/droid-bg-1788910220313.out`. It reused the unchanged frozen snapshot and
completed all four graph chunks:

- Project `proj_1a4da058bc0d`
- Graph `mirofish_28ebccbf79a74ad3`: 3 nodes, 0 edges; 10 entity type definitions
  and 9 edge type definitions persisted.
- Batch `f57ea718-9b69-52fc-b073-68eab5fcc12e`: `succeeded`, four items.
- Simulation `sim_4b19d5a3887f` completed its actual loop in 14.9 seconds, but
  `run_state.json` remained `running`, with zero rounds and actions recorded.
- The simulation database had 15 trace rows, while the expected
  `reddit/actions.jsonl` did not exist.

The standalone Reddit script never wrote the action/completion events consumed
by the controller. It then waited indefinitely for interview commands, while
the controller correctly required process exit before publishing completion.
This was not another provider stall.

The host forecast process (`2820367`) was terminated **before** stopping the
simulation through its normal API, preventing it from falling through to report
generation with incomplete evidence. The simulation is now `stopped`. The
interrupted host process did not append a terminal forecast record; its log,
simulation state, and database remain the evidence. No forecast was fabricated.

Gateway after this retry: 19 requests / 29,754 input / 21,855 output, zero
reservations and no hard stop. Retry-only delta: 13 / 25,537 / 9,610.

## Sidecar handoff repair and deployment

- Reddit API jobs now use the existing instrumented
  `run_parallel_simulation.py --reddit-only`, not a new logging implementation.
- `/api/simulation/start` accepts a strict boolean `wait_for_commands`, default
  `true` for compatibility. Fund Manager explicitly sends `false`, resulting in
  `--no-wait`. The process-exit and optional graph-ingestion barriers are retained.
- Initial Reddit action counts now come from committed database traces; the
  cursor advances before inference so seeded posts are not counted twice.
- Fund Manager refuses report generation unless the terminal simulation status
  includes positive integer round and action counts.
- Regression coverage includes a real two-round OASIS loop against an isolated
  loopback model stub: clean process exit, completion events, and exactly eight
  action records matching the database (two seeded posts plus six agent actions).
  This is offline evidence, not a market forecast.

Source backups and source-only build context:
`/home/herbert/mirofish-sidecar-fix-zy29fdqa/`. Only three changed runtime sources
and the new test file were layered onto the existing verified r5 image.
No credentials, uploads, or container writable layer were put in the image.

- Image: `mirofish-fm-live:20260908-r6`
- Image ID:
  `sha256:b7ac41f4c15e3baa0ad8a050cf3712238cd34fa9d3e91e33df627865c6a578e8`
- Previous image: `mirofish-fm-shadow:20260904-r5`
- Previous container preserved, stopped, as `mirofish-before-r6-20260908`,
  including its logs and writable layer. It was not deleted.
- Ports unchanged: `127.0.0.1:3900` and `127.0.0.1:5001`.
- Uploads bind unchanged: `/home/herbert/mirofish/backend/uploads`.
- `run-sidecar.sh` now selects r6. Shell syntax check passed.
- New live API rejects a non-boolean wait policy before simulation creation.
- Real-provider routing remains the local gateway, low alias, no boost provider.
- No inference was spent during deployment. Gateway counters remained exactly
  19 / 29,754 / 21,855, with unchanged daily caps.

## Additional approved retry

Started around 19:54 ET (23:54 UTC), PID `2860100`, log
`/tmp/droid-bg-1788911639142.out`. It loaded the same frozen snapshot.

- Project `proj_b876ba40fdf6`, graph `mirofish_271cbfa390a14c51`.
- Batch `7e1c4896-c858-5f43-aa5e-a74f7ea3c1bf`: all four items succeeded.
- Simulation `sim_3509e64cf25d`: `completed` at `2026-09-08T23:56:40.211624`,
  12/12 rounds and five actions.
- Verified 12 completed-round events, one simulation-end event, five action-log
  records, and exactly five non-refresh/non-signup database traces.
- Runner advanced normally to reporting. Report `report_94b5825e67a1` completed
  (5,315 characters).
- Final glm-5.3-max synthesis then failed: the provider spent 4,094 of the
  4,096 completion allowance on reasoning and returned empty content. Run
  `77d9cf74-b9cb-43ae-bb37-d6eb84cc8254` was recorded locally as `error`; its
  dashboard run record and trace initially returned HTTP 500 (transient; the
  same-minute host heartbeat delivered, and both records were re-delivered
  successfully later without new inference).
- No forecast was fabricated. Snapshot, caps, and guards were unchanged.

## Final synthesis repair and synthesis-only recovery

The user explicitly approved fixing the final token allowance and **one
synthesis-only recovery** reusing the completed simulation and report (no
graph/simulation/report rebuild, no new inference beyond one final call).

Runner changes (`fm_mirofish_forecast.py`, backups in
`/home/herbert/mirofish-synthesis-fix-z5hlpams/`):

- Final call allowance is `FINAL_MAX_TOKENS = 16384`, still trivially inside
  the unchanged daily gateway caps.
- `finish_reason == "length"` is now a hard error naming the allowance, and an
  empty/no-JSON response names its finish reason. Truncated JSON is never parsed.
- New `--resume-synthesis SIM_ID` path: GETs only (simulation, run-status,
  report), requires completed simulation plus positive integer round/action
  evidence, completed non-empty report, and matching simulation/report graph
  identity. It never posts to ontology/graph/simulation-start/report-generate.
  The run record carries `sim.resumed_from` for provenance.
- Dashboard push failures now log the HTTP status and response body (the 500s
  above were undiagnosable without it).

Offline verification: host/gateway suite grew from 82 to **96 passed** (14 new
tests cover the allowance, truncation/empty-content rejection, GET-only resume
provenance and its failure modes, and an end-to-end resume that fails closed if
any rebuild path is invoked). Test interpreter for that suite:
`/home/herbert/financial-assistance/algo-trading/.venv/bin/python`.

## Recovered forecast (2026-09-08 session)

Recovery run `386027e2-6fd5-47e1-9789-132558518e98`, started ~20:20 ET:

- Resumed `sim_3509e64cf25d` (12 rounds, 5 actions) and `report_94b5825e67a1`;
  frozen snapshot unchanged (`3571ebdb…`).
- Final call: 4,043 input / 3,122 output tokens (2,560 reasoning + 562 answer).
  Run usage delta: exactly 1 request. Gateway after: 66 / 178,145 / 44,364 of
  250 / 1M / 1M.
- Forecast `294414f1-4fd3-5a1d-9f35-083e13d297e1` (deterministic per
  schema/target/session), validated with zero errors:
  t1 prob_up 0.48, −8 bps expected (−95/−6/+85 p10/p50/p90);
  t5 0.47, −18 bps; t20 0.52, +22 bps.
- Delivered and verified in Mongo: canonical
  `fm_mirofish_forecasts` `_id` `SPY:2026-09-08:fm-mirofish-forecast/v1`;
  all three 2026-09-08 run records and decision traces present (two `error`,
  one `forecast_issued`). `dashboard_delivered: true` persisted locally.
- The t1 horizon satisfies the bearish condition (`prob_up < 0.50` and
  `expected_return_bps < 0`), so from **2026-09-09** new paper BUY/STRONG_BUY
  orders with ≥10 shares are eligible for the ≤10% reduction; attribution is
  recorded per order. No order attribution exists yet (markets were closed).

## Post-recovery hardening checks (same evening)

- Host suite grew to **84 passed** (6 more): cron double-fire dedupe re-push
  (succeeds with zero inference and no local rewrite when already confirmed;
  appends a confirmation when unconfirmed; exits 1 on re-push failure), holiday
  skip exit-0 path, push HTTP body logging, and the real 2026-09-08 forecast
  values through the sizing gate (inactive on 09-08, 100→90 shares on 09-09,
  stale again on 09-10).
- A production re-run of the delivered session exercised the dedupe branch end
  to end: exit 0, gateway counters unchanged (66 / 178,145 / 44,364), zero new
  local rows, idempotent re-push. Same-session reruns are free and safe.
- Catch-up audit: no session needs it. 09-03/09-04 were pre-approval shadow era
  (dry-run + failed records only); 09-05/06 weekend; 09-07 Labor Day correctly
  skipped pre-inference; 09-08 delivered. Historical catch-up is refused by
  design (`load_or_build` rejects stale/historical snapshots; `--allow-stale`
  is test-only), preserving point-in-time integrity.
- Readiness for the 2026-09-09 16:45 ET cron: gateway ready, zep-local healthy
  (3 graphs), sidecar API responding. Expected full-pipeline cost ≈ 50–60
  requests of the 250 daily cap.

## Live firings (user-approved token spend, same evening)

- **Truncation-guard probe (1 request):** forced a 64-token allowance against
  the real provider. It failed exactly like 2026-09-08 (empty content) and the
  new guard rejected it loudly: `final forecast truncated at max_tokens=64
  (finish_reason=length, content_chars=0)`. Yesterday's silent empty response
  can no longer pass.
- **Full pipeline rehearsal (44 requests, run `eb82544f`):** complete
  unattended run via `--allow-stale` — ontology, graph, 12-round simulation
  (12 actions), report, 16k synthesis (t1 0.49 / −3 bps), both dashboard
  pushes. Status correctly `quarantined` with exit 1; record carries the test
  snapshot (`69321cfb…`, test dir) and never touched the frozen live snapshot.
- **Quarantine isolation verified in Mongo:** canonical forecasts still exactly
  1 (the live `294414f1`); the rehearsal added only a `quarantined` run record
  and a `quarantined` decision trace.
- **Sizing consumer probe:** `_mirofish_latest_valid_forecast()` against the
  real file still returns the live 09-08 forecast (0.48 / −8 bps); the
  quarantined rehearsal is invisible to it.
- Gateway after all live work: 111 / 304,108 / 67,440 of 250 / 1M / 1M —
  headroom intact for the 2026-09-09 16:45 ET cron.

## 2026-09-09 pre-cutoff verification (morning, 0 tokens)

- A direct live run plus a full manual run of `fm-mirofish-cron.sh` both
  rejected cleanly at the snapshot stage: `snapshot runs after the 16:30 ET
  cutoff (now 07:5x ET) — running earlier would violate the point-in-time
  contract`. Zero gateway spend (0/0/0 on the fresh NY day), both rejections
  audited locally and in Mongo, canonical still exactly 1, heartbeat status
  freshly pushed, resolver ran with 0 newly resolved (correct — nothing
  matured), wrapper exit 1 as designed.
- Conclusion: every stage of the production path is now verified except live
  GLM inference for the 09-09 session, which is time-gated by design — today's
  official close does not exist until 16:30 ET. The next live window is the
  16:45 ET cron (or any manual fire after 16:30 ET).

Do not launch further real retries beyond the explicitly approved ones. No
cron, gateway limit, snapshot, account mode, or promotion gate was changed.
