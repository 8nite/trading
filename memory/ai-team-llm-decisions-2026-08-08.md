---
title: AI Team — per-system LLM decision jobs (deepseek-v4-flash)
date_modified: 2026-08-08
tags: [ai-team, llm-decisions, deepseek-v4-flash, crontab, advisory, buy-sell-hold, decision-rules]
status: active
related: [ai-team-dashboard-2026-08-04, hsi-no-trade-limbo-v07u-2026-08-06, project_cronjobs]
---

# AI Team — LLM trading-decision jobs (2026-08-08)

The AI Team now has **one scheduled LLM decision job per trading system** (never
mixed), using `opencode-go/deepseek-v4-flash` (same model as the brief agents) to
turn **current market + positions + trends** into per-symbol **BUY/SELL/HOLD**
recommendations, constrained by **binding rules**. Advisory only — the LLM never
executes; execution stays in each system's own pipeline (signal-api / FM TSFA /
HSI 9-signal model).

## Jobs (all Mon–Fri ET, individual crontab entries)

| System | Time ET | Wrapper | Long-form memory |
|---|---|---|---|
| MT4 Signals | 10:15 (after 10:00 review) | `~/financial-assistance/scripts/ai-team/mt4-decision.sh` | `~/signal-algo-trade/memory/ai-team/decisions/` |
| Fund Manager | 13:15 (after 13:00 main run) | `.../fm-decision.sh` | `~/financial-assistance/memory/ai-team/decisions/` |
| HSI Options | 05:00 (after 04:35 review + 03:35 push) | `.../hsi-decision.sh` | `~/financial-assistance/hsi/memory/ai-team/decisions/` |

All log to `~/financial-assistance/logs/ai-team-cron.log`, lock under
`.cron_locks/ai-team-<sys>-decision.lock`, timeout 40m (kill-after 15s).

## How it works

- **Rules**: `scripts/ai-team/decision-rules.md` — the BINDING contract (§global +
  §mt4 + §fund-manager + §hsi). A rule that says `block` forces HOLD no matter the
  model's opinion. HOLD is the default; no fabricated numbers; no martingale.
  Confidence floors: mt4 0.60 / FM 0.65 / HSI 0.70.
- **Shared helper**: `ai_decision_agent` in `ai-team-common.sh` — builds the
  prompt (rules file + precheck JSONs + per-system data context), runs opencode
  deepseek-v4-flash, requires long-form memory BEFORE the decision JSON.
- **Data**: `ai_precheck` now also captures `/api/market` + `/api/exposure`
  (newly key-gated in dashboard `middleware.ts` along with existing quality/actions)
  → `precheck-<sys>-market.json` / `precheck-<sys>-exposure.json` in `~/.ai-team/`.
- **Emit**: `emit-brief.py --kind decision` — validates (schema-normalizes:
  lowercase→uppercase actions, confidence floats, stale-date guard), posts to
  `POST /api/ingest/decision` (INGEST_API_KEY), falls back to an all-HOLD
  `fallback_decision` if the agent produced nothing.

## Dashboard changes (trading-dashboard)

- `lib/ai-team.ts`: `AiDecision`/`DecisionCall`/`RuleCheck` types, `saveDecision`
  (Mongo `ai_decisions`, id `{system}|{date}` — one decision per system per day),
  `getDecisions`, report now carries `decisions`.
- `app/api/ingest/[type]/route.ts`: `type === "decision"` case.
- `middleware.ts`: `/api/market`, `/api/exposure` added to API_KEY_PATHS.
- `app/ai-team/page.tsx`: "LLM decisions" section (per-system card: overall badge,
  market context, per-symbol action/confidence/risk flags, rules-checked accordion
  with block count, memory link).

## Decision JSON schema (advisory)

`{system, date, generated_at, model, memory_path, market_context,
rules_checked[{rule,status:pass|warn|block,detail}],
decisions[{symbol,action:BUY|SELL|HOLD,confidence,size_hint,rationale,risk_flags[]}],
overall, summary, errors[]}`

## Gotchas

- Deploy needed for dashboard changes: rebuild + retag image
  (IfNotPresent caches same-tag) + `kubectl rollout restart` in ns `trading`.
- `/api/market` + `/api/exposure` are now key-gated — the host decision jobs send
  `X-API-Key: $INGEST_API_KEY` (ai_precheck does this automatically).
- Do NOT mix systems in one decision job — the whole point of the per-system
  wrappers is that each system's rules/data context differ (see decision-rules.md).
- If a decision job fails, the dashboard still shows an entry (all-HOLD fallback
  with `global.agent-output` block rule + error) — never a silent gap.

## Test harness (scripts/ai-team/test/) — 2026-08-08

`run-case.sh <case> [dashboard-url]` + `validate-decision.py` + `fixtures/` simulate
a scheduled decision job with fixture data and run the REAL deepseek-v4-flash agent.
Sandbox state in `~/.ai-team-test/<case>/` (never touches real `~/.ai-team/`;
`AI_TEAM_STATE_DIR` env override added to ai-team-common.sh). `case.conf` sets
`system=` + `expect=mixed|blocked|fm|noedge|call|position`. Verify: agent JSON →
validator PASS → (optional) emit to dashboard.

6 cases, all PASS on 2026-08-08 (each ~1-2 min LLM run):
| case | scenario | result |
|---|---|---|
| mt4-normal-thu | healthy Thu-like: WTI flow WR 58% | WTI BUY 0.62 + 4 HOLDs, 1 block (signal-backed) |
| mt4-blocked-wed | WR 8% + stale bars + breaker | all HOLD, 4 block rules |
| fm-tues | cooldowns + thesis gate | NVDA BUY 0.70, AAPL/MSFT cooldown-blocked, TSLA thesis-gated |
| hsi-noedge-thu | 27 NO_EDGE runs | HOLD, no invented trade |
| hsi-conviction-thu | model CALL fired+filled | HOLD position, no fresh size (expect=position) |
| hsi-call-pending | model CALL fired, fill pending | CALL 0.82 echo, fill-pending flag |

Live e2e (image `llm-decisions-20260808` deployed): emit POST /api/ingest/decision
→ 200, docs in Mongo `ai_decisions` (`mt4|2026-08-08`, `hsi|2026-08-08` fallback).

### Test-driven rule/schema fixes (do not regress)
- **hsi.fired-unfilled rule clarified**: echo the model's direction (the fired order
  IS the model's size — do not suppress it), but NO additional size until fill
  resolves. First version ("do not recommend fresh size") made the agent HOLD a
  legitimately fired CALL.
- **Action vocabulary is system-native**: `BUY|SELL|HOLD` (mt4/FM) + `CALL|PUT`
  (HSI). CALL/PUT added to emit-brief.py VALID_ACTIONS, validate-decision.py,
  dashboard `DecisionAction` type + ingest route overall whitelist.
- **Validator block-matching is clause-based** (split detail on `;`/`.`): a block
  rule only blocks symbols whose OWN clause carries a negative token
  ("no signals today; only WTI has flow" does NOT block WTI).
- Provider flake observed: opencode-go occasionally rejects `deepseek-v4-flash`
  with a bogus "supported names" error — retry the run, do not chase the model id.
