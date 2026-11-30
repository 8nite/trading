"""Durable core order-sync/fill lifecycle contract.

These fixtures deliberately exercise the production ``sync_orders`` leaf
without a live broker or Mongo database.  A retry after any persistence
boundary must converge to one applied fill and one FM-owned OPEN row.
"""

import os
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from execution import core_sleeve
from execution import orders as orders_mod


NOW = datetime(2026, 8, 31, 17, 0, tzinfo=timezone.utc)
FILLED_AT = datetime(2026, 8, 31, 16, 30, tzinfo=timezone.utc)


def _matches(doc, query):
    for key, expected in (query or {}).items():
        if key == "$or":
            if not any(_matches(doc, branch) for branch in expected):
                return False
            continue
        actual = doc.get(key)
        if isinstance(expected, dict):
            if "$in" in expected and actual not in expected["$in"]:
                return False
            if "$ne" in expected and actual == expected["$ne"]:
                return False
            continue
        if actual != expected:
            return False
    return True


class Collection:
    def __init__(self, docs=None, *, fail_once=False):
        self.docs = [dict(d) for d in (docs or [])]
        self.fail_once = fail_once
        self.updates = []
        self.inserts = []
        self._indexes = {}

    def find(self, query=None, *args, **kwargs):
        return [d for d in self.docs if _matches(d, query)]

    def find_one(self, query=None, *args, **kwargs):
        for d in self.docs:
            if _matches(d, query):
                return d
        return None

    def _maybe_fail(self):
        if self.fail_once:
            self.fail_once = False
            raise RuntimeError("injected persistence failure")

    def update_one(self, query, update, upsert=False, **kwargs):
        self.updates.append((query, update))
        doc = self.find_one(query)
        if doc is None and upsert:
            doc = dict(update.get("$setOnInsert", {}))
            doc.update(update.get("$set", {}))
            if "_id" in query:
                doc.setdefault("_id", query["_id"])
            self.docs.append(doc)
        elif doc is not None:
            doc.update(update.get("$set", {}))
            for key, value in update.get("$inc", {}).items():
                doc[key] = doc.get(key, 0) + value
            for key, value in update.get("$addToSet", {}).items():
                values = doc.setdefault(key, [])
                if value not in values:
                    values.append(value)
        if doc is not None:
            self._maybe_fail()
            return SimpleNamespace(matched_count=1, modified_count=1,
                                   upserted_id=None)
        self._maybe_fail()
        return SimpleNamespace(matched_count=0, modified_count=0,
                               upserted_id=None)

    def insert_one(self, doc):
        self.inserts.append(dict(doc))
        self.docs.append(dict(doc))
        self._maybe_fail()
        return SimpleNamespace(inserted_id=doc.get("_id", "new"))

    def replace_one(self, query, replacement, upsert=False, **kwargs):
        doc = self.find_one(query)
        if doc is None:
            self.docs.append(dict(replacement))
        else:
            doc.clear()
            doc.update(replacement)
        self._maybe_fail()
        return SimpleNamespace(matched_count=1, modified_count=1)

    def create_index(self, keys, unique=False, name=None, **kwargs):
        self._indexes[name or "idx"] = {
            "key": list(keys), "unique": bool(unique),
            **({"partialFilterExpression": kwargs["partialFilterExpression"]}
               if "partialFilterExpression" in kwargs else {}),
        }

    def index_information(self):
        return dict(self._indexes)


class Broker:
    def __init__(self, order):
        self.order = order
        self.by_id_calls = []
        self.by_client_calls = []

    def get_order_by_id(self, order_id):
        self.by_id_calls.append(order_id)
        if self.order is None:
            error = RuntimeError("not found")
            error.status_code = 404
            raise error
        return self.order

    def get_order_by_client_id(self, client_id):
        self.by_client_calls.append(client_id)
        return self.order


def _state(**overrides):
    state = {
        "_id": "core",
        "status": "pending",
        "current_shares": 0,
        "cumulative_filled_qty": 0,
        "applied_filled_qty": 0,
        "target_shares": 100,
        "target_pct": 0.60,
        "spy_price": 500.0,
        "equity": 100_000.0,
        "current_gross_weight": 0.0,
        "projected_gross_weight": 0.0,
        "confirmed_core_heat": 0.0,
        "core_heat_before": 0.0,
        "projected_core_heat_after": 0.0,
        "last_rebalance": datetime(2026, 7, 1, tzinfo=timezone.utc),
        "client_order_id": "fm2core-SPY-20260831",
        "broker_order_id": "b1",
    }
    state.update(overrides)
    return state


def _order(**overrides):
    order = {
        "_id": "o1",
        "ticker": "SPY",
        "sleeve": "core",
        "side": "buy",
        "shares": 100,
        "client_order_id": "fm2core-SPY-20260831",
        "alpacaOrderId": "b1",
        "status": "submitted",
        "alpaca_status": "accepted",
        "filled_qty": 0,
        "broker_filled_qty": 0,
        "broker_order_id": "b1",
        "createdAt": NOW,
        "limit_price": 500.02,
    }
    order.update(overrides)
    return order


def _broker_order(status, filled_qty):
    return SimpleNamespace(
        id="b1",
        client_order_id="fm2core-SPY-20260831",
        symbol="SPY",
        side="buy",
        qty="100",
        limit_price="500.02",
        status=status,
        filled_qty=str(filled_qty),
        filled_avg_price="500.01",
        filled_at=FILLED_AT if filled_qty else None,
        created_at=NOW - timedelta(hours=1),
        updated_at=FILLED_AT,
    )


def _sync_columns(order_doc, state_doc):
    cols = {
        "orders": Collection([order_doc] if order_doc else []),
        "core_state": Collection([state_doc] if state_doc else []),
        "positions": Collection([]),
        "core_order_intents": Collection([]),
    }
    return cols


def _intent_snapshot():
    return {
        "entry_price": 500.0,
        "price_as_of": NOW,
        "decision_at": NOW,
        "regime": "leveraged",
        "lev_target": 1.35,
        "target_pct": 0.60,
        "current_shares": 0,
        "target_shares": 100,
        "projected_shares": 100,
        "current_gross_weight": 0.0,
        "target_gross_weight": 0.5,
        "projected_gross_weight": 0.5,
        "core_heat_before": 0.0,
        "projected_core_heat_after": 0.0,
        "confirmed_core_heat": 0.0,
        "core_max_heat": 0.35,
        "heat_semantics": "incremental_margin_v1",
        "spy_price": 500.0,
        "equity": 100_000.0,
        "last_rebalance": None,
        "action": "buy",
        "createdAt": NOW,
    }


@pytest.mark.parametrize(
    ("broker_status", "filled_qty", "expected_state"),
    [
        ("new", 0, "pending"),
        ("accepted", 0, "pending"),
        ("partially_filled", 40, "partial"),
        ("filled", 100, "filled"),
        ("canceled", 0, "degraded"),
        ("cancelled", 0, "degraded"),
        ("rejected", 0, "degraded"),
        ("expired", 0, "degraded"),
    ],
)
def test_sync_routes_every_broker_transition_through_core_reconciliation(
        broker_status, filled_qty, expected_state
):
    broker = Broker(_broker_order(broker_status, filled_qty))
    cols = _sync_columns(_order(), _state())

    with patch.object(orders_mod, "get_trading_client", return_value=broker), \
            patch("db.mongo.get_collection",
                  side_effect=lambda name: cols[name]):
        stats = orders_mod.sync_orders()

    assert stats["reconciled"] == 1
    assert cols["core_state"].docs[0]["status"] == expected_state
    assert cols["orders"].docs[0]["broker_filled_qty"] == filled_qty
    assert isinstance(cols["orders"].docs[0]["updatedAt"], datetime)


def test_sync_404_is_terminal_core_truth_not_stuck_pending():
    broker = Broker(None)
    cols = _sync_columns(_order(), _state())

    with patch.object(orders_mod, "get_trading_client", return_value=broker), \
            patch("db.mongo.get_collection",
                  side_effect=lambda name: cols[name]):
        stats = orders_mod.sync_orders()

    assert stats["reconciled"] == 1
    assert cols["orders"].docs[0]["status"] == "degraded"
    assert cols["core_state"].docs[0]["status"] == "degraded"
    assert cols["core_state"].docs[0]["degraded_reason"]


def test_sync_recovers_missing_local_order_and_refreshes_stale_intent_truth():
    broker_order = _broker_order("filled", 100)
    broker = Broker(broker_order)
    intent = {
        "_id": "i1",
        "client_order_id": "fm2core-SPY-20260831",
        "sleeve": "core",
        "ticker": "SPY",
        "side": "buy",
        "qty": 100,
        "limit_price": 500.02,
        "et_session": "2026-08-31",
        "status": "accepted",
        "broker_order_id": "b1",
        "broker_status": "accepted",
        "broker_filled_qty": 0,
        "createdAt": NOW,
    }
    intent.update(_intent_snapshot())
    cols = _sync_columns(None, _state())
    cols["core_order_intents"] = Collection([intent])

    with patch.object(orders_mod, "get_trading_client", return_value=broker), \
            patch("db.mongo.get_collection",
                  side_effect=lambda name: cols[name]):
        orders_mod.sync_orders()

    local = cols["orders"].find_one({"sleeve": "core"})
    assert local is not None
    assert local["client_order_id"] == intent["client_order_id"]
    assert local["broker_filled_qty"] == 100
    assert local["status"] == "filled"
    assert cols["core_state"].docs[0]["status"] == "filled"
    assert broker.by_id_calls == ["b1"]
    assert cols["orders"].docs[0]["broker_updated_at"] == FILLED_AT


def test_sync_repairs_legacy_order_using_broker_order_id_field():
    legacy = _order()
    legacy.pop("client_order_id")
    legacy.pop("alpacaOrderId")
    cols = _sync_columns(legacy, _state())
    broker = Broker(_broker_order("filled", 100))

    with patch.object(orders_mod, "get_trading_client", return_value=broker), \
            patch("db.mongo.get_collection",
                  side_effect=lambda name: cols[name]):
        stats = orders_mod.sync_orders()

    local = cols["orders"].docs[0]
    assert stats["reconciled"] == 1
    assert local["client_order_id"] == "fm2core-SPY-20260831"
    assert local["alpacaOrderId"] == "b1"
    assert local["status"] == "filled"
    assert cols["core_state"].docs[0]["current_shares"] == 100


def test_sync_uses_client_identity_when_stale_broker_id_is_gone():
    class ReplacementBroker(Broker):
        def get_order_by_id(self, order_id):
            self.by_id_calls.append(order_id)
            error = RuntimeError("not found")
            error.status_code = 404
            raise error

        def get_order_by_client_id(self, client_id):
            self.by_client_calls.append(client_id)
            return self.order

    replacement = _broker_order("filled", 100)
    replacement.id = "replacement-b1"
    broker = ReplacementBroker(replacement)
    local = _order(alpacaOrderId="stale-b1", broker_order_id="stale-b1")
    cols = _sync_columns(local, _state(broker_order_id="stale-b1"))

    with patch.object(orders_mod, "get_trading_client", return_value=broker), \
            patch("db.mongo.get_collection",
                  side_effect=lambda name: cols[name]):
        stats = orders_mod.sync_orders()

    assert stats["reconciled"] == 1
    assert broker.by_id_calls == ["stale-b1"]
    assert broker.by_client_calls == ["fm2core-SPY-20260831"]
    assert cols["orders"].docs[0]["alpacaOrderId"] == "replacement-b1"
    assert cols["core_state"].docs[0]["broker_order_id"] == "replacement-b1"
    assert cols["core_state"].docs[0]["current_shares"] == 100


def test_unknown_status_is_persisted_even_when_old_truth_is_accepted():
    cols = _sync_columns(_order(broker_status="accepted"), _state())
    result = core_sleeve.reconcile_core_fill(
        client_order_id="fm2core-SPY-20260831",
        broker_order_id="b1",
        cumulative_filled_qty=0,
        broker_status="mystery",
        now=NOW,
        state_col=cols["core_state"],
        orders_col=cols["orders"],
        positions_col=cols["positions"],
        broker_truth={"broker_order_id": "b1", "broker_status": "mystery"},
    )

    assert result["reason"] == "unknown_broker_status"
    assert cols["orders"].docs[0]["status"] == "degraded"
    assert cols["orders"].docs[0]["broker_fill_error"] == \
        "unknown_broker_status"
    assert cols["core_state"].docs[0]["status"] == "degraded"


def test_stale_full_fill_cannot_move_rebalance_anchor_backwards():
    old_anchor = FILLED_AT
    stale_fill = FILLED_AT - timedelta(hours=1)
    cols = _sync_columns(
        _order(),
        _state(last_rebalance=old_anchor),
    )
    result = core_sleeve.reconcile_core_fill(
        client_order_id="fm2core-SPY-20260831",
        broker_order_id="b1",
        cumulative_filled_qty=100,
        broker_status="filled",
        filled_at=stale_fill,
        now=NOW,
        state_col=cols["core_state"],
        orders_col=cols["orders"],
        positions_col=cols["positions"],
        broker_truth={
            "broker_order_id": "b1",
                "broker_client_order_id": "fm2core-SPY-20260831",
            "broker_status": "filled",
                "broker_qty": 100,
                "broker_side": "buy",
                "broker_limit_price": 500.02,
                "broker_filled_avg_price": 500.01,
            "broker_filled_qty": 100,
            "broker_filled_at": stale_fill,
                "broker_created_at": stale_fill - timedelta(minutes=5),
                "broker_updated_at": NOW,
        },
    )

    assert result["ok"]
    assert cols["core_state"].docs[0]["last_rebalance"] == old_anchor


def test_sell_reconciliation_applies_only_new_cumulative_delta():
    cols = {
        "orders": Collection([_order(side="sell", shares=100)]),
        "core_state": Collection([_state(current_shares=100)]),
        "positions": Collection([{
            "_id": "core:SPY",
            "ticker": "SPY",
            "sleeve": "core",
            "status": "OPEN",
            "qty": 100,
        }]),
    }

    first = core_sleeve.reconcile_core_fill(
        client_order_id="fm2core-SPY-20260831",
        broker_order_id="b1",
        cumulative_filled_qty=60,
        broker_status="partially_filled",
        filled_at=FILLED_AT,
        now=NOW,
        state_col=cols["core_state"],
        orders_col=cols["orders"],
        positions_col=cols["positions"],
    )
    second = core_sleeve.reconcile_core_fill(
        client_order_id="fm2core-SPY-20260831",
        broker_order_id="b1",
        cumulative_filled_qty=100,
        broker_status="filled",
        filled_at=FILLED_AT,
        now=NOW,
        state_col=cols["core_state"],
        orders_col=cols["orders"],
        positions_col=cols["positions"],
    )

    assert first["applied_delta"] == -60
    assert second["applied_delta"] == -40
    assert cols["core_state"].docs[0]["current_shares"] == 0
    assert cols["positions"].docs[0]["qty"] == 0
    assert cols["core_state"].docs[0]["status"] == "filled"


@pytest.mark.parametrize("failed_collection", ("core_state", "orders", "positions"))
def test_retry_after_any_fill_write_converges_once(failed_collection):
    cols = {
        "orders": Collection([_order()]),
        "core_state": Collection([_state()]),
        "positions": Collection([]),
    }
    cols[failed_collection].fail_once = True
    kwargs = dict(
        client_order_id="fm2core-SPY-20260831",
        broker_order_id="b1",
        cumulative_filled_qty=100,
        broker_status="filled",
        filled_at=FILLED_AT,
        now=NOW,
        state_col=cols["core_state"],
        orders_col=cols["orders"],
        positions_col=cols["positions"],
    )

    with pytest.raises(RuntimeError):
        core_sleeve.reconcile_core_fill(**kwargs)
    retry = core_sleeve.reconcile_core_fill(**kwargs)
    assert retry["ok"]
    assert cols["core_state"].docs[0]["current_shares"] == 100
    assert cols["core_state"].docs[0]["applied_filled_qty"] == 100
    assert cols["orders"].docs[0]["filled_qty"] == 100
    rows = [d for d in cols["positions"].docs
            if d.get("sleeve") == "core" and d.get("status") == "OPEN"]
    assert len(rows) == 1 and rows[0]["qty"] == 100
    assert cols["core_state"].docs[0]["last_rebalance"] == FILLED_AT
