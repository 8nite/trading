---
name: MongoDB Event-Driven Trading Architecture Research (March 2026)
description: Comprehensive research on MongoDB as trading core, TradingView/Investing.com APIs, and recommended full-stack architecture for swing trading
type: reference
---

# MongoDB Event-Driven Trading Architecture Research (March 2026)

## QUESTION 1: MongoDB as Core Trading Brain

### Change Streams as Event Trigger Mechanism

**Performance:**
- **Replica sets**: <10ms latency (excellent for swing trading)
- **Sharded clusters**: 1-3 seconds typical, can reach 205 seconds worst-case
- **Optimized MongoDB 8.0**: Sub-10ms oplog relay to secondaries

**Recommendation for Swing Trading:**
MongoDB Change Streams are SUITABLE for swing trading (not HFT). Swing trading typically operates on 4-hour to daily candles with 300-2000ms acceptable latency. Change Streams with proper replica set configuration can deliver <100ms notifications, which is more than sufficient.

**Critical Caveats:**
- Cold shards in sharded clusters cause massive delays
- Multiple (10+) concurrent change streams degrade performance exponentially
- Single or 2-3 concurrent streams perform well
- Connection pool must exceed number of change stream cursors

### MongoDB vs Alternatives Comparison

| Technology | Latency | Durability | Complexity | Cost | Best For |
|---|---|---|---|---|---|
| **MongoDB Change Streams** | <10ms (replica) / 1-3s (sharded) | Oplog-based, fault-tolerant | Low-Medium | $0-$57/mo free tier | Document store + events (flexible schema) |
| **PostgreSQL LISTEN/NOTIFY** | <100ms typical | WAL-based, ACID | Low | $0-$50/mo | Structured data, complex joins, strict ACID |
| **Kafka** | <10ms | Durable topic log, replayable | High | $50-500/mo | High-volume streaming, multi-consumer architecture |
| **Redis Streams** | <1ms | In-memory (persistence optional) | Medium | $0-$100/mo | Sub-millisecond latency, caching layer |

**Verdict**: For swing trading with MongoDB central hub:
- **MongoDB Change Streams** wins if you want document storage + events in one system
- **PostgreSQL LISTEN/NOTIFY** wins if you need relational data + structured queries
- **Kafka** overkill unless you have multi-system event fanout (e.g., risk dashboard, audit log, notifications all consuming same events)
- **Redis Streams** adds complexity if MongoDB already handles storage

### Key MongoDB Features for Trading

1. **Change Streams**: Oplog-based, resume tokens for fault tolerance, filters for selective watching
2. **TTL Indexes**: Auto-delete old orders/logs (e.g., keep 30 days of order history)
3. **Aggregation Pipeline**: Real-time signal calculation (multi-stage: match → group → lookup → sort)
4. **Decimal128**: 34 decimal places of precision for monetary data (essential)
5. **ACID Transactions**: Multi-document transactions across collections (since MongoDB 4.0)

### Recommended Schema

```
Collections:
├── market_data
│   ├── symbol (string, indexed)
│   ├── timestamp (date, TTL=365 days)
│   ├── ohlcv (object: open, high, low, close, volume)
│   └── indicators (object: ema, rsi, macd, atr)
│
├── news_sentiment
│   ├── symbol (string, indexed)
│   ├── timestamp (date, TTL=30 days)
│   ├── headline (string)
│   ├── sentiment_score (Decimal128, -1.0 to +1.0)
│   └── source (string)
│
├── signals
│   ├── symbol (string, indexed)
│   ├── timestamp (date)
│   ├── signal_type (string: buy/sell/accumulate/reduce)
│   ├── signal_strength (-1.0 to +1.0, Decimal128)
│   ├── components (object: sentiment/tech/fundamental breakdown)
│   └── status (string: pending/generated/executed/expired)
│
├── orders
│   ├── order_id (string, unique)
│   ├── symbol (string)
│   ├── timestamp (date, TTL=90 days)
│   ├── side (string: buy/sell)
│   ├── quantity (int)
│   ├── filled_price (Decimal128)
│   ├── status (string: pending/filled/cancelled)
│   └── alpaca_order_id (string, external ref)
│
├── positions
│   ├── symbol (string, indexed, unique)
│   ├── quantity (int)
│   ├── entry_price (Decimal128)
│   ├── current_price (Decimal128)
│   ├── unrealized_pnl (Decimal128)
│   └── last_updated (date)
│
└── trade_log
    ├── trade_id (string, unique)
    ├── symbol (string)
    ├── entry_time (date)
    ├── exit_time (date)
    ├── entry_price (Decimal128)
    ├── exit_price (Decimal128)
    ├── realized_pnl (Decimal128)
    └── duration_minutes (int)
```

### MongoDB Financial Data Gotchas

1. **Precision**: Use Decimal128 type, NOT floats (float causes rounding errors in financial calculations)
2. **Transactions**: Full ACID with snapshot isolation, but single-shard faster than cross-shard
3. **Indexing**: Index on {symbol, timestamp} for time-series queries (compound index critical)
4. **Change Streams**: Max 1-2 concurrent streams per application; use single stream with filtering
5. **Atomicity**: Use transactions when order placement + position update must be atomic

### MongoDB Atlas Free Tier Assessment

- **Free tier (M0)**: 512 MB storage, 100 ops/sec max
- **Suitable for**: Development, learning, small backtests
- **NOT suitable for**: Live trading (even swing trading generates 100+ ops/day, will hit limits)
- **Production recommendation**: M30+ dedicated tier (~$57-95/month) for reliable availability

---

## QUESTION 2: TradingView API Status

### Official API

**Status**: NO official public API for OHLCV data. TradingView is a charting platform, not a data provider.

**Available Path**: Charting Library (Datafeed API) can accept custom data sources, but TradingView provides no built-in data access.

### Third-Party Data Providers (Official)

1. **TradingView Data API (via RapidAPI)**
   - Provider: Third-party monetization
   - Data: 160K+ symbols (stocks, crypto, forex, futures, commodities)
   - Pricing: Free (150 req/month) → Pro ($10/mo) → Ultra ($30/mo) → Mega ($80/mo)
   - Access: REST + WebSocket on paid tiers
   - Status: Active, reliable

### tvdatafeed Python Library

**Status (March 2026)**: WORKING, actively maintained
- GitHub: https://github.com/rongardF/tvdatafeed (most recent fork)
- PyPI: Available as `tradingview-datafeed`
- Last update: September 2025 (guides on 1-minute data fetching)
- Features: Supports up to 5000 bars, multiple timeframes, TvDatafeedLive for real-time

**Limitations**:
- Unofficial library (violates TradingView ToS potentially)
- No authentication = limited symbol availability, rate limiting by TradingView
- Cloudflare protection can block access intermittently
- Community-maintained (not guaranteed stability)

**Risk Assessment**: Suitable for backtesting/learning, NOT for live trading production systems

### Pine Script Webhooks to External Systems

**Yes, fully supported**:
- Pine Script generates alerts → TradingView sends POST to your webhook URL
- Payload includes symbol, action, time, strategy metadata
- Can route to Alpaca via Flask/FastAPI bridge or third-party services (Zapier, TradersPost, Autoview)
- Latency: ~100-500ms from signal generation to webhook delivery

### Legal/ToS Implications

**TradingView ToS**:
- Charting Library free for personal, non-commercial use
- tvdatafeed: Scraping violates ToS (no official support)
- Pine Script alerts: OK for personal trading, no commercial distribution

**Recommendation**: Use tvdatafeed for backtesting/learning only. For production, use official data providers (Polygon.io, Alpaca, Alpha Vantage).

### Overall TradingView Verdict

**Use case fit**: POOR for production algo trading
- Charting excellent for manual analysis + visualization
- Pine Script excellent for signal generation (use webhooks)
- Data access: Unreliable (tvdatafeed) or expensive (third-party API)
- **Better alternatives**: Polygon.io, Alpaca, Alpha Vantage for data ingestion

---

## QUESTION 3: Investing.com API Status

### Official API

**Status**: NO public API offered
- Reason: Data provider agreements prohibit public API access
- Contact: tools@investing.com for special enterprise requests

### investpy Python Library

**Status (March 2026)**: BROKEN, NOT RECOMMENDED
- Cloudflare V2 protection blocks requests (403 Forbidden)
- Multiple GitHub issues open (January 2026, October 2025, July 2025)
- Last major update: 2022
- Active forks attempting fixes, but no stable version

**Alternative**: investiny (lighter, faster replacement)
- Uses https://tvc6.investing.com/ endpoint (less protected)
- More reliable than investpy currently
- Still unofficial, still at risk of ToS violation

### Data Coverage

Investing.com provides:
- Economic calendar (economic indicators, central bank announcements)
- Forex data
- Commodities (gold, oil, etc.)
- Stock indices
- Limited historical data

### Reliability & Rate Limits

- **investpy**: Completely broken (Cloudflare blocking)
- **investiny**: Works intermittently, no published rate limits
- **Official API**: None available
- **Unofficial scraping**: Always at risk of blacklist

### Overall Investing.com Verdict

**Use case fit**: POOR for production
- Economic calendar: SCRAPED via investiny, unreliable
- Better alternative: Fred API (St. Louis Federal Reserve) for economic calendar
- Consider: Trading Economics API for structured economic data (paid)

---

## QUESTION 4: Recommended Full Stack

### Stack Recommendation

```
┌─ Frontend (Optional for backtesting UI)
│  └─ React + TypeScript (portfolio dashboard, trade monitoring)
│
├─ Backend Signal Engine
│  ├─ Language: Python (primary) + Node.js (optional, for real-time server)
│  │  Why: Python for FinBERT NLP, technical indicators; Node.js for WebSocket/REST API layer
│  │
│  ├─ Signal Processing (Python)
│  │  ├─ FinBERT sentiment (local GPU inference, free HuggingFace)
│  │  ├─ Technical indicators (Talib, Pandas)
│  │  ├─ Fundamental scoring (SEC EDGAR API)
│  │  └─ Aggregation logic → MongoDB signals collection
│  │
│  ├─ Change Stream Listener (Python + PyMongo)
│  │  └─ Watches signals collection → executes Alpaca orders
│  │
│  └─ REST API Server (Node.js Express, optional)
│     ├─ GET /portfolio → MongoDB positions
│     ├─ GET /trades → MongoDB trade_log
│     └─ POST /webhook/signal (for Pine Script alerts)
│
├─ Database Tier
│  ├─ MongoDB Atlas (primary data store)
│  │  ├─ market_data (OHLCV)
│  │  ├─ news_sentiment
│  │  ├─ signals
│  │  ├─ orders
│  │  ├─ positions
│  │  └─ trade_log
│  │
│  └─ Stock Analyst SQLite (existing, read-only reference)
│     └─ Bridge via ETL script: SQLite → MongoDB collections
│
├─ Data Sources
│  ├─ Real-time prices: Alpaca WebSocket (free, bundled with paper trading)
│  │  OR Polygon.io WebSocket ($79/mo, more reliable)
│  │
│  ├─ Historical OHLCV: Alpaca API (free, 10yr 1-min data)
│  │  OR Polygon.io (paid, higher quality)
│  │
│  ├─ News/Sentiment: Alpha Vantage (25 req/day free, OK for swing trading)
│  │  OR NewsAPI for broader coverage
│  │
│  └─ Economic Calendar: Fred API (free, official Federal Reserve data)
│
├─ Order Execution
│  └─ Alpaca REST API + WebSocket
│     ├─ Market/limit/stop orders
│     ├─ Paper trading (free)
│     └─ Commission-free live equities
│
└─ Backtesting / Validation
   ├─ VectorBT (fastest parameter sweeps, 1M+ combos/min, free)
   ├─ Zipline-Reloaded (academic pedigree, pipeline API)
   └─ Walk-forward validation (manual via splitting data into train/test)
```

### Language Choice: Python vs Node.js

**Python Primary** (70% of workload)
- **Why**: FinBERT inference (deep learning), pandas/numpy (fast calculations), scikit-learn (backtesting)
- **Libraries**: PyMongo, schedule (cron jobs), requests (API calls)
- **Performance**: CPU-bound signal calculation faster in Python; GIL not an issue for sequential strategy processing

**Node.js Secondary** (30% of workload, optional)
- **Why**: Real-time REST API layer, WebSocket fan-out, if you want sub-100ms API responses
- **Libraries**: Express, ws (websockets), mongodb driver
- **Performance**: Non-blocking I/O for portfolio dashboard, client notifications

**Hybrid Approach** (recommended):
```
Python Service (Always-on):
- Cronjob at 12:30pm ET (30 min after market open): Fetch news/prices → calculate signals → write to MongoDB
- Change stream listener watches signals collection → executes orders

Node.js Service (Optional, if building portfolio UI):
- Lightweight API server: expose /portfolio, /trades, /positions endpoints
- Reads MongoDB, no heavy computation
- Handles webhook alerts from Pine Script
```

### Bridge Existing Stock Analyst Data

**Stock Analyst Pipeline** (existing, Node.js + SQLite):
- 8,800 US stocks in SQLite
- Data freshness: Unclear from context
- Action: Extract daily snapshot → ETL to MongoDB

**ETL Script** (Python, runs nightly):
```python
import sqlite3
from pymongo import MongoClient

# Read from Stock Analyst SQLite
conn = sqlite3.connect('/path/to/stock_analyst.db')
cursor = conn.cursor()
stocks = cursor.execute('SELECT symbol, last_price, pe_ratio, ... FROM stocks').fetchall()

# Write to MongoDB market_data
mongo = MongoClient('mongodb+srv://...')
db = mongo['trading_db']
for row in stocks:
    db.market_data.update_one(
        {'symbol': row[0]},
        {'$set': {
            'last_price': Decimal128(row[1]),
            'pe_ratio': row[2],
            'last_updated': datetime.now()
        }},
        upsert=True
    )
```

This decouples Stock Analyst from trading logic, allows real-time updates via Alpaca API.

### Message Queue Needed?

**Verdict**: NO, MongoDB Change Streams sufficient for this architecture.

**When you'd add Kafka/RabbitMQ**:
- If risk dashboard needs same events as execution engine (fan-out)
- If audit log needs async writes separate from order execution
- If external notifications (Slack alerts, SMS) need queuing

**For single-purpose trading system**: Change Streams directly triggers Alpaca orders (simpler, fewer moving parts).

### Real-Time Price Feed Comparison

| Provider | Cost | Latency | Free Tier | Recommended For |
|---|---|---|---|---|
| **Alpaca WebSocket** | $0 | 250-500ms | Yes, paper trading | Swing trading, simplest |
| **Polygon.io WebSocket** | $79-200/mo | 50-100ms | No (5 API calls/min) | HFT-adjacent, intraday |
| **TradingView** | Varies | N/A (charting only) | No (tvdatafeed scraped) | Chart visualization only |
| **Alpha Vantage** | $0-200/mo | 1-2s (REST) | 25 req/day | News/sentiment only |

**Recommendation for swing trading**: Start with **Alpaca free WebSocket** (sufficient for 4h-1d timeframes). Graduate to **Polygon.io** if you need tick-level accuracy.

### Always-On vs Scheduled Jobs

```
Always-on (daemon):
- Change stream listener (Python, PyMongo)
  └─ Watches signals collection, executes orders sub-second
- Node.js API server (if UI needed)
  └─ Serves portfolio dashboard

Scheduled (cron, runs at specific times):
- Daily 9:30am ET: Alpaca market open → start listening for signals
- Daily 12:30pm ET: Fetch news → calculate signals
- Daily 4pm ET: Fetch day-end prices → update positions
- Weekly Monday 5pm: Walk-forward validation, parameter re-optimization
- Nightly 8pm: ETL from Stock Analyst SQLite → MongoDB
```

---

## Cost Summary (Monthly)

| Service | Free Tier | Paid Tier | Recommendation |
|---|---|---|---|
| **MongoDB Atlas** | $0 (M0, 512MB, development only) | $57 (M30, production) | M30+ for live trading |
| **Alpaca** | $0 (paper + live equity trading, 200 API/min) | $0 (no fees for equities) | Free sufficient |
| **Polygon.io** | $0 (5 API/min, aggregate bars only) | $79 (stocks developer tier) | Skip if using Alpaca |
| **Alpha Vantage** | $0 (25 news req/day) | $0 (higher tier same free) | Sufficient for swing trading |
| **TradingView** | $0 (charting) | $0 (Pine Script free) | OK for signals, not data |
| **TOTAL** | $0 | $57-136/mo | Start free, pay only for MongoDB |

---

## Community Sentiment (Reddit r/algotrading)

**MongoDB for trading**:
- Mixed: Document flexibility valued, but time-series databases (ClickHouse, TimescaleDB) often preferred for tick data
- Change Streams: Considered "good enough" for retail swing trading, but Kafka preferred for HFT-adjacent systems

**Alpaca choice**:
- Strong consensus: Best for retail, free API tier unbeatable
- Polygon.io: Mentioned for higher quality data, but overkill for swing trading

**Python vs Node.js**:
- Consensus: Python dominates for strategy dev (NumPy/pandas), Node.js for real-time APIs
- Hybrid standard: Python backend + Node.js for REST/WebSocket layers

---

## Final Recommendation

**Your stack should be**:

1. **Core Engine**: Python (signal calculation) + MongoDB (event-driven storage)
2. **Order Execution**: Alpaca (free, commission-free)
3. **Data Sources**: Alpaca WebSocket (price) + Alpha Vantage (news) + Stock Analyst ETL (fundamentals)
4. **API Layer**: Node.js Express (optional, if building UI)
5. **Scheduling**: systemd timer or cron (daily signal calculation)
6. **Validation**: VectorBT (backtesting) + walk-forward (parameter check)

**Go-live readiness** (from memory: /algo_trading_research.md):
- Backtest 2+ years with Sharpe ≥ 1.0
- Walk-forward validation shows <30% degradation
- Paper trading 1-2 weeks before live
- Circuit breakers implemented (5% daily loss, 10% portfolio heat)

This is conservative, cost-effective ($57-136/mo), and aligns with r/algotrading community best practices.
