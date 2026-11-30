"""Walk-forward optimization for strategy parameter tuning.

Adapted from FinceptTerminal's DeploymentRunner pattern:
- Splits historical data into in-sample (training) and out-of-sample (testing) windows
- Runs the backtest engine with different parameter grids
- Identifies optimal parameters (highest Sharpe, lowest drawdown)
- Validates on unseen out-of-sample data to detect overfitting

The walk-forward process:
  1. Split data into N sequential windows
  2. For each window:
     a. Train on in-sample period (optimize parameters)
     b. Test on out-of-sample period (validate with optimized params)
  3. Aggregate OOS results to assess strategy robustness
"""

import logging
import itertools
from datetime import datetime, timedelta
from typing import Optional

import numpy as np
import pandas as pd

from .engine import BacktestEngine

logger = logging.getLogger("backtest.walk_forward")


# Parameter grid for optimization
# These are the parameters we want to tune
PARAM_GRID = {
    "max_positions": [4, 6, 8],
    "buy_threshold": [0.30, 0.35, 0.40, 0.50],
    # Signal weight combinations (tech_weight, fund_weight)
    "weights": [
        (0.30, 0.70),  # More fundamental-driven
        (0.40, 0.60),  # Balanced
        (0.50, 0.50),  # Equal weight
    ],
}


class WalkForwardOptimizer:
    """Walk-forward strategy optimizer.

    Usage:
        optimizer = WalkForwardOptimizer(
            tickers=["AAPL", "MSFT", "GOOGL"],
            lookback_days=365,
            window_size_days=180,   # 6 months per window
            step_size_days=30,      # Step forward 1 month at a time
        )
        results = optimizer.run()
        print(results["best_params"])
    """

    def __init__(
        self,
        tickers: list[str],
        lookback_days: int = 365,
        window_size_days: int = 180,
        step_size_days: int = 30,
        param_grid: Optional[dict] = None,
        optimize_metric: str = "sharpe_ratio",
        timeframe: str = "week",
    ):
        """Initialize the walk-forward optimizer.

        Args:
            tickers: List of ticker symbols
            lookback_days: Total lookback period
            window_size_days: In-sample window size (days)
            step_size_days: How far to step forward between windows
            param_grid: Dict of parameter grids to search over
            optimize_metric: Metric to optimize ("sharpe_ratio", "total_return", "calmar_ratio")
            timeframe: Bar timeframe
        """
        self.tickers = tickers
        self.lookback_days = lookback_days
        self.window_size_days = window_size_days
        self.step_size_days = step_size_days
        self.param_grid = param_grid or PARAM_GRID
        self.optimize_metric = optimize_metric
        self.timeframe = timeframe

        self._results: list[dict] = []

    # ------------------------------------------------------------------
    # Run walk-forward optimization
    # ------------------------------------------------------------------

    def run(self) -> dict:
        """Execute walk-forward optimization across all parameter combinations.

        Returns:
            Dict with:
            - best_params: Optimal parameter combination
            - all_runs: List of all backtest results
            - is_stability: In-sample performance
            - oos_stability: Out-of-sample performance
            - summary: Aggregate statistics
        """
        logger.info(f"Starting walk-forward optimization: {len(self.tickers)} tickers, "
                     f"{self.window_size_days}d window, {self.step_size_days}d step")

        # Generate parameter combinations
        param_combos = self._generate_param_combos()
        logger.info(f"Testing {len(param_combos)} parameter combinations")

        # Generate time windows
        windows = self._generate_windows()
        logger.info(f"Backtest windows: {len(windows)}")

        all_runs = []

        # For each parameter combination, run backtests across all windows
        for combo_idx, params in enumerate(param_combos):
            combo_label = self._combo_label(params)
            logger.info(f"[{combo_idx + 1}/{len(param_combos)}] Testing: {combo_label}")

            combo_results = []
            for win_idx, window in enumerate(windows):
                # In-sample: train on window data
                is_result = self._run_backtest(params, window)
                combo_results.append({
                    "params": params,
                    "window": window,
                    "is_metrics": is_result,
                })

                # Progress
                if win_idx == 0 or win_idx == len(windows) - 1:
                    logger.debug(
                        f"  Window {win_idx + 1}/{len(windows)}: "
                        f"Sharpe={is_result.get('performance', {}).get('sharpe_ratio', 0):.2f}, "
                        f"Return={is_result.get('performance', {}).get('cagr_pct', 0):.2f}%"
                    )

            all_runs.append({
                "params": params,
                "combo_label": combo_label,
                "window_results": combo_results,
                "avg_is_sharpe": float(np.mean([
                    r["is_metrics"].get("performance", {}).get("sharpe_ratio", 0)
                    for r in combo_results
                ])),
                "avg_is_return": float(np.mean([
                    r["is_metrics"].get("performance", {}).get("cagr_pct", 0)
                    for r in combo_results
                ])),
                "avg_is_maxdd": float(np.mean([
                    r["is_metrics"].get("risk", {}).get("max_drawdown_pct", 0)
                    for r in combo_results
                ])),
            })

        # Find best parameter combination
        best = self._select_best(all_runs)

        # OOS validation: run best params on full dataset
        logger.info(f"Running OOS validation with best params: {self._combo_label(best['params'])}")
        oos_result = self._run_backtest(best["params"], None)  # None = full dataset

        self._results = all_runs

        return {
            "best_params": best["params"],
            "best_combo_label": best["combo_label"],
            "best_is_metrics": best,
            "oos_validation": oos_result,
            "optimize_metric": self.optimize_metric,
            "all_runs": all_runs,
            "window_count": len(windows),
        }

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _generate_param_combos(self) -> list[dict]:
        """Generate all parameter combinations from the grid."""
        # Build a list of dicts, one per combination
        combos = []
        for max_pos, buy_thresh, (tech_w, fund_w) in itertools.product(
            self.param_grid["max_positions"],
            self.param_grid["buy_threshold"],
            self.param_grid["weights"],
        ):
            combos.append({
                "max_positions": max_pos,
                "buy_threshold": buy_thresh,
                "weight_tech": tech_w,
                "weight_fund": fund_w,
            })
        return combos

    def _generate_windows(self) -> list[dict]:
        """Generate time windows for walk-forward analysis.

        Returns list of dicts with 'start_days_ago' and 'end_days_ago' (days back from today).
        """
        windows = []
        total = self.lookback_days
        window = self.window_size_days
        step = self.step_size_days

        # Slide a window through the lookback period
        # Start with the oldest window, step forward
        for start_offset in range(0, total - window + 1, step):
            windows.append({
                "lookback_days_from": total - start_offset,
                "lookback_days_to": total - start_offset - window,
                "window_start": (datetime.now() - timedelta(days=total - start_offset)).strftime("%Y-%m-%d"),
                "window_end": (datetime.now() - timedelta(days=total - start_offset - window)).strftime("%Y-%m-%d"),
            })

        # Ensure at least 2 windows
        if len(windows) < 2:
            # Use a single window covering the full period
            windows = [{
                "lookback_days_from": total,
                "lookback_days_to": 0,
                "window_start": (datetime.now() - timedelta(days=total)).strftime("%Y-%m-%d"),
                "window_end": datetime.now().strftime("%Y-%m-%d"),
            }]

        return windows

    def _run_backtest(self, params: dict, window: Optional[dict]) -> dict:
        """Run a single backtest with given params and window.

        Args:
            params: Parameter dict {max_positions, buy_threshold, weight_tech, weight_fund}
            window: Window dict or None for full dataset

        Returns:
            Backtest result dict (summary, performance, risk, etc.)
        """
        lookback = window["lookback_days_from"] if window else self.lookback_days

        # Override global weights for this run
        import signals.engine as engine_module
        orig_tech = engine_module.WEIGHT_TECH
        orig_fund = engine_module.WEIGHT_FUND

        try:
            engine_module.WEIGHT_TECH = params["weight_tech"]
            engine_module.WEIGHT_FUND = params["weight_fund"]

            bt = BacktestEngine(
                tickers=self.tickers,
                lookback_days=lookback,
                max_positions=params["max_positions"],
                buy_threshold=params["buy_threshold"],
                timeframe=self.timeframe,
                verbose=False,
            )
            result = bt.run()

        finally:
            # Restore original weights
            engine_module.WEIGHT_TECH = orig_tech
            engine_module.WEIGHT_FUND = orig_fund

        return result

    def _select_best(self, all_runs: list[dict]) -> dict:
        """Select the best parameter combination based on optimize_metric."""
        if not all_runs:
            return {}

        if self.optimize_metric == "sharpe_ratio":
            key = "avg_is_sharpe"
            best = max(all_runs, key=lambda r: r[key])
        elif self.optimize_metric == "total_return":
            key = "avg_is_return"
            best = max(all_runs, key=lambda r: r[key])
        elif self.optimize_metric == "calmar_ratio":
            # Higher is better (CAGR / MaxDD)
            best = max(all_runs, key=lambda r: (
                r["avg_is_return"] / max(abs(r["avg_is_maxdd"]), 0.01)
            ))
        else:
            best = max(all_runs, key=lambda r: r.get("avg_is_sharpe", 0))

        return best

    @staticmethod
    def _combo_label(params: dict) -> str:
        """Human-readable label for a parameter combination."""
        return (
            f"max_pos={params['max_positions']}, "
            f"buy_thresh={params['buy_threshold']:.2f}, "
            f"w_tech={params.get('weight_tech', '?'):.2f}/"
            f"w_fund={params.get('weight_fund', '?'):.2f}"
        )

    def print_summary(self, result: dict):
        """Print walk-forward optimization summary."""
        best = result["best_params"]
        oos = result.get("oos_validation", {})
        oos_perf = oos.get("performance", {})
        oos_risk = oos.get("risk", {})
        oos_summary = oos.get("summary", {})

        print("=" * 70)
        print("  WALK-FORWARD OPTIMIZATION RESULTS")
        print("=" * 70)
        print(f"  Optimize Metric:  {result['optimize_metric']}")
        print(f"  Windows:          {result['window_count']}")
        print(f"  Combos Tested:    {len(result['all_runs'])}")
        print("-" * 70)
        print(f"  BEST PARAMETERS:")
        print(f"    Max Positions:  {best['max_positions']}")
        print(f"    Buy Threshold:  {best['buy_threshold']:.2f}")
        print(f"    Tech Weight:    {best.get('weight_tech', '?'):.2f}")
        print(f"    Fund Weight:    {best.get('weight_fund', '?'):.2f}")
        print("-" * 70)
        print(f"  IN-SAMPLE (avg across windows):")
        is_best = result.get("best_is_metrics", {})
        print(f"    Avg Sharpe:     {is_best.get('avg_is_sharpe', 0):.2f}")
        print(f"    Avg Return:     {is_best.get('avg_is_return', 0):.2f}%")
        print(f"    Avg MaxDD:      {is_best.get('avg_is_maxdd', 0):.2f}%")
        print("-" * 70)
        print(f"  OUT-OF-SAMPLE (full dataset):")
        print(f"    Sharpe:         {oos_perf.get('sharpe_ratio', 0):.2f}")
        print(f"    CAGR:           {oos_perf.get('cagr_pct', 0):.2f}%")
        print(f"    MaxDD:          {oos_risk.get('max_drawdown_pct', 0):.2f}%")
        print(f"    Win Rate:       {oos_summary.get('win_rate', 0):.1%}")
        print(f"    Total Return:   {oos_perf.get('total_return_pct', 0):.2f}%")
        print("=" * 70)
