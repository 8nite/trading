---
title: AI Team snapshot grounding + settle pilot + point-in-time clamp (TradingAgents PR2–PR4)
date_modified: 2026-10-03
tags: [ai-team, decisions, snapshot, settle, point-in-time, tradingagents, deploy]
status: active
related: [ai-team-review-2026-10-03, ai-team-dashboard-2026-08-04, ai-team-llm-decisions-2026-08-08]
---

# AI Team PR2–PR4 — 2026-10-03

Ports of TradingAgents `snapshot.py` (verified grounding), `settlement.py` +
`reflection.py` (score on alpha, carry lessons forward), and `date_window.py`
(point-in-time clamp). Host halves go live on next cron; dashboard halves
deployed as `ai-team-tradingagents-20261003b` (see deploy-history row).

## PR2 — verified snapshot (`scripts/ai-team/snapshot.py`)

- Code-built from the 7 precheck JSONs (+ mt4 consumers) into
  `$AI_STATE_DIR/snapshot-<sys>.md`: identity header (system, native vocab,
  as_of), per-source OK/ABSENT lines with timestamps, market table, this-system
  position slice (isolation preserved), stale/breaker lines, action count.
- Wired into `ai_precheck` (best-effort, never fails precheck); decision prompt
  cites it as source of truth; conflicts go to `errors`; needed-but-ABSENT
  source → REVIEW (rule 9) + `REPORT ABSENT: <name>`.
- `decision-rules.md` rule 2 now names the snapshot as source of truth.
- Verified vs mt4/fm fixtures + empty dir (all-ABSENT doc, exit 0); bare-list
  approvals fixtures accepted.

## PR4 — point-in-time (`--as-of`, rule 10, `as_of` field)

- `snapshot.py --as-of YYYY-MM-DD` withholds sources newer than end-of-day
  (embedded ts keys, else mtime); proven: 5 WITHHELD on fixtures at 2026-08-01.
- `as_of` passthrough: emit validates shape → ingest regex-guards → `AiDecision.as_of?`.
- Binding rule 10: replays cite only data <= as_of, never live multiples.

## PR3 — FM settle pilot (`scripts/ai-team/settle-decisions.py`)

- New key-gated `GET /api/ai-team/decisions?system=&days=` (middleware
  `API_KEY_PATHS` + in-route check) — host cannot reach cluster Mongo directly.
- Nightly (fund-manager heal, venv python): rows with date <= today-7d and ≥1
  BUY/SELL get T+5 raw/alpha vs SPY via yfinance; deterministic lesson to
  `memory/ai-team/decisions/lessons/fund-manager-<date>.md` (resolved: tag).
  HOLD/REVIEW/fallback days skipped (nothing advised). Idempotent, exit 0 always.
- FM decision prompt reads the last 5 lessons.
- Live 2026-10-03: endpoint returns 15 FM rows / 21d — ALL all-HOLD, so
  "nothing to settle" is correct; scoring math proven by synthetic unit test
  (6-session window, incomplete-window skip, eligibility matrix).

## Deploy snags (gotchas)

- New API path must join middleware `API_KEY_PATHS` or it 307s to /login
  before the route's own key check runs (route check alone is insufficient).
- Same tag + `imagePullPolicy: IfNotPresent` reuses the cached image on
  `rollout restart` — retag (`...b`) per convention instead.

## Files

- Dashboard (deployed): `middleware.ts`, `app/api/ai-team/decisions/route.ts`,
  `lib/ai-team.ts` (`as_of?`), `app/api/ingest/[type]/route.ts`, `k8s/deployment.yaml`
- Host (cron-live): `scripts/ai-team/{snapshot.py,settle-decisions.py}`,
  `ai-team-common.sh`, `decision-rules.md` (rules 2/10), `nightly-heal.sh`,
  `fm-decision.sh`
