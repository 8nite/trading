# Algorithmic Trading: Code Implementation Examples (2026)

Practical, working code snippets for each component of the end-to-end trading workflow.

---

## 1. NEWS & SENTIMENT PIPELINE

### 1.1 Fetch News from Alpha Vantage

```python
import requests
from datetime import datetime, timedelta
import json

def fetch_news_alpha_vantage(symbols, api_key, sort='LATEST'):
    """
    Fetches news for a list of symbols using Alpha Vantage News API.

    Params:
        symbols: list of tickers ['AAPL', 'MSFT', ...]
        api_key: Alpha Vantage API key
        sort: 'LATEST', 'EARLIEST', 'RELEVANCE'

    Returns:
        List of articles with sentiment scores
    """
    base_url = "https://www.alphavantage.co/query"

    all_articles = []

    for symbol in symbols:
        params = {
            'function': 'NEWS_SENTIMENT',
            'tickers': symbol,
            'sort': sort,
            'limit': 50,  # Max per request
            'apikey': api_key,
        }

        try:
            response = requests.get(base_url, params=params)
            data = response.json()

            if 'feed' in data:
                for article in data['feed']:
                    articles_dict = {
                        'symbol': symbol,
                        'headline': article['title'],
                        'summary': article['summary'],
                        'source': article['source'],
                        'url': article['url'],
                        'timestamp': article['time_published'],
                        'sentiment': article['overall_sentiment_label'],
                        'sentiment_score': float(article['overall_sentiment_score']),
                        'tickers_mentioned': [t['ticker'] for t in article.get('ticker_sentiment', [])],
                    }
                    all_articles.append(articles_dict)

            print(f"✓ Fetched {len(data.get('feed', []))} articles for {symbol}")

        except Exception as e:
            print(f"✗ Error fetching {symbol}: {e}")

    return all_articles


# Example usage:
# news = fetch_news_alpha_vantage(['AAPL', 'MSFT', 'TSLA'], api_key='YOUR_KEY')
```

### 1.2 FinBERT Sentiment Scoring (Local)

```python
from transformers import AutoTokenizer, AutoModelForSequenceClassification
import torch
import numpy as np

class FinBERTSentimentAnalyzer:
    def __init__(self):
        """
        Initialize FinBERT model from Hugging Face.
        Download once; reuse in memory.
        """
        model_name = "ProsusAI/finbert"
        self.tokenizer = AutoTokenizer.from_pretrained(model_name)
        self.model = AutoModelForSequenceClassification.from_pretrained(model_name)
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self.model.to(self.device)
        self.model.eval()

        # Label mapping
        self.labels = ['negative', 'neutral', 'positive']

    def score_text(self, text, max_length=512):
        """
        Scores a financial text (headline or body).

        Returns:
            sentiment_score: float ∈ [-1.0, +1.0]
            confidence: float ∈ [0, 1]
            label: 'positive', 'neutral', 'negative'
        """
        # Tokenize
        inputs = self.tokenizer(
            text[:max_length],
            return_tensors='pt',
            truncation=True,
            max_length=max_length,
            padding=True,
        ).to(self.device)

        # Inference
        with torch.no_grad():
            outputs = self.model(**inputs)
            logits = outputs.logits
            probs = torch.softmax(logits, dim=-1)[0].cpu().numpy()

        # Map probabilities to sentiment
        neg_prob, neu_prob, pos_prob = probs

        # Sentiment score: prob(positive) - prob(negative)
        sentiment_score = float(pos_prob - neg_prob)

        # Confidence: max probability
        confidence = float(np.max(probs))

        # Label
        label = self.labels[np.argmax(probs)]

        return {
            'sentiment_score': sentiment_score,  # ∈ [-1.0, +1.0]
            'confidence': confidence,
            'label': label,
            'probabilities': {
                'negative': float(neg_prob),
                'neutral': float(neu_prob),
                'positive': float(pos_prob),
            }
        }


# Example usage:
# analyzer = FinBERTSentimentAnalyzer()
# result = analyzer.score_text("Federal Reserve signals potential rate cuts")
# print(f"Sentiment: {result['sentiment_score']:.3f} ({result['label']})")
```

### 1.3 Fed Signal Detection

```python
import re

class FedSignalDetector:
    def __init__(self):
        self.dovish_keywords = {
            'cuts': 5, 'accommodative': 4, 'pause': 3, 'patient': 3,
            'softening': 3, 'slack': 2, 'lower for longer': 5, 'gradual': 2,
            'measured': 2, 'flexible': 2, 'vigilant but patient': 4,
        }

        self.hawkish_keywords = {
            'hikes': 5, 'tighten': 4, 'restrictive': 4, 'persistent': 3,
            'tight': 3, 'resilient inflation': 3, 'higher for longer': 5,
            'vigilance': 2, 'data-dependent': 1,  # Neutral-hawkish
        }

    def detect_fed_tone(self, text):
        """
        Analyzes text for dovish/hawkish Fed language.

        Returns:
            fed_signal: float ∈ [-1.0, +1.0]
                Positive = dovish (bullish for stocks/bonds)
                Negative = hawkish (bearish for stocks/bonds)
        """
        text_lower = text.lower()

        dovish_score = sum(
            weight for keyword, weight in self.dovish_keywords.items()
            if keyword in text_lower
        )

        hawkish_score = sum(
            weight for keyword, weight in self.hawkish_keywords.items()
            if keyword in text_lower
        )

        total = dovish_score + hawkish_score

        if total == 0:
            return 0.0  # No Fed signal detected

        # Normalize to [-1, +1]
        fed_signal = (dovish_score - hawkish_score) / total

        return fed_signal


# Example:
# detector = FedSignalDetector()
# fed_tone = detector.detect_fed_tone("Chair Powell hints at dovish stance")
# print(f"Fed tone: {fed_tone:.2f} (positive=dovish, negative=hawkish)")
```

---

## 2. TECHNICAL INDICATORS

### 2.1 Core Indicators (EMA, RSI, MACD)

```python
import numpy as np
import pandas as pd

def calculate_ema(prices, period=12):
    """
    Exponential Moving Average
    """
    return pd.Series(prices).ewm(span=period, adjust=False).mean().values

def calculate_rsi(prices, period=14):
    """
    Relative Strength Index (0-100)
    """
    prices = pd.Series(prices)
    delta = prices.diff()

    gain = (delta.where(delta > 0, 0)).rolling(window=period).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=period).mean()

    rs = gain / (loss + 1e-10)
    rsi = 100 - (100 / (1 + rs))

    return rsi.values

def calculate_macd(prices, fast=12, slow=26, signal=9):
    """
    MACD (Moving Average Convergence Divergence)

    Returns:
        macd_line, signal_line, histogram
    """
    prices = pd.Series(prices)

    ema_fast = prices.ewm(span=fast, adjust=False).mean()
    ema_slow = prices.ewm(span=slow, adjust=False).mean()

    macd_line = ema_fast - ema_slow
    signal_line = macd_line.ewm(span=signal, adjust=False).mean()
    histogram = macd_line - signal_line

    return macd_line.values, signal_line.values, histogram.values

def calculate_atr(high, low, close, period=14):
    """
    Average True Range (volatility indicator)
    """
    high = np.array(high)
    low = np.array(low)
    close = np.array(close)

    tr1 = high - low
    tr2 = np.abs(high - np.roll(close, 1))
    tr3 = np.abs(low - np.roll(close, 1))

    tr = np.maximum(tr1, np.maximum(tr2, tr3))
    atr = pd.Series(tr).rolling(window=period).mean().values

    return atr


# Example usage:
# prices = [100, 101, 99, 102, 103, 101, 104, 105, 103, 106, 107, 108]
# ema_9 = calculate_ema(prices, 9)
# rsi = calculate_rsi(prices, 14)
# macd, signal, hist = calculate_macd(prices)
# print(f"EMA(9): {ema_9[-1]:.2f}, RSI: {rsi[-1]:.1f}, MACD: {macd[-1]:.4f}")
```

### 2.2 Technical Score Calculation

```python
def calculate_technical_score(high, low, close, volume):
    """
    Combines EMA, RSI, MACD, Volume into single technical score.

    Returns:
        tech_score: float ∈ [-1.0, +1.0]
    """

    # EMA crossover signal (EMA 9 vs EMA 21)
    ema_9 = calculate_ema(close, 9)
    ema_21 = calculate_ema(close, 21)

    if ema_9[-1] > ema_21[-1] and ema_9[-2] <= ema_21[-2]:
        ema_signal = +1.0
    elif ema_9[-1] < ema_21[-1] and ema_9[-2] >= ema_21[-2]:
        ema_signal = -1.0
    elif ema_9[-1] > ema_21[-1]:
        ema_signal = +0.5
    elif ema_9[-1] < ema_21[-1]:
        ema_signal = -0.5
    else:
        ema_signal = 0.0

    # RSI signal
    rsi = calculate_rsi(close, 14)
    if rsi[-1] > 70:
        rsi_signal = +0.5
    elif rsi[-1] > 60:
        rsi_signal = +0.3
    elif rsi[-1] > 50:
        rsi_signal = +0.1
    elif rsi[-1] > 40:
        rsi_signal = -0.1
    elif rsi[-1] < 30:
        rsi_signal = -0.5
    else:
        rsi_signal = 0.0

    # MACD signal
    macd_line, signal_line, histogram = calculate_macd(close)
    if macd_line[-1] > signal_line[-1] and macd_line[-2] <= signal_line[-2]:
        macd_signal = +1.0
    elif macd_line[-1] < signal_line[-1] and macd_line[-2] >= signal_line[-2]:
        macd_signal = -1.0
    elif macd_line[-1] > signal_line[-1]:
        macd_signal = +0.5
    else:
        macd_signal = -0.5

    # Volume confirmation
    vol_sma = pd.Series(volume).rolling(20).mean().values[-1]
    if volume[-1] > vol_sma * 1.2:
        volume_signal = +0.3
    elif volume[-1] < vol_sma * 0.8:
        volume_signal = -0.3
    else:
        volume_signal = 0.0

    # Aggregate with weights
    raw_tech_score = (
        1.0 * ema_signal +
        0.6 * rsi_signal +
        0.6 * macd_signal +
        0.3 * volume_signal
    )

    # Normalize to [-1.0, +1.0]
    tech_score = np.tanh(raw_tech_score / 2.5)

    return tech_score


# Example:
# tech_score = calculate_technical_score(highs, lows, closes, volumes)
# print(f"Technical score: {tech_score:.3f}")
```

---

## 3. SIGNAL AGGREGATION & DECISION ENGINE

### 3.1 Complete Signal Aggregation

```python
import sqlite3
from datetime import datetime

def aggregate_signals(symbol, sentiment_score, technical_score, fundamental_score,
                     sentiment_weight=0.30, technical_weight=0.50, fundamental_weight=0.20):
    """
    Combines all three signal pillars into one decision.
    """

    # Normalize inputs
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

    # Conflict detection
    if abs(sentiment_norm - technical_norm) > 0.5:
        conflict = True
        confidence = chr(ord(confidence[0].lower()) - 32)  # Downgrade confidence
        final_signal *= 0.9
    else:
        conflict = False

    return {
        'symbol': symbol,
        'final_signal': final_signal,
        'decision': decision,
        'confidence': confidence,
        'conflict': conflict,
        'timestamp': datetime.now().isoformat(),
        'components': {
            'sentiment': sentiment_norm,
            'technical': technical_norm,
            'fundamental': fundamental_norm,
        }
    }


# Example:
# decision = aggregate_signals(
#     'AAPL',
#     sentiment_score=0.45,
#     technical_score=0.72,
#     fundamental_score=0.10,
# )
# print(f"{decision['symbol']}: {decision['decision']} (signal={decision['final_signal']:.2f})")
```

---

## 4. ORDER EXECUTION (Alpaca)

### 4.1 Place Trade with Alpaca API

```python
import alpaca_trade_api as tradeapi
import time
from datetime import datetime

class AlpacaTrader:
    def __init__(self, api_key, api_secret, base_url='https://paper-api.alpaca.markets'):
        """
        Initialize Alpaca client. Use paper-api for testing.
        """
        self.api = tradeapi.REST(api_key, api_secret, base_url=base_url)

    def get_current_price(self, symbol):
        """Get current bid/ask for symbol"""
        barset = self.api.get_barset(symbol, 'minute', limit=1)
        latest_bar = barset[symbol][-1]
        return latest_bar.c  # close price

    def place_market_order(self, symbol, qty, side='buy'):
        """
        Place a market order.

        side: 'buy' or 'sell'
        """
        order = self.api.submit_order(
            symbol=symbol,
            qty=qty,
            side=side,
            type='market',
            time_in_force='opg',  # At open; use 'day' for immediate
        )
        return order

    def place_limit_order(self, symbol, qty, limit_price, side='buy',
                         time_in_force='day', cancel_after_seconds=300):
        """
        Place a limit order.
        """
        order = self.api.submit_order(
            symbol=symbol,
            qty=qty,
            side=side,
            type='limit',
            limit_price=limit_price,
            time_in_force=time_in_force,
        )
        return order

    def place_stop_order(self, symbol, qty, stop_price, side='sell'):
        """
        Place a stop-loss order.
        """
        order = self.api.submit_order(
            symbol=symbol,
            qty=qty,
            side=side,
            type='stop',
            stop_price=stop_price,
            time_in_force='gtc',  # Good-til-canceled
        )
        return order

    def get_order_status(self, order_id):
        """Check order fill status"""
        order = self.api.get_order(order_id)
        return {
            'id': order.id,
            'status': order.status,
            'filled_qty': order.filled_qty,
            'filled_avg_price': order.filled_avg_price,
        }

    def get_positions(self):
        """Get all open positions"""
        positions = self.api.get_positions()
        return [{
            'symbol': pos.symbol,
            'qty': pos.qty,
            'avg_fill_price': pos.avg_fill_price,
            'current_price': pos.current_price,
            'unrealized_pl': pos.unrealized_pl,
            'unrealized_plpc': pos.unrealized_plpc,
        } for pos in positions]

    def get_account(self):
        """Get account info"""
        account = self.api.get_account()
        return {
            'buying_power': float(account.buying_power),
            'cash': float(account.cash),
            'portfolio_value': float(account.portfolio_value),
            'unrealized_pl': float(account.unrealized_pl),
        }


# Example usage:
# trader = AlpacaTrader(api_key='YOUR_KEY', api_secret='YOUR_SECRET')
#
# # Place market order
# order = trader.place_market_order('AAPL', qty=10, side='buy')
# print(f"Order placed: {order.id}")
#
# # Place limit order
# limit_order = trader.place_limit_order('AAPL', qty=10, limit_price=150.50)
# print(f"Limit order placed: {limit_order.id}")
#
# # Place stop loss
# stop_order = trader.place_stop_order('AAPL', qty=10, stop_price=145.00)
# print(f"Stop order placed: {stop_order.id}")
```

### 4.2 Complete Trade Execution Flow

```python
def execute_trade(trader, symbol, final_signal, market_conditions,
                 account_size, risk_per_trade=0.02):
    """
    Complete end-to-end trade execution.
    """

    # Step 1: Get market data
    current_price = trader.get_current_price(symbol)
    atr = calculate_atr(...)  # From your data

    # Step 2: Calculate position size
    risk_amount = account_size * risk_per_trade
    risk_per_share = 2.0 * atr  # 2× ATR stop loss
    position_size = int(risk_amount / risk_per_share)

    # Step 3: Calculate entry/exit
    entry_price = current_price
    stop_loss = current_price - (2.0 * atr)
    take_profit = current_price + (3.0 * atr)

    print(f"\n{'='*60}")
    print(f"TRADE EXECUTION: {symbol}")
    print(f"{'='*60}")
    print(f"Signal strength: {final_signal:.2f}")
    print(f"Current price: ${current_price:.2f}")
    print(f"Position size: {position_size} shares")
    print(f"Entry: ${entry_price:.2f}")
    print(f"Stop loss: ${stop_loss:.2f}")
    print(f"Take profit: ${take_profit:.2f}")
    print(f"Risk/Reward: 1:{(take_profit - entry_price) / (entry_price - stop_loss):.2f}")

    # Step 4: Place main order
    if final_signal > 0.70:
        # Strong buy signal → market order
        main_order = trader.place_market_order(symbol, position_size, side='buy')
        print(f"\nMarket order placed: {main_order.id}")
    else:
        # Weaker signal → limit order
        limit_price = current_price - (0.005 * current_price)  # 0.5% below
        main_order = trader.place_limit_order(symbol, position_size, limit_price)
        print(f"\nLimit order placed: {main_order.id} @ ${limit_price:.2f}")

    # Step 5: Wait for fill (max 30 sec)
    filled = False
    start_time = time.time()

    while time.time() - start_time < 30:
        status = trader.get_order_status(main_order.id)

        if status['status'] == 'filled':
            filled = True
            fill_price = float(status['filled_avg_price'])
            print(f"✓ Filled at ${fill_price:.2f}")
            break
        elif status['status'] == 'rejected':
            print(f"✗ Order rejected")
            return None

        time.sleep(1)

    if not filled:
        print(f"✗ Order not filled within 30s; canceling")
        return None

    # Step 6: Place stop-loss and take-profit orders
    sl_order = trader.place_stop_order(symbol, position_size, stop_loss, side='sell')
    tp_order = trader.place_limit_order(symbol, position_size, take_profit, side='sell')

    print(f"Stop loss order: {sl_order.id} @ ${stop_loss:.2f}")
    print(f"Take profit order: {tp_order.id} @ ${take_profit:.2f}")

    # Step 7: Return trade record
    trade = {
        'symbol': symbol,
        'entry_price': fill_price,
        'entry_time': datetime.now(),
        'stop_loss': stop_loss,
        'take_profit': take_profit,
        'qty': position_size,
        'risk': fill_price - stop_loss,
        'reward': take_profit - fill_price,
        'signal_strength': final_signal,
        'main_order_id': main_order.id,
        'sl_order_id': sl_order.id,
        'tp_order_id': tp_order.id,
    }

    return trade
```

---

## 5. RISK MANAGEMENT

### 5.1 Portfolio Heat Calculation

```python
def calculate_portfolio_heat(positions, account_size):
    """
    Calculates total % of account at risk.
    """
    total_risk = 0

    for pos in positions:
        entry_price = pos['entry_price']
        stop_loss = pos['stop_loss']
        qty = pos['qty']

        risk_per_share = entry_price - stop_loss
        position_risk_dollars = qty * risk_per_share
        position_risk_pct = position_risk_dollars / account_size

        # Correlation adjustment: if highly correlated, count as larger risk
        if pos.get('correlation', 0.3) > 0.7:
            position_risk_pct *= 1.2

        total_risk += position_risk_pct

        print(f"{pos['symbol']}: {position_risk_pct*100:.2f}% heat")

    print(f"\nTotal portfolio heat: {total_risk*100:.1f}%")

    if total_risk > 0.10:
        print(f"⚠️  HEAT EXCEEDS 10% LIMIT")
        return total_risk, False
    else:
        return total_risk, True


def enforce_portfolio_heat(position_size, entry_price, stop_loss,
                          account_size, max_heat=0.10):
    """
    Rejects a trade if it would exceed portfolio heat limit.
    """

    positions = get_open_positions()  # From broker
    current_heat = calculate_portfolio_heat(positions, account_size)[0]

    new_position_risk = (entry_price - stop_loss) * position_size / account_size
    projected_heat = current_heat + new_position_risk

    if projected_heat > max_heat:
        print(f"✗ Trade rejected: Would exceed heat limit")
        print(f"  Current: {current_heat*100:.1f}% → Projected: {projected_heat*100:.1f}%")
        return False
    else:
        print(f"✓ Trade OK: Heat {projected_heat*100:.1f}% < {max_heat*100:.1f}% limit")
        return True
```

### 5.2 Circuit Breaker

```python
def check_circuit_breaker(broker_client, account_size,
                         daily_loss_threshold=-0.05):
    """
    Stops all trading if daily loss exceeds threshold.
    """

    # Get account stats
    account = broker_client.get_account()
    daily_pnl = float(account.unrealized_pl)
    daily_pnl_pct = daily_pnl / (float(account.portfolio_value) - daily_pnl)

    print(f"Daily P&L: ${daily_pnl:.2f} ({daily_pnl_pct*100:.2f}%)")

    if daily_pnl_pct < daily_loss_threshold:
        print(f"\n🚨 CIRCUIT BREAKER TRIGGERED")
        print(f"Daily loss: {daily_pnl_pct*100:.2f}% (threshold: {daily_loss_threshold*100:.2f}%)")

        # Close all positions
        positions = broker_client.get_positions()
        for pos in positions:
            broker_client.close_position(pos.symbol)
            print(f"  Closed {pos.symbol} at market")

        return True  # Circuit breaker active

    return False
```

---

## 6. BACKTESTING WITH VECTORBT

```python
import vectorbt as vbt
import pandas as pd

def backtest_strategy(data, signals_df, initial_cash=10000):
    """
    Backtests a strategy using VectorBT.

    Args:
        data: DataFrame with OHLCV columns
        signals_df: DataFrame with 'entries' (bool) and 'exits' (bool) columns
    """

    # Create portfolio
    portfolio = vbt.Portfolio.from_signals(
        close=data['close'],
        entries=signals_df['entries'],
        exits=signals_df['exits'],
        init_cash=initial_cash,
        fees=0.001,  # 0.1% commission
        freq='D',  # Daily bars
    )

    # Get statistics
    stats = portfolio.stats()

    print("\n" + "="*60)
    print("BACKTEST RESULTS")
    print("="*60)
    print(f"Start value:        ${stats['Start Value']:.2f}")
    print(f"End value:          ${stats['End Value']:.2f}")
    print(f"Total return:       {stats['Total Return [%]']:.2f}%")
    print(f"Annual return:      {stats['Annual Return [%]']:.2f}%")
    print(f"Sharpe ratio:       {stats['Sharpe Ratio']:.2f}")
    print(f"Sortino ratio:      {stats['Sortino Ratio']:.2f}")
    print(f"Max drawdown:       {stats['Max Drawdown [%]']:.2f}%")
    print(f"Win rate:           {stats['Win Rate [%]']:.2f}%")
    print(f"Profit factor:      {stats['Profit Factor']:.2f}")
    print(f"Total trades:       {stats['Total Trades']}")
    print("="*60)

    return portfolio, stats


# Example usage:
# data = pd.read_csv('price_data.csv', index_col='Date')
# signals = pd.DataFrame({
#     'entries': [...],
#     'exits': [...]
# })
# portfolio, stats = backtest_strategy(data, signals)
```

---

## 7. WALK-FORWARD OPTIMIZATION

```python
import vectorbt as vbt

def walk_forward_optimization(data, lookback_months=3, test_months=1):
    """
    Walk-forward testing and optimization.
    """

    results = []

    # Calculate window dates
    test_window_days = 30 * test_months
    train_window_days = 30 * lookback_months

    total_days = len(data)

    # Walk through data
    for i in range(train_window_days, total_days, test_window_days):
        train_start = i - train_window_days
        train_end = i
        test_end = min(i + test_window_days, total_days)

        train_data = data.iloc[train_start:train_end]
        test_data = data.iloc[train_end:test_end]

        # Optimize on training data
        best_ema_short = 9
        best_sharpe = -np.inf

        for ema_short in [5, 9, 12, 15]:
            for ema_long in [20, 26, 50]:
                # Generate signals
                ema_s = vbt.MA.run(train_data['close'], ema_short)
                ema_l = vbt.MA.run(train_data['close'], ema_long)

                entries = ema_s.ma_crossed_above(ema_l)
                exits = ema_s.ma_crossed_below(ema_l)

                # Backtest
                portfolio = vbt.Portfolio.from_signals(
                    train_data['close'], entries, exits, init_cash=10000
                )

                sharpe = portfolio.stats()['Sharpe Ratio']

                if sharpe > best_sharpe:
                    best_sharpe = sharpe
                    best_ema_short = ema_short
                    best_ema_long = ema_long

        # Test on out-of-sample
        ema_s_test = vbt.MA.run(test_data['close'], best_ema_short)
        ema_l_test = vbt.MA.run(test_data['close'], best_ema_long)

        entries_test = ema_s_test.ma_crossed_above(ema_l_test)
        exits_test = ema_s_test.ma_crossed_below(ema_l_test)

        portfolio_test = vbt.Portfolio.from_signals(
            test_data['close'], entries_test, exits_test, init_cash=10000
        )

        test_sharpe = portfolio_test.stats()['Sharpe Ratio']

        results.append({
            'period': f"{i//30}",
            'best_params': f"EMA({best_ema_short}, {best_ema_long})",
            'train_sharpe': best_sharpe,
            'test_sharpe': test_sharpe,
            'degradation': (best_sharpe - test_sharpe) / best_sharpe if best_sharpe > 0 else 0,
        })

        print(f"Period {i//30}: Sharpe {best_sharpe:.2f} (train) → {test_sharpe:.2f} (test) "
              f"({results[-1]['degradation']*100:.1f}% drop)")

    return pd.DataFrame(results)
```

---

**End of Code Examples Document**
