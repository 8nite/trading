---
title: AI Team REVIEW state + run audit stamp (TradingAgents takeaways PR1)
date_modified: 2026-10-03
tags: [ai-team, decisions, validation, ingest, tradingagents]
status: active
related: [ai-team-dashboard-2026-08-04, ai-team-fixes-2026-09-09, ai-team-llm-decisions-2026-08-08]
---

# AI Team REVIEW state + run audit stamp — 2026-10-03

Ported from `tauricresearch/tradingagents` survey (structured-output REVIEW vs
HOLD in `agents/rating.py`, run-settings stamp in `reporting.py`). PR1 only;
debate layer / memory reflection / point-in-time clamps are future work.

## What changed

- **REVIEW is a first-class decision action** (model-emittable, per-symbol or
  overall). REVIEW = "could not make a rule-grounded call, needs human look or
  re-run" — distinct from healthy HOLD (no-edge) and from infra fallback
  (agent crash → HOLD with explicit `global.agent-output` block + `errors`).
  Binding rule: `decision-rules.md` §global rule 9.
- **Run audit stamp**: every decision row carries `variant` (xhigh), `rules_hash`
  (sha256-12 of `decision-rules.md`, computed by `emit-brief.py`), and optional
  sanitized `run_settings` (URLs/keys stripped at ingest). Old rows without the
  fields keep rendering (all optional/nullable).
- **Validator** (`test/validate-decision.py`): REVIEW treated as non-tradable
  everywhere HOLD is (block-rule check, blocked/noedge/position expects, mixed
  requires a tradable action, no confidence-floor/risk-flag mandate).
- **Dashboard**: `REVIEW` badge (`warn`), `CALL`/`PUT` badges fixed (were
  unstyled `badge undefined` for all HSI rows), header no longer says
  deepseek-v4-flash. Stale DeepSeek headers fixed in `mt4/fm/hsi-decision.sh`
  + `test/run-case.sh`.

## Files

- Dashboard (needs redeploy to show): `lib/ai-team.ts`, `app/api/ingest/[type]/route.ts` (decision branch), `app/ai-team/page.tsx`
- Host (live on next cron, no deploy): `scripts/ai-team/emit-brief.py`, `scripts/ai-team/decision-rules.md`, `scripts/ai-team/ai-team-common.sh`, `scripts/ai-team/{mt4,fm,hsi}-decision.sh`, `scripts/ai-team/test/{validate-decision.py,run-case.sh}`

## Verification (2026-10-03)

- `py_compile` + `bash -n` clean; `npx tsc --noEmit` exit 0
- `normalize_decision`: REVIEW passthrough, unknown→HOLD coercion kept, `rules_hash=d68e374e95e9`, URL/key settings stripped
- Validator: old HOLD/BUY docs still PASS; REVIEW passes blocked/noedge; block+BUY FAILs; all-REVIEW FAILs mixed

## Gotcha for future runs

- `decision-rules.md` continuation lines use **3-space** indent (read tool
  renders 4). Exact-match edits must use 3 spaces.
- `algo-trading/ai/llm_io.py` `DECISION_SCHEMA` has no action enum — REVIEW
  needed no change there; `emit-brief.py` `VALID_ACTIONS` is the real gate.
