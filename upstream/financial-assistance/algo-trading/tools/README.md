# Algo-Trading Tools

Reusable tools for data verification, risk checks, and trade hygiene.

## `financial_rigor.py` (vendored from AI Berkshire, MIT)

**Source:** `https://github.com/xbtlin/ai-berkshire/blob/main/tools/financial_rigor.py`
**Vendored:** 2026-06-27 (AI Berkshire × FundManager port)
**License:** MIT

Exact-arithmetic toolkit for verifying financial data. All math uses Python
`decimal.Decimal` (28-digit precision, `ROUND_HALF_EVEN`) to avoid float
drift — critical for LLM-driven pipelines that may not trust their own
mental arithmetic on PE/PB/market cap calculations.

### Why we vendored it
- Zero external deps (stdlib only)
- Catches unit errors (USD vs HKD vs CNY) via market-cap verification
- Catches stale data via cross-source validation
- Benford's Law screen for accounting anomalies (rare in retail tooling)

### Subcommands

| Command | Purpose | Tolerance |
|---|---|---|
| `verify-market-cap` | `price × shares` vs reported mcap | >5% = FAIL, 1-5% = WARN, ≤1% = PASS |
| `verify-valuation` | Compute PE / PB / ROE / P/FCF / FCF Yield / Div Yield / PS from raw inputs | Exact |
| `cross-validate` | N-source comparison of one data point | Default 2% |
| `benford` | First-digit distribution anomaly detection | Nigrini MAD thresholds, requires n≥50 |
| `calc` | Whitelist-only arithmetic calculator | Rejects non-arith chars |
| `three-scenario` | Bull/base/bear target price model | Exact |

### Usage examples

```bash
# Pre-trade market-cap check (catch unit errors)
python3 tools/financial_rigor.py verify-market-cap \
  --price 510 --shares 9.11e9 --reported 4.65e12 --currency USD

# Cross-validate revenue across 10-K, Yahoo, StockAnalysis
python3 tools/financial_rigor.py cross-validate \
  --field revenue --values '{"10-K": 7518, "Yahoo": 7500, "StockAnalysis": 7520}'

# Three-scenario DCF-style valuation
python3 tools/financial_rigor.py three-scenario \
  --price 100 --eps 5.5 --shares 1.0 \
  --growth 0.15 0.08 0.0 --pe 25 20 15 --years 3

# Benford's Law on a series of line items (needs n>=50)
python3 tools/financial_rigor.py benford --values '[1234, 2345, 3456, ...]'
```

### Where to call it in the pipeline
- **Pre-trade** (engine.py): `verify-market-cap` on every BUY before order placement
- **Post-debate** (debate.py): `cross-validate` any LLM-cited PE/PB before downstream use
- **Backtest** (backtest/): `calc` for any arithmetic that goes into the result
- **Quarterly review** (thesis-tracker): `three-scenario` to refresh valuation anchors

### Caveats
- `benford` requires n≥50 — only useful for diversified portfolios or long single-name histories
- `cross-validate` uses median (not weighted by source reliability) — primary filings get equal weight as scrapers
- `eval()` in `calc` is sandboxed (`__builtins__={}`) but a parsed AST evaluator would be safer
