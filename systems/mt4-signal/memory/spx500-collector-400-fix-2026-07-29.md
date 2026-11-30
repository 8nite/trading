---
title: SPX500 collector 400 fix — 2026-07-29 (env-var cleanup after strategy removal)
date_modified: 2026-07-29
tags: [signal-api, deployment, spx500, collector, config-drift, postmortem, k8s, gotcha]
status: deployed
related: [deployment-2026-07-20, LATEST-SUMMARY]
---

# SPX500 collector 400 fix — 2026-07-29

**Symptom**: `POST /api/v1/bars/ingest` returning HTTP 400 "no strategy
configured for symbol SPX500" once per minute, surfaced as the
"SPX500 collector still publishing" warning on the trading-dashboard
overview (`lib/actions.ts`).

## Root cause

SPX500 was decommissioned 2026-07-20 (strategy file removed; per
`PLAN.md`: "4 active strategies: XAUUSD, BTCUSD, USDINDEX, WTI
(SPX500 removed 2026-07-20)"). But the two env vars that drive symbol
allowlisting were **never cleaned up**:

- `INSTRUMENTS` (live scope) — still contained `SPX500`
- `COLLECTOR_INSTRUMENTS` — still contained `SPX500`

Flow producing the 400 (`internal/api/server.go:212` `handleIngestBars`):
1. Collector EA fetches `/api/v1/instruments?scope=collector` → SPX500
   still in list → keeps collecting + uploading SPX500 bars.
2. `collectorInstrumentEnabled("SPX500")` → true (`server.go:219`).
3. `instrumentEnabled("SPX500")` (live scope) → true (`server.go:227`).
4. `strategies.Lookup("SPX500")` → not found (no pine file) →
   `server.go:233` returns 400 "no strategy configured".

The 400 invariant at `server.go:233` is **correct** — it exists to
catch exactly this drift (live instrument listed but no strategy
loaded). Do not weaken it; fix the config instead.

## Fix

Removed `SPX500` from both env vars in `signal-api/k8s/deployment.yaml`
and on the live Deployment.

Live patch (minimal-change, avoids the image-tag drift — see gotcha):
```
kubectl set env deploy/signal-api -n algotrade \
  INSTRUMENTS=XAUUSD,BTCUSD,USDINDEX,WTI \
  COLLECTOR_INSTRUMENTS=XAUUSD,BTCUSD,USDINDEX,WTI
```

Source fix: `signal-api/k8s/deployment.yaml` lines 71 + 73.

## Verification

- After rollout, bar-ingest 400 count dropped to 0 within ~5 min
  (collector EA refreshes its instrument list every
  `instrument_refresh_min`, default 5m, and dynamically drops removed
  symbols — `SignalBarCollector.mq4` `MaybeRefreshInstruments` logs
  "Removed instrument: SPX500").
- Executor EA also stops polling `/signals/poll?symbol=SPX500` after
  its own 5m live-instrument refresh.
- trading-dashboard detector `mt4-spx500-collector-spam`
  (`lib/actions.ts`) self-resolves once the SPX500 agent log messages
  stop.

## GOTCHA — deployment.yaml image tag drift (caused a brief outage)

**`signal-api/k8s/deployment.yaml` had a stale image tag**
(`20260519-engine-log-compact`) that no longer exists in the registry
(garbage-collected). The live Deployment was running
`weekly-fixes-20260720` (set by a prior `kubectl set image`).

Applying the repo manifest verbatim (`kubectl apply -f
k8s/deployment.yaml`) reverted the image to the stale tag →
`ImagePullBackOff` → 0 ready pods (the old pod had been running from
node image cache, which was also pruned). Caused a ~2 min signal-api
outage before `kubectl rollout undo` restored the working ReplicaSet.

**Lesson (do not rediscover):**
1. For env-var-only changes to `signal-api`, prefer
   `kubectl set env deploy/signal-api ...` (targeted patch) over
   `kubectl apply -f k8s/deployment.yaml` (full manifest, risks
   reverting image to whatever stale tag the yaml carries).
2. Before `kubectl apply -f k8s/deployment.yaml`, diff the live image:
   `kubectl get deploy signal-api -n algotrade -o jsonpath='{.spec.template.spec.containers[0].image}'`
   and reconcile the yaml's `image:` first.
3. Image tags in this deployment.yaml drift because image bumps are
   done ad-hoc via `kubectl set image`, not by re-editing the yaml.

Corrected the yaml's `image:` to `weekly-fixes-20260720` so future
applies are safe — but treat that tag as a snapshot; re-verify before
any apply.

## Decommission checklist for a symbol (for next time)

When removing a symbol from production, do ALL of:
1. Delete the strategy pine from `signal-api/strategy/` + ConfigMap.
2. Remove the symbol from `INSTRUMENTS` and `COLLECTOR_INSTRUMENTS` in
   `signal-api/k8s/deployment.yaml`.
3. `kubectl set env` (or apply with a verified image tag) to roll.
4. Wait one collector refresh window (~5 min), confirm 0 400s.
5. Optionally remove the chart/EA from the broker terminal (not
   required once the server stops returning the symbol in the
   instruments list).
