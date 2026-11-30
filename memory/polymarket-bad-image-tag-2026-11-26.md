---
title: Polymarket blank paper tab — bad live image tag (2026-11-26)
date_modified: 2026-11-26
tags: [polymarket, k8s, image-pin, incident, dashboard, paper-trading, alertmanager]
status: active
related: [polymarket-infra-unstick-2026-11-19, polymarket-dashboard-2026-09-19, polymarket-health-cron-2026-11-21, INDEX]
---

# Polymarket blank paper tab — bad live image tag (2026-11-26)

## Symptom
- `/polymarket` paper tables stuck on the "Loading paper trades…" Suspense fallback — no rows. Alertmanager/Grafana criticals: `EngineDown`, `PolymarketProbeFailing`, `TradingPodRestart`.
- `/api/health` still reported `polymarket: ok` (stale equity from the dashboard 30s cache) — the health badge masked the outage for one TTL.

## Root cause
- Engine Deployment + `polymarket-fetch` CronJob were live-mutated to
  `registry.nexvision.cc/8nite/prediction-market:polymarket-v4.53-mirofish`
  — a dashboard-style `polymarket-` prefix on an engine tag. That tag does not
  exist in the registry (`NotFound`); the committed yaml pins were correct
  (`v4.53-mirofish`). The 07:00 ET autonomous cron log
  (`cron_4dybbaqemwr5mt2l`/`run_pac90g6mmwx7dasv`) confirms repo pins were still
  `v4.52-fills-gas` and clean then. The deploy history row
  (`v4.53-mirofish`, shadow, 2026-11-26) records the origin: the first apply
  used the mismatched `polymarket-v4.53-mirofish` tag and ImagePullBackOff;
  it was later corrected to the pushed tag.
- Result: engine pod `Init:ErrImagePull` (key-copy init pulls first), fetch job
  `ImagePullBackOff` (and `Forbid` blocked later cycles), watchdog job exit 1
  (health unreachable) → crashloop + Telegram alerts.

## Fix applied (all live-verified)
- Engine + fetch CronJob pins restored to `v4.53-mirofish`; new engine pod
  `polymarket-598b8fdc8-zqxxn` pulled, boot-recovered 4 open / 1532 settled,
  health 200, 5s ticks flowing, latency med ~118ms.
- Deleted stuck fetch job `polymarket-fetch-29928720` (bad tag) and created
  `polymarket-fetch-verify-260926` from the corrected CronJob — fresh cycle
  fetched 99 markets / 198 outcomes and entered price-history phase.
- Watchdog next scheduled job `polymarket-watchdog-29928730` Complete (healthy);
  Alertmanager `/api/v2/alerts` → 0 active (no Grafana in this stack — alerts
  are Prometheus → Alertmanager → Telegram).
- Authed `/polymarket` render: Paper simulation equity $119,349.86 / realized
  $110,717.56 / 8 open / 4 active windows; history 50 of 74 closed, 8 open
  holdings, 42 too-old windows; live + mirror panels render. First cold render
  immediately after engine restart still showed the fallback; second render
  (3.8s) had the full tables — cache warm, no code change needed.

## Durable lesson
- A wrong *live* image tag is invisible in git: compare `kubectl get deploy/cronjob
  -o jsonpath='{...image}'` against the yaml pins when a tab goes blank.
- `polymarket-*` is the DASHBOARD image-tag namespace; prediction-market engine
  tags are `v4.x-*`. Never mix them in `kubectl set image`.
- `Forbid` fetch crons need `activeDeadlineSeconds` (present: 1500) AND a clean
  image pin — a bad tag stalls silently until the stuck Job is deleted.

See also: [[polymarket-infra-unstick-2026-11-19]], [[polymarket-health-check-2026-11-19]]
