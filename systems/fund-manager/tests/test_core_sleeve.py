"""Core sleeve tests (FM v2, VAL-CORE-001..009).

The Alpaca account is shared with other sleeves, so every core-sleeve path is
pinned to FM-scoped ownership (`positions` ledger / sleeve=core order docs) and
to flag-off no-op behavior. All Mongo/broker access is stubbed — no live writes.
"""

import math
import os
import sys
from datetime import datetime, time, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from execution import core_sleeve, risk


ET_NOW = datetime(2026, 8, 29, 17, 0, tzinfo=timezone.utc)  # Sat, after Friday close

# Concrete dates with known business-day gaps (Jul 29 2026 = Wed, Aug 28 = Fri):
LAST_REBALANCE_INTERVAL_DONE = datetime(2026, 7, 29, 13, 0, tzinfo=timezone.utc)
LAST_REBALANCE_YESTERDAY = datetime(2026, 8, 28, 13, 0, tzinfo=timezone.utc)


def _matches(doc, query):
    for key, val in (query or {}).items():
        if isinstance(val, dict):
            continue  # operator clauses ($in/$gte) pass through in these stubs
        if doc.get(key) != val:
            return False
    return True


class _Collection:
    def __init__(self, docs=None):
        self.docs = list(docs or [])
        self.inserted = []
        self.updates = []
        self.replaced = []

    def find(self, *args, **kwargs):
        query = args[0] if args else None
        return [d for d in self.docs if _matches(d, query)]

    def find_one(self, query=None, *args, **kwargs):
        for doc in self.docs:
            if _matches(doc, query):
                return doc
        return None

    def insert_one(self, doc):
        self.inserted.append(doc)
        self.docs.append(dict(doc))
        return SimpleNamespace(inserted_id=f"id-{len(self.inserted)}")

    def update_one(self, query, update, **kwargs):
        self.updates.append((query, update, kwargs))
        matched = False
        for doc in self.docs:
            if _matches(doc, query):
                matched = True
                doc.update(update.get("$set", {}))
                for key, value in update.get("$inc", {}).items():
                    doc[key] = doc.get(key, 0) + value
                break
        if kwargs.get("upsert") and not matched:
            inserted = dict(update.get("$setOnInsert", {}))
            inserted.update(update.get("$set", {}))
            # Compatibility observation for the legacy assertions below:
            # production now uses an atomic update/upsert, not replace_one.
            self.replaced.append((query, inserted))
        return SimpleNamespace(modified_count=1)

    def replace_one(self, query, doc, **kwargs):
        self.replaced.append((query, doc))
        return SimpleNamespace(modified_count=1, upserted_id="core")

    def create_index(self, keys, unique=False, name=None):
        self._indexes = getattr(self, "_indexes", {})
        self._indexes[name or "idx"] = {
            "unique": bool(unique),
            "key": list(keys) if isinstance(keys, list) else [(keys, 1)],
        }

    def index_information(self):
        return dict(getattr(self, "_indexes", {}))


class _Broker:
    """Shared-account broker: deliberately holds non-FM lots the core must
    never enumerate (VAL-CORE-009)."""

    def __init__(self):
        self.submitted = []

    def get_all_positions(self):
        return [SimpleNamespace(symbol="RGLD", market_value=99999.0)]

    def submit_order(self, request):
        self.submitted.append(request)
        return SimpleNamespace(id=f"alpaca-{len(self.submitted)}", status="accepted")

    def get_order_by_client_id(self, coid):
        return None


# Authoritative weekday sessions after the Jul 29 interval anchor (22 of them
# → interval_elapsed at ET_NOW); the calendar surface supplies these in live.
_INTERVAL_SESSION_DATES = [
    "2026-07-30", "2026-07-31",
    "2026-08-03", "2026-08-04", "2026-08-05", "2026-08-06", "2026-08-07",
    "2026-08-10", "2026-08-11", "2026-08-12", "2026-08-13", "2026-08-14",
    "2026-08-17", "2026-08-18", "2026-08-19", "2026-08-20", "2026-08-21",
    "2026-08-24", "2026-08-25", "2026-08-26", "2026-08-27", "2026-08-28",
]
_INTERVAL_SESSIONS = [
    {"date": session_date, "close": time(16, 0)}
    for session_date in _INTERVAL_SESSION_DATES
]


def _collections(positions=None, orders=None):
    return {
        "positions": _Collection(positions or []),
        "orders": _Collection(orders or []),
        "core_state": _Collection(),
    }


ACCOUNT = {"equity": 100000.0, "last_equity": 100000.0, "buying_power": 300000.0, "cash": 40000.0}


def _good_data(spy_price=500.0, rising=True):
    if rising:
        spx = [5000.0 + i * 0.1 for i in range(210)]  # close > MA, tiny rv
    else:
        spx = [5000.0 - i * 0.1 for i in range(210)]  # close < MA
    return spx, spy_price


def _run_core(broker, collections, *, spx, spy_price, position_docs=None, order_docs=None,
              day_trade=(True, "ok"), lev_env=None, now=ET_NOW):
    def _coll(name):
        return collections.get(name) or _Collection()

    ts = now - __import__("datetime").timedelta(seconds=5)
    patches = [
        patch.object(core_sleeve, "core_enabled", return_value=True),
        patch.object(core_sleeve, "fetch_spx_closes_completed", return_value=spx),
        patch.object(core_sleeve, "fetch_exchange_sessions",
                     return_value=_INTERVAL_SESSIONS),
        patch.object(core_sleeve, "fetch_spy_nbbo",
                     return_value=(round(spy_price * 0.999, 2), round(spy_price * 1.001, 2), ts)),
        patch.object(core_sleeve, "get_collection", side_effect=_coll),
        patch("execution.risk.get_collection", side_effect=_coll),
        patch("execution.risk.get_account", return_value=dict(ACCOUNT)),
        patch("execution.core_sleeve._get_broker", return_value=broker),
        patch("execution.day_trade_guard.assert_not_day_trade", return_value=day_trade),
    ]
    if lev_env:
        patches.append(patch.dict("os.environ", lev_env))
    with patch.multiple("execution.risk", get_trading_client=lambda: broker):
        for p in patches:
            p.start()
        try:
            result = core_sleeve.run_core_pass(now=now)
        finally:
            for p in patches:
                p.stop()
    return result


# ── VAL-CORE-001: flag off ⇒ zero behavior ─────────────────────────────────

def test_flag_off_is_full_noop():
    broker, collections = _Broker(), _collections()
    with patch.object(core_sleeve, "core_enabled", return_value=False), \
         patch.object(core_sleeve, "get_collection", side_effect=collections.get), \
         patch.object(core_sleeve, "_get_broker", return_value=broker):
        result = core_sleeve.run_core_pass(now=ET_NOW)

    assert result["status"] == "disabled"
    assert broker.submitted == []
    assert collections["core_state"].replaced == []
    assert collections["orders"].inserted == []
    assert core_sleeve.core_enabled() is False  # default unset


# ── VAL-CORE-002: regime gate math + boundaries + clamp ────────────────────

def test_regime_gate_boundary_math():
    params = core_sleeve.get_core_params()
    assert params["max_lev"] == pytest.approx(1.35)

    lev = core_sleeve.compute_lev_target
    assert lev(5010.0, 5000.0, 0.10) == pytest.approx(1.35)   # above MA, rv under cap
    assert lev(5000.0, 5000.0, 0.10) == pytest.approx(1.0)    # exactly at MA → capped
    assert lev(4990.0, 5000.0, 0.10) == pytest.approx(1.0)    # below MA
    assert lev(5010.0, 5000.0, 0.20) == pytest.approx(1.0)    # rv exactly at cap → capped
    assert lev(5010.0, 5000.0, 0.21) == pytest.approx(1.0)    # rv above cap


def test_regime_gate_never_below_1x_and_never_above_cap():
    # Out-of-domain CORE_MAX_LEV now fails closed (VAL-CORE-002: finite [1.0, 1.35])
    with patch.dict("os.environ", {"CORE_MAX_LEV": "0.5"}):
        with pytest.raises(core_sleeve.CoreConfigError):
            core_sleeve.get_core_params()
    with patch.dict("os.environ", {"CORE_MAX_LEV": "2.0"}):
        with pytest.raises(core_sleeve.CoreConfigError):
            core_sleeve.get_core_params()
    # default: exactly the configured cap, never above
    assert core_sleeve.compute_lev_target(5010.0, 5000.0, 0.10) == pytest.approx(1.35)


def test_compute_regime_from_series():
    rising, _ = _good_data(rising=True)
    regime = core_sleeve.compute_regime(rising)
    assert regime["ok"] is True
    assert regime["regime"] == "leveraged"
    assert regime["lev_target"] == pytest.approx(1.35)
    assert regime["rv20"] < 0.20

    falling, _ = _good_data(rising=False)
    regime = core_sleeve.compute_regime(falling)
    assert regime["regime"] == "capped_at_1x"
    assert regime["lev_target"] == pytest.approx(1.0)

    regime = core_sleeve.compute_regime([5000.0] * 50)  # insufficient history
    assert regime["ok"] is False
    assert regime["lev_target"] == pytest.approx(1.0)


# ── VAL-CORE-003: target shares math ────────────────────────────────────────

def test_target_shares_math():
    shares = core_sleeve.compute_target_shares
    assert shares(100000.0, 0.60, 1.35, 500.0) == 162      # floor(81000/500)
    assert shares(100000.0, 0.60, 1.0, 500.0) == 120       # floor(60000/500)
    assert shares(100000.0, 0.60, 1.35, 501.0) == math.floor(81000 / 501)
    assert shares(0.0, 0.60, 1.35, 500.0) == 0
    assert shares(100000.0, 0.60, 1.35, 0.0) == 0


# ── VAL-CORE-004: rebalance triggers (4 scenarios + boundary) ──────────────

def test_rebalance_triggers_four_scenarios():
    rb = core_sleeve.rebalance_reason
    params = core_sleeve.get_core_params()

    # 1) in-band, recent rebalance → no-op
    assert rb(current_shares=120, spy_price=500.0, equity=100000.0,
              target_shares=122, last_rebalance=LAST_REBALANCE_YESTERDAY, now=ET_NOW) is None
    # drift exactly at the band boundary → strict > required → no-op
    # (|120−130| × $500 / $100k = exactly 0.05)
    assert rb(current_shares=120, spy_price=500.0, equity=100000.0,
              target_shares=130, last_rebalance=LAST_REBALANCE_YESTERDAY, now=ET_NOW) is None
    # 2) out-of-band (6% drift: |120−132| × 500 / 100000 = 0.06)
    reason = rb(current_shares=120, spy_price=500.0, equity=100000.0,
                target_shares=132, last_rebalance=LAST_REBALANCE_YESTERDAY, now=ET_NOW)
    assert reason is not None and reason.startswith("drift_band")
    # 3) interval elapsed (22 authoritative sessions since Jul 29), drift tiny
    assert rb(current_shares=120, spy_price=500.0, equity=100000.0,
              target_shares=121, last_rebalance=LAST_REBALANCE_INTERVAL_DONE,
              now=ET_NOW, session_dates=_INTERVAL_SESSIONS) == "interval_elapsed"
    # 4) T+1 day-1: rebalanced yesterday, in-band → no-op
    assert rb(current_shares=120, spy_price=500.0, equity=100000.0,
              target_shares=121, last_rebalance=LAST_REBALANCE_YESTERDAY, now=ET_NOW) is None
    # initial entry: no current position at all
    assert rb(current_shares=0, spy_price=500.0, equity=100000.0,
              target_shares=162, last_rebalance=None, now=ET_NOW) == "initial_entry"


# ── VAL-CORE-005/006: T+1-safe marketable-limit execution ──────────────────

def _core_docs_state(collections):
    return collections


def test_core_rebalance_down_respects_t1_guard():
    broker = _Broker()
    collections = _collections(
        positions=[{"ticker": "SPY", "status": "OPEN", "sleeve": "core", "qty": 200.0, "avg_entry_price": 480.0}]
    )
    spx, price = _good_data()

    result = _run_core(broker, collections, spx=spx, spy_price=price,
                       day_trade=(False, "opened today"))
    assert result["status"] == "blocked_t1"
    assert broker.submitted == []
    assert collections["orders"].inserted == []

    # next day the sell is allowed
    result = _run_core(broker, collections, spx=spx, spy_price=price, day_trade=(True, "ok"))
    assert result["status"] == "submitted"
    assert len(broker.submitted) == 1
    req = broker.submitted[0]
    assert type(req).__name__ == "LimitOrderRequest"  # marketable LIMIT, never market
    assert str(req.side).endswith("SELL")
    assert req.qty == 38  # 200 current → target 162: sell the 38-share excess
    assert float(req.limit_price) < price  # sell-side marketable (crosses the spread)
    doc = collections["orders"].replaced[-1][1]  # atomic unique upsert by coid
    assert doc["sleeve"] == "core"
    assert doc["order_type"] == "limit"


def test_core_buy_is_marketable_limit_tagged_core():
    broker = _Broker()
    collections = _collections()
    spx, price = _good_data()

    result = _run_core(broker, collections, spx=spx, spy_price=price)
    assert result["status"] == "submitted"
    req = broker.submitted[0]
    assert type(req).__name__ == "LimitOrderRequest"
    assert str(req.side).endswith("BUY")
    assert req.qty == 162
    assert float(req.limit_price) >= round(price * 1.001, 2)  # marketable for buys
    doc = collections["orders"].replaced[-1][1]  # atomic unique upsert by coid
    assert doc["sleeve"] == "core"
    assert doc["ticker"] == "SPY"
    assert doc["order_type"] == "limit"
    assert doc["status"] == "submitted"


# ── VAL-CORE-008: core_state persistence ────────────────────────────────────

def test_core_state_persisted_complete():
    broker = _Broker()
    collections = _collections()
    spx, price = _good_data()

    _run_core(broker, collections, spx=spx, spy_price=price)
    assert len(collections["core_state"].replaced) == 1
    doc = collections["core_state"].replaced[0][1]
    for key in ("date", "regime", "lev_target", "target_pct", "target_shares",
                "last_rebalance", "as_of"):
        assert key in doc, f"core_state missing {key}"
    assert doc["regime"] == "leveraged"
    assert doc["lev_target"] == pytest.approx(1.35)
    assert doc["target_pct"] == pytest.approx(0.60)
    assert doc["target_shares"] == 162
    assert isinstance(doc["as_of"], datetime)          # BSON dates, not strings
    # Submission creates PENDING only: the interval anchor advances solely on
    # terminal full fill (VAL-CORE-006) — no prior anchor here → None.
    assert doc["status"] == "pending"
    assert isinstance(doc["client_order_id"], str) and doc["client_order_id"]
    assert doc["last_rebalance"] is None


def test_core_state_hold_keeps_last_rebalance():
    broker = _Broker()
    prior_state = {"_id": "core", "regime": "capped_at_1x", "lev_target": 1.0,
                   "target_pct": 0.60, "target_shares": 162,
                   "last_rebalance": LAST_REBALANCE_YESTERDAY,
                   "as_of": LAST_REBALANCE_YESTERDAY}
    collections = {
        "positions": _Collection(
            [{"ticker": "SPY", "status": "OPEN", "sleeve": "core", "qty": 162.0, "avg_entry_price": 500.0}]
        ),
        "orders": _Collection(),
        "core_state": _Collection([prior_state]),
    }
    spx, price = _good_data()

    result = _run_core(broker, collections, spx=spx, spy_price=price, now=ET_NOW)
    # 162 current vs target 162 → in-band, day-1 → hold
    assert result["status"] in ("hold", "no_rebalance")
    assert broker.submitted == []
    doc = collections["core_state"].replaced[0][1]
    assert doc["last_rebalance"] == LAST_REBALANCE_YESTERDAY  # unchanged on hold
    assert doc["action"] in ("hold", "no_rebalance")


def test_regime_data_failure_fails_closed_no_orders():
    broker = _Broker()
    collections = _collections()
    result = _run_core(broker, collections, spx=[], spy_price=500.0)

    assert result["status"] in ("regime_unavailable", "data_unavailable")
    assert broker.submitted == []
    assert collections["orders"].inserted == []
    doc = collections["core_state"].replaced[0][1]
    assert doc["regime"] in ("insufficient_data", "unavailable")
    assert doc["lev_target"] == pytest.approx(1.0)
    assert doc["action"] in ("no_order", "hold", "no_rebalance")


# ── VAL-CORE-007: heat separation + sleeve-aware run_all_checks ────────────

def test_core_heat_uses_separate_budget():
    # Incremental-margin semantics (VAL-CORE-007): heat = max(0, qP/E − 0.60).
    from execution import risk
    collections = _collections(
        positions=[{"ticker": "SPY", "status": "OPEN", "sleeve": "core", "qty": 60.0, "avg_entry_price": 500.0}]
    )
    with patch.object(core_sleeve, "fetch_spy_price", return_value=500.0), \
         patch.object(core_sleeve, "current_decision_price", return_value=500.0), \
         patch("execution.core_sleeve.get_collection", side_effect=collections.get):
        ok, msg = risk.check_core_heat(ACCOUNT)  # gross 0.30 → heat max(0, −0.30) = 0 < 0.35
    assert ok is True

    collections2 = _collections(
        positions=[{"ticker": "SPY", "status": "OPEN", "sleeve": "core",
                    "qty": 7200.0, "avg_entry_price": 500.0}]
    )
    with patch.object(core_sleeve, "fetch_spy_price", return_value=500.0), \
         patch.object(core_sleeve, "current_decision_price", return_value=500.0), \
         patch("execution.core_sleeve.get_collection", side_effect=collections2.get):
        ok, msg = risk.check_core_heat(ACCOUNT)  # gross 36.0 → incremental heat 35.4 > 0.35
    assert ok is False
    assert "core_heat" in msg


def test_run_all_checks_core_sleeve_skips_satellite_checks():
    from execution import risk
    calls = []
    signal = {"latest_close": 500.0, "atr": 5.0}
    broker = _Broker()
    collections = _collections()

    with patch.multiple(
        "execution.risk",
        get_account=lambda: dict(ACCOUNT),
        check_circuit_breaker=lambda a: (True, "ok"),
        check_portfolio_heat=lambda a: calls.append("satellite_heat") or (True, "ok"),
        check_core_heat=lambda a: calls.append("core_heat") or (True, "ok"),
        check_vix=lambda *a, **k: (True, "ok"),
        check_existing_position=lambda t: calls.append("existing") or (True, "ok"),
        check_family_exposure=lambda t, a, e=0.0: calls.append("family") or (True, "ok"),
        check_book_saturation=lambda a: calls.append("saturation") or (True, "ok"),
        get_trading_client=lambda: broker,
    ):
        ok, reasons = risk.run_all_checks("SPY", signal, sleeve="core")

    assert ok is True
    assert "family" not in calls and "saturation" not in calls
    assert "existing" not in calls          # core always holds SPY
    assert "satellite_heat" not in calls    # separate budget, not MAX_HEAT
    assert "core_heat" in calls


def test_run_all_checks_satellite_path_unchanged():
    from execution import risk
    calls = []
    signal = {"latest_close": 100.0, "atr": 2.0}
    broker = _Broker()
    collections = _collections()

    with patch.multiple(
        "execution.risk",
        get_account=lambda: dict(ACCOUNT),
        check_circuit_breaker=lambda a: (True, "ok"),
        check_portfolio_heat=lambda a: calls.append("satellite_heat") or (True, "ok"),
        check_core_heat=lambda a: calls.append("core_heat") or (True, "ok"),
        check_vix=lambda *a, **k: (True, "ok"),
        check_existing_position=lambda t: (True, "ok"),
        check_family_exposure=lambda t, a, e=0.0: calls.append("family") or (True, "ok"),
        check_book_saturation=lambda a: calls.append("saturation") or (True, "ok"),
        get_trading_client=lambda: broker,
    ):
        ok, reasons = risk.run_all_checks("AAPL", signal)  # default sleeve

    assert ok is True
    assert "family" in calls and "saturation" in calls and "satellite_heat" in calls
    assert "core_heat" not in calls


# ── VAL-CORE-009: FM-scoped core position only ─────────────────────────────

def test_core_position_is_fm_scoped_never_broker():
    broker = _Broker()  # holds a huge non-FM SPY-like account
    collections = _collections(
        positions=[{"ticker": "SPY", "status": "OPEN", "sleeve": "core", "qty": 42.0, "avg_entry_price": 500.0}]
    )
    with patch.object(core_sleeve, "get_collection", side_effect=collections.get), \
         patch.object(core_sleeve, "_get_broker", return_value=broker):
        state = core_sleeve.core_position_state()
    assert state["shares"] == 42

    # no FM record → 0 even though the broker response has positions
    collections_empty = _collections()
    with patch.object(core_sleeve, "get_collection", side_effect=collections_empty.get), \
         patch.object(core_sleeve, "_get_broker", return_value=broker):
        assert core_sleeve.core_position_state()["shares"] == 0

    # Mongo failure → fail closed to 0
    with patch.object(core_sleeve, "get_collection", side_effect=RuntimeError("mongo down")), \
         patch.object(core_sleeve, "_get_broker", return_value=broker):
        assert core_sleeve.core_position_state()["shares"] == 0

    # fallback: sleeve=core filled order docs count when ledger has no SPY row yet
    collections_orders = _collections(
        orders=[
            {"ticker": "SPY", "sleeve": "core", "side": "buy", "status": "filled", "shares": 100},
            {"ticker": "SPY", "sleeve": "core", "side": "sell", "status": "filled", "shares": 40},
            {"ticker": "SPY", "sleeve": "satellite", "side": "buy", "status": "filled", "shares": 999},
        ]
    )
    with patch.object(core_sleeve, "get_collection", side_effect=collections_orders.get), \
         patch.object(core_sleeve, "_get_broker", return_value=broker):
        assert core_sleeve.core_position_state()["shares"] == 60


def test_core_rebalance_dedup_one_core_order_per_day():
    broker = _Broker()
    collections = _collections(
        orders=[{"ticker": "SPY", "sleeve": "core", "side": "buy", "status": "submitted",
                 "shares": 100, "createdAt": ET_NOW.replace(tzinfo=None)}]
    )
    spx, price = _good_data()
    result = _run_core(broker, collections, spx=spx, spy_price=price)
    assert result["status"] in ("skipped", "deduped", "already_submitted")
    assert broker.submitted == []
