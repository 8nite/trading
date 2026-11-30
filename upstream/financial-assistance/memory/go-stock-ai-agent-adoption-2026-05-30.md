---
title: "go-stock AI Agent Learnings — Implementation Summary"
date_modified: 2026-05-30
tags:
  - ai-agent
  - llm-integration
  - news-scraper
  - trade-schema
  - go-stock
  - learning
---

# go-stock Feature Adoption

Three features from [github.com/arvinlovegood/go-stock](https://github.com/arvinlovegood/go-stock) (5.9k stars) adopted for our financial-assistance system.

## System Comparison

| Feature | go-stock | Our System (Before) | Our System (After) |
|---------|----------|---------------------|--------------------|
| AI Stock Agent | ✅ Dual-mode (React+PlanExecute) | ✅ Multi-agent debate only | ✅ Full dual-mode agent |
| LLM Function Tools | ✅ 50+ tools | ❌ None | ✅ 14 tools (stock, risk, execution, screening, news) |
| Tool Group Filtering | ✅ Keyword-based | ❌ None | ✅ `classify_question()` → context-efficient tool selection |
| News Scraping | ✅ Chinese sources via browser | ❌ None (only AV API) | ✅ Yahoo Finance RSS (7 feeds) |
| Structured Trade Schema | ✅ `AiRecommendStocks` model | ❌ Free-form markdown | ✅ `TradeRecommendation` JSON schema |
| Telegram Interface | ❌ None | ✅ Send-only (notifications) | ✅ Two-way chat bot |
| Chat Memory | ✅ SQLite + token-aware trimming | ❌ None | ✅ Conversation history in agent |
| Context Compression | ✅ Smart content hierarchization | ❌ None | ⏳ Tool output truncation at 8k chars |

## Files Created

```
algo-trading/
├── data/
│   ├── __init__.py
│   ├── news_scraper.py          # Yahoo Finance RSS → market-learning
│   └── trade_schema.py          # Structured trade schema + journal converter
├── ai/
│   ├── __init__.py
│   ├── agent.py                 # Dual-mode agent (React + PlanExecute)
│   ├── chat.py                  # Telegram bot + local CLI
│   └── tools/
│       ├── __init__.py
│       └── stock_tools.py       # 14 LLM-callable function tools
memory/
└── trading-journal/
    └── schema.json              # JSON schema contract
```

## Tool Functions Exposed to LLM

| Group | Tools |
|-------|-------|
| **base** | `get_current_time`, `list_positions`, `get_account_summary` |
| **stock_analysis** | `get_stock_technicals`, `get_stock_fundamentals`, `get_signal_score` |
| **market** | `get_market_sentiment`, `get_sector_analysis` |
| **risk** | `get_portfolio_risk`, `check_position_size` |
| **execution** | `place_paper_trade` |
| **screening** | `screen_stocks` |
| **news** | `scrape_news` |
| **debate** | `run_debate` |

## Usage

### News Scraper
```bash
# Scrape and print
python -m data.news_scraper --limit 10

# Scrape and append to market-learning
python -m data.news_scraper --append --limit 15
```

### Trade Schema
```bash
# Save JSON schema
python -m data.trade_schema --save-schema

# Convert all markdown journals to structured format
python -m data.trade_schema --convert-all --output trades.json
```

### AI Agent
```bash
# Interactive CLI
python -m ai.agent

# Single question
python -m ai.agent "Analyze AAPL with technicals and fundamentals"

# Streaming mode
python -m ai.agent "Screen for healthcare stocks" --stream
```

### Telegram Bot
```bash
# Polling bot (default)
python -m ai.chat

# Local terminal chat
python -m ai.chat --chat

# Send test message
python -m ai.chat --test "List my positions"
```

## Agent Architecture

```
Question → classify_complexity()
  ├── "react" (simple: ≤30 words, matches simple patterns)
  │     → React Agent (iterative tool calling, max 8 rounds)
  │     → Tool group filtering (only relevant tools passed to LLM)
  │     → Execute tools + synthesize response
  │
  └── "planexecute" (complex: ≥4 tool groups, matches complex patterns)
        → Phase 1: Plan (LLM creates step-by-step execution plan)
        → Phase 2: Execute each step with tool calls
        → Phase 3: Replan (adjust remaining steps if needed)
        → Phase 4: Synthesize final analysis from all step results
```

## Telegram Commands

| Command | Action |
|---------|--------|
| `/help` | Show help message |
| `/positions` | List open positions |
| `/account` | Account summary |
| `/risk` | Portfolio risk assessment |
| `/news [tickers]` | Latest news headlines |
| `/screen [sector]` | Screen top candidates |
| `/analyze [ticker]` | Full analysis (PlanExecute mode) |
| `/quick [question]` | Quick answer (React mode) |
| `/clear` | Reset conversation history |

## Next Steps

1. **Wire cron job** — Add `news_scraper --append` to daily cron for auto news ingestion
2. **LLM config** — Set `DEBATE_LLM_API_KEY` and `DEBATE_LLM_BASE_URL` in `.env` (shares with debate agent)
3. **Tune complexity thresholds** — Adjust SIMPLE_PATTERNS/COMPLEX_PATTERNS based on usage
4. **Add more tools** — FRED macro data, earnings calendar, SEC EDGAR filings
5. **Adopt context compression** — Port go-stock's `smartContentCompress` for long tool outputs

## Links

- [[market-learning/memory]] — News scraper appends here
- [[market-analysis-integration]] — Signal pipeline that tools expose
- [[algo-trading-fixes-2026-05-16]] — Risk rules the agent respects
