---
title: AI Team adjudicator critic (TradingAgents risk-triad port)
date_modified: 2026-10-03
tags: [ai-team, decisions, adjudication, tradingagents, deploy]
status: active
related: [ai-team-review-2026-10-03, ai-team-snapshot-settle-asof-2026-10-03, ai-team-llm-decisions-2026-08-08]
---

# AI Team adjudicator — 2026-10-03

Port of TradingAgents' research-manager + risk-triad adjudication, compressed
to a single cheap critic call that runs only on tradable days. Deployed as
`ai-team-adjudicator-20261003` (digest `sha256:f63fa67…`).

## How it runs (production order: agent → adjudicate → validate → emit)

- `ai_adjudicate` (`ai-team-common.sh`, called by all 3 `*-decision.sh` after
  a successful agent run + by `test/run-case.sh` before validation):
  1. `adjudicate.py --fetch-only` saves today's other-system tradable calls to
     `cross-<sys>.json` (via `GET /api/ai-team/decisions?days=2`, best-effort).
  2. Critic prompt (triad in one pass) → `opencode run` → `critic-<sys>.json`.
  3. `adjudicate.py --critic-file` merges into `decision.json` (atomic rewrite).
- Critic may ONLY: add risk_flags (≤2/symbol), cite missed BINDING blocks
  (flipped to HOLD + block entry), note cross-system conflicts (informational).
  Never creates/upgrades tradable calls; unknown-symbol flips ignored; overall
  auto-HOLDs when nothing tradable remains.
- No tradable calls → deterministic `uncontested` (no LLM). Bad/missing critic
  → `skipped`, calls untouched. Never fails the job (emit still proceeds).

## Chain

- `emit-brief.py`: `adjudication{verdict,model,generated_at,notes[3],cross_system[3],flips[5]}` passthrough; risk_flags cap 3→5 (agent ≤3 + critic ≤2).
- Ingest allowlists verdict; `lib/ai-team.ts` types it; validator checks verdict
  enum + challenge-has-content + flip targets known symbols; DecisionCard shows
  `critic: <verdict>` badge + up to 2 notes + flip count.
- Binding rule 11 in `decision-rules.md` (§global).

## Verification (2026-10-03, offline + live)

- Merge matrix (5 cases): uncontested / challenge-flip (+block rule + overall
  auto-HOLD) / skipped / no-upgrade / emit passthrough — all PASS.
- Validator matrix: old docs pass; bad verdict, empty challenge, unknown flip
  target fail — all correct. `tsc` clean, `bash -n` clean.
- Live: rollout 1/1, `/api/health` 200. mt4 source `down` is an upstream
  Saturday feed halt (bars frozen 08:59Z, `mt4-market-closed` info filed) —
  health pipeline untouched by this deploy; re-check Monday open.

## Files

- Host (cron-live): `scripts/ai-team/adjudicate.py` (new), `ai-team-common.sh`
  (`ai_adjudicate`), `decision-rules.md` (rule 11), `*-decision.sh`,
  `test/{run-case.sh,validate-decision.py}`, `emit-brief.py`
- Dashboard (deployed): `lib/ai-team.ts`, `app/api/ingest/[type]/route.ts`,
  `app/ai-team/page.tsx`, `k8s/deployment.yaml`
