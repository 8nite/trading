"""Backtesting engine for walk-forward strategy validation.

Architecture inspired by FinceptTerminal's algo_engine/:
- CandleDataFetcher   → candle_provider.py  (historical bars)
- IndicatorEngine     → indicators.py       (EMA/RSI/MACD/ATR replay)
- ConditionEvaluator  → evaluator.py        (entry/exit rule replay)
- PositionManager     → position.py         (P&L tracking)
- BacktestEngine      → engine.py           (simulation loop)
- DeploymentRunner    → walk_forward.py     (optimization grid)
"""

from .engine import BacktestEngine
from .metrics import BacktestMetrics
from .walk_forward import WalkForwardOptimizer

__all__ = ["BacktestEngine", "BacktestMetrics", "WalkForwardOptimizer"]
