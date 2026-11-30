---
title: AI Team — daily AI briefs + self-healing dashboard tab
date_modified: 2026-08-04
tags: [ai-team, briefs, dashboard, cron, behavior-checks, self-healing, approvals, fix-allowlist]
status: active
related: [build-2026-07-20, oversight-v2-2026-07-22, hsi-decisions-tab-2026-07-24, project_cronjobs]
---

# AI Team — daily briefs, behavior checks, self-healing (2026-08-04)

New `/ai-team` dashboard tab + host-side AI cron reorganization. Each trading system's
AI work runs Mon–Fri on its own schedule, writes a **compact brief** to the dashboard
(visible in the tab) and **long-form detail to its memory folder**.

## What it is

| System | Cron (ET) | Wrapper | Phase(s) |
|---|---|---|---|
| MT4 Signals | 10:00 | `~/financial-assistance/scripts/ai-team/mt4-daily.sh` | daily review |
| Fund Manager | 08:00 / 13:00 / 16:30 | `.../fm-brief.sh morning\|main\|eod` | wraps the EXISTING fundmanager-cron.sh / trading-cron.sh, adds brief on top |
| HSI Options | 04:35 (16:35 HKT) | `.../hsi-daily.sh` | post-close review |

- Old crons kept: `~/crontab.bak.20260804`. Tue/Fri algo review + Fri thesis + Sat factor
  research unchanged.
- The 3 FM phase scripts still run their full original pipeline (live trading unchanged) —
  `fm-brief.sh` just wraps them and emits the brief after.

## Brief schema (dashboard-facing)

`{system, phase, date, generated_at, status, behavior_status: ok|degraded|broken,
headline, summary[≤5], metrics{}, decisions[], memory_path, errors[], health_checks[],
anomalies[], fix_attempts[], pending_approvals[]}`

- **behavior_status** aggregates health checks: any `fail(critical)` → broken; any
  `warn`/`fail(warning)` → degraded; else ok.
- **fix_attempts** = what the AI did: `risk_level` safe|risky|manual_only, status
  applied|failed|proposed|skipped, before_state + rollback_cmd + verification.
- **pending_approvals** = human-gated items (24h expiry, dashboard Approve/Reject).
- Long-form memory files: `~/{signal-algo-trade,financial-assistance,financial-assistance/hsi}/memory/ai-team/YYYY-MM-DD[-phase].md`

## Dashboard changes

- `app/ai-team/page.tsx` — 3 system cards (FM shows 3 phase cards), top banner, 14-day
  behavior strip, health-check accordions (fails first), fix log, approval queue.
- `lib/ai-team.ts` — types + Mongo (ai_briefs, ai_approvals, ai_fix_audit) + rollup.
- `app/api/ingest/brief` — new case in the existing `[type]` ingest route (INGEST_API_KEY).
- `app/api/ai-team/approvals` (GET, key-gated ALERTS or INGEST key; public prefix in
  middleware) — host pre-check reads pending approvals.
- `app/api/ai-team/approve` (POST, session-protected) — UI Approve/Reject.
- `components/ApprovalQueue.tsx` — client buttons.
- Deployed: `registry.nexvision.cc/8nite/trading-dashboard:ai-team-20260804b`.

## Host AI-team plumbing

- `scripts/ai-team/ai-team-common.sh` — lock/flog, log-rotate, `ai_precheck`
  (curls /api/quality + /api/actions + /api/health + /api/ai-team/approvals → state
  dir), `ai_brief_agent` (opencode flash, prompt scaffold), `ai_emit`.
- `scripts/ai-team/registry.md` — THE contract the agent reads every run: brief schema,
  per-system expected behavior, baselines (calibration + 14d rolling), fix allowlist
  with risk tiers, global rules (blast-radius ≤3 risky/run, idempotency, verification,
  expiry, no re-propose rejected).
- `scripts/ai-team/emit-brief.py` — validates the agent's JSON, normalizes, POSTs to
  `/api/ingest/brief`; on agent failure builds a deterministic fallback brief
  (status=error, health check `brief-agent` fail) so the dashboard always shows an entry.
- State dir `~/.ai-team/`: precheck JSONs + brief-*.json (unsent briefs land here).

## Key gotchas (do not rediscover)

- **INGEST_API_KEY must be in the environment** for manual wrapper runs: crontab lines
  set it inline, and it was appended to `~/financial-assistance/.env` on 2026-08-04.
  Without it, ai_precheck writes `{"error":"no-api-key"}` and ai_emit gets 401.
- **`phase: ""` must normalize to null** (route does `body.phase || null`); empty string
  breaks the `(b.phase ?? "main")` lookup in the page (brief showed in day strip but not
  the card). Read-side normalizes too.
- Ingest `_id` = `{system}|{phase||"main"}|{date}`; approvals `$setOnInsert` so user
  decisions survive re-emits.
- k8s `imagePullPolicy: IfNotPresent` + same tag = stale image risk — retag
  (`ai-team-20260804b`) when the digest changes.
- Approvals route accepts BOTH ALERTS_API_KEY and INGEST_API_KEY (k8s secret sets both;
  route picks up ALERTS first — host sends INGEST).

## First run findings (2026-08-04, real)

MT4 brief (manual run, workday): `signals.jsonl` 50.9MB / 133k lines (5x limit,
executor poll-heartbeat log spam = 68.5% of lines), XAUUSD 11d signal drought
(EXPIRED, never consumed; suggested_lots v7/20 unverified live), BTCUSD 0 signals in
100-window (known MinTP divergence, B1 watch), WTI healthy (WR 35% last 20, floor 25%),
open_price=0 53% of records (EA v2.09 broker push pending — manual). 3 pending
approvals created (store compaction, EA push, log-spam code fix). No fixes applied —
allowlist correctly judged none safe to auto-apply. Long-form:
`~/signal-algo-trade/memory/ai-team/2026-08-04-main.md`.

## Related
- [[project_cronjobs]] (upstream, financial-assistance) — old cron inventory
- [[oversight-v2-2026-07-22]] — data-quality/exposure layer this composes with
- [[hsi-decisions-tab-2026-07-24]] — prior "why no action" tab pattern
