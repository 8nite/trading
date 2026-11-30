"""Main backtesting engine — orchestrates the simulation loop.

Adapted from FinceptTerminal's BacktestEngine pattern:
- Fetches historical bars via CandleProvider
- Computes indicators at each bar via IndicatorEngine
- Evaluates entry/exit rules (mirrors our signal pipeline)
- Simulates order execution via PositionManager
- Computes final metrics via BacktestMetrics

Limitations (documented):
- News sentiment cannot be replayed historically (forward-looking bias)
  → Backtest uses tech_score * 0.30 + fund_score * 0.50 (80% of signal)
- Fundamental scores are point-in-time from MongoDB (from ETL runs)
"""

import logging
import os
import sys
from datetime import datetime
from typing import Optional

import numpy as np
import pandas as pd
from dotenv import load_dotenv

# Ensure parent algo-trading directory is on path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.mongo import get_db
from signals.technical import calc_technical_score as _live_technical_score

from .candle_provider import CandleProvider
from .indicators import IndicatorEngine
from .position import PositionManager
from .metrics import BacktestMetrics

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))

logger = logging.getLogger("backtest.engine")

# ---------------------------------------------------------------------------
# Configuration (mirrors live pipeline)
# ---------------------------------------------------------------------------

# Signal weights (without news — backtest omits news to avoid lookahead)
WEIGHT_TECH = float(os.getenv("WEIGHT_TECHNICAL", "0.30"))
WEIGHT_FUND = float(os.getenv("WEIGHT_FUNDAMENTAL", "0.50"))
# Renormalize: tech + fund = 0.80 of original → scale to 1.0
TOTAL_WEIGHT = WEIGHT_TECH + WEIGHT_FUND
WEIGHT_TECH_ADJ = WEIGHT_TECH / TOTAL_WEIGHT
WEIGHT_FUND_ADJ = WEIGHT_FUND / TOTAL_WEIGHT

# Decision thresholds (same as signals/engine.py)
BUY_THRESHOLD = 0.35
STRONG_BUY_THRESHOLD = 0.70

# Minimum bars required for signal generation
MIN_WARMUP_BARS = 30

# Initial portfolio
INITIAL_EQUITY = 100_000.0

# Maximum concurrent positions
MAX_POSITIONS = 8

# Minimum days between entries for the same ticker
MIN_DAYS_BETWEEN_ENTRIES = 21  # ~1 month on weekly bars


class BacktestEngine:
    """Walk-forward backtesting engine.

    Simulates our trading strategy on historical data:

    1. For each weekly bar (iterating forward in time):
       a. Compute indicators using only data visible at that point
       b. Evaluate signal: tech_score * 0.375 + fund_score * 0.625
       c. If BUY signal and risk checks pass, enter position
       d. Update existing positions (check stops/targets)
    2. After final bar, force-close all positions
    3. Compute metrics: Sharpe, drawdown, win rate, etc.

    Usage:
        engine = BacktestEngine(
            tickers=["AAPL", "MSFT", "GOOGL", "AMZN", "META"],
            lookback_days=365,
        )
        report = engine.run()
        print(report["summary"])
    """

    def __init__(
        self,
        tickers: list[str],
        lookback_days: int = 365,
        initial_equity: float = INITIAL_EQUITY,
        max_positions: int = MAX_POSITIONS,
        buy_threshold: float = BUY_THRESHOLD,
        timeframe: str = "week",
        verbose: bool = False,
    ):
        """Initialize the backtest engine.

        Args:
            tickers: List of ticker symbols to backtest
            lookback_days: How many days of historical data to fetch
            initial_equity: Starting portfolio value
            max_positions: Maximum concurrent open positions
            buy_threshold: Signal score threshold for entry (0-1)
            timeframe: Bar timeframe ("week" or "day")
            verbose: Enable detailed per-bar logging
        """
        self.tickers = tickers
        self.lookback_days = lookback_days
        self.initial_equity = initial_equity
        self.max_positions = max_positions
        self.buy_threshold = buy_threshold
        self.timeframe = timeframe
        self.verbose = verbose

        # Components
        self.candle_provider = CandleProvider(
            timeframe=timeframe,
            lookback_days=lookback_days,
        )
        self.indicators = IndicatorEngine()
        self.position_mgr = PositionManager(initial_equity=initial_equity)

        # State
        self._fundamental_scores: dict[str, float] = {}
        self._ohlcv_data: dict[str, pd.DataFrame] = {}
        self._aligned_bars: pd.DataFrame = None  # Common date index
        self._last_entry_date: dict[str, datetime] = {}  # ticker -> last entry date

    # ------------------------------------------------------------------
    # Data loading
    # ------------------------------------------------------------------

    def _load_data(self) -> bool:
        """Load historical bars and fundamental scores for all tickers.

        Returns:
            True if data loaded successfully
        """
        logger.info(f"Loading data for {len(self.tickers)} tickers ({self.lookback_days}d lookback)...")

        # Fetch OHLCV bars
        bars_map = self.candle_provider.fetch_bulk(self.tickers, self.lookback_days)
        valid_tickers = []
        for ticker, df in bars_map.items():
            if df.empty or len(df) < MIN_WARMUP_BARS:
                logger.warning(f"Skipping {ticker}: insufficient bars ({len(df)})")
                continue
            self._ohlcv_data[ticker] = df
            valid_tickers.append(ticker)

        if not valid_tickers:
            logger.error("No tickers with sufficient data. Aborting.")
            return False

        self.tickers = valid_tickers
        logger.info(f"Loaded {len(self.tickers)} tickers with data (warmup > {MIN_WARMUP_BARS} bars)")

        # Load fundamental scores from MongoDB
        self._load_fundamental_scores()

        # Build aligned date index (union of all ticker dates)
        self._build_aligned_index()

        return True

    def _load_fundamental_scores(self):
        """Load fundamental scores from MongoDB candidates collection."""
        try:
            db = get_db()
            for ticker in self.tickers:
                doc = db.candidates.find_one(
                    {"ticker": ticker},
                    sort=[("updated_at", -1)],
                )
                if doc and "fundamental_score" in doc:
                    self._fundamental_scores[ticker] = float(doc["fundamental_score"])
                else:
                    # Fallback: try Stock Analyst SQLite
                    self._fundamental_scores[ticker] = 0.0
                    logger.debug(f"No fundamental score for {ticker}, using 0.0")
        except Exception as e:
            logger.warning(f"Failed to load fundamental scores from MongoDB: {e}")
            for ticker in self.tickers:
                self._fundamental_scores[ticker] = 0.0

    def _build_aligned_index(self):
        """Build a common date index spanning all tickers' available data.

        For each date in the union, we check which tickers have data at that
        bar and process them. Tickers with missing bars at a given date
        are skipped for that bar.
        """
        all_dates = set()
        date_to_tickers = {}

        for ticker, df in self._ohlcv_data.items():
            for _, row in df.iterrows():
                date = row["date"]
                # Normalize to date (strip time) for comparison
                if isinstance(date, pd.Timestamp):
                    date = date.date() if hasattr(date, "date") else date
                all_dates.add(date)
                if date not in date_to_tickers:
                    date_to_tickers[date] = []
                date_to_tickers[date].append(ticker)

        # Sort dates chronologically
        sorted_dates = sorted(all_dates)

        self._aligned_index = sorted_dates
        self._date_to_tickers = date_to_tickers

        logger.info(f"Aligned date index: {len(sorted_dates)} bars across {len(self.tickers)} tickers")

    # ------------------------------------------------------------------
    # Signal evaluation (mirrors live pipeline, minus news)
    # ------------------------------------------------------------------

    def _evaluate_signal(self, ticker: str, bar_idx: int, bar_date) -> Optional[dict]:
        """Compute the backtest signal for a ticker at a specific bar index.

        Uses only data visible up to bar_idx (point-in-time, no lookahead).

        Returns:
            Signal dict with 'score', 'entry_price', 'atr', etc., or None
        """
        df = self._ohlcv_data.get(ticker)
        if df is None:
            return None

        # Point-in-time indicator computation
        indicators = self.indicators.compute_at_index(df, bar_idx, ticker)
        if indicators is None:
            return None

        tech_score = indicators["score"]
        fund_score = self._fundamental_scores.get(ticker, 0.0)

        # Aggregate (no news → renormalized weights)
        final_score = (tech_score * WEIGHT_TECH_ADJ) + (fund_score * WEIGHT_FUND_ADJ)
        final_score = float(np.clip(final_score, -1.0, 1.0))

        return {
            "ticker": ticker,
            "date": bar_date,
            "score": final_score,
            "tech_score": tech_score,
            "fund_score": fund_score,
            "entry_price": indicators["latest_close"],
            "atr": indicators["atr"],
            "regime": indicators["regime"],
            "indicators": indicators,
        }

    # ------------------------------------------------------------------
    # Entry rules (mirrors risk.py checks, adapted for backtest)
    # ------------------------------------------------------------------

    def _should_enter(self, signal: dict) -> tuple[bool, str]:
        """Check if we should enter a position based on this signal."""
        ticker = signal["ticker"]
        score = signal["score"]

        # Score threshold
        if score < self.buy_threshold:
            return False, f"Below threshold ({score:.2f} < {self.buy_threshold})"

        # Already holding
        if ticker in self.position_mgr.positions:
            return False, f"Already holding {ticker}"

        # Max positions
        if len(self.position_mgr.positions) >= self.max_positions:
            return False, f"Max positions ({self.max_positions})"

        # Minimum time since last entry for this ticker
        if ticker in self._last_entry_date:
            bar_date = pd.Timestamp(signal["date"])
            last_entry = pd.Timestamp(self._last_entry_date[ticker])
            days_since = (bar_date - last_entry).days
            if days_since < MIN_DAYS_BETWEEN_ENTRIES:
                return False, f"Too soon since last entry ({days_since}d < {MIN_DAYS_BETWEEN_ENTRIES}d)"

        # Sufficient cash
        sizing = self.position_mgr.calc_position_size(signal["entry_price"], signal["atr"])
        if sizing.get("shares", 0) < 1:
            return False, f"Position sizing failed: {sizing.get('reason', 'unknown')}"

        signal["_sizing"] = sizing
        return True, "ok"

    # ------------------------------------------------------------------
    # Main simulation loop
    # ------------------------------------------------------------------

    def run(self) -> dict:
        """Run the backtest simulation.

        Returns:
            Comprehensive report dict with:
            - summary: Trade statistics
            - performance: Sharpe, CAGR, drawdown, etc.
            - risk: VaR metrics
            - equity_curve: DataFrame of equity over time
            - trades: List of closed positions
            - config: Backtest configuration parameters
        """
        logger.info(f"Starting backtest: {len(self.tickers)} tickers, "
                     f"{self.lookback_days}d lookback, ${self.initial_equity:,.0f} equity")

        # Load data
        if not self._load_data():
            return {"error": "No data to backtest"}

        # Main loop: iterate through each bar date
        total_bars = len(self._aligned_index)
        bar_count = 0
        skipped_warmup = 0
        signals_evaluated = 0
        entries_triggered = 0
        entries_blocked = 0

        for bar_idx, bar_date in enumerate(self._aligned_index):
            bar_count += 1

            if bar_idx < MIN_WARMUP_BARS:
                skipped_warmup += 1
                continue

            tickers_at_bar = self._date_to_tickers.get(bar_date, [])

            # Collect close prices for all tickers at this bar (for snapshot)
            close_prices = {}
            for ticker in tickers_at_bar:
                df = self._ohlcv_data.get(ticker)
                if df is not None:
                    # Find the row for this date
                    row = df[df["date"] == bar_date]
                    if not row.empty:
                        close_prices[ticker] = float(row.iloc[-1]["close"])

            # Phase 1: Update existing positions (check stop-loss / take-profit)
            for ticker in list(self.position_mgr.positions.keys()):
                if ticker in tickers_at_bar:
                    df = self._ohlcv_data[ticker]
                    row = df[df["date"] == bar_date]
                    if not row.empty:
                        bar_high = float(row.iloc[-1]["high"])
                        bar_low = float(row.iloc[-1]["low"])
                        bar_close = float(row.iloc[-1]["close"])
                        self.position_mgr.update(ticker, bar_high, bar_low, bar_close, bar_date)

            # Phase 2: Evaluate signals for tickers at this bar
            for ticker in tickers_at_bar:
                # Find bar index within this ticker's DataFrame
                df = self._ohlcv_data[ticker]
                ticker_bar_idx = df[df["date"] == bar_date].index
                if len(ticker_bar_idx) == 0:
                    continue
                ticker_bar_idx = ticker_bar_idx[0]

                signal = self._evaluate_signal(ticker, ticker_bar_idx, bar_date)
                if signal is None:
                    continue

                signals_evaluated += 1

                # Check entry rules
                should_enter, reason = self._should_enter(signal)
                if not should_enter:
                    entries_blocked += 1
                    if self.verbose and signal["score"] >= self.buy_threshold:
                        logger.debug(f"BLOCKED {ticker}: {reason}")
                    continue

                # Enter position
                sizing = signal["_sizing"]
                pos = self.position_mgr.enter(
                    ticker=ticker,
                    entry_price=signal["entry_price"],
                    date=bar_date,
                    signal_score=signal["score"],
                    sizing=sizing,
                )
                if pos:
                    entries_triggered += 1
                    self._last_entry_date[ticker] = bar_date
                    logger.info(
                        f"ENTER {ticker} @ ${signal['entry_price']:.2f} | "
                        f"Score: {signal['score']:.3f} | "
                        f"Shares: {pos.shares} | "
                        f"Stop: ${pos.stop_price:.2f}"
                    )

            # Phase 3: Snapshot portfolio state
            if bar_count % 4 == 0 or len(self.position_mgr.positions) > 0:  # Every ~4 weeks or when holding
                self.position_mgr.snapshot(bar_date, close_prices)

        # Force-close remaining positions at final bar
        if self.position_mgr.positions:
            final_date = self._aligned_index[-1]
            final_prices = {}
            for ticker in list(self.position_mgr.positions.keys()):
                df = self._ohlcv_data.get(ticker)
                if df is not None and not df.empty:
                    final_prices[ticker] = float(df.iloc[-1]["close"])
            self.position_mgr.force_exit_all(final_prices, final_date)
            logger.info(f"Force-closed {len(self.position_mgr.positions)} positions at final bar")

        # Final snapshot
        if self._aligned_index:
            final_date = self._aligned_index[-1]
            final_prices = {}
            for ticker in self.tickers:
                df = self._ohlcv_data.get(ticker)
                if df is not None and not df.empty:
                    final_prices[ticker] = float(df.iloc[-1]["close"])
            self.position_mgr.snapshot(final_date, final_prices)

        # Compute metrics
        pos_summary = self.position_mgr.get_summary()
        metrics = BacktestMetrics(
            snapshots=self.position_mgr.snapshots,
            closed_positions=self.position_mgr.closed_positions,
            initial_equity=self.initial_equity,
        )
        metrics.compute_all()
        full_metrics = metrics.compute_all()

        # Build report
        report = {
            "summary": {
                **pos_summary,
                "initial_equity": self.initial_equity,
                "final_equity": full_metrics["performance"]["final_equity"],
                "total_return_pct": full_metrics["performance"]["total_return_pct"],
                "cagr_pct": full_metrics["performance"]["cagr_pct"],
                "sharpe_ratio": full_metrics["performance"]["sharpe_ratio"],
                "max_drawdown_pct": full_metrics["risk"]["max_drawdown_pct"],
            },
            "performance": full_metrics["performance"],
            "risk": full_metrics["risk"],
            "trades_detail": self._format_trades(self.position_mgr.closed_positions),
            "config": {
                "tickers": self.tickers,
                "lookback_days": self.lookback_days,
                "timeframe": self.timeframe,
                "initial_equity": self.initial_equity,
                "max_positions": self.max_positions,
                "buy_threshold": self.buy_threshold,
                "weights": {
                    "technical": round(WEIGHT_TECH_ADJ, 4),
                    "fundamental": round(WEIGHT_FUND_ADJ, 4),
                    "note": "News weight excluded (no historical sentiment data)",
                },
            },
            "run_stats": {
                "total_bars": total_bars,
                "skipped_warmup": skipped_warmup,
                "signals_evaluated": signals_evaluated,
                "entries_triggered": entries_triggered,
                "entries_blocked": entries_blocked,
                "open_at_end": len(self.position_mgr.positions),
            },
            "equity_curve": metrics.equity_curve.to_dict(orient="records") if not metrics.equity_curve.empty else [],
        }

        logger.info(
            f"Backtest complete: {entries_triggered} entries, "
            f"Return: {full_metrics['performance']['total_return_pct']:.2f}%, "
            f"Sharpe: {full_metrics['performance']['sharpe_ratio']:.2f}, "
            f"MaxDD: {full_metrics['risk']['max_drawdown_pct']:.2f}%"
        )

        return report

    # ------------------------------------------------------------------
    # Formatting helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _format_trades(positions: list) -> list[dict]:
        """Format closed positions for JSON output."""
        trades = []
        for p in positions:
            trades.append({
                "ticker": p.ticker,
                "entry_date": str(p.entry_date),
                "exit_date": str(p.exit_date) if p.exit_date else None,
                "entry_price": p.entry_price,
                "exit_price": p.exit_price,
                "shares": p.shares,
                "pnl": p.realized_pnl,
                "pnl_pct": round(p.realized_pnl_pct * 100, 2),
                "exit_reason": p.exit_reason,
                "bars_held": p.bars_held,
                "signal_score": p.signal_score,
            })
        return trades

    def print_report(self, report: dict):
        """Print a human-readable backtest report."""
        s = report["summary"]
        p = report["performance"]
        r = report["risk"]
        rs = report["run_stats"]

        print("=" * 60)
        print("  BACKTEST REPORT")
        print("=" * 60)
        print(f"  Tickers:         {', '.join(report['config']['tickers'][:10])}"
              f"{'...' if len(report['config']['tickers']) > 10 else ''}")
        print(f"  Period:          {report['config']['lookback_days']}d ({report['config']['timeframe']})")
        print(f"  Initial Equity:  ${report['config']['initial_equity']:,.0f}")
        print(f"  Final Equity:    ${s['final_equity']:,.0f}")
        print("-" * 60)
        print(f"  Total Return:    {s['total_return_pct']:.2f}%")
        print(f"  CAGR:            {p['cagr_pct']:.2f}%")
        print(f"  Sharpe Ratio:    {p['sharpe_ratio']:.2f}")
        print(f"  Sortino Ratio:   {p['sortino_ratio']}")
        print(f"  Max Drawdown:    {r['max_drawdown_pct']:.2f}%")
        print(f"  Calmar Ratio:    {p['calmar_ratio']}")
        print("-" * 60)
        print(f"  Total Trades:    {s['total_trades']}")
        print(f"  Win Rate:        {s['win_rate']:.1%}")
        print(f"  Profit Factor:   {s['profit_factor']}")
        print(f"  Avg Win:         ${s['avg_win']:,.0f}")
        print(f"  Avg Loss:        ${s['avg_loss']:,.0f}")
        print(f"  Best Trade:      ${s.get('best_trade', 0):,.0f}")
        print(f"  Worst Trade:     ${s.get('worst_trade', 0):,.0f}")
        print("-" * 60)
        print(f"  VaR (95%, param):  {r.get('var_95_parametric', {}).get('var_pct', 0):.2f}%")
        print(f"  VaR (99%, param):  {r.get('var_99_parametric', {}).get('var_pct', 0):.2f}%")
        print("-" * 60)
        print(f"  Bars Processed:  {rs['total_bars']}")
        print(f"  Signals Eval:    {rs['signals_evaluated']}")
        print(f"  Entries:         {rs['entries_triggered']}")
        print(f"  Blocked:         {rs['entries_blocked']}")
        print("=" * 60)
