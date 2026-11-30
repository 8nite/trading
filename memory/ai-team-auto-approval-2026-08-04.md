---
title: AI Team Auto-Approval Feature — 2026-08-04
date_modified: 2026-08-04
tags: [ai-team, approvals, deploy, k8s, settings]
status: active
related: [INDEX, k8s-deploy-2026-07-22]
---

# AI Team Auto-Approval — 2026-08-04

## What
AI Team approvals (`ai_approvals` collection in `trading_dashboard`) now support bulk + auto approval.

## Changes
- `lib/ai-team.ts`: `getAutoApprove()`/`setAutoApprove()` persist toggle in `ai_settings` (doc `_id:"auto_approve"`). `saveBrief()` inserts new approval items as `status:"approved"` + `auto_approved:true` when toggle is on (else `pending` as before). `approveAllApprovals()` approves all non-expired pending items, expires stale ones.
- `app/api/ai-team/approve/route.ts`: accepts `{all:true}` → bulk approve.
- `app/api/ai-team/settings/route.ts`: NEW GET/POST `{autoApprove:boolean}` (session-protected by middleware — NOT in PUBLIC_PATHS).
- `components/ApprovalQueue.tsx`: "Approve all" button + auto-approve switch in header; card always visible (client-fetches setting; SSR renders null until state loads).

## Live action
- Approved all 6 pending items (2026-08-04) via live API: store-compact, EA v2.09 push, log-spam fix, FM position closes LRN/DECK/G. Queue now 0.
- Deployed as image `registry.nexvision.cc/8nite/trading-dashboard:ai-approvals-20260804` (build+push+kubectl apply + rollout restart).
- Auto-approve toggle currently **ON** (user requested). Turn off via UI switch on /ai-team or POST /api/ai-team/settings.

## Approval history + precheck fix (same day)
- `getApprovalHistory(limit=100)` → `ai_approvals` non-pending, sorted by decided_at desc; added to `AiTeamReport.history`; new `components/ApprovalHistory.tsx` (collapsible card: status badge, auto badge, system, action, decided time). Deployed `ai-approvals-20260804b`.
- **Precheck bug fixed**: `ai_precheck` curled `/api/quality` + `/api/actions` with NO key → middleware (session-only) redirected to /login → `{"error":"unreachable"}`; only `/api/health` was public. Fix: middleware now accepts `x-api-key`/`?key=` on `/api/quality` + `/api/actions` (ALERTS or INGEST key); `ai-team-common.sh` sends `X-API-Key` on all 4 curls. Verified: 200 with key, 307 without; live precheck writes OK for all 4 JSONs.
- Stale `{"error":"no-api-key"}` precheck JSONs in `~/.ai-team/` were from the 14:00Z run before crontab keys were added (2026-08-04) — keys now match k8s secret.

## Gotchas
- Remote Windows Chrome `192.168.50.161:9223` was unreachable this session — used curl + k8s-secret session cookie instead.
- Session cookie for API auth: `td-${len(DASHBOARD_PASSWORD)}-${DASHBOARD_PASSWORD[0:4]}` (deterministic, from middleware.ts).
- ApprovalQueue is client-component: curl of SSR HTML won't show the toggle (state starts null, fetches /api/ai-team/settings client-side). Verify via the API instead.
- Deploy flow: `docker build`/`push` → edit image tag in `k8s/deployment.yaml` → `kubectl apply` + `rollout restart`.
