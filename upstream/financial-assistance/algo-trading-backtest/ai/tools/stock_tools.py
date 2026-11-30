"""
LLM-callable function tools exposing the trading system.

Adapts go-stock's tool ecosystem pattern:
- Each tool is a function with a JSON schema description
- Tools are grouped for context-efficient tool selection
- Output is JSON-serializable and size-managed

Tool Groups (mirrors go-stock's tool_groups.go):
    base           — Always available (info lookups)
    stock_analysis — Technical/fundamental analysis
    market         — Market-wide data, indices, sentiment
    risk           — Portfolio risk, position checks
    execution      — Order placement, position management
    screening      — Stock filtering/screening
    news           — News scraping
    debate         — Multi-agent debate
"""

import json
import os
import sys
import time
from datetime import datetime, timezone, date
from typing import Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))

from db.log_setup import get_logger

log = get_logger(__name__)

# Lazy import — only load MongoDB when tools that need it are called
def _get_mongo_collection(name: str):
    from db.mongo import get_collection
    return get_collection(name)

# ---------------------------------------------------------------------------
# Tool Group Classification (mirrors go-stock's tool_groups.go)
# ---------------------------------------------------------------------------

TOOL_GROUPS = {
    "base": {
        "keywords": ["code", "ticker", "symbol", "list", "time", "help", "what", "who", "status"],
        "description": "Basic lookups and info",
    },
    "stock_analysis": {
        "keywords": [
            "stock", "price", "kline", "candle", "chart", "technical", "ema", "rsi",
            "macd", "bollinger", "financial", "pe", "eps", "roe", "revenue", "profit",
            "margin", "growth", "valuation", "analyze", "analysis", "diagnose", "evaluate",
            "bull", "bear", "momentum", "trend", "support", "resistance",
        ],
        "description": "Stock price, technical, and fundamental analysis",
    },
    "market": {
        "keywords": [
            "market", "index", "sp500", "nasdaq", "dow", "sector", "sector strength",
            "macro", "gdp", "cpi", "fed", "interest rate", "inflation",
            "breadth", "vix", "fear greed", "sentiment overview",
        ],
        "description": "Market-wide data, indices, macro",
    },
    "risk": {
        "keywords": [
            "risk", "sharpe", "var", "drawdown", "correlation", "portfolio",
            "exposure", "heat", "position size", "circuit breaker", "allocation",
            "stop", "volatility", "beta",
        ],
        "description": "Portfolio risk and position sizing",
    },
    "execution": {
        "keywords": [
            "buy", "sell", "order", "execute", "position", "entry", "exit",
            "trade", "fill", "limit order", "market order", "cancel",
            "open", "close",
        ],
        "description": "Order placement and trade execution",
    },
    "screening": {
        "keywords": [
            "filter", "screen", "search", "find", "candidate", "scan", "pick",
            "top", "best", "worst", "ranking", "compare",
        ],
        "description": "Stock screening and filtering",
    },
    "news": {
        "keywords": [
            "news", "headline", "article", "rss", "yahoo finance", "scrape",
            "latest", "happening", "breaking",
        ],
        "description": "Financial news scraping",
    },
    "debate": {
        "keywords": [
            "debate", "committee", "warren buffett", "benjamin graham", "ray dalio",
            "ken griffin", "jim simons", "consensus", "vote", "dissent",
        ],
        "description": "Multi-agent debate overlay",
    },
}


def classify_question(question: str) -> list[str]:
    """Classify which tool groups a question needs.
    Returns list of group names to include (base is always included).
    """
    active = {"base"}
    lower = question.lower()
    for group, info in TOOL_GROUPS.items():
        if group == "base":
            continue
        for kw in info["keywords"]:
            if kw in lower:
                active.add(group)
                break

    # If only base matched, include stock_analysis and market by default
    if active == {"base"}:
        active.update({"stock_analysis", "market"})

    return sorted(active)


# ---------------------------------------------------------------------------
# Tool Definitions (OpenAI function-calling format)
# ---------------------------------------------------------------------------

def _make_tool(name: str, description: str, parameters: dict, group: str = "base") -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": parameters, "required": list(parameters.keys())},
        },
        "_group": group,
    }


ALL_TOOLS = [
    # --- Base tools ---
    _make_tool(
        "get_current_time",
        "Get the current date and time in UTC and Eastern US timezone.",
        {"dummy": {"type": "string", "description": "ignored, pass empty string"}},
        "base",
    ),
    _make_tool(
        "list_positions",
        "List all current open positions in the portfolio, including ticker, quantity, entry price, unrealized P&L.",
        {"dummy": {"type": "string", "description": "ignored, pass empty string"}},
        "base",
    ),
    _make_tool(
        "get_account_summary",
        "Get account summary: equity, buying power, cash, daily P&L.",
        {"dummy": {"type": "string", "description": "ignored, pass empty string"}},
        "base",
    ),

    # --- Stock Analysis tools ---
    _make_tool(
        "get_stock_technicals",
        "Get full technical analysis for a ticker: EMA/RSI/MACD/Volume scores, price vs MA levels, regime (trending/ranging), support/resistance levels.",
        {"ticker": {"type": "string", "description": "Stock ticker symbol (e.g. AAPL, NVDA)"}},
        "stock_analysis",
    ),
    _make_tool(
        "get_stock_fundamentals",
        "Get fundamental data for a ticker from the stock analyst database: composite score, PE, revenue growth, margins, ROE, debt ratios.",
        {"ticker": {"type": "string", "description": "Stock ticker symbol"}},
        "stock_analysis",
    ),
    _make_tool(
        "get_signal_score",
        "Get the full signal pipeline score for a ticker: technical + fundamental + news sentiment → composite score and BUY/HOLD/SELL decision.",
        {"ticker": {"type": "string", "description": "Stock ticker symbol"}},
        "stock_analysis",
    ),

    # --- Market tools ---
    _make_tool(
        "get_market_sentiment",
        "Get overall market sentiment: VIX level, CNN Fear & Greed, sector tailwinds/headwinds from market-learning memory.",
        {"dummy": {"type": "string", "description": "ignored, pass empty string"}},
        "market",
    ),
    _make_tool(
        "get_sector_analysis",
        "Get sector-level analysis: which sectors have tailwinds vs headwinds, sector rotation signals.",
        {"dummy": {"type": "string", "description": "ignored, pass empty string"}},
        "market",
    ),

    # --- Risk tools ---
    _make_tool(
        "get_portfolio_risk",
        "Get portfolio risk metrics: Sharpe ratio, VaR (95%), max drawdown, sector correlation, current heat level.",
        {"dummy": {"type": "string", "description": "ignored, pass empty string"}},
        "risk",
    ),
    _make_tool(
        "check_position_size",
        "Check if a position size would violate risk rules: 5% equity cap, total heat, circuit breaker status.",
        {"ticker": {"type": "string", "description": "Stock ticker"}, "target_pct": {"type": "number", "description": "Target position size as % of equity (e.g. 5.0 for 5%)"}},
        "risk",
    ),

    # --- Execution tools ---
    _make_tool(
        "place_paper_trade",
        "Place a paper trade order via Alpaca. Returns order ID and status.",
        {
            "ticker": {"type": "string", "description": "Stock ticker symbol"},
            "side": {"type": "string", "enum": ["buy", "sell"], "description": "Buy or sell"},
            "qty": {"type": "integer", "description": "Number of shares"},
            "order_type": {"type": "string", "enum": ["market", "limit"], "description": "Order type"},
            "limit_price": {"type": "number", "description": "Limit price (required for limit orders)"},
            "stop_loss": {"type": "number", "description": "Optional stop loss price"},
            "take_profit": {"type": "number", "description": "Optional take profit price"},
        },
        "execution",
    ),

    # --- Screening tools ---
    _make_tool(
        "screen_stocks",
        "Screen stocks from the candidates database. Filter by minimum fundamental score, sector, market cap.",
        {
            "min_fund_score": {"type": "number", "description": "Minimum fundamental score (0-100)"},
            "sector": {"type": "string", "description": "Sector filter (e.g. Technology, Healthcare) or 'all'"},
            "limit": {"type": "integer", "description": "Max results to return (default 10)"},
        },
        "screening",
    ),

    # --- News tools ---
    _make_tool(
        "scrape_news",
        "Scrape the latest financial news from Yahoo Finance RSS feeds. Optionally filter by ticker.",
        {
            "tickers": {"type": "string", "description": "Comma-separated tickers to filter (optional, empty for all)"},
            "limit": {"type": "integer", "description": "Max headlines to return (default 10)"},
        },
        "news",
    ),

    # --- Debate tools ---
    _make_tool(
        "run_debate",
        "Run the multi-agent debate overlay (Buffett, Graham, Dalio, Griffin, Simons) for a trade signal. Returns consensus vote and dissent level.",
        {"ticker": {"type": "string", "description": "Stock ticker symbol"}},
        "debate",
    ),

    # --- Hedge tools ---
    _make_tool(
        "compute_hedge_recommendation",
        "Compute a hedge ratio for the current portfolio. Returns the notional / shares to short on SPY (or per-sector ETF) to neutralize book beta. Method 'spy_short' = beta-weighted SPY short; 'sector' = per-sector ETF shorts. hedge_pct is the fraction of book beta to neutralize (0.5 = 50% partial hedge, the typical fund-manager default).",
        {
            "method": {"type": "string", "description": "'spy_short' (default) or 'sector'"},
            "hedge_pct": {"type": "number", "description": "Fraction of book beta to hedge (0-1, default 0.5)"},
        },
        "risk",
    ),
]


def filter_tools_by_groups(groups: list[str]) -> list[dict]:
    """Filter tools to only those belonging to active groups."""
    active = set(groups)
    return [t for t in ALL_TOOLS if t.get("_group", "base") in active]


# ---------------------------------------------------------------------------
# Tool Implementations
# ---------------------------------------------------------------------------

def execute_tool(name: str, args: dict) -> str:
    """Execute a tool function and return JSON result string."""
    try:
        result = _tool_dispatch(name, args)
        # Truncate very long results
        result_str = json.dumps(result, default=str)
        if len(result_str) > 8000:
            result_str = result_str[:8000] + f'\n...(truncated, {len(result_str)} total chars)'
        return result_str
    except Exception as e:
        log.error(f"Tool {name} failed: {e}")
        return json.dumps({"error": str(e)})


def _tool_dispatch(name: str, args: dict) -> dict:
    """Dispatch to the correct tool implementation."""
    dummy = args.get("dummy", "")

    if name == "get_current_time":
        now = datetime.now(timezone.utc)
        return {
            "utc": now.isoformat(),
            "eastern": now.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z"),
            "market_status": "closed" if now.weekday() >= 5 else "open" if 9 <= now.astimezone().hour < 16 else "closed",
        }

    elif name == "list_positions":
        return _list_positions_impl()

    elif name == "get_account_summary":
        return _account_summary_impl()

    elif name == "get_stock_technicals":
        return _technical_impl(args["ticker"])

    elif name == "get_stock_fundamentals":
        return _fundamental_impl(args["ticker"])

    elif name == "get_signal_score":
        return _signal_impl(args["ticker"])

    elif name == "get_market_sentiment":
        return _market_sentiment_impl()

    elif name == "get_sector_analysis":
        return _sector_analysis_impl()

    elif name == "get_portfolio_risk":
        return _portfolio_risk_impl()

    elif name == "check_position_size":
        return _position_size_impl(args["ticker"], args.get("target_pct", 5.0))

    elif name == "place_paper_trade":
        return _place_trade_impl(args)

    elif name == "screen_stocks":
        return _screen_impl(args.get("min_fund_score", 60), args.get("sector", "all"), args.get("limit", 10))

    elif name == "scrape_news":
        tickers_str = args.get("tickers", "")
        tickers_list = [t.strip().upper() for t in tickers_str.split(",") if t.strip()] if tickers_str else None
        return _news_impl(tickers_list, args.get("limit", 10))

    elif name == "run_debate":
        return _debate_impl(args["ticker"])

    elif name == "compute_hedge_recommendation":
        return _hedge_impl(
            method=args.get("method", "spy_short"),
            hedge_pct=args.get("hedge_pct", 0.5),
        )

    else:
        return {"error": f"Unknown tool: {name}"}


# ── Implementations ──────────────────────────────────────────

def _list_positions_impl() -> dict:
    """Get open positions from Alpaca."""
    try:
        from execution.risk import get_trading_client
        client = get_trading_client()
        positions = client.get_all_positions()
        result = []
        for p in positions:
            # Fractional shares (e.g., DRIP reinvestments) need float, not int
            try:
                qty = int(float(p.qty))
            except (ValueError, TypeError):
                qty = float(p.qty)
            result.append({
                "ticker": p.symbol,
                "qty": qty,
                "entry_price": float(p.avg_entry_price),
                "current_price": float(p.current_price),
                "unrealized_pl": float(p.unrealized_pl),
                "unrealized_plpc": float(p.unrealized_plpc) * 100,
                "market_value": float(p.market_value),
            })
        return {"positions": result, "count": len(result)}
    except Exception as e:
        return {"error": str(e), "positions": []}


def _account_summary_impl() -> dict:
    """Get account summary from Alpaca."""
    try:
        from execution.risk import get_account
        acct = get_account()
        daily_pnl = acct["equity"] - acct["last_equity"]
        return {
            "equity": round(acct["equity"], 2),
            "buying_power": round(acct["buying_power"], 2),
            "cash": round(acct["portfolio_value"], 2),
            "daily_pnl": round(daily_pnl, 2),
            "daily_pnl_pct": round(daily_pnl / acct["last_equity"] * 100, 2) if acct["last_equity"] else 0,
        }
    except Exception as e:
        return {"error": str(e)}


def _technical_impl(ticker: str) -> dict:
    """Get technical analysis for a ticker."""
    try:
        from signals.technical import calc_technical_score
        result = calc_technical_score(ticker)
        if result.get("error"):
            return {"ticker": ticker, "error": result["error"]}
        return {
            "ticker": ticker,
            "score": round(result.get("score", 0), 3),
            "ema_score": round(result.get("ema_score", 0), 3),
            "rsi_score": round(result.get("rsi_score", 0), 3),
            "macd_score": round(result.get("macd_score", 0), 3),
            "volume_score": round(result.get("volume_score", 0), 3),
            "regime": result.get("regime", "unknown"),
            "support_level": round(result.get("support_level", 0), 2) if result.get("support_level") else None,
            "resistance_level": round(result.get("resistance_level", 0), 2) if result.get("resistance_level") else None,
        }
    except Exception as e:
        return {"ticker": ticker, "error": str(e)}


def _fundamental_impl(ticker: str) -> dict:
    """Get fundamental data from MongoDB stock analyst collection."""
    try:
        collection = _get_mongo_collection("stock_analyst")
        doc = collection.find_one({"ticker": ticker.upper()}, {
            "_id": 0, "ticker": 1, "name": 1, "sector": 1,
            "fundamental_score": 1, "pe_ratio": 1, "revenue_growth": 1,
            "profit_margin": 1, "roe": 1, "debt_to_equity": 1,
            "market_cap": 1, "recommendation": 1,
        })
        if doc:
            return doc
        return {"ticker": ticker, "error": "Not found in stock analyst database"}
    except Exception as e:
        return {"ticker": ticker, "error": str(e)}


def _signal_impl(ticker: str) -> dict:
    """Run full signal pipeline for a ticker."""
    try:
        from signals.engine import process_candidate
        collection = _get_mongo_collection("stock_analyst")
        doc = collection.find_one({"ticker": ticker.upper()})
        if not doc:
            return {"ticker": ticker, "error": "Not in candidate database"}

        candidate = {
            "ticker": ticker.upper(),
            "fundamental_score": doc.get("fundamental_score", 0),
        }

        run_id = f"ai-tool-{int(time.time())}"
        signal = process_candidate(candidate, run_id)

        if signal is None:
            return {"ticker": ticker, "decision": "HOLD", "reason": "Signal below threshold or skipped"}

        return {
            "ticker": ticker,
            "decision": signal.get("decision", "HOLD"),
            "composite_score": round(signal.get("final_score", 0), 3),
            "tech_score": round(signal.get("tech_score", 0), 3),
            "fund_score": round(signal.get("fund_score", 0), 3),
            "news_score": round(signal.get("news_score", 0), 3),
            "order_type": signal.get("order_type", "limit"),
        }
    except Exception as e:
        return {"ticker": ticker, "error": str(e)}


def _market_sentiment_impl() -> dict:
    """Read market sentiment from market-learning memory."""
    try:
        repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
        ml_path = os.path.join(repo_root, "memory", "market-learning", "memory.md")
        with open(ml_path) as f:
            content = f.read()

        # Extract recent sector tailwinds/headwinds
        tailwinds = []
        headwinds = []
        for line in content.split("\n"):
            if "Sector Tailwinds:" in line:
                tailwinds.append(line.split("Sector Tailwinds:")[-1].strip())
            if "Sector Headwinds:" in line:
                headwinds.append(line.split("Sector Headwinds:")[-1].strip())

        # Get last few strategic insights
        insights = []
        for line in content.split("\n"):
            if line.startswith("* **") and "—" in line:
                insights.append(line)

        return {
            "recent_tailwinds": tailwinds[-3:] if tailwinds else [],
            "recent_headwinds": headwinds[-3:] if headwinds else [],
            "recent_insights": insights[-3:] if insights else [],
        }
    except Exception as e:
        return {"error": str(e)}


def _sector_analysis_impl() -> dict:
    """Aggregate sector analysis from market-learning."""
    return _market_sentiment_impl()  # Same source for now


def _portfolio_risk_impl() -> dict:
    """Get portfolio risk metrics."""
    try:
        from execution.risk import get_account, check_circuit_breaker
        from execution.strategy_version import (
            get_live_max_portfolio_heat, get_live_risk_per_trade, get_live_vix_threshold,
        )
        acct = get_account()
        ok, msg = check_circuit_breaker(acct)
        return {
            "equity": round(acct["equity"], 2),
            "daily_pnl": round(acct["equity"] - acct["last_equity"], 2),
            "circuit_breaker": "OK" if ok else msg,
            "max_heat": get_live_max_portfolio_heat(),
            "risk_per_trade": get_live_risk_per_trade(),
            "vix_threshold": get_live_vix_threshold(),
        }
    except Exception as e:
        return {"error": str(e)}


def _position_size_impl(ticker: str, target_pct: float) -> dict:
    """Check if a position size is within risk limits."""
    try:
        from execution.risk import get_account, check_circuit_breaker
        acct = get_account()
        ok, msg = check_circuit_breaker(acct)

        if not ok:
            return {"allowed": False, "reason": msg}

        equity = acct["equity"]
        max_size = equity * float(os.getenv("MAX_PORTFOLIO_HEAT", "0.10"))
        target_size = equity * (target_pct / 100.0)

        if target_size > max_size:
            return {"allowed": False, "reason": f"Target ${target_size:,.0f} exceeds max position size ${max_size:,.0f}"}

        # Check existing positions count
        from execution.risk import get_trading_client
        client = get_trading_client()
        positions = client.get_all_positions()
        if len(positions) >= 10:
            return {"allowed": False, "reason": f"Already have {len(positions)} positions (max 10)"}

        # Check if we already hold this ticker
        for p in positions:
            if p.symbol.upper() == ticker.upper():
                current_pct = float(p.market_value) / equity * 100
                return {"allowed": False, "reason": f"Already holding {ticker} at {current_pct:.1f}% of equity"}

        return {"allowed": True, "target_amount": round(target_size, 2), "max_allowed": round(max_size, 2)}
    except Exception as e:
        return {"allowed": False, "reason": str(e)}


def _place_trade_impl(args: dict) -> dict:
    """Place a paper trade order."""
    try:
        from execution.orders import place_order
        order = place_order(
            ticker=args["ticker"].upper(),
            side=args["side"],
            qty=int(args["qty"]),
            order_type=args.get("order_type", "market"),
            limit_price=args.get("limit_price"),
            stop_loss=args.get("stop_loss"),
            take_profit=args.get("take_profit"),
        )
        return {"status": "submitted", "order_id": order.id, "ticker": args["ticker"], "side": args["side"], "qty": args["qty"]}
    except Exception as e:
        return {"status": "failed", "error": str(e)}


def _screen_impl(min_fund_score: float, sector: str = "all", limit: int = 10) -> dict:
    """Screen stocks from candidate database."""
    try:
        collection = _get_mongo_collection("stock_analyst")
        query = {"fundamental_score": {"$gte": min_fund_score}}
        if sector and sector.lower() != "all":
            query["sector"] = sector

        cursor = collection.find(query, {
            "_id": 0, "ticker": 1, "name": 1, "sector": 1,
            "fundamental_score": 1, "pe_ratio": 1, "revenue_growth": 1, "recommendation": 1,
        }).sort("fundamental_score", -1).limit(limit)

        results = list(cursor)
        return {"candidates": results, "count": len(results), "min_score": min_fund_score}
    except Exception as e:
        return {"error": str(e), "candidates": []}


def _news_impl(tickers: Optional[list], limit: int) -> dict:
    """Scrape Yahoo Finance news."""
    try:
        from data.news_scraper import scrape_all
        entries = scrape_all(tickers=tickers)
        headlines = []
        for e in entries[:limit]:
            headlines.append({
                "title": e["title"],
                "category": e["category"],
                "sentiment": e["sentiment_hint"],
                "tickers": e["tickers"][:3],
                "published": e["published"][:19],
            })
        return {"headlines": headlines, "count": len(headlines)}
    except Exception as e:
        return {"error": str(e), "headlines": []}


def _debate_impl(ticker: str) -> dict:
    """Run multi-agent debate for a ticker."""
    try:
        from signals.agents.debate import run_debate
        # Create a minimal signal context
        signal = {
            "ticker": ticker.upper(),
            "decision": "BUY",
            "final_score": 0.5,
        }
        result = run_debate(ticker=ticker.upper(), signal=signal)
        if result is None:
            return {"ticker": ticker, "error": "Debate returned no result"}
        return {
            "ticker": ticker,
            "consensus": result.get("consensus", {}),
            "dissent_level": result.get("dissent_level", "UNKNOWN"),
            "votes": result.get("votes", {}),
            "risk_flags": result.get("risk_flags", []),
        }
    except Exception as e:
        return {"ticker": ticker, "error": str(e)}


def _hedge_impl(method: str, hedge_pct: float) -> dict:
    """Compute a hedge recommendation for the current portfolio.

    Returns a dict with method, hedge_pct, book state, and per-leg
    notional/share counts. The Telegram bot formats this as a message
    and (optionally) executes the recommendation.
    """
    try:
        from risk.hedge import compute_hedge
        if method not in ("spy_short", "sector"):
            return {"error": f"unknown method {method!r}; use 'spy_short' or 'sector'"}
        if not 0.0 <= hedge_pct <= 2.0:
            return {"error": f"hedge_pct must be in [0, 2], got {hedge_pct}"}

        rec = compute_hedge(method=method, hedge_pct=hedge_pct)
        return {
            "method": rec.method,
            "hedge_pct": rec.hedge_pct,
            "book_market_value": rec.book_market_value,
            "book_beta_dollar": rec.book_beta_dollar,
            "book_beta_weighted": rec.book_beta_weighted,
            "net_book_beta_after": rec.net_book_beta_after,
            "estimated_cost": rec.estimated_cost,
            "legs": [
                {
                    "instrument": leg.instrument,
                    "notional": leg.notional,
                    "shares": leg.shares,
                    "beta": leg.beta,
                    "rationale": leg.rationale,
                }
                for leg in rec.legs
            ],
            "notes": rec.notes,
        }
    except Exception as e:
        return {"error": str(e), "method": method, "hedge_pct": hedge_pct}
