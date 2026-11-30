"""
FundManager — Hedge Ratio Calculator.

When macro risk spikes (CPI surprise, FOMC shock, war, bank failure, oil shock),
a real fund manager does NOT dump the book. They HEDGE it.

This module computes the notional / contract count needed to neutralize market
beta (or sector-relative beta) on the current long book, and returns a
recommendation that the Telegram bot can present for execution.

Two methods are supported:

1. **Beta-weighted SPY short** — short SPY shares to neutralize book beta.
   - For each long position, compute 60-day beta vs SPY.
   - `position_beta_dollar = position.market_value × beta`
   - `total_book_beta_dollar = Σ position_beta_dollar`
   - `hedge_notional = total_book_beta_dollar × hedge_pct` (default 0.5 = 50%)
   - `hedge_shares = hedge_notional / SPY_price`

2. **Sector ETF short** — short the sector SPDR that matches the position's
   sector (XLE, XLF, XLK, etc.). Useful when the macro risk is sector-specific
   (e.g., oil spike → hedge energy longs, leaving tech longs unhedged).

The default `hedge_pct=0.5` is the typical fund-manager default: half-hedge
preserves upside while halving downside. Set to 1.0 for full neutralization.
"""

from __future__ import annotations

import logging
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Literal

import yfinance as yf

log = logging.getLogger("hedge")

# ── GICS sector → SPDR ETF map (the 11 GICS sectors) ───────────────────
SECTOR_ETF_MAP: dict[str, str] = {
    "Energy": "XLE",
    "Materials": "XLB",
    "Industrials": "XLI",
    "Consumer Discretionary": "XLY",
    "Consumer Staples": "XLP",
    "Health Care": "XLV",
    "Financials": "XLF",
    "Real Estate": "XLRE",
    "Information Technology": "XLK",
    "Communication Services": "XLC",
    "Utilities": "XLU",
}

# yfinance's sector names don't match GICS. Normalize them.
YF_TO_GICS_SECTOR: dict[str, str] = {
    "Basic Materials": "Materials",
    "Consumer Cyclical": "Consumer Discretionary",
    "Consumer Defensive": "Consumer Staples",
    "Financial Services": "Financials",
    "Healthcare": "Health Care",
    "Technology": "Information Technology",
    "Communication Services": "Communication Services",
    "Energy": "Energy",
    "Industrials": "Industrials",
    "Real Estate": "Real Estate",
    "Utilities": "Utilities",
}

# Reverse: ticker → sector name
ETF_TO_SECTOR: dict[str, str] = {v: k for k, v in SECTOR_ETF_MAP.items()}

# ── Alpaca client (for fetching positions + current price) ─────────────

APCA_DATA_BASE = "https://data.alpaca.markets"
APCA_TRADE_BASE = os.environ.get("APCA_API_BASE_URL", "https://paper-api.alpaca.markets/v2")


def _alpaca_get_trade(path: str) -> list[dict] | dict:
    """GET on the trade (paper/live) API."""
    url = f"{APCA_TRADE_BASE}{path}"
    req = urllib.request.Request(url, headers={
        "APCA-API-KEY-ID": os.environ["APCA_API_KEY_ID"],
        "APCA-API-SECRET-KEY": os.environ["APCA_API_SECRET_KEY"],
        "Accept": "application/json",
    })
    with urllib.request.urlopen(req) as resp:
        import json as _json
        return _json.loads(resp.read())


def _alpaca_get_data(path: str, params: dict) -> list[dict] | dict:
    """GET on the data API (price history)."""
    url = f"{APCA_DATA_BASE}{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={
        "APCA-API-KEY-ID": os.environ["APCA_API_KEY_ID"],
        "APCA-API-SECRET-KEY": os.environ["APCA_API_SECRET_KEY"],
        "Accept": "application/json",
    })
    with urllib.request.urlopen(req) as resp:
        import json as _json
        return _json.loads(resp.read())


# ── Data classes ───────────────────────────────────────────────────────


@dataclass
class PositionSnapshot:
    symbol: str
    qty: float
    market_value: float           # in dollars
    current_price: float
    sector: str | None = None     # GICS sector (from Alpaca asset, yfinance, or static map)
    beta: float | None = None     # 60-day beta vs SPY (filled in by compute_betas)
    beta_dollar: float = 0.0      # market_value × beta (filled in by compute_betas)


@dataclass
class HedgeLeg:
    instrument: str               # ticker to short (e.g., "SPY", "XLE")
    notional: float               # dollar notional of this hedge leg
    shares: int                   # whole shares to short (rounded down)
    beta: float | None = None     # only relevant for sector hedges
    rationale: str = ""


@dataclass
class HedgeRecommendation:
    method: Literal["spy_short", "sector"]
    hedge_pct: float              # 0.5 = 50% of book beta hedged
    book_market_value: float
    book_beta_dollar: float       # total book beta × market value
    book_beta_weighted: float     # portfolio beta (sum of betas × weights)
    legs: list[HedgeLeg] = field(default_factory=list)
    estimated_cost: float = 0.0   # short borrow fee, annualized
    notes: list[str] = field(default_factory=list)

    @property
    def net_book_beta_after(self) -> float:
        """Book beta-weighted minus the hedge's neutralizing effect."""
        if self.method == "spy_short":
            # Full SPY short reduces book beta by exactly hedge_pct × book_beta_weighted
            return self.book_beta_weighted * (1.0 - self.hedge_pct)
        # Sector hedge: rough approximation — assume each sector leg neutralizes
        # its portion of book beta in proportion to its share of book beta.
        return self.book_beta_weighted * 0.85  # notional-neutral, beta-imperfect

    def format_telegram(self) -> str:
        """Render the recommendation as a Telegram-friendly HTML message."""
        lines = [
            f"🛡 <b>FundManager — Hedge Recommendation</b>",
            f"<i>Method: {self.method}  |  Hedge: {self.hedge_pct:.0%} of book beta</i>",
            "",
            f"<b>Book state:</b>",
            f"Market value: <code>${self.book_market_value:,.2f}</code>",
            f"Portfolio beta (weighted): <code>{self.book_beta_weighted:.2f}</code>",
            f"Book beta-dollar: <code>${self.book_beta_dollar:,.2f}</code>",
            "",
            f"<b>Recommended hedge:</b>",
        ]
        for leg in self.legs:
            lines.append(
                f"  • Short <b>{leg.instrument}</b> — "
                f"<code>{leg.shares}</code> shares "
                f"(<code>${leg.notional:,.2f}</code>)"
            )
            if leg.rationale:
                lines.append(f"    <i>{leg.rationale}</i>")
        lines.append("")
        lines.append(
            f"<b>Result:</b> net book beta "
            f"<code>{self.book_beta_weighted:.2f}</code> → "
            f"<code>{self.net_book_beta_after:.2f}</code>"
        )
        if self.estimated_cost:
            lines.append(
                f"<b>Est. borrow cost:</b> <code>${self.estimated_cost:,.2f}/yr</code> "
                f"<i>(at 1% APR on short notional)</i>"
            )
        if self.notes:
            lines.append("")
            lines.append("<b>Notes:</b>")
            for n in self.notes:
                lines.append(f"  • {n}")
        lines.append("")
        lines.append(
            "<i>To execute: <code>/hedge buy</code>. To skip: <code>/hedge skip</code>.</i>"
        )
        return "\n".join(lines)


# ── Beta computation ───────────────────────────────────────────────────


def fetch_daily_returns(symbol: str, lookback_days: int = 90) -> list[float]:
    """Return daily log-returns for `symbol` over the last `lookback_days` days.

    Uses yfinance for simplicity (matches existing code style in
    signals/cross_asset.py). For a production hedge engine, swap to
    Alpaca's data API for lower latency.
    """
    ticker = yf.Ticker(symbol)
    hist = ticker.history(period=f"{lookback_days}d", interval="1d", auto_adjust=True)
    if hist is None or hist.empty or len(hist) < 5:
        return []
    closes = hist["Close"].dropna()
    if len(closes) < 2:
        return []
    # Simple returns (not log) — standard for beta regression
    return [float(closes.iloc[i] / closes.iloc[i - 1] - 1.0) for i in range(1, len(closes))]


def compute_beta(stock_returns: list[float], bench_returns: list[float]) -> float | None:
    """Compute beta via OLS regression of stock returns on bench returns.

    beta = cov(stock, bench) / var(bench)
    """
    n = min(len(stock_returns), len(bench_returns))
    if n < 10:
        return None
    xs = bench_returns[-n:]
    ys = stock_returns[-n:]
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    cov = sum((xs[i] - mean_x) * (ys[i] - mean_y) for i in range(n)) / n
    var = sum((xs[i] - mean_x) ** 2 for i in range(n)) / n
    if var <= 0:
        return None
    return cov / var


def compute_betas(
    positions: list[PositionSnapshot],
    lookback_days: int = 90,
) -> None:
    """Fill `beta` and `beta_dollar` for each position in-place.

    Also fetches SPY returns once and shares them across all positions.
    """
    spy_returns = fetch_daily_returns("SPY", lookback_days)
    if not spy_returns:
        log.warning("Could not fetch SPY returns; betas will remain unknown")
        return

    for pos in positions:
        try:
            stock_returns = fetch_daily_returns(pos.symbol, lookback_days)
            beta = compute_beta(stock_returns, spy_returns)
            if beta is not None:
                pos.beta = round(beta, 3)
                pos.beta_dollar = round(pos.market_value * beta, 2)
            else:
                pos.beta = None
                pos.beta_dollar = 0.0
        except Exception as exc:
            log.warning(f"Beta fetch failed for {pos.symbol}: {exc}")
            pos.beta = None
            pos.beta_dollar = 0.0


# ── Position fetching ──────────────────────────────────────────────────


# Static sector map for the 12 current paper-account positions (fallback when
# Alpaca/yfinance sector data is missing). Extend as needed.
_FALLBACK_SECTOR_MAP: dict[str, str] = {
    "ALSN": "Consumer Discretionary",
    "BIIB": "Health Care",
    "BLBD": "Industrials",
    "BMRN": "Health Care",
    "CALM": "Consumer Staples",
    "CRM": "Information Technology",
    "CRS": "Materials",
    "CVSA": "Consumer Staples",
    "DECK": "Consumer Discretionary",
    "FSS": "Industrials",
    "G": "Information Technology",
    "IDR": "Materials",
    "INGR": "Consumer Staples",
    "LRN": "Consumer Staples",
    "MPTI": "Information Technology",
    "NBIX": "Health Care",
    "NFG": "Energy",
    "NOV": "Energy",
    "NVDA": "Information Technology",
    "OPXS": "Industrials",
    "RMD": "Health Care",
    "SEIC": "Financials",
    "TDY": "Information Technology",
    "TGLS": "Materials",
    "USLM": "Materials",
    "ZBH": "Health Care",
}


def _get_sector(symbol: str) -> str | None:
    """Look up a GICS sector for `symbol` via yfinance; fall back to a static map.

    Returns a GICS sector name (e.g., "Information Technology") that maps
    directly to a SPDR ETF in SECTOR_ETF_MAP, or None if unmapped.
    """
    try:
        ticker = yf.Ticker(symbol)
        info = ticker.info or {}
        yf_sector = info.get("sector")
        if yf_sector and yf_sector != "Unknown":
            # Normalize yfinance sector name to GICS
            gics_sector = YF_TO_GICS_SECTOR.get(yf_sector, yf_sector)
            if gics_sector in SECTOR_ETF_MAP:
                return gics_sector
    except Exception:
        pass
    return _FALLBACK_SECTOR_MAP.get(symbol)


def fetch_current_positions() -> list[PositionSnapshot]:
    """Fetch current open positions from Alpaca."""
    raw = _alpaca_get_trade("/positions")
    if not isinstance(raw, list):
        return []
    positions: list[PositionSnapshot] = []
    for p in raw:
        try:
            symbol = p.get("symbol", "")
            qty = float(p.get("qty") or 0)
            market_value = float(p.get("market_value") or 0)
            current_price = float(p.get("current_price") or 0)
            positions.append(PositionSnapshot(
                symbol=symbol,
                qty=qty,
                market_value=market_value,
                current_price=current_price,
                sector=_get_sector(symbol),
            ))
        except Exception as exc:
            log.warning(f"Skipping malformed position: {exc}")
    return positions


# ── Hedge computation ──────────────────────────────────────────────────


def compute_spy_short_hedge(
    positions: list[PositionSnapshot],
    hedge_pct: float = 0.5,
) -> HedgeRecommendation:
    """Beta-weighted SPY short hedge.

    `hedge_pct=0.5` means we hedge 50% of book beta. Set to 1.0 for full
    market-neutral, 0.25 for a light hedge.
    """
    if not positions:
        return HedgeRecommendation(
            method="spy_short",
            hedge_pct=hedge_pct,
            book_market_value=0.0,
            book_beta_dollar=0.0,
            book_beta_weighted=0.0,
            notes=["No open positions to hedge."],
        )

    book_mv = sum(p.market_value for p in positions)
    book_beta_dollar = sum(p.beta_dollar for p in positions)
    # Portfolio beta = Σ (mv_i / book_mv × beta_i) — standard weighted definition
    book_beta_weighted = (
        sum(p.market_value * (p.beta or 0.0) for p in positions) / book_mv
        if book_mv > 0 else 0.0
    )

    # SPY price (use yfinance; we already loaded SPY returns above, but the
    # we need a fresh price for shares calc — fetch from yfinance snapshot)
    try:
        spy_price = float(yf.Ticker("SPY").history(period="1d")["Close"].iloc[-1])
    except Exception:
        spy_price = 0.0
        log.warning("Could not fetch SPY price; cannot compute shares")

    hedge_notional = book_beta_dollar * hedge_pct
    shares = int(hedge_notional // spy_price) if spy_price > 0 else 0
    actual_notional = shares * spy_price
    cost = actual_notional * 0.01  # rough 1% APR short borrow

    notes = []
    unknown_beta = [p.symbol for p in positions if p.beta is None]
    if unknown_beta:
        notes.append(
            f"Could not compute beta for: {', '.join(unknown_beta[:5])}"
            + (f" +{len(unknown_beta) - 5} more" if len(unknown_beta) > 5 else "")
            + " — those positions are excluded from the hedge."
        )
    if shares == 0 and hedge_notional > 0:
        notes.append(
            f"Hedge notional (${hedge_notional:,.2f}) below 1 SPY share (${spy_price:,.2f}) — "
            "either add capital or accept a smaller hedge."
        )

    return HedgeRecommendation(
        method="spy_short",
        hedge_pct=hedge_pct,
        book_market_value=round(book_mv, 2),
        book_beta_dollar=round(book_beta_dollar, 2),
        book_beta_weighted=round(book_beta_weighted, 3),
        legs=[HedgeLeg(
            instrument="SPY",
            notional=round(actual_notional, 2),
            shares=shares,
            beta=1.0,
            rationale=f"Neutralize {hedge_pct:.0%} of book beta via market index short",
        )],
        estimated_cost=round(cost, 2),
        notes=notes,
    )


def compute_sector_hedge(
    positions: list[PositionSnapshot],
    hedge_pct: float = 0.5,
) -> HedgeRecommendation:
    """Sector ETF short hedge.

    Groups positions by GICS sector, sums each sector's beta-dollar, then
    recommends shorting the matching SPDR ETF. Useful when the macro risk
    is sector-specific (e.g., oil spike → XLE short on energy longs, leaving
    other sectors unhedged).

    For positions whose sector has no ETF (none currently), they're left
    unhedged and a note is added.
    """
    if not positions:
        return HedgeRecommendation(
            method="sector",
            hedge_pct=hedge_pct,
            book_market_value=0.0,
            book_beta_dollar=0.0,
            book_beta_weighted=0.0,
            notes=["No open positions to hedge."],
        )

    # Group by sector
    by_sector: dict[str, list[PositionSnapshot]] = {}
    no_sector: list[PositionSnapshot] = []
    for p in positions:
        if p.sector and p.sector in SECTOR_ETF_MAP:
            by_sector.setdefault(p.sector, []).append(p)
        else:
            no_sector.append(p)

    book_mv = sum(p.market_value for p in positions)
    book_beta_dollar = sum(p.beta_dollar for p in positions)
    book_beta_weighted = (
        sum(p.market_value * (p.beta or 0.0) for p in positions) / book_mv
        if book_mv > 0 else 0.0
    )

    legs: list[HedgeLeg] = []
    notes: list[str] = []
    total_hedge = 0.0

    for sector, sec_positions in by_sector.items():
        etf = SECTOR_ETF_MAP[sector]
        sec_beta_dollar = sum(p.beta_dollar for p in sec_positions)
        sec_mv = sum(p.market_value for p in sec_positions)
        sec_beta_weighted = (
            sum(p.market_value * (p.beta or 0.0) for p in sec_positions) / sec_mv
            if sec_mv > 0 else 0.0
        )
        target_notional = sec_beta_dollar * hedge_pct
        # Get ETF price
        try:
            etf_price = float(yf.Ticker(etf).history(period="1d")["Close"].iloc[-1])
        except Exception:
            etf_price = 0.0
            notes.append(f"Could not fetch price for {etf} (sector: {sector}); skipping.")
            continue
        if etf_price <= 0 or target_notional < etf_price:
            continue
        shares = int(target_notional // etf_price)
        actual_notional = shares * etf_price
        total_hedge += actual_notional
        legs.append(HedgeLeg(
            instrument=etf,
            notional=round(actual_notional, 2),
            shares=shares,
            beta=sec_beta_weighted,
            rationale=(
                f"Hedge {sector} sector: "
                f"{len(sec_positions)} position(s), "
                f"beta-dollar ${sec_beta_dollar:,.0f}"
            ),
        ))

    if no_sector:
        symbols = ", ".join(p.symbol for p in no_sector[:5])
        notes.append(
            f"{len(no_sector)} position(s) have no sector mapping (e.g., {symbols}) — unhedged."
        )
    if not legs:
        notes.append("No sector ETFs had sufficient notional to hedge.")

    return HedgeRecommendation(
        method="sector",
        hedge_pct=hedge_pct,
        book_market_value=round(book_mv, 2),
        book_beta_dollar=round(book_beta_dollar, 2),
        book_beta_weighted=round(book_beta_weighted, 3),
        legs=legs,
        estimated_cost=round(total_hedge * 0.01, 2),  # rough 1% APR short borrow
        notes=notes,
    )


# ── Main entry point ───────────────────────────────────────────────────


def compute_hedge(
    method: Literal["spy_short", "sector"] = "spy_short",
    hedge_pct: float = 0.5,
) -> HedgeRecommendation:
    """Public entry: fetch positions, compute betas, return hedge recommendation.

    `hedge_pct` default 0.5 = 50% partial hedge (typical fund manager default).
    """
    if not 0.0 <= hedge_pct <= 2.0:
        raise ValueError(f"hedge_pct must be in [0, 2], got {hedge_pct}")

    positions = fetch_current_positions()
    if not positions:
        log.info("No open positions; returning empty hedge recommendation.")
        return HedgeRecommendation(
            method=method,
            hedge_pct=hedge_pct,
            book_market_value=0.0,
            book_beta_dollar=0.0,
            book_beta_weighted=0.0,
            notes=["No open positions."],
        )

    log.info(f"Fetched {len(positions)} positions; computing betas...")
    compute_betas(positions)
    n_with_beta = sum(1 for p in positions if p.beta is not None)
    log.info(f"Betas computed for {n_with_beta}/{len(positions)} positions.")

    try:
        from observability.metrics import metric_inc, metric_observe, metric_set
        t0 = time.time()
        if method == "spy_short":
            rec = compute_spy_short_hedge(positions, hedge_pct)
        elif method == "sector":
            rec = compute_sector_hedge(positions, hedge_pct)
        else:
            raise ValueError(f"Unknown method: {method}")
        latency_ms = (time.time() - t0) * 1000
        metric_observe("hedge_compute_latency_ms", latency_ms, labels={"method": method})
        metric_inc("hedge_recommendations", labels={"method": method})
        metric_set("hedge_last_beta_dollar", rec.book_beta_dollar)
        metric_set("hedge_last_book_mv", rec.book_market_value)
        return rec
    except ValueError:
        raise
    except Exception:
        # Re-raise but with metrics captured
        raise


# ── CLI ────────────────────────────────────────────────────────────────


if __name__ == "__main__":
    import argparse
    import json
    import sys

    parser = argparse.ArgumentParser(description="FundManager hedge ratio calculator")
    parser.add_argument(
        "--method", choices=["spy_short", "sector"], default="spy_short",
        help="Hedge method (default: spy_short)",
    )
    parser.add_argument(
        "--pct", type=float, default=0.5,
        help="Hedge aggressiveness: 0.5 = 50%% partial (default), 1.0 = full neutralization",
    )
    parser.add_argument(
        "--json", action="store_true", help="Output machine-readable JSON",
    )
    args = parser.parse_args()

    # Configure logging
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")

    try:
        rec = compute_hedge(method=args.method, hedge_pct=args.pct)
    except Exception as exc:
        print(f"❌ hedge computation failed: {exc}", file=sys.stderr)
        sys.exit(1)

    if args.json:
        print(json.dumps({
            "method": rec.method,
            "hedge_pct": rec.hedge_pct,
            "book_market_value": rec.book_market_value,
            "book_beta_dollar": rec.book_beta_dollar,
            "book_beta_weighted": rec.book_beta_weighted,
            "net_book_beta_after": rec.net_book_beta_after,
            "estimated_cost": rec.estimated_cost,
            "legs": [
                {
                    "instrument": l.instrument,
                    "notional": l.notional,
                    "shares": l.shares,
                    "beta": l.beta,
                    "rationale": l.rationale,
                }
                for l in rec.legs
            ],
            "notes": rec.notes,
        }, indent=2))
    else:
        print(rec.format_telegram())
