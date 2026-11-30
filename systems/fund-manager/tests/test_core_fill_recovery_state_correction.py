"""Regression fixtures for the second audit of core fill recovery.

These tests intentionally exercise the recovery leaf with a missing state
document, a legacy local order, and broker truth that conflicts with durable
local truth.  They never use a broker or Mongo connection.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from execution import core_sleeve
from execution import orders as orders_mod


NOW = datetime(2026, 8, 31, 17, 0, tzinfo=timezone.utc)
DAY_ONE = datetime(2026, 8, 31, 16, 30, tzinfo=timezone.utc)
DAY_TWO = datetime(2026, 9, 1, 16, 30, tzinfo=timezone.utc)
OLD_ANCHOR = datetime(2026, 7, 1, 16, 0, tzinfo=timezone.utc)


def _matches(doc, query):
    for key, expected in (query or {}).items():
        if key == "$or":
            if not any(_matches(doc, branch) for branch in expected):
                return False
            continue
        if key == "$and":
            if not all(_matches(doc, branch) for branch in expected):
                return False
            continue
        actual = doc.get(key)
        if isinstance(expected, dict):
            if "$in" in expected and actual not in expected["$in"]:
                return False
            if "$ne" in expected and actual == expected["$ne"]:
                return False
            if "$exists" in expected and (key in doc) != expected["$exists"]:
                return False
            continue
        if actual != expected:
            return False
    return True


class Collection:
    def __init__(self, docs=None):
        self.docs = [dict(doc) for doc in (docs or [])]
        self._indexes = {}
        self.updates = []

    def find(self, query=None, *args, **kwargs):
        return [dict(doc) for doc in self.docs if _matches(doc, query)]

    def find_one(self, query=None, *args, **kwargs):
        for doc in self.docs:
            if _matches(doc, query):
                return dict(doc)
        return None

    def update_one(self, query, update, upsert=False, **kwargs):
        self.updates.append((query, update))
        for doc in self.docs:
            if _matches(doc, query):
                doc.update(update.get("$set", {}))
                return SimpleNamespace(matched_count=1, modified_count=1,
                                       upserted_id=None)
        if upsert:
            doc = dict(update.get("$setOnInsert", {}))
            doc.update(update.get("$set", {}))
            if "_id" in query:
                doc.setdefault("_id", query["_id"])
            self.docs.append(doc)
            return SimpleNamespace(matched_count=0, modified_count=0,
                                   upserted_id=doc.get("_id"))
        return SimpleNamespace(matched_count=0, modified_count=0,
                               upserted_id=None)

    def insert_one(self, doc):
        self.docs.append(dict(doc))
        return SimpleNamespace(inserted_id=doc.get("_id", "new"))

    def replace_one(self, query, replacement, upsert=False, **kwargs):
        for doc in self.docs:
            if _matches(doc, query):
                doc.clear()
                doc.update(replacement)
                return SimpleNamespace(matched_count=1, modified_count=1)
        if upsert:
            self.docs.append(dict(replacement))
        return SimpleNamespace(matched_count=0, modified_count=0,
                               upserted_id=replacement.get("_id"))

    def create_index(self, keys, unique=False, name=None, **kwargs):
        self._indexes[name or "idx"] = {
            "key": list(keys), "unique": bool(unique),
            **({"partialFilterExpression": kwargs["partialFilterExpression"]}
               if "partialFilterExpression" in kwargs else {}),
        }

    def index_information(self):
        return dict(self._indexes)


class NoOrderIndex(Collection):
    def create_index(self, keys, unique=False, name=None, **kwargs):
        raise RuntimeError("index unavailable")


def _order(**overrides):
    order = {
        "_id": "o1",
        "ticker": "SPY",
        "sleeve": "core",
        "side": "buy",
        "shares": 100,
        "client_order_id": "fm2core-SPY-20260831",
        "alpacaOrderId": "b1",
        "broker_order_id": "b1",
        "status": "submitted",
        "alpaca_status": "accepted",
        "filled_qty": 0,
        "broker_filled_qty": 0,
        "createdAt": DAY_ONE,
    }
    order.update(overrides)
    return order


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
        "last_rebalance": OLD_ANCHOR,
        "client_order_id": "fm2core-SPY-20260831",
        "broker_order_id": "b1",
    }
    state.update(overrides)
    return state


def _broker(status, cumulative, *, filled_at=None, order_id="b1"):
    return SimpleNamespace(
        id=order_id,
        client_order_id="fm2core-SPY-20260831",
        symbol="SPY",
        side="buy",
        qty="100",
        limit_price="500.02",
        status=status,
        filled_qty=str(cumulative),
        filled_avg_price="500.01" if cumulative else None,
        filled_at=filled_at,
        created_at=DAY_ONE,
        updated_at=DAY_TWO,
    )


def _intent_snapshot():
    return {
        "entry_price": 500.0,
        "price_as_of": DAY_ONE,
        "decision_at": DAY_ONE,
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
        "createdAt": DAY_ONE,
    }


def _reconcile(orders, state, positions, **kwargs):
    return core_sleeve.reconcile_core_fill(
        client_order_id=kwargs.pop("client_order_id", "fm2core-SPY-20260831"),
        broker_order_id=kwargs.pop("broker_order_id", "b1"),
        cumulative_filled_qty=kwargs.pop("cumulative_filled_qty", 0),
        broker_status=kwargs.pop("broker_status", "accepted"),
        filled_at=kwargs.pop("filled_at", None),
        now=kwargs.pop("now", NOW),
        state_col=state,
        orders_col=orders,
        positions_col=positions,
        broker_truth=kwargs.pop("broker_truth", None),
    )


def _canonical_keys():
    return {
        "date", "as_of", "price_as_of", "enabled", "status",
        "degraded_reason", "regime", "lev_target", "target_pct",
        "current_gross_weight", "target_gross_weight",
        "projected_gross_weight", "core_heat_before",
        "projected_core_heat_after", "confirmed_core_heat", "core_max_heat",
        "current_shares", "target_shares", "projected_shares",
        "cumulative_filled_qty", "applied_filled_qty", "heat_semantics",
        "client_order_id", "broker_order_id", "last_rebalance",
    }


def test_accepted_legacy_repair_uses_local_row_when_index_is_unavailable():
    """The accepted-intent recovery fallback must not reference an undefined doc."""
    legacy = _order(client_order_id=None, status="submitted",
                    alpaca_status="accepted")
    cols = {
        "orders": NoOrderIndex([legacy]),
        "core_state": Collection([_state()]),
        "positions": Collection([]),
        "core_order_intents": Collection([{**{
            "client_order_id": "fm2core-SPY-20260831",
            "sleeve": "core",
            "ticker": "SPY",
            "side": "buy",
            "qty": 100,
            "limit_price": 500.02,
            "et_session": "2026-08-31",
            "status": "accepted",
            "broker_order_id": "b1",
        }, **_intent_snapshot()}]),
    }

    class Broker:
        def get_order_by_id(self, order_id):
            return _broker("filled", 100, filled_at=DAY_ONE)

        def get_order_by_client_id(self, client_id):
            return _broker("filled", 100, filled_at=DAY_ONE)

    with patch.object(orders_mod, "get_trading_client", return_value=Broker()), \
            patch("db.mongo.get_collection",
                  side_effect=lambda name: cols[name]):
        stats = orders_mod.sync_orders()

    assert stats["errors"] == 0
    assert cols["core_state"].docs[0]["current_shares"] == 100


def test_invalid_report_with_missing_state_uses_positions_and_full_document():
    """Invalid truth must degrade through the ledger without a sparse upsert."""
    orders = Collection([_order()])
    state = Collection()
    positions = Collection([{
        "_id": "core:SPY:existing",
        "ticker": "SPY",
        "sleeve": "core",
        "status": "OPEN",
        "qty": 37,
    }])

    result = _reconcile(
        orders, state, positions, cumulative_filled_qty=0,
        broker_status="partially_filled",
        broker_truth={
            "broker_order_id": "b1",
            "broker_client_order_id": "fm2core-SPY-20260831",
            "broker_status": "partially_filled",
            "broker_qty": 100,
            "broker_side": "buy",
            "broker_limit_price": 500.02,
            "broker_filled_qty": 0,
            "broker_filled_at": None,
            "broker_created_at": DAY_ONE,
            "broker_updated_at": DAY_ONE,
        },
    )

    assert result["reason"] == "partial_status_zero_fill"
    persisted = state.docs[0]
    assert persisted["status"] == "degraded"
    assert persisted["current_shares"] == 37
    assert _canonical_keys() <= set(persisted)
    assert persisted["degraded_reason"] == "partial_status_zero_fill"
    assert persisted["heat_semantics"] == "incremental_margin_v1"


def test_unknown_order_observation_still_persists_complete_degraded_state():
    """Unavailable order facts fail closed without fabricating a state row."""
    orders = Collection()
    state = Collection()
    positions = Collection([{
        "_id": "core:SPY:existing",
        "ticker": "SPY",
        "sleeve": "core",
        "status": "OPEN",
        "qty": 19,
    }])

    result = _reconcile(
        orders,
        state,
        positions,
        client_order_id="ghost-client",
        broker_order_id="ghost-broker",
        cumulative_filled_qty=10,
        broker_status="filled",
        broker_truth={
            "broker_order_id": "ghost-broker",
            "broker_status": "filled",
            "broker_filled_qty": 10,
        },
    )

    assert not result["ok"] and result["reason"] == "unknown_order"
    assert state.docs == []
    assert positions.docs[0]["qty"] == 19


def test_valid_report_after_state_loss_materializes_complete_canonical_state():
    orders = Collection([_order()])
    state = Collection()
    positions = Collection()

    result = _reconcile(
        orders, state, positions, cumulative_filled_qty=40,
        broker_status="partially_filled",
        broker_truth={
            "broker_order_id": "b1",
            "broker_client_order_id": "fm2core-SPY-20260831",
            "broker_status": "partially_filled",
            "broker_qty": 100,
            "broker_side": "buy",
            "broker_limit_price": 500.02,
            "broker_filled_avg_price": 500.01,
            "broker_filled_qty": 40,
            "broker_filled_at": None,
            "broker_created_at": DAY_ONE,
            "broker_updated_at": DAY_TWO,
        },
    )

    assert result["ok"] and result["applied_delta"] == 40
    persisted = state.docs[0]
    assert persisted["status"] == "partial"
    assert persisted["current_shares"] == 40
    assert persisted["cumulative_filled_qty"] == 40
    assert persisted["applied_filled_qty"] == 40
    assert _canonical_keys() <= set(persisted)
    assert persisted["as_of"].tzinfo == timezone.utc
    assert persisted["price_as_of"].tzinfo == timezone.utc


def test_contradictory_terminal_truth_degrades_before_merge_without_fill():
    orders = Collection([_order(
        status="filled", alpaca_status="filled", filled_qty=60,
        broker_filled_qty=60,
    )])
    state = Collection([_state(
        status="filled", current_shares=60,
        cumulative_filled_qty=60, applied_filled_qty=60,
    )])
    positions = Collection([{
        "_id": "core:SPY:existing", "ticker": "SPY", "sleeve": "core",
        "status": "OPEN", "qty": 60,
    }])

    result = _reconcile(
        orders, state, positions, cumulative_filled_qty=100,
        broker_status="canceled",
        broker_truth={
            "broker_order_id": "b1",
            "broker_client_order_id": "fm2core-SPY-20260831",
            "broker_status": "canceled",
            "broker_qty": 100,
            "broker_side": "buy",
            "broker_limit_price": 500.02,
            "broker_filled_avg_price": 500.01,
            "broker_filled_qty": 100,
            "broker_filled_at": None,
            "broker_created_at": DAY_ONE,
            "broker_updated_at": DAY_TWO,
        },
    )

    assert not result["ok"]
    assert result["reason"] == "conflicting_terminal_status"
    assert orders.docs[0]["status"] == "degraded"
    assert state.docs[0]["status"] == "degraded"
    assert state.docs[0]["current_shares"] == 60
    assert state.docs[0]["applied_filled_qty"] == 60
    assert positions.docs[0]["qty"] == 60


def test_historical_partial_then_cancelled_epoch_is_not_reconciled_again():
    local = _order(
        client_order_id="fm2core-SPY-20260828",
        status="partial",
        alpaca_status="canceled",
        broker_status="canceled",
        filled_qty=40,
        broker_filled_qty=40,
        createdAt=DAY_ONE - timedelta(days=1),
    )
    state = _state(
        client_order_id="fm2core-SPY-20260831",
        broker_order_id="new-broker",
        status="pending",
        current_shares=40,
        cumulative_filled_qty=0,
        applied_filled_qty=0,
    )
    assert orders_mod._core_recovery_is_historical(local, state)


def test_new_epoch_resets_only_order_counters_and_preserves_confirmed_facts():
    old_fill = DAY_ONE - timedelta(days=1)
    orders = Collection([_order(
        client_order_id="fm2core-SPY-20260831",
        alpacaOrderId="b2",
        broker_order_id="b2",
        status="submitted",
        alpaca_status="accepted",
        shares=50,
    )])
    state = Collection([_state(
        client_order_id="fm2core-SPY-20260828",
        broker_order_id="b1",
        status="filled",
        current_shares=100,
        cumulative_filled_qty=100,
        applied_filled_qty=100,
        broker_filled_at=old_fill,
        last_rebalance=OLD_ANCHOR,
        current_gross_weight=0.50,
        confirmed_core_heat=0.0,
    )])
    positions = Collection([{
        "_id": "core:SPY:existing", "ticker": "SPY", "sleeve": "core",
        "status": "OPEN", "qty": 100,
    }])

    result = _reconcile(
        orders, state, positions,
        client_order_id="fm2core-SPY-20260831",
        broker_order_id="b2",
        cumulative_filled_qty=20,
        broker_status="partially_filled",
        broker_truth={
            "broker_order_id": "b2",
            "broker_client_order_id": "fm2core-SPY-20260831",
            "broker_status": "partially_filled",
            "broker_qty": 50,
            "broker_side": "buy",
            "broker_limit_price": 500.02,
            "broker_filled_avg_price": 500.01,
            "broker_filled_qty": 20,
            "broker_filled_at": None,
            "broker_created_at": DAY_ONE,
            "broker_updated_at": DAY_TWO,
        },
    )

    assert result["ok"] and result["applied_delta"] == 20
    persisted = state.docs[0]
    assert persisted["current_shares"] == 120
    assert persisted["cumulative_filled_qty"] == 20
    assert persisted["applied_filled_qty"] == 20
    assert persisted["last_rebalance"] == OLD_ANCHOR
    assert persisted["confirmed_core_heat"] == 0.0
    assert persisted.get("broker_filled_at") is None


def test_t1_uses_first_observed_fill_time_not_sync_updated_at():
    orders = Collection([_order(
        status="partial",
        alpaca_status="partially_filled",
        filled_qty=40,
        broker_filled_qty=40,
        createdAt=DAY_ONE,
        updatedAt=DAY_TWO,
    )])
    # Missing both authoritative and first-observed attribution is
    # fail-closed, never inferred from mutable sync ``updatedAt``.
    assert core_sleeve.confirmed_core_buy_this_session(DAY_TWO, orders)

    orders.docs[0]["first_filled_observed_at"] = DAY_ONE
    assert core_sleeve.confirmed_core_buy_this_session(DAY_ONE, orders)
    assert not core_sleeve.confirmed_core_buy_this_session(DAY_TWO, orders)


def test_full_fill_without_authoritative_filled_at_degrades_and_keeps_anchor():
    orders = Collection([_order()])
    state = Collection([_state()])
    positions = Collection()

    result = _reconcile(
        orders, state, positions, cumulative_filled_qty=100,
        broker_status="filled",
        broker_truth={
            "broker_order_id": "b1",
            "broker_client_order_id": "fm2core-SPY-20260831",
            "broker_status": "filled",
            "broker_qty": 100,
            "broker_side": "buy",
            "broker_limit_price": 500.02,
            "broker_filled_avg_price": 500.01,
            "broker_filled_qty": 100,
            "broker_filled_at": None,
            "broker_created_at": DAY_ONE,
            "broker_updated_at": DAY_TWO,
        },
    )

    assert result["ok"] and result["applied_delta"] == 100
    persisted = state.docs[0]
    assert persisted["status"] == "degraded"
    assert persisted["degraded_reason"] == "missing_authoritative_filled_at"
    assert persisted["last_rebalance"] == OLD_ANCHOR
