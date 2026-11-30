---
title: EA version reporting — SignalExecutor v2.10 + API capture
date_modified: 2026-08-06
tags: [ai-team, mt4, ea, signal-api, deploy, feature]
status: active
related: [ai-team-board-fixes-2026-08-05, ai-team-dashboard-2026-08-04]
---

# EA version reporting (SignalExecutor → signal-api)

## What changed

- **EA** `~/signal-algo-trade/releases/mt4/executor-ea/releases/SignalExecutor.mq4`
  bumped **2.09 → 2.10**: added `EA_VERSION = "2.10"` constant (must stay in sync
  with `#property version`) and sends `ea_version` on every outbound message:
  `POST /api/v1/signals/ack`, `POST /api/v1/positions/sync` (15s heartbeat),
  `POST /api/v1/logs` (request-level, stamped onto entries), `POST /api/v1/symbol-spec`.
- **signal-api**: `ea_version` accepted on ack/sync/logs; persisted per consumer
  in `consumerAccount`/`consumerBalanceEvent` (event log → survives restart &
  compaction; version-only change also appends an event). New
  `GET /api/v1/consumers` (consumer/admin key) returns
  `{consumer_id, ea_version, balance, equity, last_seen_at, age_seconds}`.
  `/healthz` runtime `agents[*]` now includes `ea_version` (from latest log entry).
  New store test: `TestConsumerEAVersionRecordedPersistedAndStampedOnLogs`.
- **dashboard**: `/mt4-signals` Agent Runtime table got an **EA Version** column
  (reads `runtime.agents[*].ea_version` from `/healthz`).

## Deployed

- `registry.nexvision.cc/8nite/signal-api:ea-version-20260806` (ns `algotrade`)
- `registry.nexvision.cc/8nite/trading-dashboard:ea-version-20260806` (ns `trading`)
- Verified live: healthz executor `ea_version=2.10`; consumers endpoint shows
  `executor-11646892 v2.10`, balance 6,462.36, age ~10s.

## Notes / open

- `SignalBarCollector` (collector EA) does NOT yet send a version — only
  SignalExecutor was updated. Same pattern can be applied to its repo file if
  needed.
- Dashboard "EA v2.09 push pending" health-check on the AI-team board should
  clear next MT4 brief run (EA now reports 2.10).
