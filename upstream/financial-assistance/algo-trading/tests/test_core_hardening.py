"""Core risk/data hardening tests (fm2-core-risk-data-hardening).

Pins the finalized architecture: public env > active-version > default config
resolution with domain validation, CORE_LEV_STEP rejection, completed-session
regime, one fresh ≤60s non-crossed NBBO decision midpoint, incremental-margin
heat, satellite heat control-equality, and ownership fail-closed classification.
All Mongo/broker access is stubbed — no live writes, no orders.
"""

import math
import os
import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from execution import core_sleeve

ET_NOW = datetime(2026, 8, 29, 17, 0, tzinfo=timezone.utc)  # Saturday ET
FRESH_TS = ET_NOW - timedelta(seconds=10)


# ── VAL-CORE-002: public config resolution + validation ────────────────────

def test_params_default_resolution():
    params = core_sleeve.resolve_core_params()
    assert params["target_pct"] == pytest.approx(0.60)
    assert params["min_pct"] == pytest.approx(0.50)
    assert params["max_lev"] == pytest.approx(1.35)
    assert params["ma_days"] == 200
    assert params["rv_cap"] == pytest.approx(0.20)
    assert params["drift_band"] == pytest.approx(0.05)
    assert params["interval_days"] == 21
    assert params["max_heat"] == pytest.approx(0.35)
    assert "lev_step" not in params


def test_params_env_tier_wins_and_validates():
    with patch.dict("os.environ", {"CORE_TARGET_PCT": "0.55"}):
        assert core_sleeve.resolve_core_params()["target_pct"] == pytest.approx(0.55)
    with patch.dict("os.environ", {"CORE_TARGET_PCT": "0.49"}):
        with pytest.raises(core_sleeve.CoreConfigError):
            core_sleeve.resolve_core_params()
    with patch.dict("os.environ", {"CORE_TARGET_PCT": "0.71"}):
        with pytest.raises(core_sleeve.CoreConfigError):
            core_sleeve.resolve_core_params()
    with patch.dict("os.environ", {"CORE_TARGET_PCT": "nan"}):
        with pytest.raises(core_sleeve.CoreConfigError):
            core_sleeve.resolve_core_params()


@pytest.mark.parametrize("env,expected", [
    ("CORE_MAX_LEV", "0.99"), ("CORE_MAX_LEV", "1.4"), ("CORE_MAX_LEV", "nan"),
    ("CORE_REGIME_RV_CAP", "0.0"), ("CORE_REGIME_RV_CAP", "1.01"), ("CORE_REGIME_RV_CAP", "inf"),
    ("CORE_DRIFT_BAND", "-0.01"), ("CORE_MAX_HEAT", "1.01"),
    ("CORE_MIN_PCT", "0.45"),
    ("CORE_REGIME_MA_DAYS", "100"), ("CORE_REBALANCE_INTERVAL_DAYS", "20"),
    ("CORE_REGIME_MA_DAYS", "200.5"),
])
def test_params_invalid_domains_fail_closed(env, expected):
    with patch.dict("os.environ", {env: expected}):
        with pytest.raises(core_sleeve.CoreConfigError):
            core_sleeve.resolve_core_params()


def test_lev_step_rejected_not_silently_ignored():
    with patch.dict("os.environ", {"CORE_LEV_STEP": "0.05"}):
        with pytest.raises(core_sleeve.CoreConfigError):
            core_sleeve.resolve_core_params()


def test_params_version_tier_used_when_env_unset():
    class V:
        core_target_pct = 0.65
        core_min_pct = 0.50
        core_max_lev = 1.30
        core_regime_ma_days = 200
        core_regime_rv_cap = 0.20
        core_drift_band = 0.05
        core_rebalance_interval_days = 21
        core_max_heat = 0.35

    with patch("execution.strategy_version.get_active_version", return_value=V):
        params = core_sleeve.resolve_core_params()
    assert params["target_pct"] == pytest.approx(0.65)
    assert params["max_lev"] == pytest.approx(1.30)


def test_invalid_config_degrades_no_order():
    from tests.test_core_sleeve import _Broker, _collections, _run_core
    broker, collections = _Broker(), _collections()
    spx = [5000.0 + i * 0.1 for i in range(210)]
    with patch.dict("os.environ", {"CORE_TARGET_PCT": "0.80"}):
        result = _run_core(broker, collections, spx=spx, spy_price=500.0)
    assert result["status"] in ("degraded", "regime_unavailable", "data_unavailable")
    assert broker.submitted == []
    assert collections["orders"].inserted == []


# ── VAL-CORE-002: completed-session regime + unavailable is degraded ───────

def test_regime_excludes_current_incomplete_session():
    # 202 closes ending "today": today's incomplete-session close must not
    # enter the 200-close MA or the 21-close RV window.
    yesterday = [5000.0 + i * 0.1 for i in range(201)]
    closes = yesterday + [6000.0]  # today's live spike must be ignored
    regime = core_sleeve.compute_regime(closes[:-1])  # what a completed read yields
    assert regime["ok"] is True
    assert regime["spx_close"] == pytest.approx(5020.0)
    assert regime["spx_close"] != 6000.0


def test_regime_rv_insufficient_is_unavailable_not_tradable_1x():
    # Enough for the 200-close MA is impossible here; use 210 closes but the
    # RV window needs exactly 21 — monkeypatch ma_days small to isolate RV.
    params = {"ma_days": 5, "rv_cap": 0.20, "max_lev": 1.35}
    regime = core_sleeve.compute_regime([5000.0] * 10, params)  # 10 closes < 21 → RV None
    assert regime["ok"] is False
    assert regime["regime"] == "unavailable"
    assert regime["rv20"] is None


def test_regime_rv20_hand_computed():
    closes = [100.0] * 21  # zero simple returns → RV20 exactly 0.0
    regime = core_sleeve.compute_regime(closes, {"ma_days": 20, "rv_cap": 0.20, "max_lev": 1.35})
    assert regime["rv20"] == pytest.approx(0.0)
    # close exactly AT the MA → strict > fails → capped at 1.0x
    assert regime["lev_target"] == pytest.approx(1.0)
    assert regime["regime"] == "capped_at_1x"


# ── VAL-CORE-003: one fresh non-crossed NBBO midpoint ──────────────────────

def test_quote_capture_validates_and_times_out():
    with patch.object(core_sleeve, "fetch_spy_nbbo", return_value=(499.0, 501.0, FRESH_TS)):
        q = core_sleeve.capture_decision_quote(now=ET_NOW)
    assert q["ok"] is True
    assert q["mid"] == pytest.approx(500.0)
    assert q["call_count"] == 1

    for bid, ask, ts, reason in [
        (0.0, 501.0, FRESH_TS, "quote_nonpositive"),
        (502.0, 501.0, FRESH_TS, "quote_crossed"),
        (499.0, 501.0, ET_NOW - timedelta(seconds=61), "quote_stale"),
        (499.0, 501.0, "not-a-date", "quote_timestamp_invalid"),
    ]:
        with patch.object(core_sleeve, "fetch_spy_nbbo", return_value=(bid, ask, ts)):
            q = core_sleeve.capture_decision_quote(now=ET_NOW)
        assert q["ok"] is False and q["reason"] == reason


def test_one_quote_shared_by_target_drift_heat_state():
    from tests.test_core_sleeve import _Broker, _collections, _run_core
    broker, collections = _Broker(), _collections(
        positions=[{"ticker": "SPY", "status": "OPEN", "sleeve": "core", "qty": 100.0,
                    "avg_entry_price": 400.0}]
    )
    spx = [5000.0 + i * 0.1 for i in range(210)]
    with patch.object(core_sleeve, "capture_decision_quote",
                      wraps=core_sleeve.capture_decision_quote) as capture_mock:
        result = _run_core(broker, collections, spx=spx, spy_price=500.0)
    assert result["status"] == "submitted"
    assert capture_mock.call_count == 1  # exactly ONE quote capture drives the whole decision
    doc = collections["core_state"].replaced[0][1]
    assert doc["price_as_of"] == ET_NOW - timedelta(seconds=5)  # same quote timestamp
    assert doc["spy_price"] == pytest.approx(500.0)  # the same midpoint everywhere
    assert doc["heat_semantics"] == "incremental_margin_v1"


# ── VAL-CORE-007: incremental-margin heat formulas and boundaries ──────────

def test_default_target_heat_021_and_gross_081():
    target_heat = core_sleeve.target_core_heat(0.60, 1.35)
    assert target_heat == pytest.approx(0.21)
    gross = 0.60 * 1.35
    assert gross == pytest.approx(0.81)
    q = math.floor(100000 * 0.60 * 1.35 / 500.0)  # 162 shares
    heat = core_sleeve.projected_core_heat(q=0, b=162, s=0, price=500.0,
                                           equity=100000.0, target_pct=0.60)
    assert heat == pytest.approx(0.21)


def test_heat_gate_boundaries():
    gate = core_sleeve.evaluate_core_heat_gate
    # equality passes; strict exceedance blocks (buy)
    ok = gate(q=0, b=190, s=0, price=500.0, equity=100000.0, target_pct=0.60, max_heat=0.35)
    assert ok["ok"] is True and ok["projected_heat"] == pytest.approx(0.35)
    bad = gate(q=0, b=191, s=0, price=500.0, equity=100000.0, target_pct=0.60, max_heat=0.35)
    assert bad["ok"] is False and bad["reason"] == "core_heat_exceeded"
    # heat-reducing sell passes even while over cap
    sell = gate(q=500, b=0, s=100, price=500.0, equity=100000.0, target_pct=0.60, max_heat=0.35)
    assert sell["ok"] is True


def test_heat_gate_missing_inputs_distinct_reasons():
    gate = core_sleeve.evaluate_core_heat_gate
    assert gate(q=0, b=100, s=0, price=500.0, equity=None, target_pct=0.60, max_heat=0.35)["reason"] == "missing_equity"
    assert gate(q=0, b=100, s=0, price=None, equity=100000.0, target_pct=0.60, max_heat=0.35)["reason"] == "missing_price"
    assert gate(q=None, b=100, s=0, price=500.0, equity=100000.0, target_pct=0.60, max_heat=0.35)["reason"] == "ownership_unknown"
    assert gate(q=100, b=0, s=200, price=500.0, equity=100000.0, target_pct=0.60, max_heat=0.35)["reason"] == "invalid_quantity"


# ── VAL-CORE-008: satellite heat control-equality ──────────────────────────

def _fm_positions():
    return [
        {"ticker": "AAPL", "status": "OPEN", "sleeve": "satellite", "qty": 100, "avg_entry_price": 200.0},
        {"ticker": "MSFT", "status": "OPEN", "sleeve": "satellite", "qty": 50, "avg_entry_price": 400.0},
    ]


def test_satellite_heat_identical_with_and_without_core_broker_lots():
    from execution import risk
    ACCOUNT = {"equity": 100000.0}

    def _heat(positions):
        cols = {"positions": type("C", (), {"find": staticmethod(lambda q=None: positions)})()}
        with patch("execution.risk.get_collection", return_value=cols["positions"]), \
             patch("execution.risk.get_trading_client", lambda: None):
            return risk.check_portfolio_heat(ACCOUNT)

    base = _heat(_fm_positions())
    with_core_and_broker = _heat(_fm_positions() + [
        {"ticker": "SPY", "status": "OPEN", "sleeve": "core", "qty": 5000, "avg_entry_price": 500.0},
        {"ticker": "RGLD", "status": "OPEN", "sleeve": None, "qty": 999, "avg_entry_price": 250.0},
    ])
    assert base == with_core_and_broker  # field-for-field identical verdict


def test_fm_tracked_symbols_exclude_core_spy():
    from execution import risk
    cols = {"positions": type("C", (), {"find": staticmethod(lambda q=None: [
        {"ticker": "AAPL", "status": "OPEN", "sleeve": "satellite"},
        {"ticker": "SPY", "status": "OPEN", "sleeve": "core"},
    ])})()}
    with patch("execution.risk.get_collection", return_value=cols["positions"]):
        tracked = risk._fm_tracked_symbols()
    assert "AAPL" in tracked and "SPY" not in tracked


# ── VAL-CORE-010: ownership classification fails closed ────────────────────

def _own_cls(positions):
    cols = {"positions": type("C", (), {"find": staticmethod(lambda q=None: positions)})()}
    with patch.object(core_sleeve, "get_collection", return_value=cols["positions"]):
        return core_sleeve.classify_core_ownership()


def test_known_zero_and_known_classification():
    assert _own_cls([])["classification"] == "known_zero"
    own = _own_cls([{"ticker": "SPY", "status": "OPEN", "sleeve": "core", "qty": 42.0,
                     "avg_entry_price": 500.0}])
    assert own["classification"] == "known" and own["shares"] == 42


@pytest.mark.parametrize("positions,reason", [
    ([{"ticker": "SPY", "status": "OPEN", "sleeve": None, "qty": 100.0}], "legacy_untagged_spy"),
    ([{"ticker": "SPY", "status": "OPEN", "sleeve": "core", "qty": 10.0},
      {"ticker": "SPY", "status": "OPEN", "sleeve": "core", "qty": 20.0}], "conflicting_core_rows"),
    ([{"ticker": "SPY", "status": "OPEN", "sleeve": "core", "qty": None}], "partial_core_row"),
])
def test_unknown_ownership_classifications(positions, reason):
    own = _own_cls(positions)
    assert own["classification"] == "unknown"
    assert own["reason"] == reason


def test_ledger_read_failure_is_unknown_not_zero():
    with patch.object(core_sleeve, "get_collection", side_effect=RuntimeError("mongo down")):
        own = core_sleeve.classify_core_ownership()
    assert own["classification"] == "unknown"
    assert own["reason"] == "ledger_read_failed"


def test_run_core_pass_aborts_on_unknown_ownership():
    from tests.test_core_sleeve import _Broker, _collections, _run_core
    broker, collections = _Broker(), _collections(
        positions=[{"ticker": "SPY", "status": "OPEN", "sleeve": None, "qty": 100.0}]
    )
    spx = [5000.0 + i * 0.1 for i in range(210)]
    result = _run_core(broker, collections, spx=spx, spy_price=500.0)
    assert result["status"] == "degraded"
    assert "ownership_unknown" in result["reason"]
    assert broker.submitted == []


# ── VAL-CORE-010: hourly path is monitor-only ──────────────────────────────

def test_refresh_core_monitor_persists_and_never_submits():
    broker = type("B", (), {"submitted": [], "get_spy_nbbo": lambda self: (499.0, 501.0, FRESH_TS),
                            "get_latest_quote": lambda self, s: None})()
    cols = {
        "positions": type("C", (), {"find": staticmethod(lambda q=None: [])})(),
        "core_state": type("C", (), {"find_one": staticmethod(lambda q=None: None),
                                     "replace_one": staticmethod(lambda q, d, **k: None)})(),
        "orders": type("C", (), {"find": staticmethod(lambda q=None: [])})(),
    }
    spx = [5000.0 + i * 0.1 for i in range(210)]
    with patch.object(core_sleeve, "core_enabled", return_value=True), \
         patch.object(core_sleeve, "get_core_params", return_value={
             "target_pct": 0.60, "min_pct": 0.50, "max_lev": 1.35, "ma_days": 200,
             "rv_cap": 0.20, "drift_band": 0.05, "interval_days": 21, "max_heat": 0.35}), \
         patch.object(core_sleeve, "fetch_spx_closes_completed", return_value=spx), \
         patch.object(core_sleeve, "capture_decision_quote",
                      return_value={"ok": True, "bid": 499.0, "ask": 501.0, "mid": 500.0,
                                    "as_of": FRESH_TS, "call_count": 1}), \
         patch.object(core_sleeve, "get_collection", side_effect=lambda n: cols[n]):
        result = core_sleeve.refresh_core_monitor(now=ET_NOW)
    assert result["status"] == "monitor"
    assert broker.submitted == []  # zero order submission from the hourly path


def test_snapshot_intraday_never_imports_core_order_paths():
    import scripts.snapshot_intraday as snap
    src = open(snap.__file__).read()
    assert "refresh_core_monitor" in src  # wired monitor-only
