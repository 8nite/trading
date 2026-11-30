"""Focused public-path regressions for the core epoch/time correction.

These fixtures intentionally model the Mongo operators used by production.
They are kept separate from the broader acceptance layer so each audited
counterexample has a small red/green proof while the correction is developed.
"""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from execution import core_sleeve
from execution import orders as orders_mod


UTC = timezone.utc
NOW = datetime(2026, 8, 31, 17, 0, tzinfo=UTC)
CREATED = datetime(2026, 8, 31, 15, 0, tzinfo=UTC)
FILLED = datetime(2026, 8, 31, 16, 30, tzinfo=UTC)
E1_CLIENT = "fm2core-SPY-20260828"
E1_BROKER = "broker-e1"
E2_CLIENT = "fm2core-SPY-20260831"
E2_BROKER = "broker-e2"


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
            if "$exists" in expected and (key in doc) != expected["$exists"]:
                return False
            if "$in" in expected and actual not in expected["$in"]:
                return False
            if "$ne" in expected and actual == expected["$ne"]:
                return False
            if "$lt" in expected and not (
                actual is not None and actual < expected["$lt"]
            ):
                return False
            if "$eq" in expected and actual != expected["$eq"]:
                return False
            if "$type" in expected:
                if expected["$type"] == "string" and type(actual) is not str:
                    return False
            continue
        if actual != expected:
            return False
    return True


class MongoFixture:
    """A small PyMongo-equivalent collection with update-after images."""

    def __init__(self, docs=None):
        self.docs = [deepcopy(doc) for doc in (docs or [])]
        self._indexes = {
            "_id_": {"key": [("_id", 1)], "unique": True},
        }
        self.find_one_and_update_calls = []
        self.fail_next_find_one_and_update = False
        for index, doc in enumerate(self.docs):
            doc.setdefault("_id", f"fixture-{index}")

    def find(self, query=None, *args, **kwargs):
        return [deepcopy(doc) for doc in self.docs if _matches(doc, query)]

    def find_one(self, query=None, *args, **kwargs):
        for doc in self.docs:
            if _matches(doc, query):
                return deepcopy(doc)
        return None

    @staticmethod
    def _apply(original, update, *, upsert=False, query=None):
        result = deepcopy(original) if original is not None else {}
        if original is None and upsert:
            result.update(deepcopy(update.get("$setOnInsert", {})))
            if query and "_id" in query:
                result.setdefault("_id", query["_id"])
        for key, value in update.get("$set", {}).items():
            result[key] = deepcopy(value)
        for key, value in update.get("$max", {}).items():
            if key not in result or result[key] < value:
                result[key] = deepcopy(value)
        for key, value in update.get("$min", {}).items():
            if key not in result or result[key] > value:
                result[key] = deepcopy(value)
        return result

    def update_one(self, query, update, upsert=False, **kwargs):
        for index, doc in enumerate(self.docs):
            if _matches(doc, query):
                self.docs[index] = self._apply(doc, update)
                return SimpleNamespace(
                    matched_count=1, modified_count=1, upserted_id=None
                )
        if not upsert:
            return SimpleNamespace(
                matched_count=0, modified_count=0, upserted_id=None
            )
        candidate = self._apply(None, update, upsert=True, query=query)
        candidate.setdefault("_id", f"fixture-{len(self.docs)}")
        self.docs.append(candidate)
        return SimpleNamespace(
            matched_count=0, modified_count=0,
            upserted_id=candidate["_id"],
        )

    def find_one_and_update(self, query, update, upsert=False, **kwargs):
        self.find_one_and_update_calls.append(
            (deepcopy(query), deepcopy(update), deepcopy(kwargs))
        )
        if self.fail_next_find_one_and_update:
            self.fail_next_find_one_and_update = False
            return None
        for index, doc in enumerate(self.docs):
            if _matches(doc, query):
                self.docs[index] = self._apply(doc, update)
                return deepcopy(self.docs[index])
        if upsert:
            candidate = self._apply(None, update, upsert=True, query=query)
            candidate.setdefault("_id", f"fixture-{len(self.docs)}")
            self.docs.append(candidate)
            return deepcopy(candidate)
        return None

    def insert_one(self, doc):
        value = deepcopy(doc)
        value.setdefault("_id", f"fixture-{len(self.docs)}")
        self.docs.append(value)
        return SimpleNamespace(inserted_id=value["_id"])

    def index_information(self):
        return deepcopy(self._indexes)

    def create_index(self, keys, unique=False, name=None,
                     partialFilterExpression=None, **kwargs):
        spec = {"key": list(keys), "unique": bool(unique)}
        if partialFilterExpression is not None:
            spec["partialFilterExpression"] = deepcopy(
                partialFilterExpression
            )
        self._indexes[name or f"idx-{len(self._indexes)}"] = spec
        return name


def _order(*, client=E1_CLIENT, broker=E1_BROKER, side="buy",
           shares=100, status="submitted", broker_status="accepted",
           filled_qty=0, cumulative=None, epoch=None, **overrides):
    if cumulative is None:
        cumulative = filled_qty
    doc = {
        "_id": f"order-{client}",
        "ticker": "SPY",
        "sleeve": "core",
        "side": side,
        "shares": shares,
        "client_order_id": client,
        "alpacaOrderId": broker,
        "broker_order_id": broker,
        "broker_client_order_id": client,
        "status": status,
        "alpaca_status": broker_status,
        "broker_status": broker_status,
        "filled_qty": filled_qty,
        "broker_filled_qty": cumulative,
        "limit_price": 500.02,
        "broker_qty": shares,
        "broker_side": side,
        "broker_limit_price": 500.02,
        "broker_filled_avg_price": 500.01 if cumulative else None,
        "broker_filled_at": FILLED if status == "filled" else None,
        "broker_created_at": CREATED,
        "broker_updated_at": NOW,
        "createdAt": CREATED,
        "updatedAt": NOW,
        "et_session": "2026-08-31",
    }
    if epoch is not None:
        doc["core_fill_epoch"] = epoch
    doc.update(overrides)
    return doc


def _state(*, client=E1_CLIENT, broker=E1_BROKER, current=0,
           cumulative=0, applied=0, status="pending",
           epoch=None, **overrides):
    doc = {
        "_id": "core",
        "date": "2026-08-31",
        "as_of": NOW,
        "updatedAt": NOW,
        "price_as_of": CREATED,
        "enabled": True,
        "status": status,
        "degraded_reason": None,
        "regime": "capped_at_1x",
        "lev_target": 1.0,
        "target_pct": 0.60,
        "current_shares": current,
        "target_shares": 100,
        "projected_shares": current,
        "current_gross_weight": current * 500.0 / 100_000.0,
        "target_gross_weight": 0.50,
        "projected_gross_weight": 0.50,
        "core_heat_before": 0.0,
        "projected_core_heat_after": 0.0,
        "confirmed_core_heat": 0.0,
        "core_max_heat": 0.35,
        "heat_semantics": "incremental_margin_v1",
        "cumulative_filled_qty": cumulative,
        "applied_filled_qty": applied,
        "client_order_id": client,
        "broker_order_id": broker,
        "broker_status": "accepted",
        "spy_price": 500.0,
        "equity": 100_000.0,
        "last_rebalance": datetime(2026, 7, 1, 16, 0, tzinfo=UTC),
        "action": "buy",
        "sleeve": "core",
    }
    if epoch is not None:
        doc["core_fill_epoch"] = epoch
    doc.update(overrides)
    return doc


def _truth(*, client=E1_CLIENT, broker=E1_BROKER, side="buy",
           shares=100, cumulative=0, status="accepted", filled_at=None,
           updated_at=NOW, **overrides):
    truth = {
        "broker_order_id": broker,
        "broker_client_order_id": client,
        "broker_status": status,
        "broker_qty": shares,
        "broker_side": side,
        "broker_limit_price": 500.02,
        "broker_filled_avg_price": 500.01 if cumulative else None,
        "broker_filled_qty": cumulative,
        "broker_filled_at": filled_at,
        "broker_created_at": CREATED,
        "broker_updated_at": updated_at,
    }
    truth.update(overrides)
    return truth


def _columns(*, orders, state, positions=None, intents=None):
    return {
        "orders": MongoFixture(orders),
        "core_state": MongoFixture(state),
        "positions": MongoFixture(positions or []),
        "core_order_intents": MongoFixture(intents or []),
    }


def _reconcile(cols, *, client=E1_CLIENT, broker=E1_BROKER,
               side="buy", cumulative=0, status="accepted", now=NOW,
               filled_at=None, shares=100, truth=None):
    return core_sleeve.reconcile_core_fill(
        client_order_id=client,
        broker_order_id=broker,
        cumulative_filled_qty=cumulative,
        broker_status=status,
        filled_at=filled_at,
        now=now,
        state_col=cols["core_state"],
        orders_col=cols["orders"],
        positions_col=cols["positions"],
        broker_truth=truth or _truth(
            client=client, broker=broker, side=side, shares=shares,
            cumulative=cumulative, status=status, filled_at=filled_at,
        ),
    )


def test_public_buy_60_then_100_keeps_quantity_and_updated_at_operators():
    """The second atomic ownership update must retain both $max fields."""
    cols = _columns(
        orders=[_order()],
        state=[_state()],
        positions=[{
            "_id": "open",
            "ticker": "SPY",
            "sleeve": "core",
            "status": "OPEN",
            "side": "long",
            "qty": 0,
            "core_fill_epoch": f"{E1_CLIENT}:{E1_BROKER}",
            "core_fill_cumulative": 0,
            "core_fill_side": "buy",
            "openedAt": CREATED,
            "updatedAt": CREATED,
        }],
    )
    first = _reconcile(
        cols, cumulative=60, status="partially_filled",
        truth=_truth(
            cumulative=60, status="partially_filled",
            filled_at=None, updated_at=NOW - timedelta(minutes=1),
        ),
    )
    second = _reconcile(
        cols, cumulative=100, status="filled", filled_at=FILLED,
        truth=_truth(
            cumulative=100, status="filled", filled_at=FILLED,
            updated_at=NOW,
        ),
    )
    row = cols["positions"].find_one({"_id": "open"})
    assert first["applied_delta"] == 60
    assert second["applied_delta"] == 40
    assert row["qty"] == 100
    assert row["updatedAt"] == NOW
    ownership_calls = cols["positions"].find_one_and_update_calls
    assert ownership_calls
    assert ownership_calls[-1][1]["$max"]["qty"] == 100
    assert ownership_calls[-1][1]["$max"]["updatedAt"] == NOW


@pytest.mark.parametrize(
    ("side", "starting", "expected"),
    [("buy", 100, 120), ("sell", 100, 80)],
)
def test_new_epoch_zero_then_partial_20_ignores_prior_cumulative(
    side, starting, expected
):
    """E2's cumulative namespace starts at zero, independent of E1=100."""
    e1_order = _order(
        client=E1_CLIENT, broker=E1_BROKER, side=side, status="filled",
        broker_status="filled", filled_qty=100, cumulative=100,
        epoch=f"{E1_CLIENT}:{E1_BROKER}",
    )
    e2_order = _order(
        client=E2_CLIENT, broker=E2_BROKER, side=side, status="submitted",
        broker_status="accepted", filled_qty=0, cumulative=0,
        epoch=f"{E2_CLIENT}:{E2_BROKER}",
    )
    cols = _columns(
        orders=[e1_order, e2_order],
        state=[_state(
            client=E1_CLIENT, broker=E1_BROKER, current=starting,
            cumulative=100, applied=100, status="filled",
            epoch=f"{E1_CLIENT}:{E1_BROKER}",
            broker_status="filled", broker_filled_at=FILLED,
        )],
        positions=[{
            "_id": "open",
            "ticker": "SPY",
            "sleeve": "core",
            "status": "OPEN",
            "side": "long",
            "qty": starting,
            "core_fill_epoch": f"{E1_CLIENT}:{E1_BROKER}",
            "core_fill_cumulative": 100,
            "core_fill_side": side,
            "openedAt": CREATED,
            "updatedAt": FILLED,
        }],
    )
    result = _reconcile(
        cols, client=E2_CLIENT, broker=E2_BROKER, side=side,
        cumulative=20, status="partially_filled", shares=100,
        truth=_truth(
            client=E2_CLIENT, broker=E2_BROKER, side=side, cumulative=20,
            status="partially_filled", filled_at=None,
        ),
    )
    state = cols["core_state"].find_one({"_id": "core"})
    row = cols["positions"].find_one({"_id": "open"})
    assert result["ok"] and result["applied_delta"] == (20 if side == "buy" else -20)
    assert state["current_shares"] == expected
    assert state["cumulative_filled_qty"] == 20
    assert state["applied_filled_qty"] == 20
    assert row["qty"] == expected
    assert row["core_fill_epoch"] == f"{E2_CLIENT}:{E2_BROKER}"
    assert row["core_fill_cumulative"] == 20


def test_stale_old_epoch_sell_to_zero_cannot_close_new_epoch_owner():
    """A delayed E1 sell cannot mutate the active E2 row."""
    cols = _columns(
        orders=[
            _order(
                client=E1_CLIENT, broker=E1_BROKER, side="sell",
                status="canceled", broker_status="canceled",
                filled_qty=100, cumulative=100,
                epoch=f"{E1_CLIENT}:{E1_BROKER}",
            ),
            _order(
                client=E2_CLIENT, broker=E2_BROKER, side="buy",
                status="submitted", broker_status="accepted",
                epoch=f"{E2_CLIENT}:{E2_BROKER}",
            ),
        ],
        state=[_state(
            client=E2_CLIENT, broker=E2_BROKER, current=120,
            cumulative=20, applied=20, status="partial",
            epoch=f"{E2_CLIENT}:{E2_BROKER}",
        )],
        positions=[{
            "_id": "open",
            "ticker": "SPY",
            "sleeve": "core",
            "status": "OPEN",
            "side": "long",
            "qty": 120,
            "core_fill_epoch": f"{E2_CLIENT}:{E2_BROKER}",
            "core_fill_cumulative": 20,
            "core_fill_side": "buy",
            "openedAt": CREATED,
            "updatedAt": NOW,
        }],
    )
    before = deepcopy(cols["positions"].find_one({"_id": "open"}))
    result = _reconcile(
        cols, client=E1_CLIENT, broker=E1_BROKER, side="sell",
        cumulative=100, status="filled", shares=100,
        filled_at=FILLED,
        truth=_truth(
            client=E1_CLIENT, broker=E1_BROKER, side="sell",
            cumulative=100, status="filled", filled_at=FILLED,
        ),
    )
    assert not result["ok"]
    assert cols["positions"].find_one({"_id": "open"}) == before
    assert cols["core_state"].find_one({"_id": "core"})["client_order_id"] == E2_CLIENT


def test_zero_match_ownership_write_is_failure_then_retry_repairs():
    """A zero-match CAS cannot report success, but a retry may repair it."""
    cols = _columns(
        orders=[_order()],
        state=[_state()],
        positions=[{
            "_id": "open",
            "ticker": "SPY",
            "sleeve": "core",
            "status": "OPEN",
            "side": "long",
            "qty": 0,
            "core_fill_epoch": f"{E1_CLIENT}:{E1_BROKER}",
            "core_fill_cumulative": 0,
            "openedAt": CREATED,
            "updatedAt": CREATED,
        }],
    )
    cols["positions"].fail_next_find_one_and_update = True
    first = _reconcile(
        cols, cumulative=60, status="partially_filled",
        truth=_truth(cumulative=60, status="partially_filled"),
    )
    assert not first["ok"]
    assert "ownership" in first["reason"]
    retry = _reconcile(
        cols, cumulative=60, status="partially_filled",
        truth=_truth(cumulative=60, status="partially_filled"),
    )
    assert retry["ok"]
    row = cols["positions"].find_one({"_id": "open"})
    assert row["qty"] == 60
    assert cols["core_state"].find_one({"_id": "core"})["current_shares"] == 60


class _ChangingBroker:
    def __init__(self, orders):
        self.orders = list(orders)
        self.by_id_calls = []

    def get_order_by_id(self, broker_id):
        self.by_id_calls.append(broker_id)
        order = self.orders.pop(0)
        return order

    def get_order_by_client_id(self, client_id):
        raise AssertionError("client lookup is not expected in this case")


def _sdk_order(*, status, cumulative, filled_at=None, broker=E1_BROKER,
               client=E1_CLIENT, side="buy"):
    return SimpleNamespace(
        id=broker,
        client_order_id=client,
        symbol="SPY",
        side=side,
        qty="100",
        limit_price="500.02",
        status=status,
        filled_qty=str(cumulative),
        filled_avg_price="500.01" if cumulative else None,
        filled_at=filled_at,
        created_at=CREATED,
        updated_at=NOW,
    )


def _sync(cols, broker):
    with patch.object(orders_mod, "get_trading_client", return_value=broker), \
            patch("db.mongo.get_collection",
                  side_effect=lambda name: cols[name]):
        return orders_mod.sync_orders()


def test_ordinary_sync_repairs_missing_filled_at_without_reapplying_quantity():
    """A degraded full fill remains sync-eligible for one metadata repair."""
    cols = _columns(
        orders=[_order(status="submitted", broker_status="accepted")],
        state=[_state()],
    )
    broker = _ChangingBroker([
        _sdk_order(status="filled", cumulative=100, filled_at=None),
        _sdk_order(status="filled", cumulative=100, filled_at=FILLED),
        _sdk_order(status="filled", cumulative=100, filled_at=FILLED),
    ])
    first = _sync(cols, broker)
    assert first["reconciled"] == 1
    assert cols["orders"].find_one({"_id": f"order-{E1_CLIENT}"})[
        "degraded_reason"
    ] == "missing_authoritative_filled_at"
    second = _sync(cols, broker)
    order = cols["orders"].find_one({"_id": f"order-{E1_CLIENT}"})
    state = cols["core_state"].find_one({"_id": "core"})
    assert second["reconciled"] == 1
    assert order["filled_qty"] == 100
    assert order["broker_filled_at"] == FILLED
    assert order["filled_at"] == FILLED
    assert state["broker_filled_at"] == FILLED
    assert state["last_rebalance"] == FILLED
    third = _sync(cols, broker)
    assert third["reconciled"] == 0
    assert cols["core_state"].find_one({"_id": "core"})["current_shares"] == 100


def test_established_authoritative_fill_time_is_immutable_and_conflict_degrades():
    cols = _columns(
        orders=[_order(
            status="filled", broker_status="filled", filled_qty=100,
            cumulative=100, broker_filled_at=FILLED, filled_at=FILLED,
        )],
        state=[_state(
            current=100, cumulative=100, applied=100, status="filled",
            broker_status="filled", broker_filled_at=FILLED,
            last_rebalance=FILLED,
        )],
        positions=[{
            "_id": "open",
            "ticker": "SPY",
            "sleeve": "core",
            "status": "OPEN",
            "side": "long",
            "qty": 100,
            "core_fill_epoch": f"{E1_CLIENT}:{E1_BROKER}",
            "core_fill_cumulative": 100,
            "core_fill_side": "buy",
            "openedAt": CREATED,
            "updatedAt": FILLED,
        }],
    )
    before_order = cols["orders"].find_one({"_id": f"order-{E1_CLIENT}"})
    before_state = cols["core_state"].find_one({"_id": "core"})
    conflict = _reconcile(
        cols, cumulative=100, status="filled",
        filled_at=FILLED + timedelta(hours=2),
        truth=_truth(
            cumulative=100, status="filled",
            filled_at=FILLED + timedelta(hours=2),
        ),
    )
    assert not conflict["ok"]
    assert conflict["reason"] == "conflicting_authoritative_filled_at"
    assert cols["orders"].find_one({"_id": f"order-{E1_CLIENT}"})[
        "broker_filled_at"
    ] == before_order["broker_filled_at"]
    assert cols["core_state"].find_one({"_id": "core"})[
        "last_rebalance"
    ] == before_state["last_rebalance"]


def test_public_partial_fill_records_first_observed_time_once_and_unknown_t1_blocks():
    cols = _columns(
        orders=[_order()],
        state=[_state()],
    )
    observed = NOW - timedelta(minutes=5)
    first = _reconcile(
        cols, cumulative=20, status="partially_filled", now=observed,
        truth=_truth(
            cumulative=20, status="partially_filled", filled_at=None,
        ),
    )
    duplicate = _reconcile(
        cols, cumulative=20, status="partially_filled",
        now=NOW + timedelta(days=1),
        truth=_truth(
            cumulative=20, status="partially_filled", filled_at=None,
            updated_at=NOW + timedelta(days=1),
        ),
    )
    order = cols["orders"].find_one({"_id": f"order-{E1_CLIENT}"})
    state = cols["core_state"].find_one({"_id": "core"})
    assert first["ok"] and duplicate["ok"]
    assert order["first_filled_observed_at"] == observed
    assert state["first_filled_observed_at"] == observed
    assert core_sleeve.confirmed_core_buy_this_session(
        observed, cols["orders"]
    )
    # A separately seeded confirmed buy with no attribution cannot authorize
    # a sell merely because sync updatedAt is present.
    unknown_orders = MongoFixture([_order(
        status="partial", broker_status="partially_filled",
        filled_qty=20, cumulative=20, first_filled_observed_at=None,
        filled_at=None, broker_filled_at=None, updatedAt=NOW + timedelta(days=2),
    )])
    assert core_sleeve.confirmed_core_buy_this_session(
        NOW + timedelta(days=2), unknown_orders
    )


def _full_decision_snapshot(now=NOW):
    return {
        "client_order_id": E1_CLIENT,
        "sleeve": "core",
        "ticker": "SPY",
        "et_session": (
            now.astimezone(UTC).strftime("%Y-%m-%d")
            if now.date() == datetime(2026, 8, 31).date()
            else "2026-08-28"
        ),
        "side": "buy",
        "qty": 100,
        "limit_price": 500.02,
        "entry_price": 500.00,
        "price_as_of": CREATED,
        "decision_at": now,
        "regime": "capped_at_1x",
        "lev_target": 1.0,
        "target_pct": 0.60,
        "current_shares": 0,
        "target_shares": 100,
        "projected_shares": 100,
        "current_gross_weight": 0.0,
        "target_gross_weight": 0.50,
        "projected_gross_weight": 0.50,
        "core_heat_before": 0.0,
        "projected_core_heat_after": 0.0,
        "confirmed_core_heat": 0.0,
        "core_max_heat": 0.35,
        "heat_semantics": "incremental_margin_v1",
        "spy_price": 500.0,
        "equity": 100_000.0,
        "last_rebalance": datetime(2026, 7, 1, 16, 0, tzinfo=UTC),
        "action": "initial_entry",
        "status": "pending_submit",
        "createdAt": now,
    }


def test_intent_snapshot_is_read_back_verified_before_submission():
    """The broker callback sees one complete immutable write-ahead image."""
    from test_core_rebalance_identity_recovery import (
        _AtomicCollection,
        _SDKBroker,
        _run_core_patches,
    )

    broker = _SDKBroker()
    cols = {
        "positions": _AtomicCollection([{
            "ticker": "SPY", "sleeve": "core", "status": "OPEN", "qty": 0,
        }]),
        "orders": _AtomicCollection(),
        "core_state": _AtomicCollection(),
        "core_order_intents": _AtomicCollection(),
    }
    seen = []
    original_submit = broker.submit_order

    def submit(request):
        seen.append(cols["core_order_intents"].find_one({}))
        return original_submit(request)

    broker.submit_order = submit
    now = datetime(2026, 8, 28, 17, tzinfo=UTC)
    with patch.object(core_sleeve, "_get_broker", return_value=broker):
        with __import__("contextlib").ExitStack() as stack:
            for fixture_patch in _run_core_patches(cols, broker):
                stack.enter_context(fixture_patch)
            result = core_sleeve.run_core_pass(now=now)
    assert result["status"] == "submitted"
    assert len(seen) == 1
    snapshot = seen[0]
    required = set(_full_decision_snapshot()) - {"createdAt", "status"}
    assert required <= set(snapshot)
    assert snapshot["price_as_of"] < now
    assert snapshot["status"] == "submitting"


def test_missing_decision_provenance_fails_closed_without_quote_or_state_mutation():
    from test_core_rebalance_identity_recovery import (
        _AtomicCollection,
        _SDKBroker,
        _run_core_patches,
    )

    now = datetime(2026, 8, 28, 17, tzinfo=UTC)
    broker = _SDKBroker()
    legacy = _full_decision_snapshot(now)
    legacy.update({
        "status": "accepted",
        "broker_order_id": "accepted-broker",
    })
    legacy.pop("price_as_of")
    cols = {
        "positions": _AtomicCollection([{
            "ticker": "SPY", "sleeve": "core", "status": "OPEN", "qty": 0,
        }]),
        "orders": _AtomicCollection(),
        "core_state": _AtomicCollection(),
        "core_order_intents": _AtomicCollection([legacy]),
    }
    quote_calls = []
    with __import__("contextlib").ExitStack() as stack:
        for fixture_patch in _run_core_patches(cols, broker):
            stack.enter_context(fixture_patch)
        stack.enter_context(patch.object(
            core_sleeve, "capture_decision_quote",
            side_effect=lambda *_a, **_k: quote_calls.append(1),
        ))
        result = core_sleeve.run_core_pass(now=now)
    assert result["status"] == "degraded"
    assert result["reason"] == "missing_decision_provenance"
    assert quote_calls == []
    assert cols["core_state"].docs == []
    assert cols["orders"].docs == []
    assert broker.submit_calls == []
