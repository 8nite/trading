---
title: MiroFish sidecar missing — Polymarket advisor expires (2026-11-27)
date_modified: 2026-11-27
tags: [polymarket, mirofish, sidecar, advisor, incident, diagnosis]
status: resolved
related: [polymarket-paper-status-trim-fix-2026-11-26, polymarket-bad-image-tag-2026-11-26, INDEX]
---

# MiroFish sidecar missing → Polymarket advisor neutral (2026-11-27)

## Finding (diagnosis, not yet repaired)
User asked why paper trading "is not profiting". Paper equity is in fact up every
day (equity curve, no deposits/steps): 11-23 +114.51, 11-24 +2,697.67,
11-25 +2,150.14, 11-26 +1,792.55, 11-27 +87.91 (partial); broker realized
$111,114. The visible rows look losing because risk-cap TRIM sells winners
early and the bounded tape-500 shows 14/14 recent SETTLEs with `credited=$0`
— "settled 0W/8L" counts only settlement credits, while the visible 50 rows
still net **+$284.69**. Real-money live panel remains −$12.71, halted since
10-24 (separate, known).

## Real issue
The shared MiroFish sidecar container (`mirofish-fm-live:20260908-r6`,
127.0.0.1:5001) AND its image are gone (`docker ps -a` / `docker images`:
none; `run-sidecar.sh status` → DOWN). Likely removed during the 2026-11-26
disk-full cleanup. Consequence:
- 4-hourly producer cron `cron_95m5aywlmwxyuhae` failed 01:00 UTC with
  `request failed for /api/graph/ontology/generate (URLError)`.
- Engine advisor's latest artifact (generated 21:08:25Z, horizon 4h) expired
  01:00:14Z; `effective_mode=apply` is now a no-op (all baseline decisions).
- Counters: 486 active decisions, add 8 / suppress 6 / downsize 1 / flip 0,
  10,988 low_confidence of 12,525 evaluations — impact on P&L so far small.
- The live gateway on 172.17.0.1:8488 is the GLM chat proxy, NOT the MiroFish
  graph API; pointing the producer at it would not work.

## Restore (DONE 2026-11-27, user said "fix them")
- Rebuilt the pinned image from `upstream/mirofish/Dockerfile`:
  `mirofish-fm-live:20260908-r6`, digest `sha256:317e614c5ceb68529cead1099363d41ac4bc228a48022af2619602a94a9f7639`.
- `./upstream/mirofish/run-sidecar.sh start` (container runs with
  `--restart unless-stopped`); smoke `127.0.0.1:5001/api/simulation/list`
  returned 57 simulations.
- Reran the failed 4h producer once via ai-manager
  (`cron_95m5aywlmwxyuhae` / `run_0wwqyhe3mwycdnjc`): ok exit 0 in ~6m54s,
  HK proxy egress confirmed (`18.166.252.24 [HK]`), posted
  `pm_159e0528bb224601b83397cdc4c6fa3a` (`sim_348ab0ca6410`).
- Verified engine advisor `state=ACTIVE`, generated `2026-11-27T02:14:58Z`,
  forecasts BTC/ETH p_up 0.5 @ confidence 0.2, `effective_mode=apply`;
  authed `/polymarket` card shows ACTIVE with the new run (after its 30s
  cache expired — first read was stale, second was fresh). Engine health ok.
- FM forecast cron failure at 16:45 ET was unrelated: that run had
  `durationMs=0` and an empty log (never started), not a sidecar URLError.

## Durable lesson
`docker system prune` / disk cleanup can silently remove the shared MiroFish
sidecar container AND its pinned image; all three consumers expire to neutral
with no loud failure except the producer cron log. Keep the image rebuildable
from `upstream/mirofish/Dockerfile`; after any disk cleanup, smoke
`run-sidecar.sh status` before trusting advisor-driven paper decisions.

See also: [[mirofish-paper-decisions-2026-11-26]], [[polymarket-mirror-panel-2026-10-26]]
