"""Position tracking and P&L simulation for backtesting.

Adapted from FinceptTerminal's PositionManager pattern:
- Tracks multiple concurrent positions through time
- Computes P&L at each bar (unrealized) and on exit (realized)
- Enforces position caps, stop-losses, and take-profits

Does NOT call any live API — pure simulation.
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

import numpy as np

logger = logging.getLogger("backtest.position")

# ---------------------------------------------------------------------------
# Configuration (mirrors execution/orders.py and execution/risk.py)
# ---------------------------------------------------------------------------

ATR_STOP_MULTIPLIER = 4.0     # stop = entry - (4 * ATR)
ATR_TARGET_MULTIPLIER = 6.0   # target = entry + (6 * ATR) -> 1.5:1 R/R
RISK_PER_TRADE = 0.025        # 2.5% equity risk per trade
MAX_POSITION_PCT = 0.05       # max 5% equity in any single position
COMMISSION_PER_TRADE = 0.0    # Paper trading, no commissions
SLIPPAGE_PCT = 0.001          # 0.1% slippage on fills


@dataclass
class Position:
    """A single simulated position."""
    ticker: str
    entry_date: datetime
    entry_price: float
    shares: int
    stop_price: float
    target_price: float
    entry_equity: float          # Account equity at entry
    position_value: float         # Market value at entry
    signal_score: float           # Signal that triggered entry

    # State tracking
    exit_date: Optional[datetime] = None
    exit_price: Optional[float] = None
    exit_reason: Optional[str] = None  # "stop_loss", "take_profit", "time_exit"
    realized_pnl: float = 0.0
    realized_pnl_pct: float = 0.0

    # Max adverse/favorable excursion (for analytics)
    max_unrealized_pnl: float = 0.0
    min_unrealized_pnl: float = 0.0
    bars_held: int = 0


@dataclass
class PortfolioSnapshot:
    """Portfolio state at a single point in time."""
    date: datetime
    equity: float
    cash: float
    positions_value: float
    unrealized_pnl: float
    realized_pnl_cumulative: float
    open_positions: int
    total_trades: int


class PositionManager:
    """Simulates position entry, exit, and P&L tracking.

    Key behaviors:
    - Bracket orders (stop-loss + take-profit) are checked at every bar
    - Positions held beyond lookback are force-exited at last bar
    - Slippage applied on both entry and exit fills
    - Commission deducted on each trade
    """

    def __init__(self, initial_equity: float = 100_000.0):
        self.initial_equity = initial_equity
        self.equity = initial_equity
        self.cash = initial_equity
        self.realized_pnl_cumulative = 0.0

        self.positions: dict[str, Position] = {}  # ticker -> Position
        self.closed_positions: list[Position] = []  # Closed position history
        self.snapshots: list[PortfolioSnapshot] = []  # Time series of portfolio state

        # Running statistics
        self.total_trades = 0
        self.winning_trades = 0
        self.losing_trades = 0
        self.max_drawdown_pct = 0.0
        self.peak_equity = initial_equity

    # ------------------------------------------------------------------
    # Entry
    # ------------------------------------------------------------------

    def can_enter(self, ticker: str, entry_price: float) -> tuple[bool, str]:
        """Check if a new position can be entered.

        Returns:
            (allowed, reason)
        """
        if ticker in self.positions:
            return False, f"Already holding {ticker}"

        if self.equity <= 0:
            return False, "Equity exhausted"

        return True, "ok"

    def calc_position_size(
        self, entry_price: float, atr: float
    ) -> dict:
        """Calculate position size using the same ATR-based formula as orders.py.

        Returns:
            Dict with shares, stop_price, target_price, position_value, risk_amount
        """
        risk_amount = self.equity * RISK_PER_TRADE
        stop_distance = ATR_STOP_MULTIPLIER * atr

        if stop_distance <= 0:
            return {"shares": 0, "reason": "zero_atr"}

        shares = int(np.floor(risk_amount / stop_distance))
        if shares < 1:
            return {"shares": 0, "reason": "too_expensive"}

        # Cap at 5% equity
        max_shares = int(np.floor((self.equity * MAX_POSITION_PCT) / entry_price))
        if shares > max_shares:
            shares = max_shares
            if shares < 1:
                return {"shares": 0, "reason": "position_cap_zero"}

        position_value = shares * entry_price
        stop_price = entry_price - stop_distance
        target_price = entry_price + (ATR_TARGET_MULTIPLIER * atr)

        return {
            "shares": shares,
            "stop_price": round(stop_price, 2),
            "target_price": round(target_price, 2),
            "position_value": round(position_value, 2),
            "risk_amount": round(risk_amount, 2),
        }

    def enter(
        self,
        ticker: str,
        entry_price: float,
        date: datetime,
        signal_score: float,
        sizing: dict,
    ) -> Optional[Position]:
        """Enter a new position.

        Args:
            ticker: Symbol
            entry_price: Price at which we enter (with slippage)
            date: Bar date
            signal_score: Signal that triggered this entry
            sizing: Output of calc_position_size()

        Returns:
            Position object, or None if entry failed
        """
        shares = sizing.get("shares", 0)
        if shares < 1:
            return None

        # Apply slippage to entry
        slippage = entry_price * SLIPPAGE_PCT
        fill_price = entry_price + slippage  # Long: we pay the ask

        position_value = shares * fill_price
        if position_value > self.cash:
            logger.warning(
                f"Insufficient cash for {ticker}: need ${position_value:,.0f}, have ${self.cash:,.0f}"
            )
            return None

        pos = Position(
            ticker=ticker,
            entry_date=date,
            entry_price=fill_price,
            shares=shares,
            stop_price=sizing["stop_price"],
            target_price=sizing["target_price"],
            entry_equity=self.equity,
            position_value=position_value,
            signal_score=signal_score,
        )

        self.positions[ticker] = pos
        self.cash -= position_value
        self.total_trades += 1

        logger.debug(
            f"ENTER {ticker}: {shares} shares @ ${fill_price:.2f} | "
            f"Stop: ${sizing['stop_price']:.2f} | Target: ${sizing['target_price']:.2f} | "
            f"Value: ${position_value:,.0f} | Cash: ${self.cash:,.0f}"
        )
        return pos

    # ------------------------------------------------------------------
    # Update (called every bar for every open position)
    # ------------------------------------------------------------------

    def update(self, ticker: str, bar_high: float, bar_low: float, bar_close: float, date: datetime):
        """Check stop-loss and take-profit for an open position at this bar.

        For long positions:
        - Stop-loss triggers if bar_low <= stop_price
        - Take-profit triggers if bar_high >= target_price
        - If both are hit, the one closer to open determines exit
          (realistic: intra-bar price touches stop before target, or vice versa)
        """
        pos = self.positions.get(ticker)
        if pos is None:
            return

        pos.bars_held += 1

        # Update unrealized P&L
        unrealized = (bar_close - pos.entry_price) * pos.shares
        pos.max_unrealized_pnl = max(pos.max_unrealized_pnl, unrealized)
        pos.min_unrealized_pnl = min(pos.min_unrealized_pnl, unrealized)

        # Check stop-loss
        if bar_low <= pos.stop_price:
            # Slippage on stop: fill at stop, or worse
            exit_price = pos.stop_price * (1 - SLIPPAGE_PCT)
            self._exit_position(pos, exit_price, date, "stop_loss")
            return

        # Check take-profit
        if bar_high >= pos.target_price:
            exit_price = pos.target_price * (1 - SLIPPAGE_PCT)
            self._exit_position(pos, exit_price, date, "take_profit")
            return

    def force_exit(self, ticker: str, bar_close: float, date: datetime):
        """Force-close a position at market (used at end of backtest)."""
        pos = self.positions.get(ticker)
        if pos is None:
            return
        exit_price = bar_close * (1 - SLIPPAGE_PCT)
        self._exit_position(pos, exit_price, date, "time_exit")

    def force_exit_all(self, bar_close_map: dict[str, float], date: datetime):
        """Force-close all open positions at market prices."""
        for ticker in list(self.positions.keys()):
            price = bar_close_map.get(ticker, 0)
            if price > 0:
                self.force_exit(ticker, price, date)

    def _exit_position(self, pos: Position, exit_price: float, date: datetime, reason: str):
        """Internal: close a position and update statistics."""
        pos.exit_date = date
        pos.exit_price = exit_price
        pos.exit_reason = reason

        # Calculate P&L (long position)
        pnl = (exit_price - pos.entry_price) * pos.shares - (2 * COMMISSION_PER_TRADE)
        pnl_pct = (exit_price - pos.entry_price) / pos.entry_price

        pos.realized_pnl = round(pnl, 2)
        pos.realized_pnl_pct = round(pnl_pct, 4)

        # Update portfolio
        self.cash += pos.shares * exit_price
        self.realized_pnl_cumulative += pnl
        self.equity = self.cash + self._total_positions_value()

        if pnl > 0:
            self.winning_trades += 1
        else:
            self.losing_trades += 1

        logger.debug(
            f"EXIT {pos.ticker}: {reason} | "
            f"Entry: ${pos.entry_price:.2f} → Exit: ${exit_price:.2f} | "
            f"P&L: ${pnl:,.2f} ({pnl_pct:.2%}) | Bars held: {pos.bars_held}"
        )

        # Move to closed
        del self.positions[pos.ticker]
        self.closed_positions.append(pos)

    # ------------------------------------------------------------------
    # Portfolio-level calculations
    # ------------------------------------------------------------------

    def _total_positions_value(self) -> float:
        """Get current value of all open positions (at last known prices)."""
        return sum(p.position_value for p in self.positions.values())

    def snapshot(self, date: datetime, close_prices: dict[str, float]) -> PortfolioSnapshot:
        """Take a portfolio snapshot at a point in time.

        Args:
            date: Current bar date
            close_prices: Dict of ticker -> current close price
        """
        # Calculate unrealized P&L
        unrealized = 0.0
        positions_value = 0.0
        for ticker, pos in self.positions.items():
            current_price = close_prices.get(ticker, pos.entry_price)
            current_value = pos.shares * current_price
            positions_value += current_value
            unrealized += (current_price - pos.entry_price) * pos.shares

        self.equity = self.cash + positions_value

        # Track drawdown
        if self.equity > self.peak_equity:
            self.peak_equity = self.equity
        current_dd = (self.peak_equity - self.equity) / self.peak_equity if self.peak_equity > 0 else 0
        self.max_drawdown_pct = max(self.max_drawdown_pct, current_dd)

        snap = PortfolioSnapshot(
            date=date,
            equity=round(self.equity, 2),
            cash=round(self.cash, 2),
            positions_value=round(positions_value, 2),
            unrealized_pnl=round(unrealized, 2),
            realized_pnl_cumulative=round(self.realized_pnl_cumulative, 2),
            open_positions=len(self.positions),
            total_trades=self.total_trades,
        )
        self.snapshots.append(snap)
        return snap

    # ------------------------------------------------------------------
    # Final statistics
    # ------------------------------------------------------------------

    def get_summary(self) -> dict:
        """Return a summary of all trading activity."""
        all_trades = self.closed_positions + list(self.positions.values())

        if not all_trades:
            return {
                "total_trades": 0,
                "winning_trades": 0,
                "losing_trades": 0,
                "win_rate": 0.0,
                "total_pnl": 0.0,
                "total_return_pct": 0.0,
                "max_drawdown_pct": 0.0,
                "avg_win": 0.0,
                "avg_loss": 0.0,
            }

        closed = self.closed_positions
        wins = [p.realized_pnl for p in closed if p.realized_pnl > 0]
        losses = [p.realized_pnl for p in closed if p.realized_pnl <= 0]

        avg_win = np.mean(wins) if wins else 0.0
        avg_loss = np.mean(losses) if losses else 0.0
        win_rate = self.winning_trades / len(closed) if closed else 0.0

        total_pnl = self.realized_pnl_cumulative
        total_return = total_pnl / self.initial_equity if self.initial_equity > 0 else 0.0

        # Exit reason breakdown
        exit_reasons = {}
        for p in closed:
            reason = p.exit_reason or "unknown"
            exit_reasons[reason] = exit_reasons.get(reason, 0) + 1

        return {
            "total_trades": len(closed),
            "winning_trades": self.winning_trades,
            "losing_trades": self.losing_trades,
            "open_positions": len(self.positions),
            "win_rate": round(win_rate, 4),
            "total_pnl": round(total_pnl, 2),
            "total_return_pct": round(total_return * 100, 4),
            "max_drawdown_pct": round(self.max_drawdown_pct * 100, 4),
            "avg_win": round(avg_win, 2),
            "avg_loss": round(avg_loss, 2),
            "profit_factor": round(abs(sum(wins) / sum(losses)), 2) if losses and sum(losses) != 0 else float("inf"),
            "exit_reasons": exit_reasons,
            "avg_bars_held": round(np.mean([p.bars_held for p in closed]), 1) if closed else 0,
        }
