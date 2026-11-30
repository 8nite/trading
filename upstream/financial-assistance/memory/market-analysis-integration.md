---
title: "market-analysis Integration with financial-assistance"
date_modified: 2026-04-25
tags:
  - integration
  - market-analysis
  - adaptive-trading
  - market-learning
---

# market-analysis Integration

## Overview

The `~/market-analysis` project (signal generation) is now integrated with `~/financial-assistance` (trade execution + learning).

| Layer | Project | Role |
|-------|---------|------|
| Signal Generation | `~/market-analysis` | News collection, FinBERT sentiment, 6-factor composite scoring, BUY/HOLD/SELL signals |
| Trade Execution | `~/financial-assistance` | Alpaca paper trading, position sizing, stop-loss, journaling |
| Learning | Both | `market-analysis` backtests predictions; `financial-assistance` learns from executed trades |

## Bridge Script

`~/market-analysis/scripts/export_to_trading.py` is the bridge:

```bash
cd ~/market-analysis && uv run python scripts/export_to_trading.py --telegram
```

This script:
1. Reads the latest `factor_scores` from the market-analysis SQLite DB
2. Exports top BUY/SELL candidates to `~/financial-assistance/memory/market-signals/YYYY-MM-DD_signals.json`
3. Appends sector tailwinds/headwinds to `~/financial-assistance/memory/market-learning/memory.md`
4. Optionally sends a Telegram summary

## Signal JSON Contract

The exported `*_signals.json` contains:

```json
{
  "generated_at": "2026-04-25T10:00:00",
  "signal_date": "2026-04-25",
  "summary": {"BUY": 12, "HOLD": 45, "SELL": 8},
  "buy_candidates": [
    {
      "ticker": "AAPL",
      "composite": 78.5,
      "factors": {
        "momentum": 82.0,
        "value": 65.0,
        "quality": 90.0,
        "sentiment": 75.0,
        "sector_strength": 80.0,
        "graph_score": 72.0
      }
    }
  ],
  "sell_candidates": [...],
  "sector_tailwinds": ["Financials (XLF: +0.25)", "Health Care (XLV: +0.18)"],
  "sector_headwinds": ["Energy (XLE: -0.12)"]
}
```

## Daily Workflow

1. **market-analysis generates signals** (cron or manual):
   ```bash
   cd ~/market-analysis && uv run python scripts/analyze.py
   ```
2. **Export signals**:
   ```bash
   cd ~/market-analysis && uv run python scripts/export_to_trading.py --telegram
   ```
3. **adaptive-trading reads signals** when screening stocks:
   - Read `memory/market-signals/*_signals.json`
   - Cross-reference with `stockAnalyst` database
   - Execute via Alpaca paper API
4. **Journal the trade** in `memory/trading-journal/trades/`
5. **Learning loop closes**: Both projects update knowledge graphs

## How adaptive-trading Uses Signals

The `adaptive-trading` skill now follows this enhanced flow:

1. Read `market-learning/memory.md` for macro regime + sector tailwinds
2. Read latest `market-signals/*_signals.json` for quant-ranked candidates
3. Use `stockAnalyst` to filter candidates (ignore missing fundamentals)
4. Apply 5-Phase Master Institutional Framework for final selection
5. Execute via Alpaca, journal in Obsidian format

## Files Modified

- `~/market-analysis/scripts/export_to_trading.py` (new bridge script)
- `~/market-analysis/README.md` (added integration section)
- `~/market-analysis/CLAUDE.md` (added downstream integration docs)
- `~/financial-assistance/AGENTS.md` (added market-analysis integration section)

## Links

- [[market-learning/memory]] — macro insights and sector tailwinds
- [[../market-analysis/README]] — signal generation pipeline docs
- [[../market-analysis/scripts/export_to_trading.py]] — bridge script source
