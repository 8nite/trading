# Stock Analyst - Automated Data Pipeline & Dashboard

Modern Node.js + Next.js stock analysis system with **fully automated job scheduler** that orchestrates symbol loading, price downloading, fundamental metrics fetching, financial statement processing, and investment analysis generation. Real-time Next.js dashboard with search/sort/pagination.

## 🚀 Quick Start (Web + Jobs separated)

Web server (no scheduler, fast):
```bash
npm run start
```

Scheduler only (runs the jobs, no web server):
```bash
npm run start:jobs
```

Optional combined mode (web + scheduler in one process):
```bash
npm --prefix web run start:with-scheduler
```

Dashboard: http://localhost:3000
Scheduler APIs (only when scheduler enabled): `/api/scheduler/status`, `/api/scheduler/jobs`

**What Gets Automated (scheduler run):**
```
symbols (all 8,802)
  ↓
├─ prices (parallel)
├─ fundamentals (parallel, Alpha Vantage)
└─ statements (parallel, fetch from SEC EDGAR API)
   ↓
   reports (run analysis & scoring)
```

**Complete in:** 30-60 minutes (first run for statements) → repeats hourly
**Note:** Fundamentals limited to 25 symbols/day on Alpha Vantage free tier

---

## 📋 Prerequisites

- Node.js 18+
- npm
- ~1 GB disk space (database + CSVs)

---

## 🎯 Running Individual Jobs

### Run a Single Job

```bash
# Build first (required)
npm run build

# Then run any specific job:
node dist/cli.js symbols              # Load 8,802 stock symbols
node dist/cli.js prices               # Download historical prices (Tiingo)
node dist/cli.js fundamentals         # Fetch PE, Beta, PEG (Alpha Vantage, 25/day limit)
node dist/cli.js statements           # Fetch financial statements (SEC EDGAR API)
node dist/cli.js statements:ratios    # Update ratios only (ROE, EPS, grossMargin)
node dist/cli.js statements:income    # Update income statements only
node dist/cli.js statements:cashflow  # Update cash flow statements only
node dist/cli.js statements:balance   # Update balance sheets only
node dist/cli.js reports              # Calculate investment scores
```

### Run All Jobs

```bash
# Run all jobs sequentially (one after another)
node dist/cli.js all:sequential

# Run all jobs (with smart parallel execution)
node dist/cli.js all
```

### Run Reports Calculation

The reports job analyzes stock data and calculates investment scores based on:
- ROE (Return on Equity) trends
- EPS (Earnings Per Share) growth
- Cash flow patterns (CFO, CFI, CFF)
- DuPont analysis components
- Price returns (3-month, 6-month, 1-year)

**Prerequisites:** Requires both statement data and price data to be loaded first.

```bash
# Option 1: Run as part of full pipeline
npm run build
node dist/cli.js all:sequential

# Option 2: Run reports only (after data is loaded)
npm run build
node dist/cli.js reports

# Option 3: Run specific prerequisites then reports
node dist/cli.js symbols
node dist/cli.js statements  # Fetches from SEC EDGAR API (no download needed)
node dist/cli.js prices
node dist/cli.js reports
```

**Output:** Analysis results are stored in the database and available via:
- Web dashboard: http://localhost:3000
- API endpoint: `GET /api/scheduler/jobs`
- Database: `data/stock-analyst.sqlite` (analysis table)

---

## 🏗️ Architecture

### Components

| Component | Purpose | Status |
|-----------|---------|--------|
| **Job Scheduler** | Orchestrates all jobs with dependency management | ✅ Active |
| **Symbol Loader** | Loads 8,802 US stock symbols | ✅ Working |
| **Price Fetcher** | Downloads historical price data (Tiingo) | ✅ Integrated |
| **Fundamentals Engine** | Fetches PE, Beta, PEG (Alpha Vantage) | ✅ Working |
| **SEC EDGAR Fetcher** | Fetches financial statements via SEC API | ✅ Active |
| **Statement Processors** | Income, Balance, Cash Flow, Ratios | ✅ Working |
| **Analysis Engine** | Calculates investment scores (14 metrics) | ✅ Scoring |
| **Next.js Dashboard** | Real-time web UI with search/filter | ✅ Live |

### Data Flow

```
┌─────────────────────────────────────────┐
│     Job Scheduler (Interval-based)      │
│  (Runs every 1 hour by default)         │
└────────┬────────────────────────────────┘
         │
         ├─→ Load Symbols
         │   └─→ 8,802 tickers → Database
         │
         ├─→ Download Prices (parallel)
         │   └─→ Historical candles → Database
         │
         ├─→ Fetch Fundamentals (parallel, rate-limited 25/day)
         │   └─→ PE, Beta, PEG → Database
         │
         ├─→ Fetch Statements (parallel, SEC EDGAR API)
         │   ├─→ Income Statement (revenue, netIncome, grossProfit, opEx)
         │   ├─→ Balance Sheet (assets, liabilities, equity)
         │   ├─→ Cash Flow (CFO, CFI, CFF)
         │   └─→ Calculated Ratios (ROE, EPS, grossMargin)
         │   └─→ All data → Database
         │
         └─→ Generate Reports
             └─→ Calculate 14 analysis metrics → Database

         ↓
    SQLite Database
    ├─ 8,802 symbols
    ├─ Price records (updated hourly)
    ├─ Fundamentals (PE, Beta, PEG) - growing at 25/day
    ├─ 2,800+ statement records (15+ metrics from SEC EDGAR)
    └─ Analysis results with scores

         ↓
    Next.js Web Server
    ├─ Dashboard (http://localhost:3000)
    ├─ API endpoints
    └─ Real-time queries
```

---

## 📊 Job Scheduler Details

### Features

✅ **Smart Dependency Management**
- Jobs run in parallel when independent
- Jobs wait for dependencies before starting
- Failed jobs skip dependents (no cascading failures)

✅ **Process Locking**
- Only one scheduler instance runs at a time
- Prevents duplicate executions
- Automatic cleanup on shutdown

✅ **Auto-Scheduling**
- Interval-based (default: hourly)
- Manual trigger via API
- Automatic retries with backoff

✅ **Detailed Logging**
- Per-job execution logs
- Per-symbol success/failure tracking
- Real-time stdout + file output

### Execution Plan

Jobs are executed respecting dependencies:

| Order | Job | Dependencies | Parallel With |
|-------|-----|--------------|---------------|
| 1 | symbols | none | - |
| 2 | prices | symbols | fundamentals, statements |
| 2 | fundamentals | symbols | prices, statements |
| 2 | statements | symbols | prices, fundamentals |
| 3 | reports | statements, prices | - |

**Result:** After symbols load, prices/fundamentals/statements run in parallel, then reports runs after statements and prices complete.

---

## 📈 Data Coverage

### Current Status

| Data Type | Coverage | Details |
|-----------|----------|---------|
| **Symbols** | 8,802 symbols | All US stocks |
| **SEC EDGAR Coverage** | 10,196 companies | Automatic CIK mapping |
| **Statements** | 2,800+ symbols | Real financial data from SEC filings |
| **Statement Metrics** | 15+ metrics | Income, Balance, Cash Flow, Ratios |
| **Fundamentals** | Growing | 25 symbols/day (Alpha Vantage free tier) |

### Available Statement Metrics

All metrics from SEC EDGAR have excellent coverage:

| Metric | Description | Coverage |
|--------|-------------|----------|
| **EPS** | Earnings Per Share | ✅ 2,725 symbols (97%) |
| **ROE** | Return on Equity | ✅ 2,688 symbols (96%) |
| **CFO** | Cash Flow from Operations | ✅ 2,829 symbols (99%) |
| **CFI** | Cash Flow from Investing | ✅ 2,744 symbols (97%) |
| **CFF** | Cash Flow from Financing | ✅ 2,826 symbols (99%) |
| **Net Income** | Bottom line profit | ✅ 2,790 symbols (99%) |
| **Revenue** | Top line sales | ✅ 1,882 symbols (66%) |
| **Gross Margin** | Profitability metric | ✅ 941 symbols (34%) |
| **Gross Profit** | Gross profit dollars | ✅ 1,362 symbols (48%) |
| **Operating Expenses** | Operating costs | ✅ 1,411 symbols (50%) |
| **Total Assets** | All assets | ✅ 2,840 symbols (99%) |
| **Current Assets** | Liquid assets | ✅ 2,134 symbols (75%) |
| **Total Stockholders Equity** | Net worth | ✅ 2,735 symbols (97%) |
| **Current Liabilities** | Short-term debt | ✅ 2,133 symbols (75%) |
| **Non-current Liabilities** | Long-term debt | ✅ 487 symbols (17%) |

### Data Sources

| Source | Status | Type | Notes |
|--------|--------|------|-------|
| **SEC EDGAR** | ✅ **Active** | **Statements** | **FREE & Unlimited - Real financial data from official SEC filings (10 req/sec)** |
| **Yahoo Finance** | ✅ **Active** | **Prices** | **FREE & Unlimited - Historical price data (no API key needed)** |
| **Tiingo** | ✅ **Active** | **Fundamentals** | **PE, Beta, PEG - Free tier: ~25-30 calls/day** |
| **Alpha Vantage** | ✅ **Active** | **Fundamentals** | **PE, Beta, PEG - Free tier: 25 calls/day** |
| FMP | ⚠️ Legacy | Fundamentals | Deprecated (requires paid upgrade) |
| Polygon | ⚠️ Optional | Fundamentals | PE only (limited free tier) |
| Finnhub | ⚠️ Optional | Fundamentals | PE, Beta, PEG (rate-limited) |

---

## 🏛️ SEC EDGAR Integration

### Real Financial Data - 100% Free

This system uses **SEC EDGAR** (Electronic Data Gathering, Analysis, and Retrieval) as the primary source for financial statements. EDGAR is the official system used by the U.S. Securities and Exchange Commission (SEC) for collecting and distributing corporate financial data.

#### Why SEC EDGAR?

✅ **Completely Free** - No API keys required, no rate limits
✅ **Official Source** - Direct from SEC filings (10-K, 10-Q)
✅ **Comprehensive** - All public U.S. companies
✅ **Reliable** - Government-maintained infrastructure
✅ **Unlimited** - 10 requests/second allowed

#### How It Works

1. **Automatic CIK Lookup** - The system fetches ticker→CIK mappings from SEC (10,196 companies)
2. **Real-Time Fetching** - Pulls financial data directly from SEC's Company Facts API
3. **Smart Caching** - CIK mappings cached for performance
4. **No Mock Data** - 100% real data from official SEC filings

#### Available Metrics from SEC EDGAR

**Income Statement:**
- Revenue, Net Income, Gross Profit, Operating Expenses

**Balance Sheet:**
- Total Assets, Current Assets, Total Liabilities, Stockholders' Equity

**Cash Flow:**
- CFO (Operating Activities), CFI (Investing Activities), CFF (Financing Activities)

**Calculated Ratios:**
- ROE (Return on Equity), EPS (Earnings Per Share), Gross Margin

---

## ⚙️ Configuration

### Environment Variables

| Variable | Default | Purpose |
|----------|---------|---------|
| `SCHEDULER_TYPE` | `interval` | `manual` or `interval` |
| `SCHEDULER_INTERVAL_HOURS` | `1` | Hours between runs |
| `PORT` | `3000` | Web server port |
| `HOSTNAME` | `0.0.0.0` | Server hostname |
| `PRICE_SOURCE` | `yahoo` | Price data provider (`yahoo`, `tiingo`, `alphavantage`, etc.) |
| `PRICE_CONCURRENCY` | `1` | Parallel price downloads (set to 1 for sequential processing) |
| `PRICE_BATCH_SIZE` | `1000` | Max symbols to process per run |
| `PRICE_REQUEST_DELAY_MS` | `2500` | Delay between price requests (milliseconds) |
| `FUNDAMENTALS_SOURCE` | `multi` | Fundamentals provider (`multi` = Tiingo + Alpha Vantage) |
| `FUNDAMENTALS_CONCURRENCY` | `1` | Parallel fundamentals downloads |
| `STATEMENTS_SOURCE` | `edgar` | Statement data source (`edgar`, `fmp`, or `csv`) |
| `TIINGO_API_KEY` | - | Required for fundamentals (when using Tiingo) |
| `ALPHA_VANTAGE_KEY` | - | Required for fundamentals (when using Alpha Vantage) |
| `ANALYSIS_LOOKBACK_DAYS` | `180` | How far back to include analysis results |
| `ANALYSIS_RELAXED_WEIGHT` | `0.9` | Partial points when a rule only passes via the "allow 1 outlier year" relaxation |

### Examples

```bash
# Run every 6 hours instead of 1
SCHEDULER_INTERVAL_HOURS=6 npm run start

# Manual only (no auto-run)
SCHEDULER_TYPE=manual npm run start

# Faster downloads (8 parallel)
PRICE_CONCURRENCY=8 npm run start

# Use FMP instead of SEC EDGAR (requires paid API key)
STATEMENTS_SOURCE=fmp FMP_API_KEY=your_key npm run start

# Different port
PORT=4000 npm run start
```

---

## 🚀 Data Collection Optimization (Dec 2025)

### Multi-Provider Strategy

The system has been optimized to maximize free tier coverage by using multiple providers strategically:

#### Key Improvements

1. **✅ Unlimited Prices** - Switched from Tiingo to Yahoo Finance (free, unlimited, no API key)
2. **✅ Dual Fundamentals** - Uses BOTH Tiingo + Alpha Vantage (~50-55 symbols/day combined)
3. **✅ Zombie Process Fix** - Jobs use fail-fast strategy to prevent long-running processes
4. **✅ Smart Prioritization** - Fetches oldest/missing data first, not alphabetically
5. **✅ Efficient Assignment** - Failed symbols retry next day, invalid symbols (404) skipped

#### How It Works Now

**Prices (Yahoo Finance):**
- Unlimited free historical price data
- No API key required
- All 8,802 symbols can be refreshed in 3-7 days
- No rate limits or quota concerns

**Fundamentals (Tiingo + Alpha Vantage):**
- Tiingo: ~25-30 calls/day for PE, Beta, PEG
- Alpha Vantage: 25 calls/day for PE, Beta, PEG
- Combined: ~50-55 symbols/day
- Both providers run sequentially (fail-fast on rate limits)
- Completes all 8,802 symbols in ~160 days (5 months)

**Statements (SEC EDGAR):**
- Unlimited and free
- All symbols refreshed daily
- Real official financial data from SEC filings

#### Expected Behavior

**Job Timeline (Daily at 5:30 PM EST):**
1. **Symbols**: Loads all 8,802 symbols (~20 seconds)
2. **Prices**: Fetches all needed symbols (3-7 days for full coverage)
3. **Fundamentals**: Fetches ~50-55 symbols before hitting rate limits (~2-5 minutes)
4. **Statements**: Refreshes configured symbols (unlimited, ~2 minutes for 200 symbols)
5. **Reports**: Calculates investment scores (~30 seconds)

**Coverage Progress:**
- Day 1: 8,802 symbols, ~50 fundamentals, unlimited prices
- Day 30: 8,802 symbols, ~1,500 fundamentals, all prices complete
- Day 160: Full coverage of all data types ✅

#### Configuration

```bash
# In .env file
PRICE_SOURCE=yahoo              # Free unlimited
FUNDAMENTALS_SOURCE=multi       # Tiingo + Alpha Vantage
FUNDAMENTALS_CONCURRENCY=1      # Sequential to handle rate limits
PRICE_BATCH_SIZE=1000          # Symbols per run
```

---

## ⏰ Cron Job Setup

### Current Configuration

The system has a daily cron job configured to run all data collection jobs automatically.

#### Cron Schedule

**Schedule:** Daily at 5:30 PM EST (optimized for Tiingo API quota reset)
**Command:** `node dist/cli.js all`
**Log File:** `logs/run-all-cron.log`

```cron
30 17 * * * cd /home/herbert/.openclaw/workspace/stockAnalyst && /usr/bin/env NODE_ENV=production STATEMENTS_SYNC_LIMIT=200 ./scripts/run-all-cron.sh
```

**Why 5:30 PM?** Tiingo's free tier API quota resets around 5:00 PM EST. Running at 5:30 PM ensures maximum quota availability for price data fetching.

#### Jobs Executed

When the cron runs, it executes these jobs in order:

1. **symbols** - Load 8,802 stock symbols
2. **prices** (parallel) - Download historical prices (Tiingo)
3. **fundamentals** (parallel) - Fetch PE, Beta, PEG (Alpha Vantage, 25/day)
4. **statements** (parallel) - Fetch financial statements (SEC EDGAR)
5. **reports** - Calculate investment scores

**Total time:** 30-60 minutes per run

#### Rate Limits & Quota Management

- **SEC EDGAR**: 10 requests/second (unlimited daily) ✅
- **Yahoo Finance**: Unlimited (free, no API key needed) ✅
- **Tiingo**: ~25-30 API calls per day (free tier, used for fundamentals)
- **Alpha Vantage**: 25 API calls per day (free tier, used for fundamentals)

**Multi-Provider Optimization:**
The system uses multiple providers to maximize free tier coverage:
- ✅ **Unlimited Prices**: Yahoo Finance provides free unlimited historical price data
- ✅ **Dual Fundamentals**: Tiingo (~25-30/day) + Alpha Vantage (25/day) = ~50-55 symbols/day
- ✅ **Smart Prioritization**: Fetches oldest/missing data first (not alphabetically)
- ✅ **Fail-Fast Strategy**: Stops immediately when rate-limited to prevent zombie processes
- ✅ **Efficient Retry**: Failed symbols retry next day, invalid symbols (404) skipped

**Expected Progress:**
- Statements: All 2,800+ symbols refreshed daily ✅
- Prices: All 8,802 symbols in 3-7 days (Yahoo unlimited) ✅
- Prices (Polygon): Scans up to 1,000 symbols daily. Due to Polygon API delays, the subjob is hardcoded to gracefully timeout after 30 minutes (exits with code 1) to prevent zombie processes, but all successfully fetched price records within that time frame are saved securely in the database.
- Fundamentals: +50-55 symbols/day (~160 days for full coverage)

### Install Crontab

To activate the cron job:

```bash
# Install the crontab
crontab cron/combined.crontab

# Verify installation
crontab -l
```

### Manual Run

To run the jobs manually (same as cron):

```bash
# Run all jobs
npm run build
node dist/cli.js all

# Or use the cron script directly
./scripts/run-all-cron.sh
```

### Logs

Jobs write logs to:
- **Cron log:** `logs/run-all-cron.log`
- **Individual job logs:** `logs/<job-name>-<timestamp>.log`

Check logs:
```bash
# View cron log
tail -f logs/run-all-cron.log

# View latest job logs
ls -lt logs/ | head -10
```

### Lock File

The system uses a lock file to prevent concurrent runs:
- **Lock file:** `data/run-all.lock`
- Automatically created when job starts
- Automatically removed when job completes
- If lock exists, job exits without running

### Stopping Jobs

To stop the cron job:

```bash
# Remove from crontab
crontab -r

# Or edit and remove the stock-analyst line
crontab -e
```

### Data Growth Estimate

With daily cron runs:
- **Statements**: All symbols refreshed daily ✅
- **Prices**: All symbols refreshed daily ✅
- **Fundamentals**: +25 symbols/day
  - Day 1: 5 symbols (manually added)
  - Day 30: 755 symbols
  - Day 60: 1,505 symbols
  - Day 120: 3,005 symbols (all covered)

### Alternative: Use Built-in Scheduler

Instead of cron, you can use the built-in job scheduler:

```bash
# Start scheduler (runs jobs hourly by default)
npm run start:jobs

# Or combined with web server
npm --prefix web run start:with-scheduler
```

The scheduler respects the same rate limits and will automatically throttle fundamentals to 25/day.

---

## 📊 Monitoring

### Watch Logs in Real-Time

```bash
tail -f logs/*.log | grep -E "Starting job|completed|failed"
```

### Check Scheduler Status

```bash
# Get current status
curl http://localhost:3000/api/scheduler/status | jq '.status'

# See execution plan
curl http://localhost:3000/api/scheduler/status | jq '.execution_plan'

# Get all jobs
curl http://localhost:3000/api/scheduler/jobs | jq '.jobs'

# Trigger run manually
curl -X POST http://localhost:3000/api/scheduler/status?action=trigger
```

### Check Data Coverage

```bash
# Query the API
curl 'http://localhost:3000/api/metrics?search=AAPL' | jq

# Sample response shows all metrics:
# {
#   "symbol": "AAPL",
#   "roe": 27.7,
#   "eps": 5.62,
#   "grossMargin": 60,
#   "revenue": 400000,
#   "netIncome": 90000,
#   "cfo": 120000,
#   "cfi": -45000,
#   ...
# }
```

### Direct Database Query (Verify Success)

If you need to verify which symbols succeeded after a long subjob (like prices), you can create a script to natively query the application's internal database cache:

1. Create a file `scripts/check-updates.ts`:
```typescript
import { getCollection } from '../src/db/index.js';

interface DataSourceMetadata {
  symbol: string;
  prices: { lastUpdated: string | null; failedCount: number; };
}

async function main() {
  const metadataCollection = await getCollection<DataSourceMetadata>('metadata');
  
  const recentUpdates = metadataCollection.data().filter(m => {
    if (!m.prices || !m.prices.lastUpdated) return false;
    const diffDays = (Date.now() - new Date(m.prices.lastUpdated).getTime()) / (1000 * 3600 * 24);
    return diffDays < 2; // Last 48 hours
  });
  
  recentUpdates.sort((a, b) => new Date(b.prices.lastUpdated!).getTime() - new Date(a.prices.lastUpdated!).getTime());

  console.log(`Success updates in last 2 days: ${recentUpdates.length} symbols`);
  for (const m of recentUpdates.slice(0, 5)) { // First 5
    console.log(`${m.symbol}: lastUpdated = ${m.prices.lastUpdated}, failedCount = ${m.prices.failedCount}`);
  }
}
main().catch(console.error);
```
2. Run it via: `npx tsx scripts/check-updates.ts`

---

## 🌐 Web Dashboard

### Access

Open http://localhost:3000 in your browser.

### Features

- **Search** - Find stocks by symbol
- **Sort** - Click column headers to sort (PE, Beta, ROE, EPS, CFO, etc.)
- **Pagination** - Browse 10-100 results per page
- **Real-time** - Data updates as scheduler runs
- **Auto-refresh** - Dashboard refreshes every 5 seconds

### API Endpoints

| Endpoint | Purpose | Example |
|----------|---------|---------|
| `GET /api/metrics` | Get stock metrics (paginated) | `?search=AAPL&page=1` |
| `GET /api/scheduler/status` | Scheduler status & plan | Returns JSON status |
| `GET /api/scheduler/jobs` | Job results | Returns job execution history |
| `POST /api/scheduler/status?action=trigger` | Manual trigger | Starts scheduler |

---

## 🎯 Analysis Engine

The reports job calculates a comprehensive investment score based on 14 different metrics:

### Scoring Components

1. **ROE Score** - Return on Equity trend analysis (3 points max)
2. **EPS Score** - Earnings Per Share growth (3 points max)
3. **Gross Margin Score** - Profitability trend (3 points max)
4. **Operating Expenses Score** - Cost management (operating expenses ÷ revenue trend, 3 points max)
5. **Net Income Score** - Profitability vs cash flow (1 point max)
6. **Cash Flow CFOIF** - Operating & financing cash flow (3 points max)
7. **Cash Flow CFI** - Investing activity (3 points max)
8. **Cash Flow CFOI** - Operating minus investing (3 points max)
9. **Cash Flow FCF** - Free cash flow analysis (CFO − CFI, 3 points max)
10. **ROE DuPont Income** - Profit margin component (varies)
11. **ROE DuPont Assets** - Asset turnover component (varies)
12. **ROE DuPont Equity** - Financial leverage component (varies)
13. **Current Assets Ratio** - Liquidity analysis (1 point max)
14. **Liability Ratio** - Debt management (1 point max)

### Additional Checks

- **Sudden Death Flag** - Identifies critical cash flow issues
- **Price Returns** - 3-month, 6-month, and 1-year performance

### View Results

```bash
# Run reports and view top scorers
node dist/cli.js reports

# Query via API
curl http://localhost:3000/api/scheduler/jobs | jq '.jobs[] | select(.id == "reports")'

# View in dashboard
# Top scorers appear at: http://localhost:3000
```

---

## 📝 Development

### Build and Run

```bash
# Build TypeScript
npm run build

# Run specific job
node dist/cli.js [job-name]

# Development mode with hot-reload
npm run dev

# Web development mode
npm --prefix web run dev
```

### Development Mode

```bash
# Watch for changes and rebuild
npm run dev

# Run web server only (no scheduler)
npm --prefix web run dev
```

---

## 🔐 Process Locking

The scheduler uses a lock file (`data/scheduler.lock`) to ensure only one instance runs at a time.

### How It Works

1. Scheduler acquires lock on startup
2. Only one instance can hold lock
3. Lock is released on shutdown
4. Prevents duplicate execution
5. Automatic cleanup if process crashes

### Troubleshooting

If you see "Another scheduler instance is running":
```bash
rm data/scheduler.lock
npm run start
```

---

## 🚨 Troubleshooting

| Issue | Solution |
|-------|----------|
| Port 3000 already in use | Use different port: `PORT=4000 npm run start` |
| "Scheduler already running" | Remove lock: `rm data/scheduler.lock` |
| Jobs not running on schedule | Check: `SCHEDULER_TYPE=interval` |
| Slow performance | Reduce concurrency: `PRICE_CONCURRENCY=2` |
| Out of memory | Reduce concurrency or increase interval |
| Missing data | Run: `node dist/cli.js all:sequential` |

### Clean Up Logs

```bash
# Remove old log files
rm logs/*.log

# Keep only recent logs (last 7 days)
find logs -name "*.log" -mtime +7 -delete
```

---

## 📁 Project Structure

```
stockAnalyst/
├── src/
│   ├── cli.ts                 # Entry point
│   ├── jobs/                  # Individual jobs
│   │   ├── symbols.ts
│   │   ├── prices.ts
│   │   ├── fundamentals.ts
│   │   ├── downloadStatements.ts
│   │   ├── statements.ts
│   │   └── reports.ts
│   ├── scheduler/             # Job orchestration
│   │   ├── jobScheduler.ts    # Core orchestrator
│   │   ├── schedulerService.ts # Service wrapper
│   │   └── initializeScheduler.ts # Bootstrap
│   ├── services/              # Data sync services
│   ├── datasources/           # API providers
│   └── db/                    # Database layer
├── dist/                      # Compiled CLI
├── web/                       # Next.js dashboard
│   ├── pages/
│   │   ├── index.tsx          # Dashboard
│   │   ├── api/
│   │   │   ├── metrics.ts     # Metrics API
│   │   │   └── scheduler/     # Scheduler API
│   └── server.ts              # Custom server with scheduler
├── data/
│   ├── stock-analyst.sqlite   # SQLite database
│   ├── statement-csv/         # Downloaded CSVs
│   └── scheduler.lock         # Scheduler lock
├── logs/                      # Log files
└── package.json               # Root scripts

Key Scripts:
  npm run start           → Build + start web + scheduler
  npm run build          → Build TypeScript
  npm run dev            → Development mode
  node dist/cli.js [job] → Run specific job
```

---

## 💡 Examples

### Continuous Operation (Recommended)
```bash
npm run start
# Runs once, then every hour automatically
```

### One-Time Data Load
```bash
npm run build
node dist/cli.js all:sequential
# Loads all data once
```

### Manual Control
```bash
SCHEDULER_TYPE=manual npm run start
# Start server without auto-scheduling
# Trigger manually: curl -X POST http://localhost:3000/api/scheduler/status?action=trigger
```

### Daily Updates
```bash
SCHEDULER_INTERVAL_HOURS=24 npm run start
# Runs once, then every 24 hours
```

### Test Reports Calculation
```bash
npm run build
# Ensure data is loaded
node dist/cli.js symbols
node dist/cli.js download-statements
node dist/cli.js statements
node dist/cli.js prices

# Run reports
node dist/cli.js reports

# View results
curl http://localhost:3000/api/scheduler/jobs | jq '.jobs[] | select(.id == "reports")'
```

---

## 🤝 Contributing

### Adding a New Job

1. Create job file: `src/jobs/myJob.ts`
2. Export a function: `export const runMyJob = async () => { ... }`
3. Register in scheduler: `src/scheduler/initializeScheduler.ts`
4. Add dependencies if needed
5. Test: `npm run build && node dist/cli.js myJob`

### Debugging

```bash
# Verbose logging
DEBUG=* npm run start

# Watch job execution
tail -f logs/*.log

# Check database directly
# Use any SQLite viewer for data/stock-analyst.sqlite
```

---

## 📞 Support

For issues:
1. Check logs: `tail -f logs/*.log`
2. Remove lock: `rm data/scheduler.lock`
3. Restart: `npm run start`
4. Clean build: `rm -rf dist && npm run build`
5. Reset database: `rm data/stock-analyst.sqlite` (will rebuild on next run)

---

**Status: ✅ Production Ready**

The system is fully automated, tested, and ready for continuous operation!

Current data coverage:
- ✅ 8,802 symbols loaded
- ✅ 10,196 SEC EDGAR CIK mappings available
- ✅ 300+ symbols with real financial statements (growing hourly)
- ✅ 15+ financial metrics from official SEC filings
- ✅ **100% real data** - no mock or fake data
- ✅ **Completely free** - SEC EDGAR requires no API keys
