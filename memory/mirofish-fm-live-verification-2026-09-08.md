---
title: MiroFish live verification, safety repairs, and dashboard rollout
date_modified: 2026-09-08
tags: [fund-manager, mirofish, glm, verification, live-pilot, paper-trading, deploy]
status: active
related: [mirofish-fm-live-pilot-2026-09-08, mirofish-fm-forecast-pilot-2026-09-03, k8s-deploy-2026-07-22]
---

# Verification outcome

Gateway and dashboard are deployed and verified against real services. **There
is still no completed valid live market forecast and no attributed order.**
Verification occurred September 8 UTC, still September 7 (Labor Day) in New York.
The user explicitly approved fixes, gateway restart, and dashboard deployment.
The bounded paper-account exception is recorded in `MIROFISH-FM-PLAN.md` §9a.

## Bugs found and fixed

- The prior sizing hook accepted invalid probabilities, negative infinity, and
  fractional quantities whose truncation could exceed the 10% reduction limit.
  Added strict numeric/range/whole-share checks and a paper-mode guard.
- Calendar unavailability now means no sizing influence, not a weekday guess.
  An existing locally `ok` record alone is insufficient: require SPY/v1 identity,
  matching run/session/snapshot digest, no validation errors, and successful
  canonical dashboard delivery.
- Runner persists an ineligible record before delivery, then appends a
  `dashboard_delivered: true` confirmation after success. Exact-session retry can
  repair missing delivery without new inference. `--allow-stale` records are
  quarantined. Resolver adds newly resolved keys to its in-run dedupe set so
  confirmation records cannot create duplicate outcomes.
- Gateway ties reservations to their admission date so an old-day completion
  cannot erase a new-day reservation after a health read rolls the date. Exact
  input-cap exhaustion now rejects dispatch consistently with readiness.
- Heartbeat carries readiness separately from reachability. Dashboard displays
  NOT READY / READINESS UNKNOWN instead of green, shows current usage, and says
  explicitly when there is no valid live forecast. Recent Orders shows the
  reduction and forecast session. Vitest now transforms JSX for render tests.

## Checks run

| Check | Result |
|---|---|
| Runner/snapshot/resolver/sizing/heartbeat regression suite | 60 passed |
| Gateway regression suite | 18 passed |
| Combined Python suites under `TZ=UTC` | 78 passed, one dependency deprecation warning |
| Dashboard unit tests, including six new panel render tests | 96 passed |
| Dashboard TypeScript and production build | passed |
| Source-only Docker build | passed |
| Wider existing order-state and position-cap suites | 29 passed, 1 pre-existing fixture failure |

The first parallel dashboard run timed out in `VAL-OVERSIGHT-070` at 5 seconds.
The unchanged test passed in isolation and the complete suite passed with one
worker. No timeout was increased.

The wider order test
`test_valid_existing_intent_recovery_bypasses_every_fresh_guard` constructs a
fake broker but does not patch `_get_broker`; with broker credentials deliberately
blanked it tries to construct the actual client and fails. The identical failure
was reproduced using the saved pre-change `orders.py`. No real broker credentials
were supplied to that test, and the unrelated test was left unchanged.

## Real-service evidence

- Alpaca paper account: ACTIVE, not trading-blocked. Market closed. Calendar
  excludes September 7 and reports next open September 8 at 09:30 ET.
- Restart preflight: gateway PID identified, zero outstanding reservations,
  no active forecast/simulation Python processes. Restart preserved the service
  address and caps (250 requests, 1M input tokens, 1M output tokens per NY day).
- Gateway after restart: `date=2026-09-07`, `ready=true`, expired stop cleared.
- Real `glm-5.3-max` diagnostic at `2026-09-08T02:05:03.271Z`: HTTP 200, expected
  JSON response, 95 input / 80 output tokens (69 reasoning), exactly one request,
  zero remaining reservations. This was a connectivity check, **not a forecast**.
  Evidence remains in `~/.mirofish/gateway-usage.jsonl`.
- Real runner at `2026-09-08T02:05:56Z`: Labor Day rejected before snapshot fetch
  or simulation, exit 0, usage delta zero. The `error` audit record explicitly
  states `market closed`; this schema does not yet have a separate `skipped`
  status. Its dashboard ingest succeeded.
- Public `/fund-manager`: HTTP 200, PAPER ONLY live-pilot banner, no-valid-forecast
  notice, MiroFish order column, current gateway day and 1req/95in/80out usage.
  Verified with an in-memory authenticated session, no saved credentials.
- Mongo: 0 canonical forecasts, 0 outcomes, 0 orders with `sizing.mirofish`.
  Heartbeat reports gateway `up=true, ready=true` and forecast cron armed.
- Fresh uncached public health at `2026-09-08T02:09:37.157Z`: HTTP 200, overall
  `ok`, all six sources `ok`. The fetch tool reused an older health response,
  so a separate cache-busted request established post-rollout freshness.

## Deployment and rollback

- Image: `registry.nexvision.cc/8nite/trading-dashboard:mirofish-live-20260908-r1`
- Digest: `sha256:63b77533d1269ec413cc1a2236d0b69d3d94047f0d46d3faaa8a9d04a6b98d4d`
- Kubernetes rollout: 1/1 ready, image digest matched the published image.
  Only the Deployment changed; Service, Ingress, Certificate, Namespace, and
  alert CronJob were unchanged.
- Build used an explicit source-only context, excluding credentials, logs,
  artifacts, memory, Git, and host build caches. Existing user code was preserved.
- Prior image: `registry.nexvision.cc/8nite/trading-dashboard:regulatory-shadow-20260907`
- Source backup: `/home/herbert/mirofish-verify-nktfmv6o/` (private directory).
- Dashboard rollback:
  `kubectl -n trading set image deployment/trading-dashboard trading-dashboard=registry.nexvision.cc/8nite/trading-dashboard:regulatory-shadow-20260907`
- Forecast kill switch: `FM_MIROFISH_ENABLED=0`; influence kill switch:
  `FM_MIROFISH_SIZING_ENABLED=0` in the host execution environment. Dashboard
  rollback alone does not disable the host sizing consumer.

## Remaining live checks

**Follow-up:** the September 8 16:45 ET run failed at graph extraction. The
extractor and ontology repairs, approved graph-service restart, and controlled
retry are recorded in [[mirofish-fm-extractor-repair-2026-09-08]].

The first valid live forecast must complete
the real snapshot → graph → simulation → report → max synthesis → validation →
canonical delivery path. Check matching forecast/run IDs and snapshot hash, actual
simulation progress, runtime, gateway spend, and outcome replay. No historical
rebuild, synthetic history, or holiday bypass was used.

Earliest influence from that forecast is September 9. Verify attribution only on
a naturally qualifying bearish-forecast BUY; bullish/no-edge forecasts and small
orders legitimately cause no reduction. No order was forced and no future watcher
was installed. Infrastructure success is not evidence of forecasting skill.
