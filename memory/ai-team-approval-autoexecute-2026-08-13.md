---
date_modified: 2026-08-13
tags: [ai-team, approvals, auto-execute, executor, dashboard]
status: live
related: [ai-team-auto-approval-2026-08-04, ai-team-board-fixes-2026-08-05, ai-team-dashboard-2026-08-04]
---

# AI Team approval auto-execute loop (2026-08-13)

User request: approvals should auto-approve, proceed, and be logged to the dashboard.

## What was built

**Dashboard (trading-dashboard, image `approval-executor-20260813`):**
- `lib/ai-team.ts`: `ApprovalItem` gained `executed/executed_at/execution`; new
  `getApprovedUnexecuted()` + `markApprovalExecuted()` (writes FIX_AUDIT row).
  `saveBrief` auto-approve is now gated to `risk_level != "manual_only"`
  (registry rule — manual_only still waits for a human). A brief's `fix_attempts`
  with an id matching an approved approval auto-links it as executed
  (agent-applied path).
- New key-gated route `POST /api/ai-team/executions` `{id, execution}`.
- `GET /api/ai-team/approvals?status=approved&unexecuted=1` (key-gated).
- `middleware.ts`: added `/api/ai-team/executions` to PUBLIC_PATHS
  (route does its own key check). ⚠️ K8s pitfall: same image tag +
  `imagePullPolicy: IfNotPresent` = rollout reuses OLD cached image; must
  `set image ...@sha256:<new-digest>` after re-push.
- UI: ApprovalQueue copy now says "Auto-approve safe/risky"; ApprovalHistory
  shows `executed` badge + execution note.

**Host (`financial-assistance/scripts/ai-team/approval-executor.sh`, cron `*/15`):**
- Polls approved-unexecuted; executes mapped fixes:
  - `mt4.ack-cleanup*` → `~/signal-algo-trade/apply-compact.sh`
  - `mt4.restart-collector*` → `kubectl rollout restart -n algotrade deploy/signal-api`
    (NOTE: registry had wrong ns `signal-api`; actual ns is `algotrade` — fixed in registry)
  - everything else → marks `needs-agent` (daily brief agent receives them via
    precheck-executions.json and acts; result surfaces in fix log)
- Reports each result via python urllib POST (bash var must be passed as argv —
  shell vars are NOT exported to python, caused 401).

**Auto-approve setting:** enabled in Mongo
(`ai_settings._id="auto_approve", value:true`). Toggle also on /ai-team UI.

## Verified
- End-to-end: executor picked up 7 stale approved-unexecuted approvals
  (Aug 4–12 backlog), marked all executed with "needs-agent", 0 remaining.
- `fm.appr-trim-stops-20260812` → `{"ok":true,"executed":true}`.

## Operational notes
- Executor log: `financial-assistance/logs/approval-executor.log`.
- Agent prompts (ai-team-common.sh, brief + decision) now list
  `precheck-$sys-executions.json` — brief agents must execute those items and
  report via fix_attempts with matching id; decision jobs only note them.
