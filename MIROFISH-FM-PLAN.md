# FM-first MiroFish integration — implementation plan

Status: ACTIVE (implementation started 2026-09-03). Original plan agreed 2026-09-03.
Owner note: this file is the working contract for the FM MiroFish shadow pilot.
Tick the checklist as phases land; record any deviation in "Deviations" at the bottom.

**Current exception (approved September 7 ET / September 8 UTC):** the user
authorized real forecasts plus bounded influence on the existing Alpaca paper
account, overriding the 126-session wait after a valid live forecast and safety
checks. The scope and verification status are in §9a. All broader promotion gates
remain unchanged. Historical shadow-only wording below describes the original
contract, superseded only by this explicit exception.

## 0. Decision and boundaries

MiroFish (OASIS crowd simulation, `~/mirofish` sidecar) becomes an **independent,
after-close forecasting sidecar for Fund Manager**, running on GLM-5.3 via the Z.AI
Coding Plan endpoint.

It will NOT:
- enter FM's `0.50 fundamental / 0.20 news / 0.30 technical` blend,
- join the five-persona debate,
- create/modify/close orders or change position sizes,
- block or delay the existing FM workflow,
- read FM candidate scores, debate output, or orders (one-way: market data → forecast).

GLM-5.3 sufficiency, call-path math, and the OASIS `max_iteration=1` correction are
documented in `memory/mirofish-fm-forecast-pilot-2026-09-03.md`.

## 1. Daily workflow (America/New_York, NYSE calendar)

| Time | Step |
|---|---|
| 13:00 / 13:15 / 16:30 | Existing FM cron unchanged |
| 16:45 | Freeze input snapshot (cutoff 16:30) |
| 17:00 | One MiroFish shadow run (≤60 min hard deadline) |
| ≤18:00 | Validate → ingest → local store |
| 18:00 | Resolver: label matured T+1/T+5/T+20 forecasts vs official closes |

Any MiroFish failure ⇒ FM continues normally; the failure is logged and pushed.

**Target**: SPY only (primary). Horizons T+1, T+5, T+20 (NYSE sessions, official
close-to-close). Expand universe later, only after SPY pipeline is reliable.

## 2. Frozen input snapshot

Only data timestamped ≤ 16:30 ET on session date:
- SPY daily OHLCV + 1/5/20/60-session returns, 20d realized vol, volume stats,
  52w high/low distance (yfinance, `auto_adjust=True`, official close).
- Context series: VIX, DXY, US10Y yields.
- Scheduled macro releases + timestamped public headlines when a local source exists.
- Excluded: FM scores/ranks/orders, persona debate, prior MiroFish forecasts,
  anything after cutoff.

Snapshot file: `~/.mirofish/fm/snapshots/<session-date>.json` + `.sha256`. The forecast
must reference the snapshot SHA-256; runner rejects a run whose sources violate cutoff.

## 3. MiroFish pilot configuration

| Setting | Value |
|---|---|
| Platform | Reddit only |
| Agents | 24 versioned static profiles (not FM's five personas) |
| Active agents/round | 3–6 (hard max 6) |
| Rounds | ≤12 (`MIROFISH_MAX_ROUNDS`) |
| LLM concurrency | 3 (`MIROFISH_CONCURRENCY`, replaces hardcoded 30) |
| Seed | `MIROFISH_SEED` (deterministic active-agent selection) |
| Report depth | `MIROFISH_REPORT_MAX_TOOL_CALLS` (default 5), iterations (default 5) |
| Runs/day | 1, wall-clock ≤60 min |

## 4. opencode-go routing (migrated 2026-10-09 — Z.AI retired, code 1113)

2026-10-09: Z.AI balance exhausted (code 1113) and the user directed off Z.AI
entirely. The gateway now calls `opencode run --format json` per request
(model `opencode-go/muse-spark-1.3-contributor`; effort low→#high,
high/max→#xhigh) instead of `https://api.z.ai/api/coding/paas/v4`.
Sidecar `.env`, runner, aliases, caps, and telemetry are unchanged — only
`Gateway.call_upstream` branches on `GATEWAY_UPSTREAM=opencode` (default;
`"zai"` keeps the legacy HTTPS path dormant). No token file needed on the
new path; output length is uncapped client-side (downstream validation
still fails closed). 23 gateway tests pass. Original Z.AI wiring below is
historical; do not re-arm it without a recharge.

```
FM shadow runner → MiroFish sidecar → GLM gateway (host, 172.17.0.1:8488)
                                     → `opencode run` CLI (opencode-go/muse-spark-1.3-contributor)
```
(Z.AI `https://api.z.ai/api/coding/paas/v4` retired 2026-10-09: balance
exhausted, code 1113. Legacy HTTPS path kept dormant behind
`GATEWAY_UPSTREAM=zai` for emergency fallback only.)

- Gateway binds the docker bridge IP (container-reachable, not LAN-exposed) + supports
  `GLM_GATEWAY_HOST=127.0.0.1` for local testing. Optional `GLM_GATEWAY_TOKEN` in.
- Legacy Z.AI token (dormant since 2026-10-09 migration): was read only in
  the gateway from `GLM_TOKEN_FILE` (default `~/z.ai_token`, mode 0600).
  MiroFish `.env` gets `LLM_BASE_URL=http://172.17.0.1:8488/v1`,
  `LLM_MODEL_NAME=glm-5.3-low`, `LLM_API_KEY=<gateway token or dummy>`.
- Aliases: `glm-5.3-low|high|max` → opencode-go `muse-spark-1.3-contributor`
  + explicit effort→variant (low→high, high/max→xhigh). Alias names kept so
  sidecar `.env` and runner are untouched.
- Upstream risk: opencode-go account quota/errors surface as gateway
  hard-stop/transient per `classify()`; no Z.AI fallback without a recharge.

**Routing (implementation note)**: MiroFish has one process-level model env, so ALL
sidecar-internal calls run the `low` alias (bulk actions/profiles/ontology/report).
The **final forecast extraction is a runner-side direct gateway call with
the `max` alias** (report digest + strict JSON contract). Cost shows up in
gateway telemetry.

## 5. Token and request caps (per NY calendar day, state on disk)

- Input ≤ 1,000,000 tokens; output (incl. reasoning) ≤ 1,000,000; requests ≤ 250.
- Gateway reserves `max_tokens` output allowance pre-dispatch, reconciles actual usage.
- Hard stop on 401/403/429/quota markers/policy errors (no retry); exactly one retry
  for transient 5xx/network/CLI failures; never retry a throttled request.
- Telemetry: `~/.mirofish/gateway-usage.jsonl` (no prompts, no auth material) +
  `GET /usage` summary; runner embeds before/after delta in the run doc.
- Redaction: normal logs never contain authorization headers or prompt text.

## 6. Forecast contract (`fm-mirofish-forecast/v1`)

```json
{
  "schema_version": "fm-mirofish-forecast/v1",
  "forecast_id": "uuid", "run_id": "uuid",
  "target": "SPY", "session_date": "YYYY-MM-DD", "as_of": "ISO-8601",
  "input_snapshot_sha256": "hex",
  "model": {"name": "glm-5.3", "final_reasoning_effort": "max"},
  "horizons": {
    "t1": {"expected_return_bps": 0, "prob_up": 0.5,
           "p10_return_bps": 0, "p50_return_bps": 0, "p90_return_bps": 0,
           "driver_ids": [], "invalidation_conditions": []},
    "t5": {}, "t20": {}
  }
}
```

Validation (runner, strict): prob_up∈[0,1]; p10≤p50≤p90; finite numerics; return bounds
(±1000 bps T+1, ±1500 T+5, ±2500 T+20); known driver ids; snapshot hash match; exactly
one immutable forecast per (target, session, schema_version). Invalid ⇒ status
`quarantined`, never silently repaired, never published as valid.

## 7. Storage and dashboard

- Host truth: `~/.mirofish/fm/{snapshots,forecasts.jsonl,outcomes.jsonl}`.
- Dashboard (via `POST /api/ingest/fm-mirofish` and `/api/ingest/fm-mirofish-outcome`):
  Mongo `fm_mirofish_runs` (`_id date:run`), `fm_mirofish_forecasts` (immutable,
  `_id forecast_id`, insert-no-overwrite), `fm_mirofish_outcomes` (`_id
  forecast_id:horizon`, appended). Usage embedded in the run doc (gateway delta) instead
  of a separate collection.
- FM page panel: SHADOW ONLY banner, last run/forecast, horizon probabilities +
  ranges, snapshot integrity, token/request/cap consumption, schema failures, resolved
  performance vs baselines. No secrets on the dashboard.

## 8. Prospective evaluation (no synthetic history)

T+n = nth NYSE session after forecast; official close-to-close returns.
Baselines: (1) zero/historical up-rate, (2) previous-session direction, (3) simple
trend, (4) existing FM point-in-time forecast (comparator only), (5) offline combo
model fit WITHOUT touching holdout. Metrics: Brier, log loss, direction accuracy,
expected-return MAE, rank-IC, calibration error, interval coverage, regime splits,
hypothetical reduce-only portfolio effect.

## 9. Shadow phases and promotion gates

- ≥126 trading sessions shadow-only: first 63 = stabilization + rule freeze, next 63 =
  untouched holdout. T+20 stays diagnostic until ≥252 sessions.
- Promotion requires ALL: ≥95% valid scheduled runs; zero point-in-time violations;
  <5% schema failures; ≥5% relative Brier/log-loss improvement over best baseline;
  positive skill with block-bootstrap 95% CI; calibration error ≤0.08; no material
  regime degradation; reduce-only offline overlay improves drawdown/risk-adjusted
  return; separate human approval + FM calibration-policy review.
- First permitted influence: capped **max 10% size reduction**. Never open/enlarge/
  reverse/directly close. Never inside the FM score blend.

### 9a. Approved bounded paper pilot, verified 2026-09-08 UTC

- User approved: real forecasts and trading influence; retain the existing paper
  account; override the 126-session wait after a valid live forecast and safety
  checks. After verification exposed guard gaps, the user explicitly approved
  fixing them, restarting the gateway, and deploying the dashboard.
- Consumer: `algo-trading/execution/orders.py`, after existing sizing and caps.
  Only BUY/STRONG_BUY, whole-share orders of at least 10 shares. A finite T+1
  `prob_up < 0.5` and negative expected return can remove
  `floor(shares * min(configured_cap, 0.10))` shares. No increases, trade
  initiation, exits, scoring, debate, core allocation, or hedge changes.
- Require paper broker mode, a validated SPY v1 record with matching run/session/
  snapshot hash, and confirmed successful canonical dashboard delivery.
  Unconfirmed delivery, dry-run/test records, malformed values, fractional
  quantities, or unavailable exchange calendar leave the original sizing intact.
  The forecast applies only on its next confirmed NYSE session.
- Host records append `dashboard_delivered: true` only after successful canonical
  ingest. Delivery retries reuse the immutable forecast, never regenerate it.
  Resolver deduplication covers these repeated confirmation records.
- Service and dashboard rollout verified, but **no valid live forecast or
  attributed order yet**. A real `glm-5.3-max` diagnostic succeeded with 95 input /
  80 output tokens; it was not saved as a forecast. The real holiday run exited 0
  with a market-closed audit and zero inference spend.
- The September 8 scheduled run failed graph extraction. Approved extractor,
  sidecar handoff, and final-synthesis repairs are now deployed. The controlled
  retry completed its real 12-round simulation and report; an approved
  synthesis-only recovery (`--resume-synthesis`, one bounded final call) then
  produced the **first valid live forecast**: t1 prob_up 0.48, −8 bps expected,
  canonically delivered and verified in Mongo. Its mildly bearish t1 makes new
  paper BUY/STRONG_BUY orders eligible for the ≤10% reduction on September 9.
  No historical rebuild, holiday bypass, or forced trade. Natural order
  attribution is the remaining unverified step.
- First five eligible sessions: check snapshot/hash identity, positive simulation
  progress and terminal report, final max-alias usage, canonical identity match,
  gateway caps/readiness, outcome deduplication, and any real order attribution.
  These are operational checks, not proof of predictive skill. A failure must not
  be relabelled as a successful forecast.
- Kill switches: `FM_MIROFISH_ENABLED=0` for forecasts and
  `FM_MIROFISH_SIZING_ENABLED=0` for influence. Disable influence for a provenance,
  calendar, broker-mode, or cap violation; re-arm only after the cause is fixed
  and a valid real forecast passes the same checks. Broader influence still
  requires §9, the calibration policy, and separate human approval.

Evidence and rollout/rollback details:
`memory/mirofish-fm-live-verification-2026-09-08.md`.
Graph/sidecar repair and controlled retry:
`memory/mirofish-fm-extractor-repair-2026-09-08.md`.

### 9b. Paper score-tilt approval, 2026-11-26

- User approved making MiroFish a real decision input for all paper systems.
- FM adds a reduce-only score tilt before the legacy BUY threshold. It is
  evaluated only for non-calibrated, non-held candidates whose native decision
  is already BUY/STRONG_BUY; it may downgrade that decision to HOLD but can
  never create/strengthen SELL or affect holdings/exits.
- Hard cap: 0.02 score points. Freshness uses the authoritative Alpaca NYSE
  calendar with no weekday/UTC fallback. Missing calendar, malformed forecast,
  undelivered record, or stale session means zero influence.
- The existing ≤10% surviving-BUY size reduction remains in force. Attribution
  is stored on workflow funnel rows, decision traces, signals, sizing, and
  orders. Kill switches: `FM_MIROFISH_TILT_ENABLED=0` and
  `FM_MIROFISH_SIZING_ENABLED=0`.
- Daily snapshot seeds now include point-in-time FM-universe Mongo headlines;
  thin holiday seeds retain the labelled snapshot-derived fallback. The
  expected-slot watchdog detects missed runs and retries one missed start.

## 10. Implementation checklist

- [x] Phase 0 — plan file; correct outdated "thousands of calls per sim" memory doc;
      `chmod 600 ~/z.ai_token`
- [x] Phase 1 — GLM gateway in `~/mirofish/glm_gateway/` (aliases, caps, telemetry,
      retry/stop policy) + unit tests with stub upstream + live smoke probe
      **(14/14 pytest PASS; live probe through gateway → Z.AI returned `ok`, usage
      17/3/20 tokens, caps + NY-date state verified)**
- [x] Phase 2 — MiroFish env knobs: `MIROFISH_CONCURRENCY` (semaphore 30→env),
      `MIROFISH_SEED`, report-depth envs; behavior identical when unset
      **(py_compile PASS)**
- [x] Phase 3 — `fm_snapshot.py` + `fm_mirofish_forecast.py` (runner, strict
      validation, DRYRUN path, decision trace)
      **(validation unit tests PASS; live snapshot built: SPY 765.16, RV20 7.37%,
      VIX 14.32, 2 events; yfinance same-day close NOT published at 22:25 ET —
      runner fails closed with a named cause, strict cutoff verified)**
- [x] Phase 4 — `fm_mirofish_resolver.py` + `fm_mirofish_evaluate.py` (local jsonl
      truth, baselines, metrics) **(synthetic end-to-end PASS incl. idempotency)**
- [x] Phase 5 — ingest types `fm-mirofish` + `fm-mirofish-outcome`; `lib/fm-mirofish.ts`
      reader; FM page panel **(tsc + `npm run build` PASS; local e2e: ingest 200s,
      forecast immutability proven by tampered replay, panel renders with SHADOW ONLY
      banner; test docs cleaned from Mongo afterwards)**
- [x] Phase 6 — cron lines guarded `FM_MIROFISH_ENABLED=0` (16:45 forecast via
      `fm-mirofish-cron.sh` wrapper incl. gateway start; 18:00 resolver); DRYRUN
      smoke PASS **(activation still requires §11 user steps)**

## 12. Phase 7 — local memory for the graph stage (Zep Cloud replacement) — DONE 2026-09-04

MiroFish's ontology→graph stage previously required `ZEP_API_KEY` (Zep Cloud,
`zep-cloud==3.25.0` SDK, base_url pinned to `api.getzep.com/api/v2`, with a hard
guard against self-hosted endpoints). Replaced with **zep_local**:

| Piece | Where | Notes |
|---|---|---|
| zep_local shim | `~/mirofish/zep_local/` (`zep_local_server.py`, `test_zep_local_contract.py`, `run-zep-local.sh`) | Local Zep-API-v2-compatible service: SQLite+WAL store, FTS5/BM25 search, graph lifecycle, `entity-types` ontology, full batch API (create → items → process → poll, incl. reconciliation paths), single-episode add, paged nodes/edges (`Zep-Next-Cursor`), `node.get_edges`. Entity/relation **extraction runs locally via the GLM gateway** (`glm-5.3-high`, JSON mode, ontology-constrained prompt, 1 retry then item marked failed → batch terminal `partial`). Graphify-style export per build: `~/.mirofish/zep-local/exports/<graph_id>.json` + self-contained HTML viewer. Binds `172.17.0.1:8490` (docker bridge), optional `ZEP_LOCAL_TOKEN`. |
| MiroFish opt-in | `backend/app/utils/zep.py` | `ZEP_API_URL` env now sets the SDK base_url (was: ValueError "Cloud-only"). Unset ⇒ Zep Cloud, byte-identical behavior. Legacy guard test updated to assert the opt-in. |
| Cron wiring | `fm-mirofish-cron.sh` | Wrapper starts zep_local after the gateway. |

**Verification**: contract tests drive the REAL `zep-cloud==3.25.0` SDK against the
shim with a stub LLM — full lifecycle + batch reconciliation paths, 2/2 PASS
(scratch venv `/tmp/zep-test-venv`). Wire quirks discovered and handled: SDK
`create()` requires a client-supplied `graph_id`; `delete` expects 200 + JSON body
(not 204); all SDK models alias `uuid` → `uuid_`; ids are arbitrary strings, not hex.

**Activation update (§11 simplifies)**: `ZEP_API_KEY` is NO LONGER NEEDED.
Set in `~/mirofish/.env`: `ZEP_API_URL=http://172.17.0.1:8490/api/v2` and
`ZEP_API_KEY=local-memory` (any non-empty string passes MiroFish's config check).
Remaining user steps: sidecar `.env` fill + restart (compose re-reads .env), then
flip the cron guard.

## 11. Known blockers / user steps for full activation

1. `ZEP_API_KEY` required by MiroFish graph stage — user must supply (HSI pilot never
   activated for the same reason).
2. `~/mirofish/.env` must be filled with gateway URL/alias + Zep key; sidecar restarted.
3. Cron lines stay guarded OFF until 1–2 are done; shadow activation = set
   `FM_MIROFISH_ENABLED=1` in the cron env.
4. First 5 sessions: pure instrumentation — verify token burn vs caps, runtime, schema
   validity before trusting anything.

## Deviations log

- 2026-10-10 (opencode `finish_reason` repair): the 10-09 16:45 run — first
  full pipeline test on the opencode upstream — died at graph build with
  `extraction incomplete (finish_reason=None)`, and a 10-10 manual retry for
  the same session failed identically (systematic, not transient). Root cause:
  `call_opencode` returned choices without `finish_reason` (Z.AI's API always
  set it) while zep-local strictly requires `"stop"`
  (`zep_local_server.py:212`). One-line gateway fix: exit-0-with-text maps to
  `"finish_reason": "stop"` (+ test assertion; 23 gateway / 84 FM-shadow /
  22 extractor tests pass; `test_zep_local_contract.py` uncollectable —
  pre-existing missing `zep_cloud` SDK). Gateway restarted, live probe returns
  `stop` + valid JSON. Post-fix full-session rerun launched; result lands in
  `forecasts.jsonl`. Revert: drop the field (re-breaks extraction).
- 2026-10-08 (freeze, Z.AI balance exhausted): live probe proved upstream
  code 1113 "Insufficient balance or no resource package" — every forecast
  since ~Sep 19 died at ontology/generate (sidecar 502). Forecast cron set
  `FM_MIROFISH_ENABLED=0` (no more daily error rows); 18:00 resolver +
  5-min heartbeat stay armed so Sep 15–18 T+5/T+20 keep resolving and the
  dashboard keeps showing honest last-error age. UPDATE 2026-10-09: Z.AI
  retired per user direction — gateway migrated to opencode-go CLI (23 tests,
  e2e 200) and the forecast cron is re-armed (`=1`); today's 16:45 run is
  the first full pipeline test on the new upstream. Revert: `GATEWAY_UPSTREAM=zai`
  + recharge Z.AI. UPDATE 2026-10-09: Z.AI
  retired per user direction — gateway migrated to opencode-go CLI and the
  forecast cron is re-armed (`=1`); today's 16:45 run is the first full
  pipeline test on the new upstream. Gateway `classify()` now
  checks body code 1113 before the generic 429 branch so the recorded reason
  reads "insufficient balance — recharge needed" (18 gateway tests pass,
  gateway restarted). Re-arm (cron flag →1) only after a Z.AI recharge +
  a manual probe returning 200. HSI/MT4 stay as-is (same dead balance).
- 2026-10-09 (overview visibility): the outage was invisible on overview
  because no detector watched `fm_mirofish_*`. Added cached readers +
  `fm-mirofish-frozen` (info, guard off) / `fm-mirofish-quota` + `-stalled` +
  `-heartbeat` (warning) detectors in `lib/actions.ts` + 6 tests
  (`tests/mirofish-actions.test.ts`); live `/api/actions` verified showing
  the frozen-info item. Fixed detector edge cases found live (Infinity age,
  NaN stall gate).
- 2026-10-09 (gateway hardening): nested `error.code` 1113 check (Z.AI nests
  it; flat-only check missed the live 429), `/healthz` `s["stopped"]`
  KeyError on fresh state files, +2 tests (20 gateway tests pass). One free
  429 probe recorded the truthful stop reason; gateway restarted twice
  (second restart: process had died silently sometime after the first —
  no crash in log, cause unknown, worth watching).
- 2026-10-09 (opencode-go migration): per user direction Z.AI is retired.
  Gateway upstream is now `opencode run` CLI (23 tests pass); e2e probe
  through the gateway returned 200 consumed by the sidecar contract.
  Forecast cron re-armed (`FM_MIROFISH_ENABLED=1`) — today's 16:45 run is
  the first full pipeline test on the new upstream. Revert: set
  `GATEWAY_UPSTREAM=zai` in the gateway env + recharge Z.AI.
  (replaces the bare status cron line, chains the heartbeat): restarts
  gateway / zep-local / sidecar when down, flap guard 3/h then LOUD,
  trading logic untouched. Kill-tested live (gateway DOWN → recovered).
  Hardened `run-gateway.sh` / `run-zep-local.sh` stop paths with the
  `[g]`-bracket trick — bare `pkill -f` matches the caller's own `bash -c`
  command line and kills your shell (did exactly that today).

- 2026-09-08 UTC: user-approved bounded paper exception in §9a implemented and
  guarded. Gateway restarted; dashboard `mirofish-live-20260908-r1` deployed.
  Real provider connectivity and holiday skip verified; complete market-forecast
  and natural-order verification remain time-gated, not claimed complete.
- 2026-09-03: routing deviation recorded in §4 (single low-alias sidecar env; max only
  on runner-side final call) — per-stage model selection would require deeper MiroFish
  surgery; final max-effort call compensates.
- 2026-09-03: `fm_mirofish_usage` collection folded into run docs (`usage_delta`) —
  gateway attribution per run is window-based; a dedicated collection adds no query value.
- 2026-09-04 (pre-first-run audit repairs): §5 output reservation now actually
  persisted pre-dispatch and reconciled after (concurrency-proven); §6/§7
  one-immutable-forecast rule enforced host-side (deterministic id + skip) and
  dashboard-side (natural-key canonical collection, conflicting replay → 409, runs
  insert-only); §8 baselines horizon-specific (n-session up-rate / prev-dir / fixed
  5d trend); §9 CI is a true 95% (p2.5/p97.5); §3 active-agent 3–6 clamp enforced in
  BOTH sidecar runners + pinned image `mirofish-fm-shadow:20260904-r1` (reddit runner
  was the unpatched one being executed); snapshots fail-closed revalidated, `--allow-stale`
  quarantined to `snapshots-test/`; cron wrapper propagates failure; heartbeat every
  5 min with guard auto-read from crontab.
- 2026-09-04 (first production attempt, evening): §2 snapshot provider deviation —
  SPY series may swap wholesale to **Alpaca IEX** when yfinance leaves the
  same-day close NaN after the cutoff (whole-series swap keeps returns
  internally consistent; provenance in `sources.spy_provider` + snapshot note).
  Sidecar env: `ZEP_API_URL` must be the BARE root (SDK appends `/api/v2`).
  **Sep-4 sample missed**: three consecutive mid-sim stalls (OASIS round 1,
  unresolved — watchdog added in image `20260904-r3`) plus a Zhipu 429 hard
  stop at 21:11 ET. Cron stays disarmed through the weekend; Monday = stall
  diagnosis → fix → rearm → gate-5 verification.
- 2026-09-04 (late evening — stall SOLVED, pipeline hardened, cron REARMED):
  root cause of the three stalls PROVEN by injected-crash repro — an exception
  raised outside an OASIS action handler's internal try/except kills the
  platform task silently and every agent spins forever in
  `Channel.read_from_send_queue` (0.1s poll). Gateway usage log confirmed each
  stall followed a clean 200 (no error, no retry). Fixes in pinned image
  `mirofish-fm-shadow:20260904-r5` (build-time patch, anchors pinned to oasis
  0.2.5): platform dispatch now per-message fault-tolerant (any raise → logged
  `[PLATFORM]` error response, loop survives), channel reads bounded (300s
  TimeoutError), stall watchdog retained. Verified offline: the same injected
  crash hung the unpatched sim forever and completes 12 rounds in 2.6s on r5.
  `MIROFISH_CONCURRENCY=6` (30 burst tripped the 429); gateway 429 hard-stop
  now surfaces `Retry-After`. Cron REARMED (`FM_MIROFISH_ENABLED=1`, next fire
  Monday 2026-09-07 16:45 ET) — Monday is the live gate-5 verification.
