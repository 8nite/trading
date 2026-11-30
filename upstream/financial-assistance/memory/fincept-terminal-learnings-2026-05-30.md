---
date_modified: 2026-05-30
tags: [architecture, learning, fincept-terminal, backtesting, risk-metrics, macro-data, multi-agent]
---

# FinceptTerminal Learnings — Features Adopted 2026-05-30

## Source
Analysis of [Fincept-Corporation/FinceptTerminal](https://github.com/Fincept-Corporation/FinceptTerminal) (24.7k stars, C++20/Qt6 desktop finance terminal).
AGPL-3.0 — patterns only, no code copied.

## What We Adopted

### P0: Backtesting Engine (`algo-trading/backtest/`)
Five modules implementing walk-forward strategy validation:

| Module | File | Role |
|--------|------|------|
| CandleProvider | `candle_provider.py` | Fetches historical OHLCV bars from Alpaca, caches in MongoDB |
| IndicatorEngine | `indicators.py` | Point-in-time EMA/RSI/MACD/ADX/ATR computation (no lookahead) |
| PositionManager | `position.py` | Simulates entries, stop-loss/take-profit exits, P&L tracking |
| BacktestMetrics | `metrics.py` | Sharpe, Sortino, Calmar, VaR, Max Drawdown, trade stats |
| BacktestEngine | `engine.py` | Orchestration loop: load data → iterate bars → evaluate signals → enter/exit → report |
| WalkForwardOptimizer | `walk_forward.py` | Grid search over params, in-sample/out-of-sample validation |

**Key design:** All components are replayable — the same signal logic used live (technical.py scoring) is reproduced point-in-time. News is excluded (no historical sentiment data), so backtest uses tech_score × 0.375 + fund_score × 0.625.

### P1: Live Portfolio Risk Metrics (`execution/risk.py`)
Added to existing risk module:
- `log_portfolio_snapshot()` — records equity to MongoDB every signal pass
- `compute_sharpe_ratio()` — annualized Sharpe from equity time series
- `compute_sortino_ratio()` — downside-only risk metric
- `compute_var()` — parametric and historical VaR at 95%/99%
- `compute_portfolio_correlation()` — pairwise position correlation matrix
- `portfolio_risk_report()` — comprehensive risk dashboard

Integrated into `signals/engine.py` — auto-logs snapshot after each signal pass.

### P2: FRED Macro Data Connector (`signals/macro.py`)
- Fetches 8 key FRED series (GDP, UNRATE, CPI, FEDFUNDS, DGS10, DGS2, M2SL, INDPRO)
- Classifies regime: EXPANSION / STAGFLATION / RECESSION / TIGHTENING
- Produces macro risk adjustment factor (0.5 in recession → 1.0 in expansion)
- Integrated into `orders.py` position sizing via `get_macro_risk_adjustment()`
- Requires `FRED_API_KEY` in `.env` (free from St. Louis Fed)
- Cache TTL: 24 hours, persisted to MongoDB `market_regime` collection

### P3: Multi-Agent Debate Overlay (`signals/agents/debate.py`)
5 personas evaluate every BUY signal before execution:

| Agent | Lens | Check |
|-------|------|-------|
| Warren Buffett | Value/moat | Long-term thesis, competitive moat |
| Benjamin Graham | Deep value | Margin of safety, PE, book value |
| Bridgewater/Dalio | Macro risk | Economic cycle, tail risk, correlation |
| Citadel/Griffin | Technical timing | RSI, MACD, momentum, entry quality |
| Renaissance/Simons | Quantitative | Statistical edge, factor alignment |

Output: consensus vote, dissent level (STRONG_CONSENSUS → STRONG_DISAGREEMENT), risk flags. STRONG_BUY signals downgraded to BUY on strong dissent. Rule-based default (no LLM API needed); LLM path ready for production.

### P3: Strategy Versioning (`execution/strategy_version.py`)
- All tunable parameters versioned as `StrategyVersion` dataclass
- Persisted to MongoDB `strategy_versions` collection
- `deploy_version()`, `rollback_to()`, `list_versions()`, `diff_versions()`
- SHA256 checksum for parameter integrity
- Bootstraps default "v1.0-default" on first import

## Files Created
```
algo-trading/backtest/
├── __init__.py
├── candle_provider.py    (fetch historical bars)
├── indicators.py         (point-in-time tech indicators)
├── position.py           (simulated P&L tracking)
├── metrics.py            (Sharpe, Sortino, VaR, drawdown)
├── engine.py             (main simulation loop)
└── walk_forward.py       (parameter optimization)

algo-trading/signals/
├── macro.py              (FRED data + regime classification)
└── agents/
    └── debate.py         (multi-agent trade evaluation)

algo-trading/execution/
└── strategy_version.py   (version management + rollback)
```

## Files Modified
- `algo-trading/execution/risk.py` — added VaR, Sharpe, Sortino, correlation, portfolio_risk_report()
- `algo-trading/execution/orders.py` — macro risk adjustment in position sizing
- `algo-trading/signals/engine.py` — debate integration + risk snapshot logging
- `algo-trading/.env` — added FRED_API_KEY, RISK_FREE_RATE

## Architecture

```
main.py
  ├── [NEW] signals/macro.py ─── FRED API → macro regime → risk adjustment
  ├── execution/strategy_version.py ─── version control for all params
  │
  ├── signals/engine.py ─── aggregate (news + tech + fund) → decision
  │       ├── [NEW] signals/agents/debate.py ─── 5-agent evaluation
  │       ├── execution/orders.py ─── [MODIFIED] macro-adjusted position sizing
  │       └── execution/risk.py ─── [MODIFIED] VaR/Sharpe/correlation
  │
  └── [NEW] backtest/engine.py ─── walk-forward strategy validation
           ├── candle_provider.py (historical bars)
           ├── indicators.py (replayable tech indicators)
           ├── position.py (simulated P&L)
           ├── metrics.py (full performance report)
           └── walk_forward.py (param grid optimization)
```

## Related
- [[algo-trading-fixes-2026-05-16]]
- [[market-analysis-integration]]
- `~/market-analysis` (signal generation layer)
