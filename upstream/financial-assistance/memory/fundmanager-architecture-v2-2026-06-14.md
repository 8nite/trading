---
date_modified: 2026-06-14
tags: [fundmanager, architecture, redesign, hedging, macro, black-swan, no-etf]
status: draft-for-review
---

# FundManager Architecture Redesign — v2

## The two non-negotiable constraints

1. **No ETF holdings.** All positions are individual stocks (US equities via Alpaca).
   Direct ownership cuts expense ratio, tracking error, and fund-flow noise. Diversification
   must be earned by holding enough uncorrelated single names, not by buying an ETF wrapper.

2. **No high-frequency trading.** The system runs on a daily/weekly cadence. Macro
   and black-swan events trigger **analysis + recommendation**, not auto-execution.
   The fund manager is *informed* in real time, but acts at human pace.

## The hedge, not sell, principle

When macro risk spikes (CPI, FOMC, war, bank failure), a real fund manager does **not**
dump the book. They **hedge** — typically by shorting an index ETF (SPY) or buying
puts. This preserves the alpha of their stock picks while neutralizing market beta.

We will support both SPY-short hedges and long-put hedges. The system computes the
correct notional, presents a recommendation, and (via Telegram control) lets the
user execute or override.

## Layered architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                   Layer 0: Data plane (existing)                │
│  Alpaca, FRED, yfinance, SEC EDGAR, VIX, market-data           │
└─────────────────────────────────────────────────────────────────┘
                              │
┌─────────────────────────────────────────────────────────────────┐
│                   Layer 1: Single-stock research               │
│  Bottom-up: stockAnalyst, technical, news, insider, fundamentals│
│  → Per-ticker composite score in [-1, +1]                       │
└─────────────────────────────────────────────────────────────────┘
                              │
┌─────────────────────────────────────────────────────────────────┐
│                   Layer 2: Sleeves (NEW)                        │
│  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐           │
│  │ Momentum │ │ Catalyst │ │  Value   │ │MacroTilt │           │
│  │  Sleeve  │ │  Sleeve  │ │  Sleeve  │ │  Sleeve  │           │
│  └────┬─────┘ └────┬─────┘ └────┬─────┘ └────┬─────┘           │
│       │ signals + sizing rules per sleeve                       │
│       └─────────────────┬──────────────────────────────────────-┘
│                         ▼                                       │
│              PortfolioAggregator                                │
│       (merges sleeve signals under unified risk budget,        │
│        with per-sleeve capital allocation)                      │
└─────────────────────────────────────────────────────────────────┘
                              │
┌─────────────────────────────────────────────────────────────────┐
│         Layer 3: Macro + Black-Swan Analysis (NEW)              │
│  ┌──────────────────┐  ┌──────────────────┐  ┌──────────────┐  │
│  │ Daily Macro Brief│  │ Event Watcher    │  │ Single-Name  │  │
│  │  (cron, 1x/day)  │  │ (on-demand)      │  │ Shock Watch  │  │
│  │  Investing.com   │  │ "what's happening│  │ (held names  │  │
│  │  calendar +      │  │  with [event]?"  │  │  8-K monitor)│  │
│  │  FRED + cross-   │  │                  │  │              │  │
│  │  asset regime    │  │                  │  │              │  │
│  └────────┬─────────┘  └────────┬─────────┘  └──────┬───────┘  │
│           └──────────────────────┬──────────────────┘          │
│                                  ▼                             │
│                  AnalysisRecommendation                        │
│        (regime context, playbook, hedge ratio)                 │
│                                                                  │
│   Output: Telegram message + Mongo state, NO auto-trade        │
└─────────────────────────────────────────────────────────────────┘
                              │
┌─────────────────────────────────────────────────────────────────┐
│         Layer 4: Hedging engine (NEW)                           │
│  HedgeRatioCalculator                                          │
│    - Inputs: book positions, betas, sector exposures            │
│    - Methods: beta-weighted SPY short, long-put (SPY puts)     │
│    - Output: {hedge_instrument, notional, contracts, est_cost} │
│                                                                  │
│  Two modes:                                                     │
│    A) Recommended (analysis only — Telegram)                    │
│    B) Executed (on user command via Telegram /hedge)            │
└─────────────────────────────────────────────────────────────────┘
                              │
┌─────────────────────────────────────────────────────────────────┐
│         Layer 5: Control plane (Telegram, NEW)                 │
│  /status  /regime  /hedge  /halt  /reduce  /risk  /positions   │
│  + auto-scheduled daily / weekly reports                       │
└─────────────────────────────────────────────────────────────────┘
                              │
┌─────────────────────────────────────────────────────────────────┐
│         Layer 6: Risk + observability (existing + enhanced)    │
│  Vol-targeting, drawdown circuit breakers, factor exposure     │
│  Prometheus metrics, structured alerts                          │
└─────────────────────────────────────────────────────────────────┘
```

## The four new components, concretely

### 1. Sleeve framework (`sleeves/`)

Each sleeve is a class implementing a common interface:

```python
class Sleeve(Protocol):
    name: str
    capital_weight: float          # e.g. 0.40 for Momentum
    universe_filter: Callable      # returns eligible tickers
    score(ticker, context) -> float  # in [-1, +1]
    sizing_rule(ticker, score) -> float  # % of sleeve capital
    holding_period: timedelta      # typical
```

**Default 3 sleeves (recommended starting point):**

| Sleeve | Capital | Universe | Score sources | Holding | Rationale |
|---|---|---|---|---|---|
| **Momentum** | 40% | Top-100 liquid US, no micro-caps | Multi-TF TA, price trends, RSI, MACD | 30-90d | Captures medium-term trend |
| **Catalyst** | 30% | All US | Insider buys, 8-K events, news sentiment, earnings surprises | 5-30d | Event-driven alpha |
| **Value** | 30% | Top-500 US, fundamental filter | P/E, P/B, FCF yield, debt/equity | 90-180d | Mean-reversion / long-term |

Each sleeve produces a ranked list of (ticker, score, size) candidates. The
**PortfolioAggregator** merges them, enforcing:
- Total capital ≤ equity × 1.0 (no margin)
- Per-position cap 5% of equity
- Per-sector cap 30% of equity
- Per-sleeve exposure cap = sleeve capital_weight
- Cross-sleeve deduplication (same ticker, take highest score)

### 2. Macro event watcher (`macro/events.py`)

**NOT** a real-time poller. It runs:
- **Daily macro brief** — at 8:00 AM ET (before market open), fetches the day's
  high-impact events from Investing.com + FRED release schedule. Surfaces them
  in the daily report with a **playbook**:
  - "CPI 8:30 ET — high impact. Pre-event recommendation: hedge ratio X%."
  - "FOMC 14:00 ET — high impact. Pre-event: tighten stops; consider 50% hedge."
- **On-demand event probe** — when triggered by Telegram (`/event CPI` or
  `/event war`) or by the daily scan, runs a one-shot analysis of recent
  news / VIX / cross-asset moves for the named event, returns:
  - Severity score (1-5)
  - Affected holdings
  - Recommended hedge ratio
  - Recommended sleeve tilt
- **Black-swan detection** — runs once a day at 6:00 PM ET (after close), scans
  the day's news for crisis signatures (bank failure, war escalation, sovereign
  downgrade, large fraud). On match, queues a Telegram alert for next morning's
  brief with the recommended action.

This satisfies "react to black swans" **at the pace the user wants** — analysis
in the morning, with the option to ask for on-demand checks during the day.

### 3. Hedge ratio calculator (`risk/hedge.py`)

The core math for the user's specific request — "hedge our position by shorting
the S&P500 if we want to hold the position."

```python
def compute_hedge(
    positions: list[Position],     # current book
    method: Literal["spy_short", "spy_puts", "sector_etf"]
) -> HedgeRecommendation:
    """
    Returns the notional / contract count needed to neutralize
    market beta, plus an estimated cost and a confidence range.
    """
```

**Method 1: Beta-weighted SPY short** (the user's example)
- For each position, get its 60-day beta vs SPY (or compute from price series).
- `position_beta_dollar = position.market_value × beta`
- `total_book_beta_dollar = Σ position_beta_dollar`
- `hedge_notional = total_book_beta_dollar`  (to fully neutralize)
- `hedge_shares = hedge_notional / SPY_price`
- Output: "Short 142 SPY to neutralize $X of long beta. Margin impact: $Y."
- Optional: `hedge_pct=0.5` to neutralize only 50% (typical partial hedge)

**Method 2: Long SPY puts**
- Same notional target, but expressed as put contracts.
- Pick strike = SPY × 0.95 (5% OTM), expiration = 30 DTE.
- `contracts = hedge_notional / (100 × put_premium)`
- Output: "Buy 4 SPY 540 puts expiring 2026-07-17. Est cost: $2,400. Max protection: SPY down to 540."

**Method 3: Sector ETF short**
- Group positions by sector, find the matching SPDR (XLK, XLF, XLE, etc.).
- Hedge sector-relative rather than market-wide.
- Useful when macro risk is sector-specific (e.g., oil shock → hedge XLE longs only).

**Cost-benefit in the report:**
- Estimated cost of hedge (option premium or short borrow fee).
- Estimated protection (max SPY drawdown absorbed).
- Net portfolio beta after hedge.
- Recommendation: "Hedge 50% — costs $X, protects against SPY down -3% or worse. Net book beta drops from 1.15 → 0.58."

### 4. Control plane (`telegram/control.py` + extensions to `ai/chat.py`)

**New Telegram commands** (extending the existing bot):

| Command | What it does |
|---|---|
| `/status` | Book state, today's P&L, current regime, sleeve exposures |
| `/regime` | FRED macro regime + cross-asset regime + sector tilts |
| `/hedge [pct]` | Compute and present hedge ratio (default 100% = full neutralization) |
| `/hedge buy` | After `/hedge`, execute the recommendation (requires confirmation) |
| `/event [name]` | On-demand analysis of a specific event (CPI, FOMC, war, etc.) |
| `/halt` | Set `kill_switch=true` in Mongo. Engine refuses new entries. |
| `/resume` | Clear kill switch |
| `/reduce [ticker] [pct]` | Trim a position by % (default 100% = full close) |
| `/risk` | Full risk report (drawdown, heat, beta, factor exposure) |
| `/sleeves` | Per-sleeve P&L and capital allocation |

The bot stays polling-only but the response time is fast (no LLM for `/status` etc.
— those hit Mongo directly).

## What stays the same

- **Existing engine** for the **single combined signal** — this becomes the
  "Momentum sleeve" by default. Lower risk, incremental migration.
- **Risk framework** (`execution/risk.py`) — extended, not replaced.
- **Alpaca execution** (`execution/orders.py`) — extended with hedge methods
  (SPY short, put long, sector short).
- **MongoDB schemas** — extended with `sleeves`, `events`, `hedge_recommendations`,
  `kill_switch` collections.
- **HSI options system** — completely untouched.

## Migration plan (proposed, in order)

1. **Phase A — No-ETF constraint** (1-2 days). Remove ETF suggestions from
   market-learning prompts and adaptive-trading. Strengthen stock selection.
2. **Phase B — Sleeve framework** (1-2 weeks). Build `sleeves/` directory with
   the 3 default sleeves. PortfolioAggregator. Migrate engine to call
   `aggregator.run()` instead of generating signals directly. Per-sleeve P&L
   attribution.
3. **Phase C — Macro event layer** (1 week). Build `macro/events.py` with the
   daily brief + on-demand probe + black-swan detector. Investing.com scraper.
4. **Phase D — Hedge ratio calculator** (1 week). Build `risk/hedge.py` with
   all 3 methods. Wire into the daily brief and on-demand `/hedge` command.
5. **Phase E — Control plane** (1 week). Telegram commands. Kill switch.
   Status dashboard.
6. **Phase F — Vol-targeting + drawdown breakers** (1-2 weeks). Circuit breakers
   as auto-throttle (not auto-halt) — they reduce sizing and halt new entries,
   never force-trim the book.
7. **Phase G — Observability** (1 week). Prometheus metrics, structured alerts,
   `/risk` deep report.

Total: **6-8 weeks** for the full system. Each phase is independently shippable.

## What I'm proposing for this session

Based on the user's answers, the most aligned single deliverable is:

**Phase A + Phase D in one shot** — establish the no-ETF constraint and build
the hedge ratio calculator end-to-end (the math, the daily recommendation, the
Telegram `/hedge` command). This is ~2-3 days of work and gives the user a
concrete new capability (hedged book + macro analysis layer) without committing
to the full multi-sleeve rebuild.

The macro event layer (Phase C) can be a follow-up session — it's 1 week and
logically depends on the hedge calculator (because events *trigger* hedge
recommendations).

## Open questions for the user (before code)

1. **Sleeves — 3 or 4?** Momentum + Catalyst + Value (default), or also add
   MacroTilt (regime-driven directional bets)?
2. **Default hedge method** — beta-weighted SPY short, long SPY puts, or both
   (configurable per event)?
3. **What % of book to hedge by default?** Full neutralization (100%), 50%
   partial (typical fund manager default), or configurable per event?
4. **First session scope** — Phase A+D only (no-ETF + hedge calculator), or
   also include Phase C (macro event layer) in the same session?
