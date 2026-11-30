"""Per-symbol strategy configuration for the long-history daily evaluator.

Every parameter below is ported **faithfully** from the live Pine file named in
``source_pine``. The daily evaluator (``evaluator.py``) runs the *same* S&R
consolidation-zone-breakout rules as the live Pine strategies, just on daily
bars instead of M1/H1. Parameters that are intraday-only (trading session) are
recorded here for traceability but are no-ops on daily bars (a daily bar spans
the whole session); that adaptation is documented in the verdict memory doc.

The 5 live strategies are all the SAME underlying S&R zone-breakout strategy
with different tuned parameters per symbol. One parameterized evaluator covers
all five.

Symbol -> yfinance ticker mapping (architecture B3):
    XAUUSD  -> GC=F        (gold futures)
    WTI     -> CL=F        (WTI crude futures)
    SPX500  -> ^GSPC       (S&P 500 cash index; ES=F used as fallback in data.py)
    USDINDEX-> DX-Y.NYB    (DXY)
    BTCUSD  -> BTC-USD     (bitcoin)
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Optional


@dataclass(frozen=True)
class StrategyConfig:
    symbol: str                 # internal name (XAUUSD, WTI, SPX500, USDINDEX, BTCUSD)
    yfinance_ticker: str        # primary yfinance symbol
    yfinance_fallback: Optional[str]  # secondary ticker if primary 4xx/empty
    source_pine: str            # live Pine file the rules were ported from
    # --- Zone detection (GRP1) ---
    lookback: int
    buckets: int
    merge: int
    active_pct: float
    max_zone_w: int
    # --- Signals (GRP4) ---
    min_signal: int
    min_consol: int
    confirm_bars: int
    bo_margin: float
    min_break_pct: float
    # --- Strategy (GRP5) ---
    trade_long: bool
    trade_short: bool
    min_tp_pct: float
    use_fb: bool
    fb_bars: int
    min_sl_ticks: int
    min_rr: float
    # --- Friction (per contract / percent) ---
    commission_type: str        # "cash_per_contract" | "percent"
    commission_value: float
    # --- Tick size for min_sl_ticks -> price conversion (live broker mintick) ---
    tick_size: float
    # --- Optional fields (with defaults) ---
    # Zone strength tiers (GRP2)
    weak_min: int = 5
    medium_min: int = 15
    strong_min: int = 50
    major_min: int = 150
    cooldown: int = 3
    session: str = ""           # intraday-only; no-op on daily bars

    @property
    def min_sl_price(self) -> float:
        """min_sl expressed in price units (ticks * tick_size)."""
        return self.min_sl_ticks * self.tick_size


# ---------------------------------------------------------------------------
# Live configs — ported from signal-api/strategy/*.pine (sha256-stable; the
# harness never edits these files). See VAL-MT4-014.
# ---------------------------------------------------------------------------

STRATEGIES: dict[str, StrategyConfig] = {
    "XAUUSD": StrategyConfig(
        symbol="XAUUSD", yfinance_ticker="GC=F", yfinance_fallback=None,
        source_pine="XAUUSD_v2026-05-22-recalibrated.pine",
        lookback=200, buckets=150, merge=2, active_pct=40.0, max_zone_w=15,
        min_signal=15, min_consol=2, confirm_bars=3, bo_margin=0.3,
        min_break_pct=0.12, cooldown=3,
        trade_long=True, trade_short=False, min_tp_pct=0.20,
        use_fb=True, fb_bars=3, min_sl_ticks=2000, min_rr=2.0, session="",
        commission_type="cash_per_contract", commission_value=2.05,
        tick_size=0.01,
    ),
    "WTI": StrategyConfig(
        symbol="WTI", yfinance_ticker="CL=F", yfinance_fallback=None,
        source_pine="WTI_v2026-08-14-overlap-session.pine",
        lookback=500, buckets=150, merge=0, active_pct=30.0, max_zone_w=7,
        min_signal=15, min_consol=2, confirm_bars=2, bo_margin=0.3,
        min_break_pct=0.10, cooldown=3,
        trade_long=False, trade_short=True, min_tp_pct=0.25,
        use_fb=True, fb_bars=3, min_sl_ticks=600, min_rr=2.5,
        session="0300-1100",  # intraday London/NY-overlap; no-op on daily bars
        commission_type="percent", commission_value=0.04,
        tick_size=0.001,
    ),
    "SPX500": StrategyConfig(
        symbol="SPX500", yfinance_ticker="^GSPC", yfinance_fallback="ES=F",
        source_pine="SPX500_v2026-07-29-minsl-fix.pine",
        lookback=100, buckets=150, merge=0, active_pct=40.0, max_zone_w=7,
        min_signal=20, min_consol=1, confirm_bars=3, bo_margin=0.3,
        min_break_pct=0.08, cooldown=3,
        trade_long=True, trade_short=True, min_tp_pct=0.20,
        use_fb=False, fb_bars=3, min_sl_ticks=1200, min_rr=1.5, session="",
        commission_type="cash_per_contract", commission_value=2.05,
        tick_size=0.01,
    ),
    "USDINDEX": StrategyConfig(
        symbol="USDINDEX", yfinance_ticker="DX-Y.NYB", yfinance_fallback=None,
        source_pine="USDINDEX_v2026-06-27-h1.pine",
        lookback=100, buckets=150, merge=0, active_pct=30.0, max_zone_w=7,
        min_signal=15, min_consol=2, confirm_bars=3, bo_margin=0.3,
        min_break_pct=0.05, cooldown=3,
        trade_long=False, trade_short=True, min_tp_pct=0.30,
        use_fb=False, fb_bars=3, min_sl_ticks=20, min_rr=1.5, session="",
        commission_type="percent", commission_value=0.04,
        tick_size=0.001,
    ),
    "BTCUSD": StrategyConfig(
        symbol="BTCUSD", yfinance_ticker="BTC-USD", yfinance_fallback=None,
        source_pine="BTCUSD_v2026-05-28-h1.pine",
        lookback=100, buckets=150, merge=0, active_pct=30.0, max_zone_w=7,
        min_signal=15, min_consol=2, confirm_bars=3, bo_margin=0.3,
        min_break_pct=0.10, cooldown=3,
        trade_long=True, trade_short=True, min_tp_pct=0.70,
        use_fb=False, fb_bars=3, min_sl_ticks=12, min_rr=1.5, session="",
        commission_type="cash_per_contract", commission_value=10.0,
        tick_size=0.01,
    ),
}

# Canonical order for reports / iteration
SYMBOL_ORDER = ["XAUUSD", "WTI", "SPX500", "USDINDEX", "BTCUSD"]
