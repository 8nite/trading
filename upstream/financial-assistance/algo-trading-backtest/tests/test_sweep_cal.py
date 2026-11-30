"""Unit tests for backtest.sweep_cal pure helpers — mission m3-fm-sweeps.

Covers: threshold decision function (default + parameterized), safety env
builder (scratch-DB + skip-debate guardrails, no leakage), metrics math.
"""
import os
import sys
from types import SimpleNamespace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backtest.sweep_cal import (  # noqa: E402
    DEFAULT_DB,
    build_child_env,
    default_decision,
    make_order_type,
    make_threshold_decision,
    profit_factor,
    sharpe_ratio,
    drawdown_series,
    _wrap_thresholds,
)
from backtest.inject import _backtest_news_score  # noqa: E402


class TestDefaultDecision:
    """The copied default must match live get_decision semantics."""

    def test_risk_off_bars(self):
        assert default_decision(0.70) == "STRONG_BUY"
        assert default_decision(0.6999) == "BUY"
        assert default_decision(0.35) == "BUY"
        assert default_decision(0.3499) == "HOLD"
        assert default_decision(-0.35) == "SELL"
        assert default_decision(-0.70) == "STRONG_SELL"

    def test_risk_on_bars_lowered_by_0_10(self):
        assert default_decision(0.60, risk_on=True) == "STRONG_BUY"
        assert default_decision(0.5999, risk_on=True) == "BUY"
        assert default_decision(0.25, risk_on=True) == "BUY"
        assert default_decision(0.2499, risk_on=True) == "HOLD"


class TestParameterizedDecision:
    def test_buy_045_strong_065(self):
        d = make_threshold_decision(0.45, 0.65)
        assert d(0.65) == "STRONG_BUY"
        assert d(0.6499) == "BUY"
        assert d(0.45) == "BUY"
        assert d(0.4499) == "HOLD"
        # sell bars unchanged
        assert d(-0.35) == "SELL"
        assert d(-0.70) == "STRONG_SELL"

    def test_buy_030_keeps_strong_default(self):
        d = make_threshold_decision(0.30, 0.70)
        assert d(0.70) == "STRONG_BUY"
        assert d(0.30) == "BUY"
        assert d(0.2999) == "HOLD"

    def test_risk_on_offset_preserved(self):
        d = make_threshold_decision(0.40, 0.60)
        assert d(0.50, risk_on=True) == "STRONG_BUY"   # 0.60-0.10
        assert d(0.4999, risk_on=True) == "BUY"        # 0.40-0.10
        assert d(0.2999, risk_on=True) == "HOLD"

    def test_strong_must_exceed_buy(self):
        try:
            make_threshold_decision(0.50, 0.45)
            raised = False
        except AssertionError:
            raised = True
        assert raised


class TestParameterizedOrderRouting:
    def test_strong_bar_controls_market_routing(self):
        order_type = make_order_type(0.60)
        assert order_type(0.60) == "market"
        assert order_type(0.5999) == "limit"
        assert order_type(-0.60) == "market"
        assert order_type(-0.5999) == "limit"

    def test_risk_on_offset_is_preserved(self):
        order_type = make_order_type(0.60)
        assert order_type(0.50, risk_on=True) == "market"
        assert order_type(0.4999, risk_on=True) == "limit"

    def test_wrap_thresholds_updates_engine_order_type(self, monkeypatch):
        monkeypatch.setenv("FM_SWEEP_BUY_THRESHOLD", "0.35")
        monkeypatch.setenv("FM_SWEEP_STRONG_THRESHOLD", "0.60")
        engine = SimpleNamespace(
            get_decision=lambda score, risk_on=False: "old",
            buy_threshold=lambda risk_on=False: 0.35,
            get_order_type=lambda score, risk_on=False: "old",
        )

        override = _wrap_thresholds(engine)

        assert override == {"buy_threshold": 0.35, "strong_threshold": 0.60}
        assert engine.get_order_type(0.60) == "market"
        assert engine.get_order_type(0.5999) == "limit"


class TestOfflineNewsStub:
    def test_stub_is_zero_news_and_has_no_live_source(self):
        result = _backtest_news_score("AAPL")
        assert result["score"] == 0.0
        assert result["article_count"] == 0
        assert result["source"] == "backtest_no_historical_news"
        assert result["articles"] == []


class TestBuildChildEnv:
    BASE = {"PATH": "/usr/bin", "HOME": "/home/x", "MONGO_DB": "mission_m3fm_t"}

    def test_forces_safety_flags(self):
        env = build_child_env(dict(self.BASE), {})
        assert env["BACKTEST_SKIP_DEBATE"] == "1"
        assert env["MONGO_DB"] == "mission_m3fm_t"

    def test_refuses_default_db(self):
        base = dict(self.BASE)
        base["MONGO_DB"] = DEFAULT_DB
        try:
            build_child_env(base, {})
            raised = False
        except ValueError:
            raised = True
        assert raised

    def test_refuses_missing_db(self):
        base = {k: v for k, v in self.BASE.items() if k != "MONGO_DB"}
        try:
            build_child_env(base, {})
            raised = False
        except ValueError:
            raised = True
        assert raised

    def test_no_leakage_between_runs(self):
        dirty = dict(self.BASE)
        dirty["MAX_BUYS_PER_DAY"] = "6"
        dirty["TRAIL_STOP_PCT"] = "0.15"
        env1 = build_child_env(dirty, {"MAX_BUYS_PER_DAY": 3})
        assert env1["MAX_BUYS_PER_DAY"] == "3"
        assert "TRAIL_STOP_PCT" not in env1  # stripped from inherited env
        # next run with an empty plan gets a clean slate even from the same parent
        env2 = build_child_env(dirty, {})
        assert "MAX_BUYS_PER_DAY" not in env2

    def test_values_stringified(self):
        env = build_child_env(dict(self.BASE), {"CHAN_ATR_MULT": 3.5})
        assert env["CHAN_ATR_MULT"] == "3.5"


class TestMetrics:
    def test_sharpe_and_dd(self):
        eqs = [100.0] + [100 * (1.01 ** i) for i in range(1, 30)]
        eqs += [eqs[-1] * 0.97]
        s = sharpe_ratio(eqs)
        dd = drawdown_series(eqs)
        assert s is not None and s > 0
        assert -0.032 < min(dd) < -0.028

    def test_profit_factor(self):
        assert profit_factor([100.0, -50.0, 25.0]) == round(125 / 50, 3)
        # no wins but gross loss > 0 → 0.0 (same convention as the M2 exporter);
        # undefined only when there is no gross loss at all.
        assert profit_factor([-10.0, -20.0]) == 0.0
        assert profit_factor([10.0, 20.0]) is None
