"""Performance metrics for backtesting.

Adapted from FinceptTerminal's QuantLib analytics:
- Sharpe Ratio
- Sortino Ratio
- Maximum Drawdown
- Calmar Ratio
- Annualized Return / Volatility
- Value at Risk (VaR)
- Win/Loss statistics
"""

import logging
from typing import Optional

import numpy as np
import pandas as pd

logger = logging.getLogger("backtest.metrics")


class BacktestMetrics:
    """Compute performance metrics from a backtest's snapshot history and trade log.

    Usage:
        metrics = BacktestMetrics(snapshots, closed_positions, initial_equity)
        summary = metrics.compute_all()
    """

    def __init__(
        self,
        snapshots: list,
        closed_positions: list,
        initial_equity: float,
        risk_free_rate: float = 0.04,  # 4% annual
    ):
        """Initialize metrics calculator.

        Args:
            snapshots: List of PortfolioSnapshot objects from PositionManager
            closed_positions: List of closed Position objects
            initial_equity: Starting portfolio value
            risk_free_rate: Annual risk-free rate (default 4%)
        """
        self.snapshots = snapshots
        self.closed_positions = closed_positions
        self.initial_equity = initial_equity
        self.risk_free_rate = risk_free_rate

        self._equity_curve: Optional[pd.DataFrame] = None
        self._daily_returns: Optional[pd.Series] = None

    # ------------------------------------------------------------------
    # Equity curve construction
    # ------------------------------------------------------------------

    def build_equity_curve(self) -> pd.DataFrame:
        """Build a DataFrame of equity over time from snapshots."""
        if not self.snapshots:
            return pd.DataFrame()

        records = []
        for snap in self.snapshots:
            records.append({
                "date": snap.date,
                "equity": snap.equity,
                "cash": snap.cash,
                "positions_value": snap.positions_value,
                "unrealized_pnl": snap.unrealized_pnl,
                "realized_pnl_cumulative": snap.realized_pnl_cumulative,
                "open_positions": snap.open_positions,
                "total_trades": snap.total_trades,
            })
        df = pd.DataFrame(records)
        if not df.empty:
            df = df.sort_values("date").reset_index(drop=True)
            # Fill in initial point if missing
            if df.iloc[0]["equity"] != self.initial_equity:
                first_date = df.iloc[0]["date"]
                df = pd.concat([
                    pd.DataFrame([{
                        "date": first_date,
                        "equity": self.initial_equity,
                        "cash": self.initial_equity,
                        "positions_value": 0,
                        "unrealized_pnl": 0,
                        "realized_pnl_cumulative": 0,
                        "open_positions": 0,
                        "total_trades": 0,
                    }]),
                    df,
                ]).reset_index(drop=True)

        self._equity_curve = df
        return df

    @property
    def equity_curve(self) -> pd.DataFrame:
        if self._equity_curve is None:
            self.build_equity_curve()
        return self._equity_curve

    # ------------------------------------------------------------------
    # Return metrics
    # ------------------------------------------------------------------

    def total_return(self) -> float:
        """Total return over the backtest period."""
        if self.equity_curve.empty:
            return 0.0
        return (self.equity_curve["equity"].iloc[-1] / self.initial_equity) - 1

    def annualized_return(self) -> float:
        """CAGR: Compound Annual Growth Rate."""
        df = self.equity_curve
        if df.empty or len(df) < 2:
            return 0.0

        total_return = (df["equity"].iloc[-1] / df["equity"].iloc[0])
        years = (df["date"].iloc[-1] - df["date"].iloc[0]).days / 365.25

        if years <= 0 or total_return <= 0:
            return 0.0

        return total_return ** (1 / years) - 1

    def annualized_volatility(self) -> float:
        """Annualized volatility of weekly/daily returns."""
        returns = self._get_periodic_returns()
        if returns is None or len(returns) < 2:
            return 0.0

        # Determine periods per year
        df = self.equity_curve
        if len(df) >= 2:
            avg_days = (df["date"].iloc[-1] - df["date"].iloc[0]).days / max(len(df) - 1, 1)
            periods_per_year = 365.25 / max(avg_days, 1)
        else:
            periods_per_year = 52  # Default to weekly

        return float(np.std(returns) * np.sqrt(periods_per_year))

    def sharpe_ratio(self) -> float:
        """Sharpe Ratio: (return - rf) / volatility."""
        ann_ret = self.annualized_return()
        ann_vol = self.annualized_volatility()
        if ann_vol == 0:
            return 0.0
        rf_period = self.risk_free_rate
        return (ann_ret - rf_period) / ann_vol

    def sortino_ratio(self) -> float:
        """Sortino Ratio: uses only downside deviation."""
        returns = self._get_periodic_returns()
        if returns is None or len(returns) < 2:
            return 0.0

        downside = returns[returns < 0]
        if len(downside) < 2:
            return float("inf") if self.annualized_return() > 0 else 0.0

        df = self.equity_curve
        avg_days = (df["date"].iloc[-1] - df["date"].iloc[0]).days / max(len(df) - 1, 1)
        periods_per_year = 365.25 / max(avg_days, 1)

        downside_vol = float(np.std(downside) * np.sqrt(periods_per_year))
        if downside_vol == 0:
            return float("inf") if self.annualized_return() > 0 else 0.0

        return (self.annualized_return() - self.risk_free_rate) / downside_vol

    # ------------------------------------------------------------------
    # Drawdown metrics
    # ------------------------------------------------------------------

    def max_drawdown(self) -> dict:
        """Maximum drawdown and related stats."""
        df = self.equity_curve
        if df.empty:
            return {"max_drawdown_pct": 0, "max_drawdown_duration_days": 0, "peak_equity": 0, "trough_equity": 0}

        equity = df["equity"].values
        peak = np.maximum.accumulate(equity)
        drawdowns = (peak - equity) / peak

        max_dd = float(np.max(drawdowns))
        max_dd_idx = int(np.argmax(drawdowns))
        peak_idx = int(np.argmax(equity[: max_dd_idx + 1]))

        # Drawdown duration
        dd_start = df["date"].iloc[peak_idx]
        dd_end = df["date"].iloc[max_dd_idx]

        # Find recovery (when equity returns above previous peak)
        recovery_idx = None
        for i in range(max_dd_idx, len(equity)):
            if equity[i] >= peak[max_dd_idx]:
                recovery_idx = i
                break

        dd_duration = (dd_end - dd_start).days
        recovery_days = (df["date"].iloc[recovery_idx] - dd_end).days if recovery_idx else None

        return {
            "max_drawdown_pct": round(max_dd * 100, 2),
            "max_drawdown_duration_days": dd_duration,
            "recovery_days": recovery_days,
            "peak_equity": round(float(peak[max_dd_idx]), 2),
            "trough_equity": round(float(equity[max_dd_idx]), 2),
        }

    def calmar_ratio(self) -> float:
        """Calmar Ratio: CAGR / Max Drawdown."""
        cagr = self.annualized_return()
        dd = self.max_drawdown()
        max_dd_pct = dd["max_drawdown_pct"] / 100 if dd["max_drawdown_pct"] > 0 else 0.01
        if max_dd_pct == 0:
            return float("inf") if cagr > 0 else 0.0
        return cagr / max_dd_pct

    # ------------------------------------------------------------------
    # VaR (Value at Risk)
    # ------------------------------------------------------------------

    def var_parametric(self, confidence: float = 0.95) -> dict:
        """Parametric VaR assuming normally distributed returns.

        Returns:
            Dict with VaR dollar amount and percentage at given confidence level.
        """
        returns = self._get_periodic_returns()
        if returns is None or len(returns) < 2:
            return {"var_dollar": 0.0, "var_pct": 0.0, "confidence": confidence}

        from scipy import stats as sp_stats

        z_score = sp_stats.norm.ppf(1 - confidence)
        current_equity = self.equity_curve["equity"].iloc[-1] if not self.equity_curve.empty else self.initial_equity

        var_pct = float(np.std(returns) * z_score)
        var_dollar = float(current_equity * abs(var_pct))

        return {
            "var_dollar": round(var_dollar, 2),
            "var_pct": round(var_pct * 100, 4),
            "confidence": confidence,
            "method": "parametric",
        }

    def var_historical(self, confidence: float = 0.95) -> dict:
        """Historical VaR from actual return distribution."""
        returns = self._get_periodic_returns()
        if returns is None or len(returns) < 2:
            return {"var_dollar": 0.0, "var_pct": 0.0, "confidence": confidence}

        current_equity = self.equity_curve["equity"].iloc[-1] if not self.equity_curve.empty else self.initial_equity
        var_pct = float(np.percentile(returns, (1 - confidence) * 100))
        var_dollar = float(current_equity * abs(var_pct))

        return {
            "var_dollar": round(var_dollar, 2),
            "var_pct": round(var_pct * 100, 4),
            "confidence": confidence,
            "method": "historical",
        }

    # ------------------------------------------------------------------
    # Trade-level metrics
    # ------------------------------------------------------------------

    def trade_statistics(self) -> dict:
        """Win rate, average win/loss, profit factor from closed trades."""
        closed = self.closed_positions
        if not closed:
            return {
                "total_closed": 0,
                "wins": 0,
                "losses": 0,
                "win_rate": 0.0,
                "avg_win": 0.0,
                "avg_loss": 0.0,
                "profit_factor": 0.0,
                "avg_bars_held": 0.0,
                "best_trade": 0.0,
                "worst_trade": 0.0,
            }

        wins = [p.realized_pnl for p in closed if p.realized_pnl > 0]
        losses = [p.realized_pnl for p in closed if p.realized_pnl <= 0]

        gross_profit = sum(wins)
        gross_loss = abs(sum(losses)) if losses else 0

        return {
            "total_closed": len(closed),
            "wins": len(wins),
            "losses": len(losses),
            "win_rate": round(len(wins) / len(closed), 4) if closed else 0.0,
            "avg_win": round(np.mean(wins), 2) if wins else 0.0,
            "avg_loss": round(np.mean(losses), 2) if losses else 0.0,
            "profit_factor": round(gross_profit / gross_loss, 2) if gross_loss > 0 else float("inf"),
            "avg_bars_held": round(float(np.mean([p.bars_held for p in closed])), 1),
            "best_trade": round(float(max(p.realized_pnl for p in closed)), 2),
            "worst_trade": round(float(min(p.realized_pnl for p in closed)), 2),
            "best_trade_pct": round(float(max(p.realized_pnl_pct for p in closed)) * 100, 2),
            "worst_trade_pct": round(float(min(p.realized_pnl_pct for p in closed)) * 100, 2),
        }

    # ------------------------------------------------------------------
    # Portfolio-level correlation (from equity curve + benchmark)
    # ------------------------------------------------------------------

    def benchmark_correlation(self, benchmark_returns: Optional[pd.Series] = None) -> dict:
        """Correlation of strategy returns vs benchmark (default: SPY)."""
        returns = self._get_periodic_returns()
        if returns is None or benchmark_returns is None or len(returns) < 2:
            return {"correlation": None, "beta": None, "alpha": None}

        # Align dates
        common = returns.index.intersection(benchmark_returns.index)
        if len(common) < 2:
            return {"correlation": None, "beta": None, "alpha": None}

        strat = returns.loc[common]
        bench = benchmark_returns.loc[common]

        correlation = float(strat.corr(bench))
        beta = float(np.cov(strat, bench)[0][1] / np.var(bench)) if np.var(bench) > 0 else 0.0
        alpha = float(np.mean(strat) - beta * np.mean(bench))

        return {
            "correlation": round(correlation, 4),
            "beta": round(beta, 4),
            "alpha_daily": round(alpha, 6),  # per-period alpha
        }

    # ------------------------------------------------------------------
    # Full report
    # ------------------------------------------------------------------

    def compute_all(self) -> dict:
        """Compute all metrics and return as a structured dict."""
        trade_stats = self.trade_statistics()
        dd = self.max_drawdown()

        return {
            "performance": {
                "initial_equity": self.initial_equity,
                "final_equity": round(float(self.equity_curve["equity"].iloc[-1]), 2) if not self.equity_curve.empty else self.initial_equity,
                "total_return_pct": round(self.total_return() * 100, 2),
                "cagr_pct": round(self.annualized_return() * 100, 2),
                "annualized_volatility_pct": round(self.annualized_volatility() * 100, 2),
                "sharpe_ratio": round(self.sharpe_ratio(), 2),
                "sortino_ratio": round(self.sortino_ratio(), 2) if self.sortino_ratio() != float("inf") else "inf",
                "calmar_ratio": round(self.calmar_ratio(), 2) if self.calmar_ratio() != float("inf") else "inf",
            },
            "risk": {
                **dd,
                "var_95_parametric": self.var_parametric(0.95),
                "var_99_parametric": self.var_parametric(0.99),
                "var_95_historical": self.var_historical(0.95),
            },
            "trades": trade_stats,
        }

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _get_periodic_returns(self) -> Optional[pd.Series]:
        """Compute period-over-period returns from equity curve."""
        df = self.equity_curve
        if df is None or df.empty or len(df) < 2:
            return None
        returns = df["equity"].pct_change().dropna()
        if len(returns) < 2:
            return None
        # Attach date index
        returns.index = df["date"].iloc[1:].values
        return returns
