# Algorithmic Trading Workflow: Complete End-to-End Signal Flow (2026)

**Date:** March 21, 2026
**Scope:** Detailed algorithmic workflows from news ingestion → order execution, with practical code patterns, thresholds, and decision logic.

---

## Table of Contents

1. [Complete Workflow Diagram](#complete-workflow-diagram)
2. [News & Sentiment Interpretation Workflow](#a-news-interpretation-workflow)
3. [Technical Indicator Workflow](#b-technical-indicator-workflow)
4. [Fundamental Analysis Integration](#c-fundamental-analysis-integration)
5. [Signal Aggregation & Decision Engine](#d-signal-aggregation--decision-engine)
6. [Order Execution Workflow](#e-order-execution-workflow)
7. [Risk Management Rules](#f-risk-management-rules)
8. [Feedback Loop & Learning](#g-feedback-loop-learning)

---

## COMPLETE WORKFLOW DIAGRAM

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                                                                             │
│                     ALGO TRADING SIGNAL FLOW SYSTEM                        │
│                                                                             │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  DATA INGESTION (Real-time, ~100ms latency)                                │
│  ┌─────────────────────────────────────────────────────────────┐           │
│  │ • Alpha Vantage News API (25 req/day free; sentiment)       │           │
│  │ • FinBERT sentiment scoring (local inference)               │           │
│  │ • Polygon.io ticker data (OHLCV, tick-by-tick)            │           │
│  │ • Yahoo Finance / SEC EDGAR (fundamentals, earnings)        │           │
│  │ • SQLite cache (price history, earnings, news)             │           │
│  └─────────────────────────────────────────────────────────────┘           │
│                                  ↓                                          │
│  SIGNAL GENERATION (Per ticker, sub-second)                                │
│  ┌─────────────────────────────────────────────────────────────┐           │
│  │ Pillar 1: NEWS & SENTIMENT SCORING                          │           │
│  │  └─ Raw news → FinBERT → Sentiment score [-1.0, +1.0]     │           │
│  │  └─ Fed detection (keyword matching: "rate", "FOMC", ...)  │           │
│  │  └─ Political/tariff detection (keywords: tariff, sanction) │           │
│  │  └─ Final: sentiment_score ∈ [-1.0, +1.0]                 │           │
│  │                                                              │           │
│  │ Pillar 2: TECHNICAL INDICATOR SCORING                       │           │
│  │  └─ EMA 9/21 crossover signal → +1 (bullish), -1 (bearish) │           │
│  │  └─ RSI(14) signal → in [0,1]; RSI > 70 = +0.5, <30 = -0.5 │           │
│  │  └─ MACD(12,26,9) signal → line vs signal line (+1/-1)     │           │
│  │  └─ Volume confirmation → +0.3 (high vol), -0.3 (low vol)  │           │
│  │  └─ Final: tech_score ∈ [-2.5, +2.5] → normalized         │           │
│  │                                                              │           │
│  │ Pillar 3: FUNDAMENTAL SCORING                               │           │
│  │  └─ P/E ratio (vs sector avg) → +0.3 to -0.3              │           │
│  │  └─ Revenue growth (YoY) → +0.3 to -0.3                    │           │
│  │  └─ Earnings surprise (actual vs consensus) → +0.5 to -0.5 │           │
│  │  └─ Final: fundamental_score ∈ [-1.0, +1.0]               │           │
│  └─────────────────────────────────────────────────────────────┘           │
│                                  ↓                                          │
│  SIGNAL AGGREGATION & WEIGHTING (Real-time)                                │
│  ┌─────────────────────────────────────────────────────────────┐           │
│  │ Final Signal = (30% × sentiment) + (50% × technical)       │           │
│  │                 + (20% × fundamental)                       │           │
│  │                                                              │           │
│  │ Final Signal ∈ [-1.0, +1.0]                                │           │
│  │                                                              │           │
│  │ Decision:                                                    │           │
│  │  • Signal > +0.60 → BUY signal (high conviction)           │           │
│  │  • Signal ∈ [0.30, 0.60] → HOLD / accum signal            │           │
│  │  • Signal ∈ [-0.30, +0.30] → NEUTRAL (ignore)             │           │
│  │  • Signal ∈ [-0.60, -0.30] → HOLD / reduce signal         │           │
│  │  • Signal < -0.60 → SELL signal (high conviction)          │           │
│  └─────────────────────────────────────────────────────────────┘           │
│                                  ↓                                          │
│  CONFLICT DETECTION & RESOLUTION                                            │
│  ┌─────────────────────────────────────────────────────────────┐           │
│  │ IF sentiment DISAGREES with technical (diff > 0.5):         │           │
│  │  └─ Downweight the minority signal by 50%                  │           │
│  │  └─ Increase confidence threshold by 10%                   │           │
│  │  └─ Use fundamental as tiebreaker                          │           │
│  │                                                              │           │
│  │ IF fundamental contradicts technical (dividend cut):        │           │
│  │  └─ Alert human operator / log decision                    │           │
│  │  └─ Reduce position size by 30%                            │           │
│  └─────────────────────────────────────────────────────────────┘           │
│                                  ↓                                          │
│  POSITION SIZING & KELLY CRITERION                                         │
│  ┌─────────────────────────────────────────────────────────────┐           │
│  │ IF signal ≥ 0.60:                                           │           │
│  │  └─ Position size = (1/4 Kelly) × Account_Size × Signal   │           │
│  │  └─ Stop Loss = Entry - (ATR × 2)                         │           │
│  │  └─ Take Profit = Entry + (ATR × 3)                       │           │
│  │  └─ Risk = Account_Size × risk_per_trade (default 2%)     │           │
│  │                                                              │           │
│  │ IF portfolio_heat (total risk) > 10%:                      │           │
│  │  └─ Reject trade; add to queue                             │           │
│  │  └─ Resume when existing positions close                   │           │
│  └─────────────────────────────────────────────────────────────┘           │
│                                  ↓                                          │
│  RISK CHECKS & CIRCUIT BREAKERS                                            │
│  ┌─────────────────────────────────────────────────────────────┐           │
│  │ Check 1: Daily loss limit (if P&L < -5% of account)        │           │
│  │  └─ STOP all new trades; close existing at market          │           │
│  │                                                              │           │
│  │ Check 2: Liquidity check (if daily vol < $1M)             │           │
│  │  └─ Skip trade; add to backlog                             │           │
│  │                                                              │           │
│  │ Check 3: Correlation check (if new trade > 0.7 corr)      │           │
│  │  └─ Reduce size by 50%; or skip if same sector             │           │
│  │                                                              │           │
│  │ Check 4: Volatility regime (if VIX > 30)                  │           │
│  │  └─ Reduce position size by 40%; increase risk threshold   │           │
│  └─────────────────────────────────────────────────────────────┘           │
│                                  ↓                                          │
│  ORDER EXECUTION                                                            │
│  ┌─────────────────────────────────────────────────────────────┐           │
│  │ Step 1: Prepare order                                       │           │
│  │  ├─ Symbol, quantity, price (entry), stop, take-profit    │           │
│  │  └─ Order type: limit (for tech signals) or market (news)  │           │
│  │                                                              │           │
│  │ Step 2: Submit to Alpaca API                               │           │
│  │  ├─ Wait for fill (real-time status polling)              │           │
│  │  └─ Max wait: 30 seconds; if not filled, cancel           │           │
│  │                                                              │           │
│  │ Step 3: Handle fill & slippage                             │           │
│  │  ├─ Log actual fill price vs intended                      │           │
│  │  └─ Adjust stop/take-profit if slippage > 0.5%            │           │
│  │                                                              │           │
│  │ Step 4: Confirm execution                                  │           │
│  │  └─ Store order_id, fill_price, entry_time in SQLite      │           │
│  └─────────────────────────────────────────────────────────────┘           │
│                                  ↓                                          │
│  TRADE MONITORING & MANAGEMENT                                             │
│  ┌─────────────────────────────────────────────────────────────┐           │
│  │ • Real-time P&L tracking (update every 5 sec)              │           │
│  │ • Stop loss / take profit monitoring (broker-side)         │           │
│  │ • Position scaling: Scale out at +50%, +100%, +150% gains  │           │
│  │ • Rebalancing: Weekly check of sector concentration        │           │
│  └─────────────────────────────────────────────────────────────┘           │
│                                  ↓                                          │
│  LEARNING & IMPROVEMENT LOOP                                               │
│  ┌─────────────────────────────────────────────────────────────┐           │
│  │ Daily:                                                       │           │
│  │  └─ Log all trades (signal, entry, exit, P&L, duration)    │           │
│  │                                                              │           │
│  │ Weekly:                                                      │           │
│  │  └─ Calculate Sharpe ratio, win rate, avg trade duration   │           │
│  │  └─ Walk-forward test on last 20 days vs last 60 days     │           │
│  │  └─ Flag if performance dropped > 20%                      │           │
│  │                                                              │           │
│  │ Monthly:                                                     │           │
│  │  └─ Re-optimize indicator parameters (VectorBT)            │           │
│  │  └─ Adjust signal weights if accuracy < 50%                │           │
│  │  └─ Check for strategy drift; retrain models if needed     │           │
│  └─────────────────────────────────────────────────────────────┘           │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## A. NEWS INTERPRETATION WORKFLOW

### A1: How to Score a News Article for Trading Impact

**Source:** Alpha Vantage News API returns sentiment scores; FinBERT refines them.

#### Step 1: Raw News Input
```
Input: {
  headline: "Federal Reserve signals potential rate cuts in Q2",
  body: "Chair Powell hints at dovish stance...",
  source: "Reuters",
  timestamp: "2026-03-21T09:30:00Z",
  tickers_mentioned: ["SPY", "TLT"],
  sentiment: "positive"  // from API
}
```

#### Step 2: FinBERT Sentiment Scoring
```
FinBERT Classification:
  positive_prob = 0.72
  negative_prob = 0.18
  neutral_prob = 0.10

Sentiment Score = positive_prob - negative_prob = 0.54
```

**Interpretation:**
- Sentiment score ∈ [-1.0, +1.0]
- **≥ +0.60:** Strong bullish signal (high conviction)
- **[+0.30, +0.60):** Mild bullish (accumulate signal)
- **[-0.30, +0.30]:** Neutral (ignore for trading)
- **(-0.60, -0.30]:** Mild bearish (reduce signal)
- **≤ -0.60:** Strong bearish signal (high conviction)

#### Step 3: Impact Weighting by Event Type

| Event Type | Weight | Decay Time | Example |
|-----------|--------|-----------|---------|
| **Fed Rate Decision** | 3.0x | 48 hours | Rate increase/cut announcement |
| **Earnings Beat/Miss** | 2.5x | 72 hours | EPS surprise ±5% |
| **Executive Order** | 2.0x | 24 hours | Tariff announcement |
| **Merger/Acquisition** | 2.5x | 96 hours | M&A news |
| **Analyst Downgrade** | 1.5x | 48 hours | Price target reduction |
| **General News** | 1.0x | 12 hours | Market commentary |

**Formula:**
```
weighted_sentiment = base_sentiment × event_weight × decay_factor(hours_old)

decay_factor(hours_old) = e^(-hours_old / 12)  // Half-life of 12 hours
```

### A2: Fed Signal Detection (Hawkish vs Dovish)

**Keywords to Monitor:**

| Dovish Signals (Bullish for stocks) | Hawkish Signals (Bearish for stocks) |
|-------------------------------------|--------------------------------------|
| "rate cuts", "accommodative", "pause" | "rate hikes", "tighten", "restrictive" |
| "inflation softening", "labor slack" | "inflation persistent", "tight labor" |
| "patient", "flexible", "vigilant" | "vigilant", "data-dependent", "persistent" |
| "gradual", "measured", "lower for longer" | "higher for longer", "restriction", "restraint" |

**Implementation:**
```python
def detect_fed_signal(text):
    dovish_keywords = ["rate cuts", "accommodative", "pause", "softening"]
    hawkish_keywords = ["rate hikes", "tighten", "restrictive", "persistent"]

    dovish_score = sum(text.count(k) for k in dovish_keywords)
    hawkish_score = sum(text.count(k) for k in hawkish_keywords)

    fed_signal = (dovish_score - hawkish_score) / (dovish_score + hawkish_score + 1)
    # fed_signal ∈ [-1.0, +1.0]

    return fed_signal
```

**Impact on Tradables:**
- Dovish Fed → Long treasuries (TLT, IEF), long growth (QQQ), short financials
- Hawkish Fed → Long financials (XLF), short bonds, short unprofitable tech
- Neutral Fed → Monitor other signals

### A3: Political Event Detection & Sector Mapping

**Tariff/Sanction Keywords:**
```
Tariff Keywords: "tariff", "25% tariff", "Section 232", "Section 301",
                 "trade war", "trade deal", "customs duty"

Sanction Keywords: "OFAC", "sanctions", "trade restrictions", "embargo",
                   "banned exports"

Executive Order Keywords: "executive order", "signed into law", "effective immediately"
```

**Sector Mapping (Example: US-China Tariffs):**

| Tariff Target | Affected Sectors | Tickers | Trade Signal |
|---------------|-----------------|---------|--------------|
| **Steel/Aluminum** | Industrials, Construction | XLI, CLX, MTZ | SHORT if tariff increases |
| **Tech Components** | Tech, Semiconductors | QQQ, XLK, NVDA, TSMC | SHORT long-term |
| **Agriculture** | Agri-business, Fertilizer | MON, CF | SHORT (export tax) |
| **Automotive** | Auto makers, Parts | F, GM, LMB | LONG (domestic benefit) |
| **Consumer Goods** | Retail | XRT, AMZN | SHORT (higher prices) |

**Implementation:**
```python
def map_tariff_to_sectors(tariff_text):
    sector_impacts = {
        'steel': ('XLI', -0.4, 'industrial materials'),
        'agriculture': ('MON', -0.5, 'export shock'),
        'technology': ('QQQ', -0.3, 'supply chain'),
        'automotive': ('F', +0.2, 'domestic protection'),
    }

    impacts = []
    for keyword, (ticker, impact_score, reason) in sector_impacts.items():
        if keyword in tariff_text.lower():
            impacts.append({
                'ticker': ticker,
                'signal': impact_score,  # ∈ [-1, +1]
                'rationale': reason,
                'decay_hours': 48,
            })

    return impacts
```

### A4: NLP Pipeline: Text → Actionable Signal

```
Raw News Text
    ↓
[Tokenization & Preprocessing]
    ↓
[FinBERT Sentiment Classification]
    ↓
[Event Type Detection (Fed, Earnings, Executive Order)]
    ↓
[Keyword Extraction (sector tags, tickers)]
    ↓
[Weight by Impact Type & Recency]
    ↓
[Sentiment Score ∈ [-1, +1]]
    ↓
[Decision: BUY? SELL? HOLD?]
```

**Pseudocode:**
```python
def process_news_to_signal(article):
    # Step 1: Sentiment
    finbert_score = finbert_model.predict(article['headline'])  # ∈ [-1, +1]

    # Step 2: Event Type Detection
    event_type = detect_event_type(article['body'])  # "Fed", "Earnings", etc.
    event_weight = EVENT_WEIGHTS.get(event_type, 1.0)

    # Step 3: Recency Decay
    hours_old = (now() - article['timestamp']).total_seconds() / 3600
    decay = np.exp(-hours_old / 12)  # Half-life 12 hours

    # Step 4: Weighted Score
    final_sentiment = finbert_score * event_weight * decay
    final_sentiment = np.clip(final_sentiment, -1.0, +1.0)

    # Step 5: Sector Mapping
    sectors = extract_sectors(article['body'])

    # Step 6: Decision
    if final_sentiment > 0.60:
        decision = 'BUY'
    elif final_sentiment < -0.60:
        decision = 'SELL'
    else:
        decision = 'HOLD'

    return {
        'sentiment_score': final_sentiment,
        'decision': decision,
        'event_type': event_type,
        'sectors': sectors,
    }
```

### A5: Handling Conflicting Signals

**Scenario 1: Positive News + Bearish Technicals**
```
News Signal: +0.70 (strong bullish)
Tech Signal: -0.40 (bearish)
Fundamental Signal: +0.10 (neutral)

Weighted Aggregation (before conflict):
  = (0.30 × 0.70) + (0.50 × -0.40) + (0.20 × 0.10)
  = 0.21 - 0.20 + 0.02
  = +0.03 (nearly neutral)

Resolution:
  1. Flag conflict: sentiment != technical
  2. Downweight sentiment by 50% → sentiment_score *= 0.5
  3. Increase confidence threshold by 10%: need >0.70 to trade
  4. Use fundamental as tiebreaker

Final Weighted Signal = (0.30×0.35) + (0.50×-0.40) + (0.20×0.10) = -0.065
Decision: HOLD (don't trade until alignment)
```

### A6: Realistic Latency from News Publish to Order

**Latency Breakdown (Retail Algo):**

| Component | Typical Latency | Range |
|-----------|-----------------|-------|
| News API response (Alpha Vantage) | 50-200ms | 30-500ms |
| FinBERT inference (local GPU) | 100-300ms | 50-1000ms |
| Signal calculation (Python) | 10-50ms | 5-100ms |
| Database write (SQLite) | 20-100ms | 10-500ms |
| Order submission (Alpaca REST) | 100-300ms | 50-1000ms |
| Broker processing | 50-150ms | 20-500ms |
| **TOTAL** | **330-1200ms** | **165-3500ms** |

**Practical Insight:**
- **Institutional HFT:** <5ms (colocated, Direct Market Access)
- **Retail Algo (your system):** 300ms-2s (realistic, acceptable)
- **Manual Trading:** 5-30 seconds (human reaction time)

**Optimization Tips:**
1. Cache historical data locally (reduces DB lookups)
2. Use WebSocket instead of REST polling for market data
3. Pre-compute features (EMA, RSI) in background
4. Use GPU for FinBERT (if available)
5. Order queueing: prioritize high-conviction signals

---

## B. TECHNICAL INDICATOR WORKFLOW

### B1: Which Indicators Work Best Together

**Avoid Redundancy:**

| Don't Combine | Why | Alternative |
|---------------|-----|-------------|
| **EMA + SMA** | Both are moving averages (highly correlated) | Use EMA alone; add RSI |
| **MACD + RSI alone** | Both momentum (redundant); miss trend | Add volume; add EMA |
| **Bollinger Bands + Stochastic** | Both are volatility oscillators | Use Bollinger for breakout; RSI for overbought |
| **Multiple EMAs (9,21,50,200)** | Overcomplicated; many false signals | Use just 9/21; add MACD |

**Recommended Signal Stack (Balanced & Efficient):**
```
Primary Trend:        EMA 9 crossover EMA 21
Momentum:             RSI(14) + MACD(12,26,9)
Volume Confirmation:  Volume SMA > 20-day avg
Volatility Regime:    ATR(14); VIX level
```

### B2: Signal Stacks: Combining RSI + MACD + EMA Crossover

**Technical Signal Score Calculation:**

```python
def calculate_technical_score(ohlcv_data):
    """
    Returns technical_score ∈ [-2.5, +2.5] (will be normalized)
    """

    # Component 1: EMA Crossover (Weight: 1.0)
    ema_9 = calculate_ema(close, period=9)
    ema_21 = calculate_ema(close, period=21)

    if ema_9[-1] > ema_21[-1] and ema_9[-2] <= ema_21[-2]:
        ema_signal = +1.0  # Bullish crossover
    elif ema_9[-1] < ema_21[-1] and ema_9[-2] >= ema_21[-2]:
        ema_signal = -1.0  # Bearish crossover
    elif ema_9[-1] > ema_21[-1]:
        ema_signal = +0.5  # Uptrend
    elif ema_9[-1] < ema_21[-1]:
        ema_signal = -0.5  # Downtrend
    else:
        ema_signal = 0.0

    # Component 2: RSI(14) (Weight: 0.6)
    rsi = calculate_rsi(close, period=14)

    if rsi[-1] > 70:
        rsi_signal = +0.5  # Overbought (caution on buy)
    elif rsi[-1] > 60:
        rsi_signal = +0.3  # Strong momentum
    elif rsi[-1] > 50:
        rsi_signal = +0.1  # Mild momentum
    elif rsi[-1] > 40:
        rsi_signal = -0.1  # Weak momentum
    elif rsi[-1] < 30:
        rsi_signal = -0.5  # Oversold (caution on sell)
    else:
        rsi_signal = 0.0

    # Component 3: MACD(12,26,9) (Weight: 0.6)
    macd_line, signal_line, histogram = calculate_macd(close, 12, 26, 9)

    if macd_line[-1] > signal_line[-1] and macd_line[-2] <= signal_line[-2]:
        macd_signal = +1.0  # Bullish crossover
    elif macd_line[-1] < signal_line[-1] and macd_line[-2] >= signal_line[-2]:
        macd_signal = -1.0  # Bearish crossover
    elif macd_line[-1] > signal_line[-1]:
        macd_signal = +0.5  # Above signal line
    elif macd_line[-1] < signal_line[-1]:
        macd_signal = -0.5  # Below signal line
    else:
        macd_signal = 0.0

    # Component 4: Volume Confirmation (Weight: 0.3)
    vol_sma_20 = calculate_sma(volume, period=20)

    if volume[-1] > vol_sma_20[-1] * 1.2:  # 20% above average
        volume_signal = +0.3  # Strong volume
    elif volume[-1] < vol_sma_20[-1] * 0.8:  # 20% below average
        volume_signal = -0.3  # Weak volume
    else:
        volume_signal = 0.0

    # Aggregate with weights
    tech_score = (
        1.0 * ema_signal +
        0.6 * rsi_signal +
        0.6 * macd_signal +
        0.3 * volume_signal
    )
    # tech_score ∈ [-2.5, +2.5]

    return tech_score
```

**Interpretation:**
- **≥ +1.5:** Strong bullish technical setup (PRIMARY SIGNAL)
- **[+0.5, +1.5):** Mild bullish
- **[-0.5, +0.5]:** Neutral (wait for confirmation)
- **(-1.5, -0.5]:** Mild bearish
- **≤ -1.5:** Strong bearish technical setup

### B3: Volume as Confirmation

**Volume Rules of Thumb:**

| Setup | Volume Signal | Validity |
|-------|---------------|------------|
| **Breakout above resistance** | Volume > 120% of 20-day avg | Valid move (80% follow-through) |
| **Breakout on low volume** | Volume < 80% of 20-day avg | Weak move (40% follow-through) |
| **Trending up** | Volume increasing on up days | Healthy trend |
| **Trending up, declining volume** | Volume decreasing | Exhaustion signal; reversal likely |
| **Reversal move** | High volume spike | Conviction move; likely to hold |

**Implementation:**
```python
def confirm_breakout_with_volume(price, volume, resistance_level):
    """
    Returns confidence in breakout: 0.0 (weak) to 1.0 (strong)
    """

    if price[-1] > resistance_level and price[-2] <= resistance_level:
        # Breakout occurred
        vol_sma = np.mean(volume[-20:])
        vol_confirmation = min(1.0, volume[-1] / vol_sma)

        if vol_confirmation > 1.2:  # High volume
            return 1.0
        elif vol_confirmation > 0.8:  # Normal volume
            return 0.6
        else:  # Low volume
            return 0.2

    return 0.0
```

### B4: Regime Detection (Trending vs Ranging)

**Market Regimes:**

| Regime | Characteristics | Signal Adjustment |
|--------|-----------------|-------------------|
| **Strong Uptrend** | HLC > 20/50/200 EMA; RSI 50-70 | Buy dips to EMA; profit target +3 ATR |
| **Strong Downtrend** | HLC < 20/50/200 EMA; RSI 30-50 | Sell rallies to EMA; profit target -3 ATR |
| **Range-Bound** | Price oscillating between support/resistance | Buy support; sell resistance; tight stops |
| **High Volatility** | ATR > 20-day avg; VIX > 25 | Reduce position size 40%; tighter stops |
| **Low Volatility** | ATR < 20-day avg; VIX < 15 | Increase position size 20%; wider stops |

**Detection Code:**
```python
def detect_market_regime(close, atr_period=14, vix=None):
    """
    Returns regime: 'strong_uptrend', 'strong_downtrend', 'range', etc.
    """

    ema_9 = calculate_ema(close, 9)
    ema_20 = calculate_ema(close, 20)
    ema_50 = calculate_ema(close, 50)
    rsi = calculate_rsi(close, 14)
    atr = calculate_atr(high, low, close, atr_period)
    atr_ma = np.mean(atr[-20:])

    # Trend analysis
    if close[-1] > ema_9[-1] > ema_20[-1] > ema_50[-1]:
        trend = 'strong_uptrend'
    elif close[-1] < ema_9[-1] < ema_20[-1] < ema_50[-1]:
        trend = 'strong_downtrend'
    else:
        trend = 'range_bound'

    # Volatility analysis
    if atr[-1] > atr_ma * 1.5 or (vix and vix[-1] > 25):
        volatility = 'high'
    elif atr[-1] < atr_ma * 0.7:
        volatility = 'low'
    else:
        volatility = 'normal'

    return {
        'trend': trend,
        'volatility': volatility,
        'position_size_multiplier': (
            1.0 if volatility == 'normal'
            else 0.6 if volatility == 'high'
            else 1.2
        ),
        'stop_loss_multiplier': (
            1.0 if volatility == 'normal'
            else 1.5 if volatility == 'high'
            else 0.7
        ),
    }
```

### B5: Technical Signal Score (Normalized)

After calculating all components, normalize to [-1.0, +1.0]:

```python
def normalize_technical_score(raw_score):
    """
    raw_score ∈ [-2.5, +2.5]
    Returns normalized_score ∈ [-1.0, +1.0]
    """
    normalized = np.tanh(raw_score / 2.5)  # Sigmoid-like scaling
    return normalized
```

### B6: Avoiding False Signals / Whipsaws

**Whipsaw Reduction Strategies:**

1. **Multi-Timeframe Confirmation:** Require same signal on 1h AND 4h charts (80% fewer false signals)
2. **Counter-Trend Filter:** If price moved >3% in last hour, ignore contrary signals
3. **Volume Gate:** Only trade breakouts with vol > 100% of average
4. **Indicator Divergence:** Wait for RSI/price divergence before entry
5. **Consolidation Filter:** If range(close[-20:]) < 1% of price, skip trades (consolidation phase)

**Example Pseudocode:**
```python
def should_trade_signal(signal, timeframe_1h, timeframe_4h, recent_move, volatility):
    """
    Returns True only if signal is high-conviction
    """

    # Rule 1: Multi-timeframe agreement
    if timeframe_1h != timeframe_4h:
        return False  # Disagree; skip

    # Rule 2: Counter-trend filter
    if recent_move > 3.0:  # 3% move in 1h
        return False  # Too much momentum already

    # Rule 3: Volatility gate
    if volatility == 'low':
        return False  # Boring market; skip

    # Rule 4: Indicator divergence
    if rsi_divergence and signal > 0.5:
        return True  # Strong signal + divergence

    # Rule 5: Consolidation filter
    if consolidation_phase:
        return False  # Narrow range; skip

    return signal > 0.65  # High conviction threshold
```

---

## C. FUNDAMENTAL ANALYSIS INTEGRATION

### C1: Earnings Surprise Translation to Signals

**Standardized Unexpected Earnings (SUE):**

```
SUE = (Actual EPS - Consensus EPS) / Std_Dev(Estimate_Errors)

SUE Interpretation:
  SUE > 2.0 → Strong beat (0.5 to 1.0 signal)
  SUE ∈ [0.5, 2.0] → Mild beat (0.2 to 0.5 signal)
  SUE ∈ [-0.5, 0.5] → In line / slight miss
  SUE ∈ [-2.0, -0.5] → Mild miss (-0.2 to -0.5 signal)
  SUE < -2.0 → Major miss (-0.5 to -1.0 signal)
```

**Post-Earnings Announcement Drift (PEAD):**
- Stocks that beat often continue rising for 3-10 trading days
- Stocks that miss often continue falling for 3-10 trading days
- **Signal Decay:** Drift effect weakens after day 3; nearly gone by day 10

**Implementation:**
```python
def earnings_surprise_signal(actual_eps, consensus_eps, std_dev_estimates):
    """
    Returns earnings_signal ∈ [-1.0, +1.0]
    """

    sue = (actual_eps - consensus_eps) / (std_dev_estimates + 0.01)

    if sue > 2.0:
        signal = 0.8  # Strong beat
    elif sue > 0.5:
        signal = 0.4  # Mild beat
    elif sue > -0.5:
        signal = 0.0  # In line
    elif sue > -2.0:
        signal = -0.4  # Mild miss
    else:
        signal = -0.8  # Major miss

    return signal
```

### C2: Fundamental Score (P/E, Revenue Growth, Debt)

**Composite Fundamental Score:**

```python
def fundamental_score(pe_ratio, sector_pe, revenue_growth, debt_to_equity,
                      dividend_yield=0.0):
    """
    Returns fundamental_score ∈ [-1.0, +1.0]
    """

    # Component 1: Valuation (P/E vs Sector)
    pe_percentile = percentile(pe_ratio, sector_pe)  # ∈ [0, 1]

    if pe_percentile < 0.3:
        valuation_signal = +0.4  # Cheap
    elif pe_percentile > 0.7:
        valuation_signal = -0.4  # Expensive
    else:
        valuation_signal = 0.0

    # Component 2: Growth (Revenue YoY)
    if revenue_growth > 0.15:  # >15% growth
        growth_signal = +0.4
    elif revenue_growth > 0.05:  # 5-15% growth
        growth_signal = +0.2
    elif revenue_growth > 0.0:  # 0-5% growth
        growth_signal = 0.1
    else:
        growth_signal = -0.4  # Declining revenue

    # Component 3: Financial Health (Debt/Equity)
    if debt_to_equity < 0.5:
        health_signal = +0.2  # Strong balance sheet
    elif debt_to_equity < 1.5:
        health_signal = 0.0  # Normal
    else:
        health_signal = -0.3  # Leveraged

    # Component 4: Dividend Yield (bonus)
    if dividend_yield > 0.03:  # >3% yield
        dividend_signal = +0.1
    else:
        dividend_signal = 0.0

    # Aggregate
    fundamental = (
        0.4 * valuation_signal +
        0.4 * growth_signal +
        0.15 * health_signal +
        0.05 * dividend_signal
    )

    return np.clip(fundamental, -1.0, +1.0)
```

**Scoring Example:**
```
Company: Apple
  P/E = 30 (vs sector avg 28) → percentile 60% → valuation = -0.2
  Revenue growth = 8% → growth_signal = +0.2
  Debt/Equity = 1.2 → health_signal = 0.0
  Dividend yield = 0.5% → dividend_signal = 0.0

  Fundamental Score = 0.4×(-0.2) + 0.4×0.2 + 0.15×0.0 + 0.05×0.0 = +0.04
  Interpretation: NEUTRAL (fundamental neither supports nor opposes trade)
```

### C3: When Fundamentals Override Technical Signals

**Override Rules:**

1. **Dividend Cut Announced**
   - Tech says BUY; Fundamental says SELL
   - Action: Reduce position size 50%; require tech score > 0.80 to trade

2. **Major Earnings Miss**
   - Tech says trending up; earnings miss major
   - Action: STOP; close position at market (don't wait for limit fill)

3. **Debt Crisis / Credit Downgrade**
   - Tech says breakout; fundamental deteriorates rapidly
   - Action: Alert operator; cap position size at 1% of portfolio

4. **Acquisition Announced (Hostile)**
   - Tech says normal; deal news bullish for some, bearish for others
   - Action: Flag trade; wait for deal clarity (typical 2-4 week uncertainty)

---

## D. SIGNAL AGGREGATION & DECISION ENGINE

### D1: Combining Scores into One Final Decision

**Weighted Signal Aggregation:**

```python
def aggregate_signals(sentiment_score, technical_score, fundamental_score,
                      sentiment_weight=0.30,
                      technical_weight=0.50,
                      fundamental_weight=0.20):
    """
    Combines three pillars into one decision.

    Returns:
      final_signal ∈ [-1.0, +1.0]
      decision ∈ {'BUY', 'ACCUMULATE', 'HOLD', 'REDUCE', 'SELL'}
    """

    # Normalize all inputs to [-1.0, +1.0]
    sentiment_norm = np.clip(sentiment_score, -1.0, +1.0)
    technical_norm = np.clip(technical_score, -1.0, +1.0)
    fundamental_norm = np.clip(fundamental_score, -1.0, +1.0)

    # Weighted average
    final_signal = (
        sentiment_weight * sentiment_norm +
        technical_weight * technical_norm +
        fundamental_weight * fundamental_norm
    )

    # Decision logic
    if final_signal > 0.60:
        decision = 'BUY'
        confidence = 'HIGH'
    elif final_signal > 0.30:
        decision = 'ACCUMULATE'
        confidence = 'MEDIUM'
    elif final_signal > -0.30:
        decision = 'HOLD'
        confidence = 'LOW'
    elif final_signal > -0.60:
        decision = 'REDUCE'
        confidence = 'MEDIUM'
    else:
        decision = 'SELL'
        confidence = 'HIGH'

    return {
        'final_signal': final_signal,
        'decision': decision,
        'confidence': confidence,
        'components': {
            'sentiment': sentiment_norm,
            'technical': technical_norm,
            'fundamental': fundamental_norm,
        }
    }
```

### D2: Scoring Matrix with Weights

| Component | Weight | Normalized Range | Examples | Interpretation |
|-----------|--------|------------------|----------|-----------------|
| **Sentiment (News)** | 30% | [-1.0, +1.0] | Fed dovish +0.7; tariff -0.6 | Market catalysts, narrative |
| **Technical (Indicators)** | 50% | [-1.0, +1.0] | EMA bullish +0.8; RSI bearish -0.5 | Price action, momentum, trend |
| **Fundamental (Financials)** | 20% | [-1.0, +1.0] | Growth +0.4; valuation -0.2 | Long-term company health |

**Why These Weights?**
- **Technical = 50%:** Price action is primary (most reactive to real trades)
- **Sentiment = 30%:** News provides catalyst, but noise risk (many false starts)
- **Fundamental = 20%:** Long-term signal, changes slowly (confirmation role)

**Alternative Weighting Schemes:**

| Trading Style | Sentiment | Technical | Fundamental |
|---------------|-----------|-----------|-------------|
| **Day Trader** | 10% | 85% | 5% |
| **Swing Trader** | 25% | 50% | 25% |
| **Position Trader** | 20% | 40% | 40% |
| **Value Investor** | 15% | 25% | 60% |
| **Your System (Balanced)** | **30%** | **50%** | **20%** |

### D3: Decision Thresholds

| Final Signal | Decision | Trade? | Notes |
|--------------|----------|--------|-------|
| **≥ +0.70** | BUY | YES | Very high conviction; full size |
| **[+0.60, +0.70)** | BUY | YES | High conviction; full size |
| **[+0.50, +0.60)** | BUY | YES | Medium-high conviction; 75% size |
| **[+0.40, +0.50)** | ACCUMULATE | YES | Medium conviction; 50% size |
| **[+0.30, +0.40)** | ACCUMULATE | MAYBE | Low-medium conviction; skip if portfolio heat high |
| **[-0.30, +0.30]** | HOLD | NO | Neutral; wait for clarity |
| **(-0.40, -0.30]** | REDUCE | MAYBE | Mild bearish; consider closing longs |
| **(-0.50, -0.40)** | REDUCE | YES | Medium bearish; 50% reduction |
| **(-0.60, -0.50]** | SELL | YES | High bearish; close longs, consider short |
| **≤ -0.70** | SELL | YES | Very high conviction bearish; full exit |

### D4: Decision Engine Pseudocode

```python
def decision_engine(sentiment, technical, fundamental,
                    portfolio_state, market_conditions):
    """
    Complete decision logic from signals to trade decision.
    """

    # Step 1: Aggregate signals
    agg = aggregate_signals(sentiment, technical, fundamental)
    final_signal = agg['final_signal']

    # Step 2: Conflict detection
    if (abs(sentiment - technical) > 0.5):
        # Sentiment and technical disagree strongly
        agg['conflict'] = True
        agg['confidence'] *= 0.8  # Reduce conviction
        final_signal *= 0.9  # Dampen signal

    # Step 3: Volatility adjustment
    if market_conditions['vix'] > 30:  # High volatility
        agg['volatility_regime'] = 'high'
        final_signal *= 0.7  # More conservative

    # Step 4: Market regime filter
    regime = detect_market_regime()

    if regime['trend'] == 'strong_downtrend' and final_signal > 0:
        # Trying to buy in strong downtrend
        final_signal *= 0.6  # Less aggressive
        agg['warning'] = 'Buying in downtrend; risky'

    # Step 5: Portfolio constraints
    if portfolio_state['heat'] > 10:
        # Portfolio already has high risk
        if abs(final_signal) < 0.70:
            final_signal = 0.0  # Skip marginal signals
            agg['reason'] = 'Portfolio heat too high'

    # Step 6: Time decay
    # If last similar trade was <2 days ago, reduce conviction
    if (time_since_last_signal() < timedelta(days=2) and
        similar_signal_direction()):
        final_signal *= 0.8  # Overtrading filter

    # Step 7: Final decision
    decision = determine_decision(final_signal)

    return {
        'signal': final_signal,
        'decision': decision,
        'confidence': agg['confidence'],
        'position_size_fraction': calculate_position_size(final_signal,
                                                          market_conditions),
        'warnings': agg.get('warning', []),
    }
```

---

## E. ORDER EXECUTION WORKFLOW

### E1: Market Order vs Limit Order Decision

| Situation | Order Type | Rationale |
|-----------|-----------|-----------|
| **News-driven signal (high urgency)** | MARKET | Price moving fast; entry timing critical |
| **Technical breakdown signal (stop loss)** | MARKET | Must exit; slippage acceptable vs loss |
| **EMA crossover (normal entry)** | LIMIT | Time to be patient; set limit 0.3% below ask |
| **Earnings surprise (gap up)** | MARKET | Already gapped; limit likely won't fill |
| **Fed announcement aftermath** | LIMIT | Extreme volatility; use limit to cap slippage |
| **End of day scalp** | LIMIT | Last 5 min of market; limit preferred |
| **Post-market news** | Market at open | Use market order to fill at open |

**Strategy: Hybrid Order Logic**

```python
def choose_order_type(signal_type, market_conditions):
    """
    Returns ('market', params) or ('limit', params)
    """

    if signal_type in ['news_fed', 'earnings_major', 'gap_event']:
        # Time-critical signals
        return ('market', {})

    elif signal_type == 'technical_breakdown':
        # Must exit
        return ('market', {})

    else:  # Normal entries (EMA, MACD, etc.)
        # Can afford to wait
        if market_conditions['volatility'] == 'high':
            # Use limit; high slippage risk
            return ('limit', {
                'price': current_price - 0.003 * current_price,  # 0.3% below
                'time_in_force': 'day',
                'cancel_after_seconds': 300,  # 5 min cancel
            })
        else:
            # Normal volatility; limit at fair price
            return ('limit', {
                'price': current_price - 0.001 * current_price,  # 0.1% below
                'time_in_force': 'day',
                'cancel_after_seconds': 600,  # 10 min cancel
            })
```

### E2: Entry/Exit Calculation (ATR-based)

```python
def calculate_entry_exit(current_price, atr, signal_strength):
    """
    Calculates entry price, stop loss, take profit.
    """

    # Entry: for limit orders, scale with signal strength
    if signal_strength > 0.70:
        entry_price = current_price  # Market order or aggressive limit
        offset = 0.000
    else:
        entry_price = current_price - (0.01 * signal_strength * atr)
        offset = entry_price - current_price

    # Stop Loss (2× ATR below entry)
    stop_loss = entry_price - (2.0 * atr)

    # Take Profit (3× ATR above entry)
    take_profit = entry_price + (3.0 * atr)

    # Risk/Reward Ratio
    risk = entry_price - stop_loss
    reward = take_profit - entry_price
    risk_reward_ratio = reward / risk  # Typically 1.5:1 or better

    return {
        'entry_price': entry_price,
        'stop_loss': stop_loss,
        'take_profit': take_profit,
        'risk': risk,
        'reward': reward,
        'risk_reward_ratio': risk_reward_ratio,
    }
```

### E3: Position Size Calculation

```python
def calculate_position_size(signal_strength, account_size, atr, entry_price,
                           stop_loss, max_risk_per_trade=0.02):
    """
    Uses Kelly Criterion (1/4 Kelly for safety)

    Returns: number_of_shares to buy
    """

    # Risk per trade (% of account)
    risk_amount = account_size * max_risk_per_trade

    # Risk per share
    risk_per_share = entry_price - stop_loss

    # Position size (shares)
    position_size_base = risk_amount / (risk_per_share + 0.0001)

    # Kelly adjustment: scale by signal strength
    # Strong signal (>0.70) → full Kelly; weak signal → reduced
    kelly_fraction = min(0.25, signal_strength / 4.0)  # 1/4 Kelly max

    position_size = position_size_base * kelly_fraction

    # Round down to whole shares
    position_size = int(position_size)

    # Sanity checks
    if position_size > account_size / 10:
        # Don't risk >10% per trade
        position_size = int(account_size / (10 * risk_per_share))

    return position_size
```

**Example:**
```
Account: $10,000
Signal strength: 0.72 (strong)
Entry price: $150
Stop loss: $145
ATR: $2.50

Risk per trade: $10,000 × 2% = $200
Risk per share: $150 - $145 = $5
Base position size: $200 / $5 = 40 shares

Kelly fraction: min(0.25, 0.72 / 4.0) = 0.18
Final position size: 40 × 0.18 = 7 shares

Position value: 7 × $150 = $1,050 (10.5% of account)
Max loss: 7 × $5 = $35 (0.35% of account)
→ Conservative, safe sizing
```

### E4: Order of Operations (Alpaca REST API)

```python
def place_trade(symbol, signal, market_conditions):
    """
    Complete order execution flow via Alpaca API.
    """

    # Step 1: Prepare order parameters
    current_price = get_current_price(symbol)
    atr = calculate_atr(symbol)

    entry_exit = calculate_entry_exit(current_price, atr, signal)
    position_size = calculate_position_size(signal, account_size, atr,
                                           entry_exit['entry_price'],
                                           entry_exit['stop_loss'])

    order_type, order_params = choose_order_type(signal, market_conditions)

    # Step 2: Create stop-loss and take-profit orders
    # (Alpaca supports attached orders via OTO - One-Triggers-Other)

    if order_type == 'market':
        main_order = {
            'symbol': symbol,
            'qty': position_size,
            'side': 'buy',  # or 'sell'
            'type': 'market',
            'time_in_force': 'opg',  # at open next day, or immediate
        }
    else:  # limit
        main_order = {
            'symbol': symbol,
            'qty': position_size,
            'side': 'buy',
            'type': 'limit',
            'limit_price': order_params['price'],
            'time_in_force': order_params['time_in_force'],
        }

    # Step 3: Submit main order
    try:
        response = alpaca_client.submit_order(**main_order)
        order_id = response['id']
        fill_price = None  # Not filled yet
    except Exception as e:
        logger.error(f"Order submission failed: {e}")
        return None

    # Step 4: Wait for fill (polling, max 30 sec for limit orders)
    start_time = time.time()
    filled = False

    while time.time() - start_time < 30:
        order_status = alpaca_client.get_order(order_id)

        if order_status['status'] == 'filled':
            fill_price = order_status['filled_avg_price']
            filled = True
            logger.info(f"Order {order_id} filled at ${fill_price}")
            break

        elif order_status['status'] == 'rejected':
            logger.error(f"Order rejected: {order_status['reason']}")
            return None

        time.sleep(1)  # Poll every 1 second

    if not filled and time.time() - start_time >= 30:
        # Cancel unfilled limit orders after timeout
        alpaca_client.cancel_order(order_id)
        logger.warning(f"Order {order_id} cancelled after timeout")
        return None

    # Step 5: Adjust stop/take-profit based on actual fill
    actual_risk = fill_price - entry_exit['stop_loss']

    if actual_risk > entry_exit['risk'] * 1.01:
        # Slippage occurred; adjust SL
        adjusted_stop = fill_price - (entry_exit['risk'] * 0.95)
        adjusted_target = fill_price + (entry_exit['reward'] * 0.95)
    else:
        adjusted_stop = entry_exit['stop_loss']
        adjusted_target = entry_exit['take_profit']

    # Step 6: Submit stop-loss order
    sl_order = alpaca_client.submit_order(
        symbol=symbol,
        qty=position_size,
        side='sell',
        type='stop',
        stop_price=adjusted_stop,
        time_in_force='gtc',  # Good-til-canceled
    )

    # Step 7: Submit take-profit order
    tp_order = alpaca_client.submit_order(
        symbol=symbol,
        qty=position_size,
        side='sell',
        type='limit',
        limit_price=adjusted_target,
        time_in_force='gtc',
    )

    # Step 8: Log trade
    trade_log = {
        'symbol': symbol,
        'side': 'buy',
        'quantity': position_size,
        'entry_price': fill_price,
        'entry_time': time.time(),
        'stop_loss': adjusted_stop,
        'take_profit': adjusted_target,
        'risk': fill_price - adjusted_stop,
        'reward': adjusted_target - fill_price,
        'signal_strength': signal,
        'order_id': order_id,
        'sl_order_id': sl_order['id'],
        'tp_order_id': tp_order['id'],
    }

    # Store in SQLite
    store_trade_log(trade_log)

    return trade_log
```

### E5: Handling Partial Fills, Rejections, Slippage

```python
def handle_order_outcome(order_response):
    """
    Processes various order outcomes.
    """

    if order_response['status'] == 'filled':
        # Success case
        fill_price = order_response['filled_avg_price']
        quantity = order_response['filled_qty']

        slippage = abs(fill_price - order_response['limit_price']) / order_response['limit_price']

        if slippage > 0.005:  # >0.5% slippage
            logger.warning(f"High slippage: {slippage*100:.2f}%")
            # Adjust SL/TP accordingly

        return {
            'status': 'success',
            'fill_price': fill_price,
            'quantity': quantity,
            'slippage': slippage,
        }

    elif order_response['status'] == 'partially_filled':
        # Partial fill case
        quantity = order_response['filled_qty']
        fill_price = order_response['filled_avg_price']
        outstanding_qty = order_response['qty'] - quantity

        logger.warning(f"Partial fill: {quantity} filled, {outstanding_qty} pending")

        # Re-submit for remaining qty
        retry_order = submit_order(symbol, outstanding_qty, ...)

        return {
            'status': 'partial',
            'filled_qty': quantity,
            'pending_qty': outstanding_qty,
            'fill_price': fill_price,
        }

    elif order_response['status'] == 'rejected':
        # Rejection cases
        reason = order_response.get('reason', 'unknown')

        if 'insufficient' in reason.lower():
            logger.error(f"Insufficient buying power: {reason}")
        elif 'halted' in reason.lower():
            logger.error(f"Stock halted: {reason}")
        elif 'liquidity' in reason.lower():
            logger.warning(f"Low liquidity: {reason}")

        return {
            'status': 'rejected',
            'reason': reason,
        }

    elif order_response['status'] == 'expired':
        # Order timed out
        logger.warning("Order expired; never filled")
        return {
            'status': 'expired',
        }
```

---

## F. RISK MANAGEMENT RULES (RUNTIME ENFORCEMENT)

### F1: Circuit Breaker (Daily Loss Limit)

```python
def check_circuit_breaker(portfolio_state, account_size):
    """
    Stops all trading if daily loss exceeds threshold.
    """

    daily_loss = portfolio_state['daily_pnl']
    daily_loss_pct = daily_loss / account_size

    DAILY_LOSS_THRESHOLD = -0.05  # 5% max daily loss

    if daily_loss_pct < DAILY_LOSS_THRESHOLD:
        logger.critical(f"CIRCUIT BREAKER TRIGGERED: {daily_loss_pct*100:.2f}% loss")

        # Immediate actions:
        # 1. Stop new trades
        trading_enabled = False

        # 2. Close all open positions at market (emergency exit)
        for position in get_open_positions():
            close_position_at_market(position)

        # 3. Alert operator
        send_alert(f"Daily loss limit exceeded: {daily_loss_pct*100:.2f}%")

        # 4. Log incident
        log_circuit_breaker_event({
            'timestamp': time.time(),
            'daily_loss_pct': daily_loss_pct,
            'account_size': account_size,
            'open_positions': len(get_open_positions()),
        })

        return True  # Circuit breaker active

    return False  # Normal trading continues
```

### F2: Portfolio Heat (Total Risk Exposure)

```python
def calculate_portfolio_heat(positions, account_size):
    """
    Calculates total % of account at risk across all positions.
    """

    total_risk = 0

    for position in positions:
        entry_price = position['entry_price']
        stop_loss = position['stop_loss']
        quantity = position['qty']

        risk_per_share = entry_price - stop_loss
        position_risk = quantity * risk_per_share
        position_risk_pct = position_risk / account_size

        # Correlation check: reduce heat for correlated positions
        if position['correlation_to_portfolio'] > 0.7:
            # This stock moves with portfolio; treat as part of same trade
            position_risk_pct *= 1.2  # Weight up

        total_risk += position_risk_pct

    return total_risk

def enforce_portfolio_heat_limit(position_info, account_size, max_heat=0.10):
    """
    Rejects trade if adding it would exceed max portfolio heat.
    """

    current_heat = calculate_portfolio_heat(get_open_positions(), account_size)
    new_position_risk = position_info['risk'] / account_size
    projected_heat = current_heat + new_position_risk

    MAX_PORTFOLIO_HEAT = max_heat  # 10% of account

    if projected_heat > MAX_PORTFOLIO_HEAT:
        logger.warning(f"Portfolio heat {projected_heat*100:.1f}% exceeds max {MAX_PORTFOLIO_HEAT*100:.1f}%")
        logger.info(f"Trade rejected. Close existing position first.")
        return False  # Don't take trade

    return True  # Safe to trade
```

**Portfolio Heat Example:**
```
Account: $10,000
Position 1: 50 shares @ $100 entry, $95 stop = $250 risk = 2.5% heat
Position 2: 30 shares @ $150 entry, $140 stop = $300 risk = 3.0% heat
Position 3: 20 shares @ $200 entry, $190 stop = $200 risk = 2.0% heat

Total heat: 2.5% + 3.0% + 2.0% = 7.5% (safe)

New trade: 40 shares @ $75 entry, $70 stop = $200 risk = 2.0% heat
Projected heat: 7.5% + 2.0% = 9.5% (still < 10% limit → OK)
```

### F3: Correlation Check (New Trade vs Existing)

```python
def check_position_correlation(new_symbol, existing_positions, correlation_threshold=0.70):
    """
    Prevents over-concentration by checking if new trade correlates with existing ones.
    """

    for existing_position in existing_positions:
        # Calculate correlation matrix (price moves)
        correlation = calculate_price_correlation(
            new_symbol,
            existing_position['symbol'],
            lookback_days=30
        )

        if correlation > correlation_threshold:
            logger.warning(f"{new_symbol} corr={correlation:.2f} with {existing_position['symbol']}")

            # Options:
            # 1. Reject trade entirely
            return False, "Too correlated"

            # 2. Reduce position size
            # position_size *= 0.5
            # return True, "Reduced size due to correlation"

    return True, "OK"  # Not correlated; safe
```

### F4: Volatility Regime Adjustment

```python
def adjust_for_volatility(signal_strength, vix_level, atr_regime):
    """
    Scales position size and thresholds based on market volatility.
    """

    if vix_level > 30:  # High volatility (VIX > 30 = panic)
        position_size_multiplier = 0.4  # Take 60% smaller positions
        threshold_increase = 0.10  # Need 10% higher signal to trade
        stop_loss_multiplier = 1.5  # Wider stops (1.5× ATR instead of 2×)

    elif vix_level > 20:  # Moderate-high volatility
        position_size_multiplier = 0.7
        threshold_increase = 0.05
        stop_loss_multiplier = 1.2

    elif vix_level < 12:  # Low volatility (complacency)
        position_size_multiplier = 1.2  # Can take 20% larger
        threshold_increase = -0.05  # Lower threshold (easier to trade)
        stop_loss_multiplier = 0.8  # Tighter stops

    else:  # Normal volatility
        position_size_multiplier = 1.0
        threshold_increase = 0.0
        stop_loss_multiplier = 1.0

    adjusted_threshold = 0.60 + threshold_increase

    return {
        'position_size_multiplier': position_size_multiplier,
        'threshold': adjusted_threshold,
        'stop_loss_multiplier': stop_loss_multiplier,
        'regime': 'high' if vix_level > 30 else 'normal' if vix_level < 20 else 'elevated',
    }
```

---

## G. FEEDBACK LOOP / LEARNING

### G1: Logging Trade Decisions

**What to Log (Complete Trade Record):**

```python
def log_trade_decision(trade):
    """
    Stores complete decision rationale for post-mortem analysis.
    """

    trade_log = {
        # Execution details
        'timestamp': time.time(),
        'symbol': trade['symbol'],
        'side': 'buy' or 'sell',
        'quantity': trade['qty'],
        'entry_price': trade['entry_price'],
        'entry_time': trade['entry_time'],
        'exit_price': trade.get('exit_price'),
        'exit_time': trade.get('exit_time'),
        'duration_seconds': trade.get('exit_time') - trade['entry_time'],

        # P&L
        'gross_pnl': trade.get('exit_price', 0) * trade['qty'] -
                     trade['entry_price'] * trade['qty'],
        'net_pnl': trade.get('net_pnl'),  # After commissions
        'pnl_pct': (trade.get('exit_price', 0) - trade['entry_price']) / trade['entry_price'],

        # Signal components (decision rationale)
        'sentiment_score': trade['sentiment_score'],
        'technical_score': trade['technical_score'],
        'fundamental_score': trade['fundamental_score'],
        'final_signal': trade['final_signal'],
        'decision': trade['decision'],  # 'BUY', 'HOLD', 'SELL', etc.

        # Risk management
        'stop_loss': trade['stop_loss'],
        'take_profit': trade['take_profit'],
        'risk_reward_ratio': trade['risk_reward_ratio'],
        'portfolio_heat_at_entry': trade['portfolio_heat'],
        'max_drawdown_during_trade': trade.get('max_drawdown'),

        # Market conditions at entry
        'vix_at_entry': trade['vix'],
        'market_regime': trade['regime'],  # 'uptrend', 'downtrend', etc.
        'atr_at_entry': trade['atr'],

        # News/events
        'news_events': trade.get('news_events', []),  # Any news during holding
        'fed_event': trade.get('fed_event'),

        # Exit reason
        'exit_reason': trade.get('exit_reason'),  # 'SL', 'TP', 'override', etc.

        # Metadata
        'backtest_mode': False,  # Set to True if backtesting
        'strategy_version': '1.0',  # For tracking strategy changes
    }

    # Store in SQLite
    db.execute("""
        INSERT INTO trade_log
        (symbol, side, entry_price, exit_price, pnl, sentiment, technical,
         fundamental, final_signal, decision, duration, exit_reason)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        trade_log['symbol'],
        trade_log['side'],
        trade_log['entry_price'],
        trade_log.get('exit_price'),
        trade_log.get('net_pnl'),
        trade_log['sentiment_score'],
        trade_log['technical_score'],
        trade_log['fundamental_score'],
        trade_log['final_signal'],
        trade_log['decision'],
        trade_log.get('duration_seconds'),
        trade_log.get('exit_reason'),
    ))

    db.commit()

    logger.info(f"Trade logged: {trade_log['symbol']} {trade_log['decision']} "
                f"Entry=${trade_log['entry_price']:.2f} "
                f"PnL=${trade_log.get('net_pnl', 'pending'):.2f}")
```

### G2: Detecting Strategy Drift

```python
def detect_strategy_drift(lookback_days=30):
    """
    Compares recent performance against baseline.
    Flags if strategy is degrading.
    """

    # Load trade logs
    trades_30d = db.query("""
        SELECT * FROM trade_log
        WHERE timestamp > ? AND timestamp <= ?
    """, (time.time() - 30*86400, time.time()))

    trades_60d = db.query("""
        SELECT * FROM trade_log
        WHERE timestamp > ? AND timestamp <= ?
    """, (time.time() - 60*86400, time.time()))

    # Calculate metrics
    def calc_metrics(trades):
        win_count = len([t for t in trades if t['pnl'] > 0])
        loss_count = len([t for t in trades if t['pnl'] < 0])
        total_trades = len(trades)

        win_rate = win_count / total_trades if total_trades > 0 else 0
        avg_win = np.mean([t['pnl'] for t in trades if t['pnl'] > 0]) if win_count > 0 else 0
        avg_loss = np.mean([t['pnl'] for t in trades if t['pnl'] < 0]) if loss_count > 0 else 0
        profit_factor = sum([t['pnl'] for t in trades if t['pnl'] > 0]) / \
                       abs(sum([t['pnl'] for t in trades if t['pnl'] < 0])) if loss_count > 0 else 0

        return {
            'win_rate': win_rate,
            'profit_factor': profit_factor,
            'avg_win': avg_win,
            'avg_loss': avg_loss,
        }

    metrics_30d = calc_metrics(trades_30d)
    metrics_60d = calc_metrics(trades_60d)

    # Drift detection
    win_rate_drop = metrics_60d['win_rate'] - metrics_30d['win_rate']
    profit_factor_drop = metrics_60d['profit_factor'] - metrics_30d['profit_factor']

    if win_rate_drop > 0.15:  # Win rate dropped >15%
        logger.warning(f"DRIFT DETECTED: Win rate dropped from {metrics_60d['win_rate']:.2%} "
                      f"to {metrics_30d['win_rate']:.2%}")
        return True, 'win_rate'

    if profit_factor_drop > 0.5:  # Profit factor degraded
        logger.warning(f"DRIFT DETECTED: Profit factor dropped from {metrics_60d['profit_factor']:.2f} "
                      f"to {metrics_30d['profit_factor']:.2f}")
        return True, 'profit_factor'

    return False, None
```

### G3: Walk-Forward Optimization

**Process:**

```
Month 1: Optimize parameters on Jan data   →  Test on Feb data
Month 2: Optimize parameters on Jan+Feb    →  Test on Mar data
Month 3: Optimize parameters on Jan+Feb+Mar → Test on Apr data
...

Out-of-sample testing ensures strategy generalizes to unseen data.
```

**Implementation:**

```python
def walk_forward_optimization(lookback_months=3, test_months=1):
    """
    Performs walk-forward testing and re-optimization.
    """

    # Step 1: Define windows
    train_end_date = (today - timedelta(days=30*test_months))
    train_start_date = (train_end_date - timedelta(days=30*lookback_months))
    test_start_date = train_end_date
    test_end_date = today

    # Step 2: Get training data
    train_data = get_price_data(train_start_date, train_end_date)
    test_data = get_price_data(test_start_date, test_end_date)

    # Step 3: Optimize parameters on training data (VectorBT)
    bt_train = vbt.Portfolio.from_signals(
        train_data['close'],
        train_data['entries'],
        train_data['exits'],
        init_cash=10000,
    )

    optimal_params = {}
    best_sharpe = -np.inf

    for ema_short in [5, 9, 12]:
        for ema_long in [21, 26, 50]:
            # Generate signals with these params
            signals = generate_signals(train_data, ema_short, ema_long)

            # Backtest
            bt = vbt.Portfolio.from_signals(train_data['close'], signals['entries'], signals['exits'])
            sharpe = bt.stats()['Sharpe Ratio']

            if sharpe > best_sharpe:
                best_sharpe = sharpe
                optimal_params = {'ema_short': ema_short, 'ema_long': ema_long}

    # Step 4: Test on out-of-sample data
    signals_test = generate_signals(test_data, **optimal_params)
    bt_test = vbt.Portfolio.from_signals(test_data['close'], signals_test['entries'], signals_test['exits'])

    sharpe_train = bt_train.stats()['Sharpe Ratio']
    sharpe_test = bt_test.stats()['Sharpe Ratio']

    # Step 5: Compare in-sample vs out-of-sample
    degradation = (sharpe_train - sharpe_test) / sharpe_train

    if degradation > 0.30:  # >30% performance drop
        logger.warning(f"OVERFITTING DETECTED: Sharpe {sharpe_train:.2f} → {sharpe_test:.2f} "
                      f"({degradation*100:.1f}% drop)")
    else:
        logger.info(f"Walk-forward OK: Sharpe {sharpe_train:.2f} → {sharpe_test:.2f}")

    return {
        'optimal_params': optimal_params,
        'sharpe_train': sharpe_train,
        'sharpe_test': sharpe_test,
        'degradation': degradation,
    }
```

**Retraining Frequency:**
- **Daily:** Too much (noise); skip
- **Weekly:** Moderate; reoptimize if big market move
- **Monthly:** Recommended (balance adaptation vs overfitting)
- **When drift detected:** Immediate retraining

---

## PRACTICAL IMPLEMENTATION CHECKLIST

### Before Going Live

- [ ] Backtest strategy on 2+ years historical data
- [ ] Walk-forward validation shows <30% performance drop
- [ ] Paper trading for 1-2 weeks with real market data
- [ ] Risk management circuit breakers implemented
- [ ] All trades logged with complete decision rationale
- [ ] Portfolio heat system enforced (max 10% per trade)
- [ ] News/sentiment pipeline tested (no crashes on high volume)
- [ ] Order execution tested (market + limit orders working)
- [ ] Slippage models validated against real fills

### Live Trading Rules

1. **Start Small:** Trade 1-2% of account per position initially
2. **Monitor Daily:** Check P&L, drift metrics, circuit breaker status
3. **Weekly Review:** Win rate, Sharpe ratio, correlation changes
4. **Monthly Reoptimization:** Run walk-forward; adjust parameters if needed
5. **Stop Loss Discipline:** Never remove a stop loss; always exit on signal
6. **Correlation Awareness:** Max 0.70 correlation between open positions
7. **News Events:** Manual override capability for unexpected black swans
8. **Drawdown Limit:** If daily loss > 5%, stop all trading; review

---

## COMMUNITY THRESHOLDS & BEST PRACTICES

**From r/algotrading & QuantStart Community:**

| Metric | Conservative | Moderate | Aggressive |
|--------|-------------|----------|-----------|
| **Win Rate (Min)** | 55% | 50% | 45% |
| **Profit Factor** | >2.0 | >1.5 | >1.2 |
| **Sharpe Ratio** | >1.5 | >1.0 | >0.5 |
| **Max Drawdown** | <10% | <15% | <20% |
| **Risk per Trade** | 1% | 2% | 3% |
| **Portfolio Heat (Max)** | 5% | 10% | 15% |
| **Sentiment Signal Threshold** | >0.70 | >0.60 | >0.50 |

---

## SUMMARY: FULL DATA FLOW

```
Real-time Data Feed (Polygon.io, Alpha Vantage, SEC EDGAR)
    ↓
[News & Sentiment] → Score [-1, +1]
[Technical Indicators] → Score [-1, +1]
[Fundamental Analysis] → Score [-1, +1]
    ↓
[Signal Aggregation] → Weighted average
    ↓
[Conflict Detection] → Resolve disagreements
    ↓
[Risk Checks] → Circuit breaker, portfolio heat, correlation
    ↓
[Position Sizing] → Kelly Criterion (1/4 Kelly)
    ↓
[Order Submission] → Market or limit order
    ↓
[Trade Monitoring] → Real-time P&L, SL/TP management
    ↓
[Trade Logging] → Complete decision rationale
    ↓
[Weekly Analysis] → Win rate, Sharpe, drift detection
    ↓
[Monthly Reoptimization] → Walk-forward, parameter adjustment
```

---

**End of Detailed Workflow Document**
