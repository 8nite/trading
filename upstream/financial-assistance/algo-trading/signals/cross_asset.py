"""Cross-Asset Context for Trade Analysis

Fetches a snapshot of cross-asset prices (commodities, forex, crypto, key rates)
to provide macro context for the multi-agent debate and sector rotation decisions.

Why: equity analysis in isolation misses the bigger picture. Gold/oil moves often
lead sector rotation; the dollar index drives multinational earnings; the yield
curve and VIX set the risk regime. All free, all via yfinance.

Inspired by OpenAlice's "Multi-asset" market data layer and FinceptTerminal's
"world macro context" panel.

Symbols tracked (all available free via yfinance):

  Commodities:
    GC=F     Gold futures          (risk-off barometer, USD hedge)
    SI=F     Silver futures        (industrial + monetary metal)
    CL=F     WTI Crude oil         (inflation proxy, energy sector)
    HG=F     Copper futures        (China growth proxy, industrials)

  Forex / USD:
    DX-Y.NYB  US Dollar Index      (inverse of risk assets)
    EURUSD=X  EUR/USD              (dollar strength gauge)

  Crypto:
    BTC-USD   Bitcoin              (risk appetite proxy)
    ETH-USD   Ethereum

  Rates / Volatility:
    ^TNX     10-Year Treasury yield  (long rates, growth expectations)
    ^FVX     5-Year Treasury yield
    ^TYX     30-Year Treasury yield
    ^VIX     CBOE Volatility Index  (equity fear gauge)

Cache: 60-minute TTL. All calls are best-effort with timeouts — failure of
cross-asset fetch must NEVER block the signal pipeline.

Usage:
    from signals.cross_asset import get_cross_asset_context
    ctx = get_cross_asset_context()
    print(ctx.summary_text)  # Human-readable one-paragraph summary
"""

import os
import sys
import logging
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone, timedelta
from typing import Optional

import yfinance as yf
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from db.log_setup import get_logger

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"), override=True)

log = get_logger(__name__)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

CACHE_TTL_MIN = int(os.getenv("CROSS_ASSET_CACHE_TTL_MIN", "60"))
FETCH_TIMEOUT_SEC = int(os.getenv("CROSS_ASSET_FETCH_TIMEOUT_SEC", "8"))
ENABLED = os.getenv("CROSS_ASSET_ENABLED", "true").lower() == "true"

# ---------------------------------------------------------------------------
# Symbol registry — each entry: (yfinance_symbol, display_name, category)
# ---------------------------------------------------------------------------

SYMBOL_REGISTRY: list[tuple[str, str, str]] = [
    # Commodities
    ("GC=F",    "Gold",                  "commodity"),
    ("SI=F",    "Silver",                "commodity"),
    ("CL=F",    "Crude Oil (WTI)",       "commodity"),
    ("HG=F",    "Copper",                "commodity"),
    # Forex / USD
    ("DX-Y.NYB","US Dollar Index (DXY)", "forex"),
    ("EURUSD=X","EUR/USD",               "forex"),
    # Crypto
    ("BTC-USD", "Bitcoin",               "crypto"),
    ("ETH-USD", "Ethereum",              "crypto"),
    # Rates
    ("^TNX",    "10Y Treasury Yield",    "rate"),
    ("^FVX",    "5Y Treasury Yield",     "rate"),
    ("^TYX",    "30Y Treasury Yield",    "rate"),
    ("^VIX",    "VIX (Volatility)",      "rate"),
]


@dataclass
class AssetSnapshot:
    """One cross-asset data point."""
    symbol: str
    name: str
    category: str
    price: float = 0.0
    change_1d_pct: Optional[float] = None
    change_5d_pct: Optional[float] = None
    change_1m_pct: Optional[float] = None
    error: Optional[str] = None


@dataclass
class CrossAssetContext:
    """Snapshot of all cross-asset data + a derived regime."""
    fetched_at: str = ""
    assets: list[AssetSnapshot] = field(default_factory=list)
    risk_regime: str = "NEUTRAL"   # RISK_ON / RISK_OFF / NEUTRAL
    dollar_regime: str = "STABLE"  # STRENGTHENING / WEAKENING / STABLE
    yield_curve_signal: str = "STEEP"  # STEEP / FLAT / INVERTED (from 10Y - 2Y proxy using 10Y - 5Y)
    summary_text: str = ""

    def to_dict(self) -> dict:
        return {
            "fetched_at": self.fetched_at,
            "assets": [asdict(a) for a in self.assets],
            "risk_regime": self.risk_regime,
            "dollar_regime": self.dollar_regime,
            "yield_curve_signal": self.yield_curve_signal,
            "summary_text": self.summary_text,
        }

    def get(self, symbol: str) -> Optional[AssetSnapshot]:
        for a in self.assets:
            if a.symbol == symbol:
                return a
        return None


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------

_cache: Optional[CrossAssetContext] = None
_last_fetch: Optional[datetime] = None


def _cache_is_fresh() -> bool:
    global _last_fetch
    if _cache is None or _last_fetch is None:
        return False
    age_min = (datetime.now(timezone.utc) - _last_fetch).total_seconds() / 60
    return age_min < CACHE_TTL_MIN


def _fetch_one(symbol: str, name: str, category: str) -> AssetSnapshot:
    """Fetch one symbol with timeout-safe retries. Returns AssetSnapshot with error on failure."""
    snap = AssetSnapshot(symbol=symbol, name=name, category=category)
    try:
        ticker = yf.Ticker(symbol)
        # 1-month daily history — enough for 1d/5d/1m change
        hist = ticker.history(period="1mo", timeout=FETCH_TIMEOUT_SEC)
        if hist is None or hist.empty or len(hist) < 2:
            snap.error = "no_data"
            return snap
        close = hist["Close"].dropna()
        if close.empty:
            snap.error = "no_close_data"
            return snap
        snap.price = round(float(close.iloc[-1]), 4)
        if len(close) >= 2:
            prev = float(close.iloc[-2])
            if prev > 0:
                snap.change_1d_pct = round((snap.price - prev) / prev * 100, 2)
        if len(close) >= 6:
            five_d = float(close.iloc[-6])
            if five_d > 0:
                snap.change_5d_pct = round((snap.price - five_d) / five_d * 100, 2)
        if len(close) >= 21:
            one_m = float(close.iloc[0])
            if one_m > 0:
                snap.change_1m_pct = round((snap.price - one_m) / one_m * 100, 2)
    except Exception as e:
        snap.error = f"{type(e).__name__}: {str(e)[:100]}"
        log.debug(f"Cross-asset fetch failed for {symbol}: {snap.error}")
    return snap


def _derive_regimes(ctx: CrossAssetContext) -> None:
    """Compute risk/dollar/yield-curve regime from raw assets."""
    # Risk regime — combine VIX, gold, equities-proxies (none here, use VIX + crypto)
    vix = ctx.get("^VIX")
    btc = ctx.get("BTC-USD")
    gold = ctx.get("GC=F")
    oil = ctx.get("CL=F")
    dxy = ctx.get("DX-Y.NYB")
    tnx = ctx.get("^TNX")
    fvx = ctx.get("^FVX")

    # Risk-off triggers: VIX > 25, BTC 1d < -3%, gold 1d > +2% (flight to safety)
    risk_off_signals = 0
    risk_on_signals = 0
    if vix and vix.price and vix.change_1d_pct is not None:
        if vix.price > 25 and vix.change_1d_pct > 5:
            risk_off_signals += 1
        elif vix.price < 18 and vix.change_1d_pct < -5:
            risk_on_signals += 1
    if btc and btc.change_1d_pct is not None:
        if btc.change_1d_pct < -3:
            risk_off_signals += 1
        elif btc.change_1d_pct > 3:
            risk_on_signals += 1
    if gold and gold.change_1d_pct is not None and gold.change_1d_pct > 2:
        risk_off_signals += 1
    if oil and oil.change_1d_pct is not None:
        if oil.change_1d_pct < -4:
            risk_off_signals += 1
        elif oil.change_1d_pct > 4:
            risk_on_signals += 1

    if risk_off_signals >= 2 and risk_off_signals > risk_on_signals:
        ctx.risk_regime = "RISK_OFF"
    elif risk_on_signals >= 2 and risk_on_signals > risk_off_signals:
        ctx.risk_regime = "RISK_ON"
    else:
        ctx.risk_regime = "NEUTRAL"

    # Dollar regime — 5-day change of DXY
    if dxy and dxy.change_5d_pct is not None:
        if dxy.change_5d_pct > 1.5:
            ctx.dollar_regime = "STRENGTHENING"
        elif dxy.change_5d_pct < -1.5:
            ctx.dollar_regime = "WEAKENING"
        else:
            ctx.dollar_regime = "STABLE"
    else:
        ctx.dollar_regime = "UNKNOWN"

    # Yield curve — use 10Y - 5Y as a 2Y proxy (we don't have ^IRX for 13W reliably everywhere)
    if tnx and fvx and tnx.price and fvx.price:
        spread = tnx.price - fvx.price
        if spread < 0:
            ctx.yield_curve_signal = "INVERTED"
        elif spread < 0.3:
            ctx.yield_curve_signal = "FLAT"
        else:
            ctx.yield_curve_signal = "STEEP"
    else:
        ctx.yield_curve_signal = "UNKNOWN"


def _build_summary(ctx: CrossAssetContext) -> str:
    """Build a one-paragraph human-readable summary for prompts and logs."""
    parts = [f"Cross-Asset Context ({ctx.fetched_at[:16]} UTC):"]
    parts.append(f"  Risk regime: {ctx.risk_regime}")
    parts.append(f"  Dollar: {ctx.dollar_regime} | Yield curve: {ctx.yield_curve_signal}")
    for a in ctx.assets:
        if a.error:
            continue
        changes = []
        if a.change_1d_pct is not None:
            changes.append(f"1d={a.change_1d_pct:+.1f}%")
        if a.change_5d_pct is not None:
            changes.append(f"5d={a.change_5d_pct:+.1f}%")
        change_str = " | ".join(changes) if changes else "no_change_data"
        parts.append(f"  {a.name:25s} {a.price:>10.2f}  ({change_str})")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def fetch_all(force: bool = False) -> CrossAssetContext:
    """Fetch all cross-asset data, with cache.

    Args:
        force: If True, bypass cache and re-fetch from yfinance.

    Returns:
        CrossAssetContext (never raises; errors are recorded per-asset).
    """
    global _cache, _last_fetch

    if not ENABLED:
        log.debug("Cross-asset fetch disabled (CROSS_ASSET_ENABLED=false)")
        return CrossAssetContext(fetched_at=datetime.now(timezone.utc).isoformat())

    if not force and _cache_is_fresh():
        log.debug(f"Using cached cross-asset data (age={((datetime.now(timezone.utc) - _last_fetch).total_seconds()/60):.0f}m)")
        return _cache

    log.info(f"Fetching {len(SYMBOL_REGISTRY)} cross-asset symbols via yfinance...")
    assets = [_fetch_one(s, n, c) for s, n, c in SYMBOL_REGISTRY]
    succeeded = sum(1 for a in assets if not a.error)

    ctx = CrossAssetContext(
        fetched_at=datetime.now(timezone.utc).isoformat(),
        assets=assets,
    )
    _derive_regimes(ctx)
    ctx.summary_text = _build_summary(ctx)

    _cache = ctx
    _last_fetch = datetime.now(timezone.utc)

    log.info(f"Cross-asset fetch: {succeeded}/{len(assets)} succeeded | risk={ctx.risk_regime} dollar={ctx.dollar_regime} curve={ctx.yield_curve_signal}")
    if succeeded < len(assets) // 2:
        log.warning(f"Cross-asset: only {succeeded}/{len(assets)} symbols succeeded — partial data")

    return ctx


def get_cross_asset_context(force: bool = False) -> CrossAssetContext:
    """Convenience wrapper — fetch_all with cache."""
    return fetch_all(force=force)


# ---------------------------------------------------------------------------
# Standalone test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    ctx = get_cross_asset_context(force=True)
    print(ctx.summary_text)
    print()
    print(f"Risk regime:      {ctx.risk_regime}")
    print(f"Dollar regime:    {ctx.dollar_regime}")
    print(f"Yield curve:      {ctx.yield_curve_signal}")
    print(f"\nAs dict (first 500 chars):")
    import json
    print(json.dumps(ctx.to_dict(), indent=2)[:500])
