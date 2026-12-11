"""Focused FM engine/order tests for MiroFish decision wiring."""
import copy
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class SignalCollection:
    def __init__(self, duplicate=False):
        self.docs = []
        self.duplicate = duplicate

    def find_one(self, query):
        return {"_id": "existing"} if self.duplicate else None

    def insert_one(self, doc):
        doc = copy.deepcopy(doc)
        doc.setdefault("_id", f"sig-{len(self.docs) + 1}")
        self.docs.append(doc)
        return NS(inserted_id=doc["_id"])

    def update_one(self, query, update, **kwargs):
        for doc in self.docs:
            if doc.get("_id") == query.get("_id"):
                doc.update(copy.deepcopy(update.get("$set", {})))
                return NS(matched_count=1)
        return NS(matched_count=0)


class Workflow:
    def __init__(self, stop_after_signal=False):
        self.rows = []
        self.entry_block = "fixture-stop" if stop_after_signal else None

    def record(self, ticker, status, reason, **kwargs):
        self.rows.append({"ticker": ticker, "status": status, "reason": reason, **kwargs})


def _engine(monkeypatch, *, tech, fund=0.5, news=0.0, held=False, cal_ctx=None,
            workflow=None, duplicate=False):
    import signals.engine as engine
    import signals.mirofish_tilt as mt
    import research.promotion as promotion
    import signals.social as social

    col = SignalCollection(duplicate=duplicate)
    workflow = workflow or Workflow()
    monkeypatch.setattr(engine, "get_collection", lambda name: col)
    monkeypatch.setattr(engine, "calc_technical_score", lambda ticker: {
        "score": tech, "regime": "up", "latest_close": 100.0, "atr": 2.0,
        "avg_volume": 1_000_000, "components": {}, "indicators": {}})
    monkeypatch.setattr(engine, "get_news_score", lambda ticker: {
        "score": news, "source": "fixture", "article_count": 1})
    monkeypatch.setattr(engine, "WEIGHT_NEWS", 0.20)
    monkeypatch.setattr(engine, "WEIGHT_TECH", 0.30)
    monkeypatch.setattr(engine, "WEIGHT_FUND", 0.50)
    monkeypatch.setattr(engine, "FM_DECISION_JOURNAL", False)
    monkeypatch.setattr(engine, "REGIME_TREND_GATE", False)
    monkeypatch.setattr(engine, "RANK_CONCENTRATION", False)
    monkeypatch.setattr(engine, "EARNINGS_BLACKOUT", False)
    monkeypatch.setattr(engine, "FM_RISK_DEBATE_FLAG", False)
    monkeypatch.setattr(engine, "FM_LLM_DECISION", "off")
    monkeypatch.setattr(engine, "_load_thesis_sell_overlay", lambda: {})
    monkeypatch.setattr(social, "ENABLED", False)
    monkeypatch.setattr(promotion, "evaluate_tilt", lambda *a, **k: (0.0, {"status": "neutral"}))
    traces = []
    monkeypatch.setattr(social, "trace_line", lambda *a, **k: traces.append((a, k)))
    return engine, mt, col, workflow, traces


def _process(engine, workflow, *, held=False, cal_ctx=None, ticker="FIXTURE", fund=0.5):
    return engine.process_candidate(
        candidate={"ticker": ticker, "fundamental_score": fund, "sector": "tech"},
        run_id="run-fixture", market_context={}, risk_on=False, held=held,
        trend_gate={"trend_allowed": True}, cal_ctx=cal_ctx, workflow=workflow)


def test_buy_to_hold_records_funnel_and_trace_attribution(monkeypatch):
    engine, mt, col, workflow, traces = _engine(monkeypatch, tech=1 / 3)
    calls = []

    def evaluate():
        calls.append(True)
        return -0.02, {"status": "applied", "reason": "bearish_tilt",
                       "forecast_id": "f1", "session_date": "2026-11-25"}

    monkeypatch.setattr(mt, "evaluate_mirofish_tilt", evaluate)
    assert _process(engine, workflow) is None
    assert calls == [True]
    row = workflow.rows[-1]
    assert (row["status"], row["reason"]) == ("hold", "mirofish_downgrade")
    assert row["mirofish_tilt"]["applied"] is True
    assert row["mirofish_tilt"]["pre_tilt_decision"] == "BUY"
    assert row["mirofish_tilt"]["post_tilt_decision"] == "HOLD"
    assert any(a[0] == "fm-mirofish" and a[2] == "buy-to-hold" for a, _ in traces)
    assert any(a[0] == "fm-social" and a[3] == "mirofish_downgrade" for a, _ in traces)


@pytest.mark.parametrize("tech,fund,expected", [(0.20, 0.5, "HOLD"), (-0.90, -0.5, "SELL")])
def test_native_hold_or_sell_never_evaluates_tilt(monkeypatch, tech, fund, expected):
    engine, mt, col, workflow, traces = _engine(
        monkeypatch, tech=tech, fund=fund, duplicate=expected == "SELL")
    monkeypatch.setattr(mt, "evaluate_mirofish_tilt",
                        lambda: pytest.fail("ineligible native decision evaluated"))
    _process(engine, workflow, fund=fund)
    attr = workflow.rows[-1]["mirofish_tilt"]
    assert attr["status"] == "skipped"
    assert attr["reason"] == "native_not_buy"
    assert attr["pre_tilt_decision"] == expected


def test_held_candidate_never_evaluates_tilt(monkeypatch):
    engine, mt, col, workflow, traces = _engine(monkeypatch, tech=0.90, held=True)
    monkeypatch.setattr(mt, "evaluate_mirofish_tilt",
                        lambda: pytest.fail("holding evaluated"))
    assert _process(engine, workflow, held=True) is None
    assert workflow.rows[-1]["mirofish_tilt"]["reason"] == "held"


def test_strong_buy_can_only_downgrade(monkeypatch):
    engine, mt, col, workflow, traces = _engine(
        monkeypatch, tech=0.90, fund=0.88, workflow=Workflow(stop_after_signal=True))
    monkeypatch.setattr(mt, "evaluate_mirofish_tilt", lambda: (
        -0.02, {"status": "applied", "reason": "bearish_tilt"}))
    signal = _process(engine, workflow, fund=0.88)
    assert signal["decision"] == "BUY"
    assert signal["mirofish_tilt"]["pre_tilt_decision"] == "STRONG_BUY"
    assert signal["mirofish_tilt"]["post_tilt_decision"] == "BUY"
    assert signal["final_score"] == 0.69


def test_positive_or_nonfinite_tilt_is_rejected(monkeypatch):
    for bad in (0.02, float("nan"), float("inf")):
        engine, mt, col, workflow, traces = _engine(
            monkeypatch, tech=0.60, workflow=Workflow(stop_after_signal=True))
        monkeypatch.setattr(mt, "evaluate_mirofish_tilt", lambda bad=bad: (
            bad, {"status": "applied", "reason": "fixture"}))
        signal = _process(engine, workflow)
        assert signal["final_score"] == 0.43
        assert signal["mirofish_tilt"]["reason"] == "invalid_tilt"
        assert signal["mirofish_tilt"]["applied"] is False


def test_calibrated_candidate_never_evaluates_tilt(monkeypatch):
    import signals.calibration as calibration

    ticker = "CALFIX"
    cal_ctx = {
        "precomputed": {ticker: {
            "tech_result": {"score": 0.5, "regime": "up", "atr": 2.0,
                            "latest_close": 100.0, "avg_volume": 1_000_000},
            "news_result": {"score": 0.3, "article_count": 1, "source": "fixture"},
            "news": 0.3, "tech": 0.5}},
        "rank_transformed": {ticker: {"fund": 0.6, "news": 0.3, "tech": 0.5}},
        "weights": {"fund": 0.5, "news": 0.2, "tech": 0.3},
        "fit": {"method": "platt", "a": 1.0, "b": -0.5, "calibrated": True},
        "thresholds": {"strong_buy": 0.65, "buy": 0.55,
                       "sell": 0.45, "strong_sell": 0.35},
    }
    engine, mt, col, workflow, traces = _engine(
        monkeypatch, tech=0.5, workflow=Workflow(stop_after_signal=True))
    monkeypatch.setattr(calibration, "calibrated_composite", lambda *a: (0.06, 0.56))
    monkeypatch.setattr(mt, "evaluate_mirofish_tilt",
                        lambda: pytest.fail("calibrated candidate evaluated"))
    signal = _process(engine, workflow, cal_ctx=cal_ctx, ticker=ticker)
    assert signal["decision"] == "BUY"
    assert signal["mirofish_tilt"]["reason"] == "calibrated"


def _bear_record(session="2026-11-25"):
    digest = "a" * 64
    return {"status": "ok", "run_id": "r1", "dashboard_delivered": True,
            "validation_errors": [],
            "forecast": {"schema_version": "fm-mirofish-forecast/v1", "target": "SPY",
                         "forecast_id": "f1", "run_id": "r1", "session_date": session,
                         "input_snapshot_sha256": digest,
                         "horizons": {"t1": {"prob_up": 0.4, "expected_return_bps": -10},
                                      "t5": {}, "t20": {}}},
            "snapshot": {"sha256": digest, "session_date": session}}


def _orders(monkeypatch):
    import execution.orders as orders
    monkeypatch.setattr(orders, "FM_MIROFISH_SIZING_ENABLED", True)
    monkeypatch.setattr(orders, "_paper_mode", lambda: True)
    monkeypatch.setattr(orders, "_mirofish_latest_valid_forecast", lambda: _bear_record())
    monkeypatch.setattr(orders, "_mirofish_exchange_open_dates",
                        lambda: {"2026-11-25", "2026-11-27"})
    monkeypatch.setattr(orders, "_mirofish_et_now",
                        lambda: datetime(2026, 11, 27, 10, 0, tzinfo=ZoneInfo("America/New_York")))
    return orders


@pytest.mark.parametrize("cap,expected", [("0.10", 90), ("0.50", 90), ("0.05", 95)])
def test_sizing_reduction_is_buy_only_whole_shares_and_at_most_ten_percent(monkeypatch, cap, expected):
    orders = _orders(monkeypatch)
    monkeypatch.setattr(orders, "FM_MIROFISH_MAX_REDUCTION", float(cap))
    sizing = {"shares": 100, "entry_price": 50.0, "position_value": 5000.0}
    attr = orders.apply_mirofish_sizing("AAPL", sizing, {"side": "buy", "decision": "BUY"})
    assert attr["applied"] is True
    assert sizing["shares"] == expected
    assert attr["reduction"] <= 10
    assert isinstance(sizing["shares"], int)


@pytest.mark.parametrize("cap", [float("nan"), float("inf"), -1.0])
def test_invalid_sizing_cap_never_increases_or_reduces(monkeypatch, cap):
    orders = _orders(monkeypatch)
    monkeypatch.setattr(orders, "FM_MIROFISH_MAX_REDUCTION", cap)
    sizing = {"shares": 100, "entry_price": 50.0}
    attr = orders.apply_mirofish_sizing("AAPL", sizing, {"side": "buy", "decision": "BUY"})
    assert sizing["shares"] == 100
    assert attr["applied"] is False


def test_sizing_skips_sell_hold_live_and_fractional(monkeypatch):
    orders = _orders(monkeypatch)
    for signal in ({"side": "sell", "decision": "SELL"},
                   {"side": "buy", "decision": "HOLD"}):
        sizing = {"shares": 100}
        assert orders.apply_mirofish_sizing("AAPL", sizing, signal)["applied"] is False
        assert sizing["shares"] == 100
    monkeypatch.setattr(orders, "_paper_mode", lambda: False)
    sizing = {"shares": 100}
    assert orders.apply_mirofish_sizing("AAPL", sizing, {"side": "buy", "decision": "BUY"})["reason"] == "paper_only"
    monkeypatch.setattr(orders, "_paper_mode", lambda: True)
    sizing = {"shares": 100.5}
    assert orders.apply_mirofish_sizing("AAPL", sizing, {"side": "buy", "decision": "BUY"})["reason"] == "invalid_shares"
    assert sizing["shares"] == 100.5


def test_sizing_calendar_unavailable_has_no_weekday_fallback(monkeypatch):
    orders = _orders(monkeypatch)
    monkeypatch.setattr(orders, "_mirofish_exchange_open_dates", lambda: None)
    sizing = {"shares": 100}
    attr = orders.apply_mirofish_sizing("AAPL", sizing, {"side": "buy", "decision": "BUY"})
    assert attr["reason"] == "calendar_unavailable"
    assert sizing["shares"] == 100
    assert orders._mirofish_next_session("2026-11-25", None) is None
    assert orders._mirofish_is_trading_day("2026-11-25", None) is False


def test_sizing_skips_thanksgiving_and_requires_open_forecast_session(monkeypatch):
    orders = _orders(monkeypatch)
    monkeypatch.setattr(orders, "_mirofish_et_now",
                        lambda: datetime(2026, 11, 26, 10, 0, tzinfo=ZoneInfo("America/New_York")))
    sizing = {"shares": 100}
    assert orders.apply_mirofish_sizing("AAPL", sizing, {"side": "buy", "decision": "BUY"})["reason"] == "stale_forecast"
    monkeypatch.setattr(orders, "_mirofish_et_now",
                        lambda: datetime(2026, 11, 27, 10, 0, tzinfo=ZoneInfo("America/New_York")))
    monkeypatch.setattr(orders, "_mirofish_latest_valid_forecast",
                        lambda: _bear_record("2026-11-26"))
    sizing = {"shares": 100}
    assert orders.apply_mirofish_sizing("AAPL", sizing, {"side": "buy", "decision": "BUY"})["reason"] == "stale_forecast"
    assert sizing["shares"] == 100


def test_order_doc_persists_score_tilt_attribution(monkeypatch):
    orders = _orders(monkeypatch)

    class Collection:
        def __init__(self):
            self.docs = []
        def find_one(self, query):
            return None
        def insert_one(self, doc):
            self.docs.append(copy.deepcopy(doc))
            return NS(inserted_id="order-1")
        def update_one(self, *a, **k):
            return NS(matched_count=1)

    signals, order_col = Collection(), Collection()
    monkeypatch.setattr(orders, "get_collection",
                        lambda name: signals if name == "signals" else order_col)
    monkeypatch.setattr(orders, "get_live_entry_price", lambda ticker: {"price": 100.0, "source": "fixture"})
    monkeypatch.setattr(orders, "run_all_checks", lambda *a: (True, []))
    monkeypatch.setattr(orders, "get_account", lambda: {"equity": 100_000.0})
    monkeypatch.setattr(orders, "calc_position_size", lambda *a: {
        "shares": 100, "position_value": 10_000.0, "position_pct_equity": 10.0,
        "stop_distance": 3.0, "stop_price": 97.0, "target_price": 112.0})
    import signals.macro as macro
    monkeypatch.setattr(macro, "dynamic_position_cap", lambda: (20.0, "fixture"))
    monkeypatch.setattr(orders, "get_trading_client", lambda: NS(
        submit_order=lambda req: NS(id="broker-1", status="accepted")))
    tilt_attr = {"status": "applied", "applied": True, "tilt": -0.02,
                 "pre_tilt_decision": "BUY", "post_tilt_decision": "HOLD"}
    signal = {"_id": "sig-1", "ticker": "AAPL", "run_id": "run", "decision": "BUY",
              "side": "buy", "order_type": "limit", "latest_close": 100.0, "atr": 2.0,
              "final_score": 0.38, "final_score_base": 0.40,
              "mirofish_tilt": tilt_attr}

    result = orders.place_order(signal)

    assert result["status"] == "submitted"
    doc = order_col.docs[0]
    assert doc["mirofish_tilt"] == tilt_attr
    assert doc["sizing"]["mirofish_score_tilt"] == tilt_attr
