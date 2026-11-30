---
name: Algorithmic Trading System Research (2026)
description: Complete end-to-end algo trading workflow from news ingestion to order execution, with signal scoring, decision thresholds, and practical implementation patterns
type: reference
---

## Algo Trading Research Summary (March 21, 2026)

### Key Deliverables Created

1. **ALGO_TRADING_WORKFLOW_DETAILED.md** - Complete 7-section workflow document covering:
   - A: News Interpretation (FinBERT, Fed detection, tariff mapping, NLP pipeline)
   - B: Technical Indicators (EMA/RSI/MACD stacking, volume confirmation, regime detection)
   - C: Fundamental Analysis (earnings surprises, P/E scoring, override rules)
   - D: Signal Aggregation (weighted scoring matrix 30/50/20, decision thresholds)
   - E: Order Execution (market vs limit, position sizing Kelly criterion, Alpaca API flow)
   - F: Risk Management (circuit breakers, portfolio heat, correlation checks)
   - G: Feedback Loop (logging, drift detection, walk-forward optimization)

2. **ALGO_TRADING_CODE_EXAMPLES.md** - Working Python code for:
   - Alpha Vantage news fetching with sentiment scores
   - FinBERT local inference for sentiment (-1.0 to +1.0 scoring)
   - Fed signal detection (dovish/hawkish keyword matching)
   - Technical indicators (EMA, RSI, MACD, ATR calculations)
   - Signal aggregation with conflict detection
   - Alpaca order execution (market, limit, stop orders)
   - Portfolio heat calculation
   - Circuit breaker enforcement

3. **ALGO_TRADING_RESEARCH_SUMMARY.md** - Quick reference guide with:
   - Executive summary (data flow)
   - Key thresholds lookup table
   - Position sizing formula (Kelly Criterion 1/4 Kelly)
   - Signal scoring breakdown for each pillar
   - Latency breakdown (300-2000ms retail realistic)
   - Risk management checklist
   - Community best practices from r/algotrading

### Critical Thresholds

**Final Signal Thresholds:**
- ≥ +0.70 → STRONG BUY (full position)
- [+0.50, +0.70) → BUY (75% position)
- [+0.30, +0.50) → ACCUMULATE (50% position)
- [-0.30, +0.30] → HOLD (no trade)
- (-0.50, -0.30] → REDUCE (50% exit)
- < -0.50 → SELL (full exit)

**Risk Limits:**
- Portfolio heat (total risk) max: 10%
- Risk per trade: 2% of account
- Daily loss circuit breaker: -5%
- VIX > 30: reduce position size 60%
- Position correlation: max 0.70

**Signal Weights:**
- Sentiment: 30% (catalyst, news-driven)
- Technical: 50% (entry timing, momentum)
- Fundamental: 20% (conviction, quality check)

### Key Insights from Research

1. **Sentiment Workflow**: News → FinBERT scoring → event type weighting → recency decay (12hr half-life) → final score. Treat sentiment as confirmation, not primary signal.

2. **Technical Signals**: EMA+MACD+RSI+Volume is non-redundant stack. Multi-timeframe confirmation (1h + 4h agree) reduces false signals 80%. Whipsaws avoided with volume gates and consolidation filters.

3. **News-to-Order Latency**: Retail realistic is 300-2000ms (vs HFT <5ms). Acceptable for event-driven strategies. Use limit orders for normal setups; market orders for news-driven urgency.

4. **Position Sizing**: Kelly Criterion (1/4 Kelly is practice standard for safety). Example: $10K account, signal 0.72, $5 risk/share → 7 shares ($1,050 position = 1% account risk).

5. **Fed Detection**: Dovish keywords (cuts, accommodative, pause) vs hawkish (hikes, tighten, persistent). Powell's tone affects stocks/bonds for 24-48 hours post-announcement.

6. **Tariff Impact**: Sector-specific mapping (steel → SHORT, auto → LONG). Acute impact 24-96 hours; normalization 2-4 weeks.

7. **Walk-Forward Validation**: Monthly re-optimization essential. If backtest Sharpe > test Sharpe by >30%, indicates overfitting. Keep degradation < 20%.

8. **Risk Management**: Circuit breaker (5% daily loss), portfolio heat (10% max), correlation check (0.70), all mandatory before live trading.

### Tools & APIs

**Data/News:**
- Alpha Vantage (news + sentiment scores, 25 req/day free)
- FinBERT (HuggingFace, free, local GPU inference)
- Polygon.io (tick-by-tick, WebSocket, $100-300/mo)
- SEC EDGAR (fundamentals, free)

**Execution:**
- Alpaca (REST API, paper + live, commission-free equities)
- IBKR (multi-asset, complex API, $10K minimum)

**Backtesting:**
- VectorBT (fastest parameter sweeps, 1M+ combos/min)
- NautilusTrader (realistic order semantics, latency modeling)

**Validation:**
- Zipline-Reloaded (pipeline API, academic pedigree)
- TradingView (charting, paper trading, community scripts)

### Implementation Checklist

Pre-live:
- ✓ Backtest 2+ years historical
- ✓ Walk-forward validation shows < 30% degradation
- ✓ Paper trading 1-2 weeks
- ✓ Circuit breakers implemented
- ✓ Trade logging complete
- ✓ Position sizing via Kelly
- ✓ All orders include SL/TP

Live trading:
- ✓ Start with 1-2% per position
- ✓ Daily P&L monitoring
- ✓ Weekly drift detection (Sharpe tracking)
- ✓ Monthly re-optimization
- ✓ Win rate ≥ 50%, Sharpe ≥ 1.0, Drawdown < 15%

### Research Sources

**Academic/Technical:**
- FinBERT paper: https://arxiv.org/abs/1908.10063
- Post-Earnings Drift research (Oxford Academic)
- Sentiment Indicators research (Sage Journals, 2025)
- Walk-Forward Optimization (QuantInsti blog)

**Community:**
- r/algotrading (1.8M members, consensus on VectorBT + Alpaca + walk-forward)
- Quora discussions on signal confidence thresholds
- Order flow analysis (Bookmap resources)
- QuantConnect research notebooks

**Broker Documentation:**
- Alpaca API docs (orders, execution semantics)
- IBKR TWS API documentation
- MetaTrader 5 MQL5 language

### When to Revisit

- **Weekly**: Check Sharpe ratio, win rate, drift metrics
- **Monthly**: Run walk-forward optimization, adjust parameters
- **Quarterly**: Reassess model weights (sentiment/tech/fundamental) if market regime changes
- **Annually**: Full system audit, consider new data sources (sentiment from social media, alternative data)

### Known Gotchas

1. **Sentiment noise**: Feed too much weight to noise; use only with strong technical confirmation (50% weight or less)
2. **Overfitting**: Walk-forward mandatory; backtesting alone misleading (30%+ performance drop typical)
3. **Execution latency**: Retail system slower than research; allow 500-2000ms from signal to fill
4. **Slippage**: Limit orders reduce slippage but may not fill (trade-off). Market orders guarantee fill but accept slippage.
5. **Correlation creep**: Initially low-corr positions can become correlated in crises; monitor weekly
6. **VIX spikes**: Portfolio heat calculations fail in high-vol crashes; enforce 60% position reduction when VIX > 30
7. **Fed calendar risk**: FOMC days have 2-3x normal volatility; consider larger stops or skip trading

---

**Files saved to /home/herbert/financial-assistance/**
- ALGO_TRADING_WORKFLOW_DETAILED.md (7 sections, 2000+ lines)
- ALGO_TRADING_CODE_EXAMPLES.md (working Python code, all 7 components)
- ALGO_TRADING_RESEARCH_SUMMARY.md (quick reference, thresholds, best practices)
