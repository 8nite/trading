---
title: Fix Dashboard Overview Warnings + Memory Workflow — 2026-08-19
date_modified: 2026-08-19
tags: [fix, warnings, deploy, social, deepcopy, health, actions, memory, droid-config]
status: active
related: [INDEX, k8s-deploy-2026-07-22]
---

# Fix Dashboard Overview Warnings — 2026-08-19

## Problem

Dashboard overview showing false-positive "action required" warnings:

1. **DeepCopy "not connected"** — Always displayed as a yellow warning in the exposure panel header, even though DeepCopy is not configured. Pure noise.
2. **Social trade state push failures invisible** — `social-signals.py` was pushing to `http://127.0.0.1:3010` by default (wrong URL). The push failures were logged but never surfaced in the dashboard as action items.
3. **No automatic memory consultation** — Droid wasn't reading memory before tasks, leading to rediscovery of known facts.

## Changes

### 1. DeepCopy warning conditional (`app/page.tsx:326`)
```diff
-<span className="normal-case tracking-normal text-warn">DeepCopy follower: not connected</span>
+{process.env.DEEPCOPY_ENABLED && <span className="normal-case tracking-normal text-warn">DeepCopy follower: not connected</span>}
```
Warning only appears when `DEEPCOPY_ENABLED` env is explicitly set.

### 2. Social-trades staleness detector (`lib/actions.ts:311-342`)
New detector in the action-items engine:
- >2h old: info-level action item
- >6h old: warning-level action item  
- Never pushed: info-level action item

Imports `cachedSocialTradeState` from cache, fetches alongside other detectors.

### 3. Social-signals.py startup warning (`scripts/social-signals.py:54-60`)
When `DASHBOARD_URL` is localhost/127.0.0.1, logs a prominent startup warning telling the operator to set `DASHBOARD_URL` + `INGEST_API_KEY` env vars. Also added CLI arg support (args 3 and 4 for dashboard URL and ingest key).

### 4. Memory workflow enforced (`AGENTS.md`)
Created `AGENTS.md` at project root with mandatory memory-first workflow:
- Read `memory/INDEX.md` before any task
- Search memory for relevant docs
- Update INDEX.md after significant changes
- Create new memory docs for substantial changes
- Use subagents for parallel memory exploration

## Deploy

Image: `registry.nexvision.cc/8nite/trading-dashboard:fix-warnings-20260819`
- Built: `docker build` → 4a7af30a7892
- Pushed: digest sha256:a7b5337a...
- Applied: `kubectl apply -f k8s/deployment.yaml`
- Rolled out: ~12s, pod running

## Verification

- All 6 health sources: **ok**
- DeepCopy text: **gone** from overview HTML
- Social-signals push: **working** (`dashboard state pushed: {'ok': True, 'trades': 4, 'dryrun': False}`)
- No false action items in Attention Required panel

## Memory updated

- `memory/INDEX.md`: detector list, DeepCopy gap note, image tag
- `memory/k8s-deploy-2026-07-22.md`: deploy history table, build commands clarification
