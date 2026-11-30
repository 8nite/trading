"""Order-lifecycle safety tests: unfilled / unexecuted order handling.

Regression coverage for the 2026-09-18 audit findings (Fund Manager,
Alpaca paper): naive-datetime sync crash, PyMongo claim attribute,
cancel-before-replace, partial-fill preservation, verified terminal states,
exit-retry dedup, available-qty clamping, and fill-confirmed reflections.

All broker/database interactions use in-memory doubles. No network, no live
state, no ledger writes.
"""

import os
import sys
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace as NS

import pytest

import db.mongo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from execution import orders as O

NOW = datetime(2026, 9, 18, 12, 0, tzinfo=timezone.utc)
OLD = NOW - timedelta(days=3)
UUID = "11111111-1111-4111-8111-111111111111"


class Col:
    """Minimal Mongo collection double supporting the sync query shapes."""

    def __init__(self, docs=()):
        self.docs = [dict(d) for d in docs]

    def _match(self, d, q):
        for k, v in q.items():
            if isinstance(v, dict):
                if "$in" in v and d.get(k) not in v["$in"]:
                    return False
                if "$gte" in v and not (d.get(k) is not None and d.get(k) >= v["$gte"]):
                    return False
                if "$gt" in v and not (d.get(k, 0) > v["$gt"]):
                    return False
                if "$nin" in v and d.get(k) in v["$nin"]:
                    return False
            elif d.get(k) != v:
                return False
        return True

    def find(self, q, *a, **k):
        return [dict(d) for d in self.docs if self._match(d, q)]

    def find_one(self, q, *a, **k):
        for d in self.docs:
            if self._match(d, q):
                return dict(d)
        return None

    def update_one(self, q, update, **k):
        for d in self.docs:
            if self._match(d, q):
                d.update(update.get("$set", {}))
                return NS(matched_count=1, modified_count=1)
        return NS(matched_count=0, modified_count=0)

    def insert_one(self, doc):
        self.docs.append(dict(doc))
        return NS(inserted_id="mock")


class Broker:
    """Broker double with scripted order states."""

    def __init__(self, status="new", qty=10, filled=0, check="canceled"):
        self.status = status
        self.qty = qty
        self.filled = filled
        self.check = check
        self.cancelled = []
        self.submitted = []

    def _order(self, status, filled):
        return NS(status=status, qty=str(self.qty),
                  filled_qty=str(filled), filled_avg_price="99.0",
                  symbol="TEST", side="buy")

    def get_order_by_id(self, oid):
        if self.cancelled:
            if isinstance(self.check, Exception):
                raise self.check
            return self._order(self.check, self.filled)
        return self._order(self.status, self.filled)

    def cancel_order_by_id(self, oid):
        self.cancelled.append(oid)

    def submit_order(self, req):
        self.submitted.append(req)
        return NS(id="mock-new", status="new")

    def get_open_position(self, ticker):
        return NS(qty="63", qty_available="0")


def _base_doc(**kw):
    doc = {
        "_id": "local1", "ticker": "TEST", "side": "buy",
        "order_type": "limit", "status": "submitted",
        "alpacaOrderId": UUID, "entry_price": 99.0,
        "createdAt": OLD, "sizing": {"stop_distance": 5.0, "reward_risk_ratio": 2.0},
    }
    doc.update(kw)
    return doc


def _cols(doc, broker, monkeypatch):
    cols = {"orders": Col([doc]), "core_order_intents": Col([])}
    # sync_orders() imports get_collection from db.mongo at call time, so
    # the double must be installed there (not on execution.orders).
    monkeypatch.setattr(db.mongo, "get_collection",
                        lambda name: cols.setdefault(name, Col([])))
    monkeypatch.setattr(O, "get_trading_client", lambda: broker)
    return cols


def _stub_pricing(monkeypatch):
    monkeypatch.setattr(O, "get_live_entry_price",
                        lambda ticker: {"price": 101.0, "source": "mock"})
    monkeypatch.setattr(O, "LimitOrderRequest", lambda **kw: NS(**kw))
    monkeypatch.setattr(O, "StopLossRequest", lambda **kw: NS(**kw))
    monkeypatch.setattr(O, "TakeProfitRequest", lambda **kw: NS(**kw))


def test_terminal_cancel_preserves_partial_fill(monkeypatch):
    broker = Broker(status="canceled", filled=4)
    cols = _cols(_base_doc(), broker, monkeypatch)
    stats = O.sync_orders()
    row = cols["orders"].docs[0]
    assert row["status"] == "canceled"
    assert row["filled_shares"] == 4
    assert stats["cancelled"] == 1


def test_naive_created_at_does_not_abort_sync(monkeypatch):
    _stub_pricing(monkeypatch)
    doc = _base_doc()
    doc["createdAt"] = OLD.replace(tzinfo=None)  # PyMongo decodes BSON dates naive
    cols = _cols(doc, Broker(status="new"), monkeypatch)
    stats = O.sync_orders()  # must not raise TypeError
    assert stats["repriced"] == 1
    assert cols["orders"].docs[0]["status"] == "cancelled"


def test_reprice_waits_for_confirmed_cancel(monkeypatch):
    _stub_pricing(monkeypatch)
    broker = Broker(status="new", check="pending_cancel")
    cols = _cols(_base_doc(), broker, monkeypatch)
    stats = O.sync_orders()
    assert broker.submitted == []  # no replacement while cancel unconfirmed
    assert cols["orders"].docs[0]["status"] == "submitted"
    assert stats["repriced"] == 0


def test_reprice_exhaustion_leaves_unconfirmed_orders_submitted(monkeypatch):
    broker = Broker(status="new", check="pending_cancel")
    cols = _cols(_base_doc(reprice_count=2), broker, monkeypatch)
    stats = O.sync_orders()
    assert cols["orders"].docs[0]["status"] == "submitted"
    assert stats["cancelled"] == 0
    assert stats["errors"] == 1


def test_sell_dedup_ignores_failed_attempts():
    col = Col([{"ticker": "T", "side": "sell", "createdAt": OLD, "status": "rejected"}])
    assert O._sell_attempted_today(col, "T", NOW - timedelta(hours=1)) is False
    col2 = Col([{"ticker": "T", "side": "sell", "createdAt": NOW, "status": "submitted"}])
    assert O._sell_attempted_today(col2, "T", NOW - timedelta(hours=1)) is True


def test_exit_qty_clamps_to_available():
    qty, note = O._exit_qty_available(Broker(), "ALSN", 63)
    assert qty == 0 and "held" in note


def test_reprice_sizes_from_post_cancel_fills(monkeypatch):
    _stub_pricing(monkeypatch)

    class FillingBroker(Broker):
        def get_order_by_id(self, oid):
            if self.cancelled:
                return self._order("canceled", 5)
            return self._order("new", 2)

    broker = FillingBroker()
    cols = _cols(_base_doc(), broker, monkeypatch)
    doc = cols["orders"].docs[0]
    assert O._reprice_stale_limit(dict(doc), broker.get_order_by_id(UUID),
                                  broker, cols["orders"], NOW) is True
    assert broker.submitted[0].qty == 5  # 10 - max(2 seen, 5 confirmed)
