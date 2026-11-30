---
date_modified: 2026-06-27
tags:
  - reflection
  - closed-loop-learning
  - debate
  - tradingagents
  - learning-loop
  - profitability
  - fundmanager
status: shipped
---

# Reflection Learning Loop — Shipped 2026-06-27

## Origin

Researched the [TauricResearch/TradingAgents](https://github.com/tauricresearch/tradingagents)
multi-agent LLM trading framework and identified the **reflection-based closed-loop
learning** as the single highest-ROI port. The framework:

1. Fetches realized return + alpha vs SPY after each decision
2. Generates a one-paragraph reflection
3. Injects recent same-ticker + cross-ticker lessons into the *next* Portfolio
   Manager prompt — closing the feedback loop

Our system already had the journal + run_logs + debate, but the journal never
fed lessons back into the decision prompt. This was the gap.

## What was built

### 1. `algo-trading/reflection.py` (new module, ~280 lines)

Core functions:
- `record_reflection(...)` — idempotent upsert into `trade_reflections` collection
  keyed on `(ticker, close_date)`. Re-recording the same close is a no-op.
- `get_reflections_for_ticker(ticker, limit=3)` — most recent N for a ticker
- `get_cross_ticker_lessons(exclude_ticker, min_alpha_pct=1.0)` — high-alpha
  lessons from OTHER tickers, used to surface cross-cutting mistakes
- `format_reflections_for_prompt(...)` — token-efficient one-line-per-reflection
  formatter with α-sign prefix so the LLM can pattern-match winners vs losers
- `build_reflection_text(...)` — deterministic 1-sentence reflection generator
  (no LLM cost; uses [k=v] context tags for later filtering)

Schema (`trade_reflections`):
```
{ _id, ticker, trade_date, close_date, entry_price, exit_price, shares,
  realized_pnl, realized_pnl_pct, holding_days, exit_reason,
  benchmark_pnl_pct, alpha_pct, reflection_text, lesson_tags, created_at }
```

Indexes: `(ticker, created_at DESC)` and `created_at DESC`.

### 2. `signals/agents/debate.py` — reflection context wired into LLM prompt

New helpers:
- `_get_reflection_context(ticker)` — fetches same-ticker + cross-ticker
  reflections; returns `{}` on failure (robust fallback)
- `_build_debate_prompt(..., reflection_context=None)` — injects a
  `=== REFLECTIONS (closed-loop learning from prior trades) ===` block
  between the NEWS and AGENTS sections

All four functions now accept `reflection_context`:
`run_debate`, `_rule_based_debate`, `_llm_debate`, `_build_debate_prompt`.

### 3. `execution/orders.py` — reflection hook on trade close

New function `_record_reflection_on_close(ticker, entry_price, exit_price,
shares, realized_pnl_pct, holding_days, exit_reason)`:
- Looks up SPY return over the holding window via yfinance (for alpha)
- Generates deterministic reflection text
- Writes to `trade_reflections` collection
- Failures are non-fatal (the exit order already succeeded)

Wired into `auto_exit_stop_violations()` after a successful sell submission.
Future work: wire into `place_order` for SELL-side manual orders.

## Design decisions

**Why deterministic reflection text (not LLM-generated)?**
- LLM cost: ~50-100 reflections/week × $0.001 each = trivial, but adds latency
  and a second failure mode. Deterministic template is enough for the LLM to
  reason over — the reflection text is a *prompt input*, not the deliverable.
- Tradeoff: less poetic, but zero added complexity, fully testable, and the
  LLM still produces the rich analysis downstream.

**Why cross-ticker lessons with min_alpha_pct=1.0?**
- Filters out noise (marginal trades don't teach much)
- The 1% threshold matches our sleeve attribution standard
- `n_same=3, n_cross=2` keeps the prompt block ≤5 lines / ~200 tokens

**Why store benchmark_pnl_pct separately from alpha_pct?**
- Future "performance by regime" analysis needs raw benchmark, not just alpha
- Lets us re-rank lessons if the alpha threshold changes

**Why idempotent on (ticker, close_date)?**
- A trade can be re-closed (partial fill + remainder fill) within minutes
- Re-running the auto-exit shouldn't double-record

## Validation

Pure-function unit tests (no MongoDB required):
```
Test 1 (win): AAPL win +5.2% (α+1.8%) via take_profit [regime_at_entry=EXPANSION sleeve=momentum]
Test 2 (loss): NVDA loss -3.4% (α-5.1%) via stop_loss [had_insider_selling=yes earnings_in_days=2]
Test 3 (empty): REFLECTIONS: none yet (first time debating this ticker)
Test 4 (mixed): [2026-06-15 α+1.8%] momentum entry paid off
                 [MSFT 2026-06-10 α+3.1%] sector rotation tailwind
```

All four files parse cleanly: `reflection.py`, `debate.py`, `orders.py`, `retain.py`.

## What's NOT done (in backlog)

- **Wire into `place_order` for SELL-side manual orders** — currently only the
  auto-exit path records reflections. Manual /reduce via Telegram doesn't yet.
- **Cron-triggered reflection batch** — for the first 2 weeks after deploy, we
  should backfill reflections for the existing 60+ closed trades in `orders`
  by joining on `orders.where(side=sell)`. A `python -m reflection backfill`
  command would do this.
- **Prompt-injection A/B test** — measure whether reflection-injected debates
  produce higher Sharpe / better consensus. Until we have ≥30 closed trades
  with reflections, this is a small-sample comparison.
- **LLM-generated reflection text** — replace the deterministic template once
  we have enough data to confirm the LLM produces measurably better reflections
  than the template (likely marginal, but worth measuring).

## Files changed

| File | Action | Lines |
|---|---|---|
| `algo-trading/reflection.py` | create | 280 |
| `algo-trading/signals/agents/debate.py` | edit (reflection context threaded through 4 functions + prompt block) | +60 |
| `algo-trading/execution/orders.py` | edit (reflection hook in auto_exit) | +60 |
| `memory/retain.py` | create (memory consolidation script, added in earlier session) | 215 |
| `CLAUDE.md` | edit (documented `retain` tool) | +30 |

## Memory cross-references

- `fundmanager-architecture-v2-2026-06-14.md` — the full FundManager v2 design
- `openalice-analysis-enhancements-2026-06-02.md` — the prior additive-analysis
  wave that established the catalyst + news + cross-asset + macro integration
  pattern this builds on
- `github-setup-2026-06-27.md` — repo state on 2026-06-27
