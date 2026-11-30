---
title: "AI Berkshire × FundManager Port — 2026-06-27"
date: 2026-06-27
tags:
  - memory
  - learning
  - ai-berkshire
  - value-sleeve
  - thesis-tracker
  - financial-rigor
  - fundmanager-architecture
aliases:
  - AI Berkshire Adoption
---

# AI Berkshire × FundManager Port — 2026-06-27

## What

Ported value-investing methodology from the public
[xbtlin/ai-berkshire](https://github.com/xbtlin/ai-berkshire) framework
into the FundManager pipeline. Source: 3.7k★ MIT-licensed value-investing
skill collection built on Claude Code.

## Why

Per `[[fundmanager-architecture-v2-2026-06-14]]`, the Value sleeve was
documented as the weakest part of the stack: shallow ratios only, no DCF,
no moat analysis, blocked by the ATR-based risk system. AI Berkshire is
fundamentally a value-investing framework with strong anti-bias mechanisms
that map onto exactly those gaps.

Three components were strongest fits:
- `financial_rigor.py` — exact-decimal arithmetic for LLM-driven PE/PB
  calculations (drop-in, zero deps, MIT)
- `thesis-tracker` red-line system — pre-committed falsifiable
  hypotheses + health formula `10 − ⚫×3 − 🔴×2 − 🟡×1 − red_line×5`
- `investment-checklist` mirror test + 8-item quick-kill veto — 10-min
  pre-buy veto layer

## What changed

### Phase 1 — LLM upgrade
- `algo-trading/.env`: `OPENCODE_DEBATE_MODEL=opencode-go/deepseek-v4-pro`,
  `OPENCODE_DEBATE_VARIANT=max`
- `algo-trading/signals/agents/debate.py`: `_call_opencode` now passes
  `--model` and `--variant` flags, resolves full path (cron-safe), removed
  invalid `--no-interactive` flag
- Verified end-to-end: 11.4s response, valid JSON

### Phase 2 — Vendored tool
- `algo-trading/tools/financial_rigor.py` — vendored from upstream
  (MIT, stdlib-only, ~340 LOC, 6 subcommands)
- `algo-trading/tools/__init__.py` + `README.md`
- Tested: `verify-market-cap` 0.08% PASS, all valuations exact

### Phase 3 — Skill merge
- `.claude/skills/adaptive-trading/SKILL.md` grew 258 → 336 lines
- **Phase 3.5: Value-Investing Discipline Layer** — 8-item quick-kill
  veto + Mirror Test (5-sentence articulation) + A/B/C information
  richness rating
- **Phase 3.6: Pre-Trade Financial Verification** — hard gate via
  `verify-market-cap` and `cross-validate` before any BUY
- **Phase 5.5: Post-Entry Thesis Tracking** — thesis file lifecycle,
  health formula, action mapping
- `debate.py` Buffett persona: added "Will the moat be WIDER in 10 years?"
  + anti-consensus check
- `debate.py` Graham persona: added Munger-inversion "How does this
  company die in 5 years?"

### Phase 4 — Backfill
- 4 Value-sleeve thesis files backfilled (CVSA, DECK, G, LRN) — all
  rated **C** (information-scarce) with TBD narrative fields
- `algo-trading/tools/thesis_backfill.py` — idempotent
- System review at
  `memory/trading-journal/system-reviews/2026-06-27-value-thesis-backfill.md`

### Phase 5 — Quarterly review cron
- `algo-trading/tools/thesis_review.py` — re-scores theses, writes
  sell-overlay JSON
- `scripts/cron-thesis-review.sh` — Friday 18:00 ET
- `signals/engine.py` — new `_load_thesis_sell_overlay()` reads
  the JSON, blocks BUYs for any ticker with health ≤ 4
- 30-day backfill grace prevents auto-closing freshly-retro-apply'd
  positions
- Wired into `[[project_cronjobs|project_cronjobs]]`

### Phase 6 — Memory
- This note. `[[MEMORY|Memory Index]]` updated to reference the port.

## Success metrics & rollback

| Metric | Target | Window | Rollback trigger |
|---|---|---|---|
| Value sleeve Sharpe | > 0 (currently negative) | 90d | Worsens → revert Phase 3 + 5 |
| Thesis-driven sells / total sells | ≥ 80% | 90d | < 50% → tighten prompts |
| LLM cost per Value candidate | ≤ $0.50 | per cron | > $2 → cap or downgrade |
| Mirror-test failures | 10-30% | ongoing | 0% too lenient, >50% too strict |
| `financial_rigor.py` blocks caught | ≥ 1/20 candidates | ongoing | 0/50 → tool not being called |

## What was deliberately NOT done

- ❌ No new top-level skills (everything merged into `adaptive-trading`)
- ❌ No structural change to the 5-persona debate (only prompt enrichment)
- ❌ No touching Momentum/Catalyst/MacroTilt sleeves
- ❌ No HK/A-share source imports
- ❌ No auto-execution (thesis-tracker only emits *signals*)
- ❌ No adoption of AI Berkshire's +66% as an expectation (treat as
  methodology, not edge proof)

## What I'd do differently

- The 4 backfilled theses score health=2 (SELL) under rule-based scoring
  because every field is TBD. The 30-day backfill grace hides this from
  the engine, but the *first* LLM-enriched review should populate all
  the hypotheses and red lines manually so the next cron pass produces
  a real signal instead of a TBD-derived one.
- AI Berkshire's source hierarchy is HK/A-share-heavy. We didn't port
  any of the source code, but the methodology assumes multi-source
  cross-validation. The current `cross-validate` usage is 0/50 because
  we don't have multiple sources per data point. A future phase should
  wire macrotrends + stockanalysis as a second/third source for the
  engine-cited PE/PB.

## Wikilinks

- [[fundmanager-architecture-v2-2026-06-14]] — base architecture
- [[fundmanager-full-rebuild-2026-06-14]] — full rebuild history
- [[fundmanager-sleeve-orders-2026-06-14]] — sleeve framework
- [[fundmanager-hedge-engine-2026-06-14]] — hedge engine (unchanged)
- [[fundmanager-cron-wiring-2026-06-14]] — cron wiring
- [[fundmanager-trade-history-pnl-2026-06-14]] — P&L attribution
- [[project_cronjobs|project_cronjobs]] — cronjob catalog (updated)
- [[openalice-analysis-enhancements-2026-06-02]] — predecessor port
- [[fincept-terminal-learnings-2026-05-30]] — earlier learnings
- [[MEMORY|Memory Index]]
