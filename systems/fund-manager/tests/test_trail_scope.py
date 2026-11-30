"""FM exit account-scope regression tests.

The Alpaca paper account is shared with the AI-team sleeve.  These fixtures
keep AI-team lots in the broker response while only the FM-owned positions
collection is eligible for exit decisions.
"""

import os
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from execution import orders, risk


INCIDENT_SYMBOLS = {"RGLD", "PLTR", "TDY"}
FM_SYMBOLS = {"FMONE", "FMTWO"}


def _broker_position(symbol: str, *, current: float = 70.0, entry: float = 50.0):
    return SimpleNamespace(
        symbol=symbol,
        current_price=current,
        qty=10,
        unrealized_plpc=(current - entry) / entry,
        avg_entry_price=entry,
        market_value=current * 10,
        unrealized_pl=(current - entry) * 10,
    )


class _Collection:
    def __init__(self, docs=None):
        self.docs = list(docs or [])
        self.inserted = []
        self.updates = []

    def find(self, *args, **kwargs):
        return list(self.docs)

    def find_one(self, query=None, *args, **kwargs):
        if query and query.get("_id") in FM_SYMBOLS:
            return {"_id": query["_id"], "hwm_price": 100.0, "avg_entry_price": 50.0}
        return None

    def insert_one(self, doc):
        self.inserted.append(doc)
        return SimpleNamespace(inserted_id=f"order-{len(self.inserted)}")

    def update_one(self, query, update, **kwargs):
        self.updates.append((query, update, kwargs))
        return SimpleNamespace(modified_count=1, modifiedCount=1)


class _Broker:
    def __init__(self, positions):
        self.positions = positions
        self.submitted = []

    def get_all_positions(self):
        return self.positions

    def get_open_position(self, ticker):
        return next((p for p in self.positions if p.symbol == ticker), None)

    def submit_order(self, request):
        self.submitted.append(request)
        return SimpleNamespace(id=f"alpaca-{len(self.submitted)}", status="accepted")


@pytest.fixture
def mixed_account():
    """FM positions plus the three known non-FM incident lots."""
    positions = [_broker_position(symbol) for symbol in sorted(FM_SYMBOLS | INCIDENT_SYMBOLS)]
    tracking = _Collection(
        [
            {"ticker": "FMONE", "status": "OPEN", "side": "long"},
            {"ticker": "FMTWO", "status": "OPEN", "side": "long"},
        ]
    )
    broker = _Broker(positions)
    return broker, tracking


def _mongo_collections(tracking):
    return {
        "positions": tracking,
        "orders": _Collection(),
        "position_hwm": _Collection(),
    }


def test_fm_tracked_symbols_fail_closed_and_ignore_closed_records():
    tracking = _Collection(
        [
            {"ticker": "FMONE", "status": "OPEN"},
            {"ticker": "closed-fm", "status": "CLOSED"},
            {"ticker": "not-fm", "status": "CLOSED"},
        ]
    )
    with patch("execution.risk.get_collection", return_value=tracking):
        assert risk._fm_tracked_symbols() == {"FMONE"}

    with patch("execution.risk.get_collection", side_effect=RuntimeError("mongo unavailable")):
        assert risk._fm_tracked_symbols() == set()


def test_trail_submits_only_for_fm_tracked_positions(mixed_account):
    broker, tracking = mixed_account
    collections = _mongo_collections(tracking)

    with patch.object(orders, "get_trading_client", return_value=broker), \
         patch("execution.risk.get_trading_client", return_value=broker), \
         patch.object(orders, "get_collection", side_effect=collections.get), \
         patch("execution.risk.get_collection", return_value=tracking), \
         patch("db.mongo.get_collection", side_effect=collections.get), \
         patch.object(orders, "EXIT_CHANDELIER", False), \
         patch.object(orders, "_record_reflection_on_close", return_value=None), \
         patch("execution.day_trade_guard.assert_not_day_trade", return_value=(True, "ok")):
        results = orders.trail_profit_stops()

    submitted = {r["ticker"] for r in results if r.get("status") == "submitted"}
    assert submitted == FM_SYMBOLS
    assert submitted.isdisjoint(INCIDENT_SYMBOLS)
    assert {request.symbol for request in broker.submitted} == FM_SYMBOLS


def test_auto_exit_submits_only_for_fm_tracked_positions(mixed_account):
    broker, tracking = mixed_account
    broker.positions = [
        _broker_position(symbol, current=40.0, entry=50.0)
        for symbol in sorted(FM_SYMBOLS | INCIDENT_SYMBOLS)
    ]
    collections = _mongo_collections(tracking)

    with patch.object(orders, "get_trading_client", return_value=broker), \
         patch("execution.risk.get_trading_client", return_value=broker), \
         patch.object(orders, "get_collection", side_effect=collections.get), \
         patch("execution.risk.get_collection", return_value=tracking), \
         patch("db.mongo.get_collection", side_effect=collections.get), \
         patch("execution.risk.check_thesis_intact", return_value=(False, "broken")), \
         patch.object(orders, "_record_reflection_on_close", return_value=None), \
         patch("execution.day_trade_guard.assert_not_day_trade", return_value=(True, "ok")):
        results = orders.auto_exit_stop_violations()

    submitted = {r["ticker"] for r in results if r.get("status") == "submitted"}
    assert submitted == FM_SYMBOLS
    assert submitted.isdisjoint(INCIDENT_SYMBOLS)
    assert {request.symbol for request in broker.submitted} == FM_SYMBOLS


def test_signal_sell_refuses_untracked_broker_lot(mixed_account):
    broker, tracking = mixed_account
    signal = {"_id": "signal-1", "ticker": "RGLD", "decision": "SELL"}
    signal_collection = _Collection()
    order_collection = _Collection()

    def collection_for(name):
        return {
            "positions": tracking,
            "signals": signal_collection,
            "orders": order_collection,
        }.get(name)

    with patch.object(orders, "get_trading_client", return_value=broker), \
         patch.object(orders, "get_collection", side_effect=collection_for), \
         patch("execution.risk.get_collection", return_value=tracking), \
         patch("db.mongo.get_collection", side_effect=collection_for):
        result = orders.place_sell_order(signal)

    assert result["status"] == "skipped"
    assert "not_fm_tracked" in result["reasons"]
    assert broker.submitted == []
    assert signal_collection.updates


def test_all_exit_scans_fail_closed_without_fm_tracking():
    broker = _Broker([_broker_position(symbol) for symbol in sorted(INCIDENT_SYMBOLS)])
    tracking = _Collection()
    collections = _mongo_collections(tracking)

    with patch.object(orders, "get_trading_client", return_value=broker), \
         patch("execution.risk.get_trading_client", return_value=broker), \
         patch.object(orders, "get_collection", side_effect=collections.get), \
         patch("execution.risk.get_collection", return_value=tracking), \
         patch("db.mongo.get_collection", side_effect=collections.get):
        assert orders.trail_profit_stops() == []
        assert orders.auto_exit_stop_violations() == []

    assert broker.submitted == []