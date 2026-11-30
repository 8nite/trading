---
title: MT4 false critical — legacy agents trip health check (2026-08-13)
date_modified: 2026-08-13
tags: [mt4, dashboard, bug-fix, health, alerts, agents, signal-api]
status: active
related: [INDEX, build-2026-07-20, ai-team-followups-2026-08-06, ea-version-reporting-2026-08-06]
---

# MT4 critical "unhealthy agent" false alarm — root cause + fix (2026-08-13)

## Symptom
Dashboard `/api/health` reported MT4 Signals **down — "unhealthy agent"**
(overall = down), and the overview fired a **critical** "2 agent(s) in ERROR"
action. Yet the live MT4 pipeline was fully healthy: bars fresh, signals
executing, no ERROR logs in signal-api.

## Root cause
signal-api `/healthz` always emits three agent entries — `collector`
(SignalBarCollector), `executor` (SignalExecutor), `trader` (SignalTrader).
The collector/executor EAs were **superseded by the unified SignalTrader v3.02**
(both ingest + execution), so they never report and are permanently
`observed:false, healthy:false`. Dashboard health logic counted ANY
`healthy:false` agent as an error:

- `lib/health.ts` — `agents.find(a => !a.healthy || a.level === "ERROR")` → down
- `lib/actions.ts` — same filter → critical "agent(s) in ERROR" item

## Fix
Only **observed** agents count toward agent health; unobserved entries are
legacy names, ignored:

- `lib/health.ts`: filter `agents` to `a.observed`. New `noAgentsReporting`
  guard (`agents.length === 0 && stale.length > 0 && !marketClosed`) keeps a
  REAL outage (EA fully dead) classified as down with reason
  "no EA agents reporting".
- `lib/actions.ts`: same observed-only filter; new critical
  `mt4-no-agents-reporting` item replaces the false one for the real-outage
  case.
- MT4 page Agent Runtime table untouched (shows raw agent facts).

## Deployed
- Image: `registry.nexvision.cc/8nite/trading-dashboard:mt4-health-fix-20260813`
- `kubectl apply -f k8s/deployment.yaml` + rollout — verified live:
  `/api/health` overall **ok**, MT4 **ok**; alerts evaluator clean
  (no MT4 critical item; remaining MT4 items are warnings: execution gap,
  WTI WR, concentration).

## Gotchas (do not rediscover)
- signal-api healthz agent list is STATIC: collector/executor/trader are
  always present. `observed:false` = legacy/unused EA name, NOT a fault.
- A dead EA surfaces as stale bars; if bars also go stale with zero observed
  agents, `mt4-no-agents-reporting` fires — that is the real-outage signal.
- k8s apply: `dashboard-secret` now lives in `k8s/secret.yaml` (GIT-IGNORED,
  moved 2026-08-13 to stop committing live keys in deployment.yaml). Apply
  order: `kubectl apply -f k8s/secret.yaml -f k8s/deployment.yaml`.
  INGEST_API_KEY/ALERTS_API_KEY are the full-length values there.
