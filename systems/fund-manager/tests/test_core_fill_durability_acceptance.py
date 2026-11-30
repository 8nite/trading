"""Production-faithful ownership/fill concurrency regressions.

The collection below intentionally implements Mongo's logical predicates,
partial unique indexes, and atomic ``find_one_and_update`` behavior.  These
tests do not provide a compatibility fallback for a weak fixture: a passing
result must come from the ownership identity and fill CAS protocol.
"""

from copy import deepcopy
from datetime import datetime, time, timedelta, timezone
import math
from threading import Barrier, Lock, Thread
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from pymongo.errors import DuplicateKeyError

from execution import core_sleeve
from execution import orders as orders_mod


NOW = datetime(2026, 8, 31, 17, 0, tzinfo=timezone.utc)
FILL_AT = datetime(2026, 8, 31, 16, 30, tzinfo=timezone.utc)


def _value(doc, key):
    return doc.get(key)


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
        actual = _value(doc, key)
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
            if "$lte" in expected and not (
                actual is not None and actual <= expected["$lte"]
            ):
                return False
            if "$eq" in expected and actual != expected["$eq"]:
                return False
            if "$type" in expected:
                if expected["$type"] == "string" and not isinstance(actual, str):
                    return False
            continue
        if actual != expected:
            return False
    return True


class MongoCollection:
    """Small Mongo-like collection with real predicate/index semantics."""

    def __init__(self, docs=None):
        self.docs = []
        for doc in (docs or []):
            candidate = deepcopy(doc)
            self._assign_id(candidate)
            self.docs.append(candidate)
        self._indexes = {
            "_id_": {
                "key": [("_id", 1)],
                "unique": True,
            }
        }
        self._lock = Lock()
        self._read_barrier = None
        self._read_barrier_mode = None
        self.find_one_and_update_calls = []
        self.fail_after_update_once = False

    def _assign_id(self, doc):
        if doc.get("_id") is None:
            doc["_id"] = f"fixture-{len(self.docs) + 1}"

    def arm_open_read_barrier(self, parties=2):
        self._read_barrier = Barrier(parties)
        self._read_barrier_mode = "open"

    def arm_state_read_barrier(self, parties=2):
        self._read_barrier = Barrier(parties)
        self._read_barrier_mode = "state"

    def _maybe_barrier_open_read(self, query):
        open_query = (
            query
            and query.get("ticker") == "SPY"
            and query.get("sleeve") == "core"
            and isinstance(query.get("status"), dict)
            and set(query["status"].get("$in", ())) == {"OPEN", "ACTIVE"}
        )
        state_query = query and query.get("_id") == "core"
        if (
            self._read_barrier is not None
            and (
                (self._read_barrier_mode == "open" and open_query)
                or (self._read_barrier_mode == "state" and state_query)
            )
        ):
            barrier = self._read_barrier
            try:
                barrier.wait(timeout=5)
            finally:
                if self._read_barrier is barrier:
                    self._read_barrier = None
                    self._read_barrier_mode = None

    @staticmethod
    def _partial_matches(doc, partial):
        return _matches(doc, partial)

    def _assert_unique(self, docs):
        for name, spec in self._indexes.items():
            if not spec.get("unique"):
                continue
            partial = spec.get("partialFilterExpression")
            selected = [
                doc for doc in docs
                if partial is None or self._partial_matches(doc, partial)
            ]
            keys = spec["key"]
            seen = set()
            for doc in selected:
                identity = tuple(doc.get(field) for field, _direction in keys)
                if identity in seen:
                    raise DuplicateKeyError(
                        f"duplicate key for faithful index {name}")
                seen.add(identity)

    def find(self, query=None, *args, **kwargs):
        self._maybe_barrier_open_read(query)
        with self._lock:
            return [
                deepcopy(doc) for doc in self.docs if _matches(doc, query)
            ]

    def find_one(self, query=None, *args, **kwargs):
        self._maybe_barrier_open_read(query)
        with self._lock:
            for doc in self.docs:
                if _matches(doc, query):
                    return deepcopy(doc)
        return None

    def create_index(
        self, keys, unique=False, name=None, partialFilterExpression=None, **kwargs
    ):
        spec = {
            "key": list(keys),
            "unique": bool(unique),
        }
        if partialFilterExpression is not None:
            spec["partialFilterExpression"] = deepcopy(
                partialFilterExpression
            )
        with self._lock:
            candidate = dict(self._indexes)
            candidate[name or "idx"] = spec
            old = self._indexes
            self._indexes = candidate
            try:
                self._assert_unique(self.docs)
            except Exception:
                self._indexes = old
                raise
        return name or "idx"

    def index_information(self):
        with self._lock:
            return deepcopy(self._indexes)

    def _updated(self, original, update, *, upsert=False):
        if "$set" not in update and "$setOnInsert" not in update and "$inc" not in update:
            return deepcopy(update)
        result = deepcopy(original) if original is not None else {}
        if original is None and upsert:
            for key, value in update.get("$setOnInsert", {}).items():
                result[key] = deepcopy(value)
        for key, value in update.get("$set", {}).items():
            result[key] = deepcopy(value)
        for key, value in update.get("$inc", {}).items():
            result[key] = result.get(key, 0) + value
        for key, values in update.get("$max", {}).items():
            if key not in result or result[key] < values:
                result[key] = deepcopy(values)
        for key, values in update.get("$min", {}).items():
            if key not in result or result[key] > values:
                result[key] = deepcopy(values)
        return result

    def update_one(self, query, update, upsert=False, **kwargs):
        with self._lock:
            for index, doc in enumerate(self.docs):
                if _matches(doc, query):
                    candidate = self._updated(doc, update)
                    docs = list(self.docs)
                    docs[index] = candidate
                    self._assert_unique(docs)
                    self.docs[index] = candidate
                    if self.fail_after_update_once:
                        self.fail_after_update_once = False
                        raise RuntimeError("injected write failure")
                    return SimpleNamespace(
                        matched_count=1, modified_count=1, upserted_id=None
                    )
            if not upsert:
                return SimpleNamespace(
                    matched_count=0, modified_count=0, upserted_id=None
                )
            candidate = self._updated(None, update, upsert=True)
            if "_id" in query and "$and" not in query and "$or" not in query:
                candidate.setdefault("_id", query["_id"])
            self._assign_id(candidate)
            self._assert_unique(self.docs + [candidate])
            self.docs.append(candidate)
            if self.fail_after_update_once:
                self.fail_after_update_once = False
                raise RuntimeError("injected write failure")
            return SimpleNamespace(
                matched_count=0,
                modified_count=0,
                upserted_id=candidate.get("_id"),
            )

    def find_one_and_update(self, query, update, upsert=False, **kwargs):
        self.find_one_and_update_calls.append(
            (deepcopy(query), deepcopy(update), dict(kwargs))
        )
        target = next(
            (doc for doc in self.docs if _matches(doc, query)),
            None,
        )
        target_id = target.get("_id") if target is not None else None
        result = self.update_one(query, update, upsert=upsert)
        if result.matched_count or result.upserted_id is not None:
            # Mongo returns the AFTER image when requested by the production
            # code.  The fixture supports both return-document modes.
            after = kwargs.get("return_document")
            if after is not None:
                for doc in self.docs:
                    if (
                        target_id is not None and doc.get("_id") == target_id
                    ) or (
                        result.upserted_id is not None
                        and doc.get("_id") == result.upserted_id
                    ):
                        return deepcopy(doc)
        return None

    def insert_one(self, doc):
        with self._lock:
            candidate = deepcopy(doc)
            self._assign_id(candidate)
            self._assert_unique(self.docs + [candidate])
            self.docs.append(candidate)
            return SimpleNamespace(inserted_id=candidate.get("_id"))


class _NoopLock:
    """Simulate separate worker processes for the barriered test."""

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def _order(**overrides):
    value = {
        "_id": "order-1",
        "ticker": "SPY",
        "sleeve": "core",
        "side": "buy",
        "shares": 100,
        "client_order_id": "core-order-1",
        "broker_client_order_id": "core-order-1",
        "alpacaOrderId": "broker-1",
        "broker_order_id": "broker-1",
        "status": "submitted",
        "alpaca_status": "accepted",
        "filled_qty": 0,
        "broker_filled_qty": 0,
        "createdAt": NOW,
        "et_session": "2026-08-31",
        "order_type": "limit",
        "limit_price": 500.02,
    }
    value.update(overrides)
    return value


def _state(**overrides):
    value = {
        "_id": "core",
        "status": "pending",
        "current_shares": 0,
        "target_shares": 100,
        "target_pct": 0.60,
        "spy_price": 500.0,
        "equity": 100_000.0,
        "current_gross_weight": 0.0,
        "projected_gross_weight": 0.0,
        "confirmed_core_heat": 0.0,
        "core_heat_before": 0.0,
        "projected_core_heat_after": 0.0,
        "cumulative_filled_qty": 0,
        "applied_filled_qty": 0,
        "last_rebalance": datetime(2026, 7, 1, 16, 0, tzinfo=timezone.utc),
        "client_order_id": "core-order-1",
        "broker_order_id": "broker-1",
        "date": "2026-08-31",
        "as_of": NOW,
        "price_as_of": NOW,
        "enabled": True,
        "degraded_reason": None,
        "regime": "leveraged",
        "lev_target": 1.35,
        "target_gross_weight": 0.5,
        "core_max_heat": 0.35,
        "projected_shares": 0,
        "heat_semantics": "incremental_margin_v1",
        "sleeve": "core",
    }
    value.update(overrides)
    return value


def _intent_snapshot(*, created_at=NOW, current_shares=0,
                     target_shares=100, projected_shares=100,
                     action="buy", last_rebalance=None):
    """Complete immutable decision basis for accepted-intent recovery."""
    return {
        "entry_price": 500.0,
        "price_as_of": created_at,
        "decision_at": created_at,
        "regime": "leveraged",
        "lev_target": 1.35,
        "target_pct": 0.60,
        "current_shares": current_shares,
        "target_shares": target_shares,
        "projected_shares": projected_shares,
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
        "last_rebalance": last_rebalance,
        "action": action,
        "createdAt": created_at,
    }


def _truth(cumulative, status):
    return {
        "broker_order_id": "broker-1",
        "broker_client_order_id": "core-order-1",
        "broker_status": status,
        "broker_qty": 100,
        "broker_side": "buy",
        "broker_limit_price": 500.02,
        "broker_filled_qty": cumulative,
        "broker_filled_avg_price": 500.01,
        "broker_filled_at": FILL_AT if cumulative == 100 else None,
        "broker_created_at": NOW - timedelta(hours=1),
        "broker_updated_at": FILL_AT if cumulative == 100 else NOW,
    }


def _sync_columns(order_doc, state_doc):
    """Production collection names wired to the real sync entry point."""
    return {
        "orders": MongoCollection([order_doc] if order_doc else []),
        "core_state": MongoCollection([state_doc] if state_doc else []),
        "positions": MongoCollection([]),
        "core_order_intents": MongoCollection([]),
    }


def _reconcile(columns, cumulative, status):
    return core_sleeve.reconcile_core_fill(
        client_order_id="core-order-1",
        broker_order_id="broker-1",
        cumulative_filled_qty=cumulative,
        broker_status=status,
        filled_at=FILL_AT if cumulative == 100 else None,
        now=NOW,
        state_col=columns["state"],
        orders_col=columns["orders"],
        positions_col=columns["positions"],
        broker_truth=_truth(cumulative, status),
    )


def test_barriered_60_vs_100_cumulative_fills_keep_greatest_and_one_open_row():
    columns = {
        "orders": MongoCollection([_order()]),
        "state": MongoCollection([_state()]),
        "positions": MongoCollection(),
    }
    # Force both workers to compute their delta from the same stale durable
    # state image; the state CAS must then make the loser re-read/replay.
    columns["state"].arm_state_read_barrier()
    outcomes = []

    def worker(cumulative, status):
        try:
            outcomes.append(_reconcile(columns, cumulative, status))
        except BaseException as exc:  # report thread failures in assertions
            outcomes.append({"exception": repr(exc)})

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(core_sleeve, "_CORE_FILL_LOCK", _NoopLock())
        threads = [
            Thread(
                target=worker,
                args=(60, "partially_filled"),
            ),
            Thread(
                target=worker,
                args=(100, "filled"),
            ),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=8)
            assert not thread.is_alive(), "barriered worker did not converge"

    assert all("exception" not in result for result in outcomes)
    state = columns["state"].find_one({"_id": "core"})
    open_rows = columns["positions"].find(
        {
            "ticker": "SPY",
            "sleeve": "core",
            "status": {"$in": ["OPEN", "ACTIVE"]},
        }
    )
    assert state["current_shares"] == 100
    assert state["cumulative_filled_qty"] == 100
    assert state["applied_filled_qty"] == 100
    assert state["status"] == "filled"
    assert state["broker_status"] == "filled"
    assert state["last_rebalance"] == FILL_AT
    assert state["current_gross_weight"] == pytest.approx(0.5)
    assert state["confirmed_core_heat"] == pytest.approx(0.0)
    assert len(open_rows) == 1
    assert open_rows[0]["status"] == "OPEN"
    assert open_rows[0]["qty"] == 100
    assert open_rows[0]["core_fill_cumulative"] == 100
    assert any(
        spec.get("unique")
        and spec.get("partialFilterExpression", {}).get("status")
        == {"$in": ["OPEN", "ACTIVE"]}
        for spec in columns["positions"].index_information().values()
    )


def test_two_workers_observing_no_open_row_use_one_canonical_identity():
    positions = MongoCollection()
    positions.arm_open_read_barrier()
    errors = []
    results = []

    def writer(quantity, key):
        try:
            results.append(
                core_sleeve._ensure_core_position(
                    positions, quantity, NOW, ownership_key=key
                )
            )
        except BaseException as exc:
            errors.append(repr(exc))

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(core_sleeve, "_CORE_FILL_LOCK", _NoopLock())
        threads = [
            Thread(
                target=writer,
                args=(60, "fill-60"),
            ),
            Thread(
                target=writer,
                args=(100, "fill-100"),
            ),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=8)
            assert not thread.is_alive(), "ownership barrier did not converge"

    assert not errors
    assert len(results) == 2 and all(results)
    open_rows = positions.find(
        {
            "ticker": "SPY",
            "sleeve": "core",
            "status": {"$in": ["OPEN", "ACTIVE"]},
        }
    )
    assert len(open_rows) == 1
    assert open_rows[0]["status"] == "OPEN"
    assert open_rows[0]["qty"] == 100


def test_duplicate_open_ownership_fails_closed_without_closing_history():
    closed = {
        "_id": "closed-history",
        "ticker": "SPY",
        "sleeve": "core",
        "status": "CLOSED",
        "qty": 17,
        "closedAt": datetime(2026, 7, 1, tzinfo=timezone.utc),
        "audit": {"raw": "byte-preserved"},
    }
    positions = MongoCollection(
        [
            {
                "_id": "open-a",
                "ticker": "SPY",
                "sleeve": "core",
                "status": "OPEN",
                "qty": 40,
            },
            {
                "_id": "open-b",
                "ticker": "SPY",
                "sleeve": "core",
                "status": "OPEN",
                "qty": 20,
            },
            closed,
        ]
    )
    columns = {
        "orders": MongoCollection([_order()]),
        "state": MongoCollection([_state()]),
        "positions": positions,
    }
    before_closed = deepcopy(closed)

    result = _reconcile(columns, 60, "partially_filled")

    assert not result["ok"]
    assert "ownership" in result["reason"]
    assert positions.find(
        {"status": "OPEN", "ticker": "SPY", "sleeve": "core"}
    )[0]["qty"] == 40
    assert len(
        positions.find({"status": "OPEN", "ticker": "SPY", "sleeve": "core"})
    ) == 2
    assert positions.find_one({"_id": "closed-history"}) == before_closed


def test_delayed_smaller_ownership_event_cannot_regress_greatest_fill():
    positions = MongoCollection()
    core_sleeve._ensure_core_position(
        positions, 100, NOW, ownership_key="fill-100"
    )
    core_sleeve._ensure_core_position(
        positions, 60, NOW, ownership_key="fill-60"
    )

    rows = positions.find(
        {
            "ticker": "SPY",
            "sleeve": "core",
            "status": {"$in": ["OPEN", "ACTIVE"]},
        }
    )
    assert len(rows) == 1
    assert rows[0]["qty"] == 100


@pytest.mark.parametrize("failed_boundary", ("state", "orders", "positions"))
def test_retry_after_each_atomic_write_boundary_applies_fill_once(
    failed_boundary,
):
    columns = {
        "orders": MongoCollection([_order()]),
        "state": MongoCollection([_state()]),
        "positions": MongoCollection(),
    }
    columns[failed_boundary].fail_after_update_once = True

    with pytest.raises(RuntimeError):
        _reconcile(columns, 100, "filled")

    result = _reconcile(columns, 100, "filled")

    assert result["ok"]
    state = columns["state"].find_one({"_id": "core"})
    order = columns["orders"].find_one({"_id": "order-1"})
    rows = columns["positions"].find(
        {
            "ticker": "SPY",
            "sleeve": "core",
            "status": {"$in": ["OPEN", "ACTIVE"]},
        }
    )
    assert state["current_shares"] == 100
    assert state["applied_filled_qty"] == 100
    _assert_complete_state(state, status="filled")
    assert order["filled_qty"] == 100
    assert len(rows) == 1 and rows[0]["qty"] == 100
    assert state["last_rebalance"] == FILL_AT


# ── Definitive VAL-CORE-005/006 acceptance matrix ──────────────────────────

_STATE_KEYS = {
    "date", "as_of", "price_as_of", "enabled", "status",
    "degraded_reason", "regime", "lev_target", "target_pct",
    "current_gross_weight", "target_gross_weight", "projected_gross_weight",
    "core_heat_before", "projected_core_heat_after", "confirmed_core_heat",
    "core_max_heat", "current_shares", "target_shares", "projected_shares",
    "cumulative_filled_qty", "applied_filled_qty", "heat_semantics",
    "client_order_id", "broker_order_id", "last_rebalance",
}
_STATE_STATUSES = {
    "monitor", "hold", "pending", "partial", "filled", "deferred_t1",
    "degraded",
}
_REGIMES = {"leveraged", "capped_at_1x", "unavailable"}


def _assert_complete_state(state, *, status=None):
    """Assert the externally persisted VAL-CORE-009 image, not a test alias."""
    assert _STATE_KEYS <= set(state), sorted(_STATE_KEYS - set(state))
    assert state["status"] in _STATE_STATUSES
    if status is not None:
        assert state["status"] == status
    assert state["enabled"] is True
    assert state["regime"] in _REGIMES
    assert state["degraded_reason"] is None or isinstance(
        state["degraded_reason"], str
    )
    assert isinstance(state["date"], str)
    assert len(state["date"]) == 10 and state["date"][4] == "-"
    assert state["heat_semantics"] == "incremental_margin_v1"
    for key in ("as_of", "price_as_of"):
        assert isinstance(state[key], datetime)
        assert state[key].tzinfo is not None
        assert state[key].utcoffset() == timezone.utc.utcoffset(state[key])
    if state["last_rebalance"] is not None:
        assert isinstance(state["last_rebalance"], datetime)
        assert state["last_rebalance"].tzinfo is not None
        assert state["last_rebalance"].utcoffset() == timezone.utc.utcoffset(
            state["last_rebalance"]
        )
    for key in (
        "lev_target", "target_pct", "current_gross_weight",
        "target_gross_weight", "projected_gross_weight", "core_heat_before",
        "projected_core_heat_after", "confirmed_core_heat", "core_max_heat",
    ):
        assert type(state[key]) in (int, float), key
        assert math.isfinite(float(state[key])) and state[key] >= 0, key
    for key in (
        "current_shares", "target_shares", "projected_shares",
        "cumulative_filled_qty", "applied_filled_qty",
    ):
        assert type(state[key]) is int and state[key] >= 0, key
    assert state["client_order_id"] is None or isinstance(
        state["client_order_id"], str
    )
    assert state["broker_order_id"] is None or isinstance(
        state["broker_order_id"], str
    )


@pytest.mark.parametrize(
    ("broker_status", "filled_qty", "expected_status"),
    [
        ("new", 0, "pending"),
        ("accepted", 0, "pending"),
        ("pending_new", 0, "pending"),
        ("held", 0, "pending"),
        ("partially_filled", 40, "partial"),
        ("partial", 40, "partial"),
        ("unfilled", 0, "degraded"),
        ("filled", 100, "filled"),
        ("canceled", 0, "degraded"),
        ("cancelled", 0, "degraded"),
        ("rejected", 0, "degraded"),
        ("expired", 0, "degraded"),
    ],
    ids=lambda value: str(value),
)
def test_acceptance_sync_matrix_persists_each_broker_lifecycle_state(
    broker_status, filled_qty, expected_status
):
    """All active/partial/terminal broker reports use one durable finalizer."""
    columns = _sync_columns(
        _order(alpacaOrderId="b1", broker_order_id="b1"),
        _state(broker_order_id="b1"),
    )
    result = core_sleeve.reconcile_core_fill(
        client_order_id="core-order-1",
        broker_order_id="b1",
        cumulative_filled_qty=filled_qty,
        broker_status=broker_status,
        filled_at=FILL_AT if filled_qty == 100 else None,
        now=NOW,
        state_col=columns["core_state"],
        orders_col=columns["orders"],
        positions_col=columns["positions"],
        broker_truth={
            "broker_order_id": "b1",
            "broker_client_order_id": "core-order-1",
            "broker_status": broker_status,
            "broker_qty": 100,
            "broker_side": "buy",
            "broker_limit_price": 500.02,
            "broker_filled_avg_price": 500.01 if filled_qty else None,
            "broker_filled_qty": filled_qty,
            "broker_filled_at": FILL_AT if filled_qty == 100 else None,
            "broker_created_at": NOW - timedelta(hours=1),
            "broker_updated_at": FILL_AT if filled_qty else NOW,
        },
    )
    assert result["ok"] is True
    state = columns["core_state"].find_one({"_id": "core"})
    _assert_complete_state(state, status=expected_status)
    order = columns["orders"].find_one({"_id": "order-1"})
    assert order["sleeve"] == "core"
    assert order["ticker"] == "SPY"
    assert order["broker_filled_qty"] == filled_qty
    assert order["broker_status"] == broker_status
    assert state["current_shares"] == filled_qty
    assert state["applied_filled_qty"] == filled_qty
    if broker_status in {"canceled", "cancelled", "rejected", "expired"}:
        assert state["last_rebalance"] == _state()["last_rebalance"]


def test_acceptance_monotonic_broker_truth_rejects_stale_side_price_status_and_time():
    old = {
        "broker_order_id": "b1",
        "broker_status": "partially_filled",
        "broker_qty": 100,
        "broker_side": "buy",
        "broker_limit_price": 500.02,
        "broker_filled_avg_price": 500.01,
        "broker_filled_qty": 60,
        "broker_filled_at": FILL_AT,
        "broker_created_at": NOW - timedelta(minutes=5),
        "broker_updated_at": NOW,
        "broker_client_order_id": "core-order-1",
    }
    stale = {
        "broker_order_id": "b1",
        "broker_status": "accepted",
        "broker_qty": 99,
        "broker_side": "sell",
        "broker_limit_price": 499.00,
        "broker_filled_avg_price": 499.00,
        "broker_filled_qty": 40,
        "broker_filled_at": FILL_AT - timedelta(minutes=1),
        "broker_created_at": NOW - timedelta(minutes=10),
        "broker_updated_at": NOW - timedelta(minutes=1),
        "broker_client_order_id": "other-client",
    }
    merged = core_sleeve._merge_broker_truth(old, stale)
    assert merged["broker_order_id"] == "b1"
    assert merged["broker_status"] == "partially_filled"
    assert merged["broker_qty"] == 100
    assert merged["broker_side"] == "buy"
    assert merged["broker_limit_price"] == 500.02
    assert merged["broker_filled_avg_price"] == 500.01
    assert merged["broker_filled_qty"] == 60
    assert merged["broker_filled_at"] == FILL_AT
    assert merged["broker_created_at"] == old["broker_created_at"]
    assert merged["broker_updated_at"] == old["broker_updated_at"]
    assert merged["broker_client_order_id"] == "core-order-1"

    newer = {
        **stale,
        "broker_status": "filled",
        "broker_qty": 100,
        "broker_side": "buy",
        "broker_limit_price": 500.03,
        "broker_filled_avg_price": 500.04,
        "broker_filled_qty": 100,
        "broker_filled_at": FILL_AT + timedelta(minutes=1),
        "broker_updated_at": NOW + timedelta(minutes=1),
        "broker_client_order_id": "core-order-1",
    }
    advanced = core_sleeve._merge_broker_truth(merged, newer)
    assert advanced["broker_status"] == "filled"
    assert advanced["broker_qty"] == 100
    assert advanced["broker_side"] == "buy"
    assert advanced["broker_limit_price"] == 500.03
    assert advanced["broker_filled_qty"] == 100
    # Authoritative terminal fill attribution is immutable once established;
    # the conflicting later timestamp is rejected by the public reconciler.
    assert advanced["broker_filled_at"] == FILL_AT
    assert advanced["broker_updated_at"] == NOW + timedelta(minutes=1)


class _SyncBroker:
    """Broker adapter with observable identity refreshes and 404 behavior."""

    def __init__(self, order=None):
        self.order = order
        self.by_id_calls = []
        self.by_client_calls = []
        self.cancel_calls = []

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

    def cancel_order_by_id(self, order_id):
        self.cancel_calls.append(order_id)


def _broker_order(status, filled_qty, *, order_id="broker-1"):
    return SimpleNamespace(
        id=order_id,
        client_order_id="core-order-1",
        symbol="SPY",
        side="buy",
        qty="100",
        limit_price="500.02",
        status=status,
        filled_qty=str(filled_qty),
        filled_avg_price="500.01",
        filled_at=FILL_AT if filled_qty else None,
        created_at=NOW - timedelta(hours=1),
        updated_at=FILL_AT if filled_qty else NOW,
    )


def _run_sync(columns, broker):
    """Call the real production sync entry point over fixture collections."""
    with patch.object(
        orders_mod, "get_trading_client", return_value=broker
    ), patch(
        "db.mongo.get_collection", side_effect=lambda name: columns[name]
    ):
        return orders_mod.sync_orders()


_SYNC_LIFECYCLE_CASES = [
    *(
        (
            local_status,
            broker_status,
            0,
            "submitted" if broker_status == "held" else "pending",
            "pending",
        )
        for local_status in ("pending", "submitted", "partial")
        for broker_status in ("new", "accepted", "pending_new", "held")
    ),
    *(
        (local_status, broker_status, 40, "partial", "partial")
        for local_status in ("pending", "submitted", "partial")
        for broker_status in ("partially_filled", "partial")
    ),
    *(
        (local_status, "filled", 100, "filled", "filled")
        for local_status in ("pending", "submitted", "partial")
    ),
    *(
        (local_status, broker_status, 0, "degraded", "degraded")
        for local_status in ("pending", "submitted", "partial")
        for broker_status in ("canceled", "rejected", "expired")
    ),
]


@pytest.mark.parametrize(
    (
        "local_status", "broker_status", "filled_qty",
        "expected_order_status", "expected_state_status",
    ),
    _SYNC_LIFECYCLE_CASES,
    ids=lambda value: str(value),
)
def test_real_sync_reconciles_pending_submitted_partial_rows_for_all_statuses(
    local_status,
    broker_status,
    filled_qty,
    expected_order_status,
    expected_state_status,
):
    """The public sync path covers each persisted/local broker lifecycle."""
    columns = _sync_columns(
        _order(status=local_status, alpaca_status="accepted"),
        _state(),
    )
    broker = _SyncBroker(_broker_order(broker_status, filled_qty))

    stats = _run_sync(columns, broker)

    assert stats["reconciled"] == 1
    assert stats["errors"] == 0
    local = columns["orders"].find_one({"_id": "order-1"})
    state = columns["core_state"].find_one({"_id": "core"})
    assert local["status"] == expected_order_status
    assert local["broker_status"] == broker_status
    assert local["broker_filled_qty"] == filled_qty
    assert state["status"] == expected_state_status
    assert state["current_shares"] == filled_qty
    assert state["applied_filled_qty"] == filled_qty
    _assert_complete_state(state, status=expected_state_status)


def test_real_sync_refreshes_stale_local_truth_before_reconciling_fill():
    """The persisted accepted/zero-fill image never outranks fresh broker truth."""
    broker_order = _broker_order("filled", 100, order_id="b1")
    columns = _sync_columns(
        _order(alpacaOrderId="b1", broker_order_id="b1"),
        _state(broker_order_id="b1"),
    )
    broker = _SyncBroker(broker_order)

    stats = _run_sync(columns, broker)

    assert stats["reconciled"] == 1
    assert stats["filled"] == 1
    assert stats["errors"] == 0
    assert broker.by_id_calls == ["b1"]
    local = columns["orders"].find_one({"_id": "order-1"})
    state = columns["core_state"].find_one({"_id": "core"})
    assert local["status"] == "filled"
    assert local["broker_status"] == "filled"
    assert local["broker_filled_qty"] == 100
    assert local["filled_qty"] == 100
    assert state["status"] == "filled"
    assert state["current_shares"] == 100
    assert state["applied_filled_qty"] == 100
    assert columns["positions"].find_one(
        {"ticker": "SPY", "sleeve": "core", "status": "OPEN"}
    )["qty"] == 100


@pytest.mark.parametrize("local_present", (True, False),
                         ids=("local-404", "missing-local-404"))
def test_sync_404_is_terminal_for_local_and_recoverable_missing_local_rows(
    local_present,
):
    """A definitive broker 404 cannot leave either form stuck pending."""
    order = _order(alpacaOrderId="gone", broker_order_id="gone")
    state = _state(broker_order_id="gone")
    columns = _sync_columns(order if local_present else None, state)
    intent = {
        "_id": "intent-gone",
        "client_order_id": "core-order-1",
        "sleeve": "core",
        "ticker": "SPY",
        "side": "buy",
        "qty": 100,
        "limit_price": 500.02,
        "et_session": "2026-08-31",
        "status": "accepted",
        "broker_order_id": "gone",
        "broker_status": "accepted",
        "createdAt": NOW,
    }
    intent.update(_intent_snapshot())
    columns["core_order_intents"] = MongoCollection(
        [] if local_present else [intent]
    )
    broker = _SyncBroker(None)

    stats = _run_sync(columns, broker)

    assert stats["reconciled"] == 1
    assert stats["errors"] == 0
    assert broker.by_id_calls == ["gone"]
    local = columns["orders"].find_one({"client_order_id": "core-order-1"})
    state = columns["core_state"].find_one({"_id": "core"})
    assert local is not None
    assert local["status"] == "degraded"
    assert state["status"] == "degraded"
    assert state["degraded_reason"] == "terminal_not_found_no_fill"
    assert state["current_shares"] == 0
    assert state["applied_filled_qty"] == 0
    _assert_complete_state(state, status="degraded")


class _OrderIndexUnavailable(MongoCollection):
    """Local-order store whose identity DDL is unavailable after a crash."""

    def create_index(self, *args, **kwargs):
        raise RuntimeError("local order index unavailable")


def test_sync_recovers_crash_accepted_intent_when_local_order_persistence_is_lost():
    """Broker/client identity recovery still applies one fill without local order DDL."""
    intent = {
        "_id": "intent-crash",
        "client_order_id": "core-order-1",
        "sleeve": "core",
        "ticker": "SPY",
        "side": "buy",
        "qty": 100,
        "limit_price": 500.02,
        "et_session": "2026-08-31",
        "status": "accepted",
        "broker_order_id": "recovered-broker",
        "broker_status": "accepted",
        "broker_filled_qty": 0,
        "createdAt": NOW,
    }
    intent.update(_intent_snapshot())
    columns = {
        "orders": _OrderIndexUnavailable(),
        "core_state": MongoCollection([_state(broker_order_id="recovered-broker")]),
        "positions": MongoCollection(),
        "core_order_intents": MongoCollection([intent]),
    }
    broker = _SyncBroker(
        _broker_order("filled", 100, order_id="recovered-broker")
    )

    stats = _run_sync(columns, broker)

    assert stats["reconciled"] == 1
    # No local order exists to classify in the sync summary, but the durable
    # state/ownership finalizer still records the broker's terminal fill.
    assert stats["filled"] == 0
    assert stats["errors"] == 0
    assert broker.by_id_calls == ["recovered-broker"]
    assert columns["orders"].docs == []
    state = columns["core_state"].find_one({"_id": "core"})
    _assert_complete_state(state, status="filled")
    assert state["current_shares"] == 100
    assert state["cumulative_filled_qty"] == 100
    assert state["applied_filled_qty"] == 100
    assert state["broker_order_id"] == "recovered-broker"
    assert state["last_rebalance"] == FILL_AT
    open_rows = columns["positions"].find(
        {"ticker": "SPY", "sleeve": "core", "status": "OPEN"}
    )
    assert len(open_rows) == 1
    assert open_rows[0]["qty"] == 100
    refreshed_intent = columns["core_order_intents"].find_one(
        {"_id": "intent-crash"}
    )
    assert refreshed_intent["broker_status"] == "filled"
    assert refreshed_intent["broker_filled_qty"] == 100


@pytest.mark.parametrize("id_shape", ("missing", "null"))
def test_sync_repairs_legacy_local_order_identity_without_duplicate_rows(id_shape):
    """Broker/client identity repairs old local rows in place, not by insertion."""
    legacy = _order(alpacaOrderId="b1", broker_order_id="b1")
    if id_shape == "missing":
        legacy.pop("client_order_id")
    else:
        legacy["client_order_id"] = None
    columns = _sync_columns(
        legacy,
        _state(broker_order_id="b1"),
    )
    broker = _SyncBroker(_broker_order("filled", 100, order_id="b1"))

    stats = _run_sync(columns, broker)

    assert stats["reconciled"] == 1
    assert stats["errors"] == 0
    assert broker.by_id_calls == ["b1"]
    assert len(columns["orders"].docs) == 1
    local = columns["orders"].docs[0]
    assert local["client_order_id"] == "core-order-1"
    assert local["alpacaOrderId"] == "b1"
    assert local["status"] == "filled"
    assert local["filled_qty"] == 100
    assert columns["core_state"].docs[0]["current_shares"] == 100
    assert len(columns["positions"].find(
        {"ticker": "SPY", "sleeve": "core", "status": "OPEN"}
    )) == 1


def test_historical_partial_terminal_intent_isolated_from_new_order_epoch():
    old_intent = {
        "_id": "old-intent",
        "client_order_id": "old-coid",
        "sleeve": "core",
        "ticker": "SPY",
        "side": "buy",
        "qty": 100,
        "limit_price": 500.02,
        "et_session": "2026-08-28",
        "status": "accepted",
        "broker_order_id": "old-broker",
        "broker_status": "canceled",
        "broker_filled_qty": 40,
        "createdAt": NOW - timedelta(days=3),
    }
    old_intent.update(_intent_snapshot(
        created_at=NOW - timedelta(days=3),
        current_shares=40,
        target_shares=100,
        projected_shares=100,
        action="buy",
        last_rebalance=NOW - timedelta(days=4),
    ))
    old_order = _order(
        client_order_id="old-coid",
        alpacaOrderId="old-broker",
        broker_order_id="old-broker",
        status="partial",
        alpaca_status="canceled",
        broker_status="canceled",
        filled_qty=40,
        broker_filled_qty=40,
        createdAt=NOW - timedelta(days=3),
        et_session="2026-08-28",
    )
    active_state = _state(
        client_order_id="new-coid",
        broker_order_id="new-broker",
        status="pending",
        current_shares=40,
        cumulative_filled_qty=0,
        applied_filled_qty=0,
    )
    columns = _sync_columns(old_order, active_state)
    columns["core_order_intents"] = MongoCollection([old_intent])
    columns["positions"].docs = [_pass_position(40)]
    broker = _SyncBroker(
        _broker_order("canceled", 40, order_id="old-broker")
    )
    state_before = deepcopy(columns["core_state"].find_one({"_id": "core"}))
    position_before = deepcopy(columns["positions"].docs[0])

    stats = _run_sync(columns, broker)

    assert stats["reconciled"] == 1
    assert stats["errors"] == 0
    assert broker.by_id_calls == ["old-broker"]
    assert columns["core_state"].find_one({"_id": "core"}) == state_before
    assert columns["positions"].docs[0] == position_before
    assert columns["orders"].find_one({"_id": "order-1"}) == old_order
    refreshed_intent = columns["core_order_intents"].find_one(
        {"_id": "old-intent"}
    )
    assert refreshed_intent["broker_status"] == "canceled"
    assert refreshed_intent["broker_filled_qty"] == 40


def test_new_broker_epoch_resets_order_counters_without_resetting_holdings():
    old_fill = FILL_AT - timedelta(days=1)
    order = _order(
        client_order_id="new-coid",
        alpacaOrderId="new-broker",
        broker_order_id="new-broker",
        status="submitted",
        alpaca_status="accepted",
        shares=50,
    )
    state = _state(
        client_order_id="old-coid",
        broker_order_id="old-broker",
        status="filled",
        current_shares=100,
        cumulative_filled_qty=100,
        applied_filled_qty=100,
        broker_filled_at=old_fill,
        last_rebalance=old_fill,
        current_gross_weight=0.50,
        confirmed_core_heat=0.0,
    )
    columns = _sync_columns(order, state)
    # The surviving state is the confirmed-ownership source after a crash;
    # reconciliation must preserve its 100 shares while rebuilding the
    # missing OPEN ledger row at the resulting 120 shares.

    result = core_sleeve.reconcile_core_fill(
        client_order_id="new-coid",
        broker_order_id="new-broker",
        cumulative_filled_qty=20,
        broker_status="partially_filled",
        filled_at=None,
        now=NOW,
        state_col=columns["core_state"],
        orders_col=columns["orders"],
        positions_col=columns["positions"],
        broker_truth=_truth_for(
            order_id="new-broker",
            client_id="new-coid",
            status="partially_filled",
            cumulative=20,
            quantity=50,
        ),
    )

    assert result["ok"] is True
    assert result["applied_delta"] == 20
    persisted = columns["core_state"].find_one({"_id": "core"})
    _assert_complete_state(persisted, status="partial")
    assert persisted["current_shares"] == 120
    assert persisted["cumulative_filled_qty"] == 20
    assert persisted["applied_filled_qty"] == 20
    assert persisted["last_rebalance"] == old_fill
    assert persisted["broker_filled_at"] is None
    rebuilt = columns["positions"].find_one(
        {"ticker": "SPY", "sleeve": "core", "status": "OPEN"}
    )
    assert rebuilt is not None and rebuilt["qty"] == 120


def test_t1_uses_first_observed_fill_session_not_mutable_sync_time():
    day_one = datetime(2026, 8, 28, 17, 0, tzinfo=timezone.utc)
    day_two = datetime(2026, 8, 31, 17, 0, tzinfo=timezone.utc)
    orders = MongoCollection([_order(
        status="partial",
        alpaca_status="partially_filled",
        filled_qty=40,
        broker_filled_qty=40,
        createdAt=day_one,
        updatedAt=day_two,
    )])

    # Missing attribution is fail-closed: sync updatedAt cannot authorize a
    # sell, so the unknown session remains blocked.
    assert core_sleeve.confirmed_core_buy_this_session(day_two, orders)
    orders.docs[0]["first_filled_observed_at"] = day_one
    assert core_sleeve.confirmed_core_buy_this_session(day_one, orders)
    assert not core_sleeve.confirmed_core_buy_this_session(day_two, orders)


class _CorePassBroker:
    """Read/write-observable broker double for the public core pass."""

    def __init__(self):
        self.submitted = []
        self.orders_by_coid = {}

    def submit_order(self, request):
        self.submitted.append(request)
        order_id = f"pass-broker-{len(self.submitted)}"
        order = SimpleNamespace(
            id=order_id,
            client_order_id=request.client_order_id,
            symbol=request.symbol,
            side=request.side,
            qty=str(request.qty),
            limit_price=str(request.limit_price),
            status="accepted",
            filled_qty="0",
            filled_avg_price=None,
            filled_at=None,
            created_at=NOW,
            updated_at=NOW,
        )
        self.orders_by_coid[request.client_order_id] = order
        return order

    def get_order_by_client_id(self, client_order_id):
        return self.orders_by_coid.get(client_order_id)


_PASS_SESSION_DATES = [
    "2026-07-01", "2026-07-02", "2026-07-06", "2026-07-07",
    "2026-07-08", "2026-07-09", "2026-07-10", "2026-07-13",
    "2026-07-14", "2026-07-15", "2026-07-16", "2026-07-17",
    "2026-07-20", "2026-07-21", "2026-07-22", "2026-07-23",
    "2026-07-24", "2026-07-27", "2026-07-28", "2026-07-29",
    "2026-07-30", "2026-07-31", "2026-08-03", "2026-08-04",
    "2026-08-05", "2026-08-06", "2026-08-07", "2026-08-10",
    "2026-08-11", "2026-08-12", "2026-08-13", "2026-08-14",
    "2026-08-17", "2026-08-18", "2026-08-19", "2026-08-20",
    "2026-08-21", "2026-08-24", "2026-08-25", "2026-08-26",
    "2026-08-27", "2026-08-28", "2026-08-31",
]
_PASS_SESSIONS = [
    {"date": session_date,
     "close": time(13, 0) if session_date == "2026-07-24" else time(16, 0)}
    for session_date in _PASS_SESSION_DATES
]


def _pass_position(shares):
    return {
        "_id": "core-position",
        "ticker": "SPY",
        "sleeve": "core",
        "status": "OPEN",
        "qty": shares,
        "avg_entry_price": 500.0,
    }


def _run_core_pass_fixture(
    columns,
    broker,
    *,
    now,
    bid=499.98,
    ask=500.02,
):
    """Run the production daily entry point against isolated collections."""
    params = {
        "target_pct": 0.60,
        "min_pct": 0.50,
        "max_lev": 1.35,
        "ma_days": 200,
        "rv_cap": 0.20,
        "drift_band": 0.05,
        "interval_days": 21,
        "max_heat": 0.35,
    }
    spx = [5000.0 + index * 0.1 for index in range(210)]
    quote_calls = []

    def quote():
        quote_calls.append(True)
        return bid, ask, now - timedelta(seconds=5)

    def collection(name):
        return columns[name]

    patches = [
        patch.object(core_sleeve, "core_enabled", return_value=True),
        patch.object(core_sleeve, "get_core_params", return_value=params),
        patch.object(
            core_sleeve, "fetch_spx_closes_completed", return_value=spx
        ),
        patch.object(
            core_sleeve, "fetch_exchange_sessions",
            return_value=_PASS_SESSIONS,
        ),
        patch.object(core_sleeve, "fetch_spy_nbbo", side_effect=quote),
        patch.object(core_sleeve, "get_collection", side_effect=collection),
        patch("execution.risk.get_collection", side_effect=collection),
        patch(
            "execution.risk.get_account",
            return_value={
                "equity": 100_000.0,
                "last_equity": 100_000.0,
                "buying_power": 300_000.0,
                "cash": 40_000.0,
            },
        ),
        patch.object(core_sleeve, "_get_broker", return_value=broker),
        patch(
            "execution.day_trade_guard.assert_not_day_trade",
            return_value=(True, "ok"),
        ),
        patch("execution.risk.run_all_checks", return_value=(True, [])),
    ]
    for active in patches:
        active.start()
    try:
        result = core_sleeve.run_core_pass(now=now)
    finally:
        for active in reversed(patches):
            active.stop()
    assert quote_calls == [True]
    return result


def test_marketable_limit_rounds_buy_up_and_sell_down_at_tick_edges():
    assert core_sleeve.marketable_limit_from_quote(
        "buy", 499.98, 500.005
    ) == 500.01
    assert core_sleeve.marketable_limit_from_quote(
        "buy", 499.98, 500.00
    ) == 500.00
    assert core_sleeve.marketable_limit_from_quote(
        "sell", 499.995, 500.01
    ) == 499.99
    assert core_sleeve.marketable_limit_from_quote(
        "sell", 500.00, 500.02
    ) == 500.00


def test_public_core_pass_submits_spy_limit_at_or_above_fresh_ask():
    columns = _sync_columns(
        _order(),
        _state(current_shares=120, target_shares=162),
    )
    columns["positions"].docs = [_pass_position(120)]
    broker = _CorePassBroker()
    now = datetime(2026, 8, 28, 19, 0, tzinfo=timezone.utc)

    result = _run_core_pass_fixture(
        columns, broker, now=now, bid=499.98, ask=500.005
    )

    assert result["status"] == "submitted"
    assert len(broker.submitted) == 1
    request = broker.submitted[0]
    assert request.symbol == "SPY"
    assert request.type.value == "limit"
    assert request.side.value == "buy"
    assert request.qty == 42
    assert request.limit_price == 500.01
    assert request.limit_price >= 500.005
    assert request.limit_price != pytest.approx((499.98 + 500.005) / 2)
    state = columns["core_state"].find_one({"_id": "core"})
    _assert_complete_state(state, status="pending")
    assert state["current_shares"] == 120
    assert state["applied_filled_qty"] == 0
    assert state["last_rebalance"] == _state()["last_rebalance"]
    local = columns["orders"].find_one({"sleeve": "core", "ticker": "SPY"})
    assert local["side"] == "buy"
    assert local["status"] == "submitted"


@pytest.mark.parametrize(
    ("filled_qty", "filled_status"),
    ((20, "partially_filled"), (100, "filled")),
    ids=("partial-buy", "full-buy"),
)
def test_whole_sleeve_same_session_buy_defers_every_core_sell(
    filled_qty, filled_status
):
    anchor = _state()["last_rebalance"]
    columns = _sync_columns(
        _order(),
        _state(current_shares=300, target_shares=162),
    )
    columns["positions"].docs = [_pass_position(300)]
    now = datetime(2026, 8, 28, 19, 0, tzinfo=timezone.utc)
    columns["orders"].docs = [{
        "_id": "same-session-buy",
        "ticker": "SPY",
        "sleeve": "core",
        "side": "buy",
        "shares": 100,
        "status": filled_status,
        "alpaca_status": filled_status,
        "filled_qty": filled_qty,
        "first_filled_observed_at": now - timedelta(minutes=10),
        "createdAt": now - timedelta(minutes=20),
    }]
    broker = _CorePassBroker()

    result = _run_core_pass_fixture(columns, broker, now=now)

    assert result == {
        "status": "deferred_t1",
        "reason": "confirmed_core_buy_this_session",
    }
    assert broker.submitted == []
    state = columns["core_state"].find_one({"_id": "core"})
    _assert_complete_state(state, status="deferred_t1")
    assert state["current_shares"] == 300
    assert state["applied_filled_qty"] == 0
    assert state["last_rebalance"] == anchor
    assert state["price_as_of"] == now - timedelta(seconds=5)


def test_deferred_sell_recomputes_next_session_from_current_state_and_quote():
    columns = _sync_columns(
        _order(),
        _state(current_shares=300, target_shares=162),
    )
    columns["positions"].docs = [_pass_position(300)]
    same_session = datetime(2026, 8, 28, 19, 0, tzinfo=timezone.utc)
    columns["orders"].docs = [{
        "_id": "same-session-buy",
        "ticker": "SPY",
        "sleeve": "core",
        "side": "buy",
        "shares": 60,
        "status": "filled",
        "alpaca_status": "filled",
        "filled_qty": 60,
        "first_filled_observed_at": same_session - timedelta(minutes=10),
        "createdAt": same_session - timedelta(minutes=20),
    }]
    first_broker = _CorePassBroker()

    deferred = _run_core_pass_fixture(
        columns, first_broker, now=same_session, bid=499.98, ask=500.02
    )
    assert deferred["status"] == "deferred_t1"
    assert first_broker.submitted == []

    # A new session gets a new quote and recomputes target/quantity, rather
    # than replaying yesterday's 180-share sell or its 500-dollar price.
    columns["orders"].docs = []
    next_session = datetime(2026, 8, 31, 17, 0, tzinfo=timezone.utc)
    next_broker = _CorePassBroker()
    result = _run_core_pass_fixture(
        columns, next_broker, now=next_session, bid=480.0, ask=480.5
    )

    assert result["status"] == "submitted"
    assert len(next_broker.submitted) == 1
    request = next_broker.submitted[0]
    assert request.symbol == "SPY"
    assert request.type.value == "limit"
    assert request.side.value == "sell"
    assert request.qty == 132  # floor(100000*.60*1.35/480.25) = 168
    assert request.limit_price == 480.0
    assert request.limit_price <= 480.0
    state = columns["core_state"].find_one({"_id": "core"})
    _assert_complete_state(state, status="pending")
    assert state["current_shares"] == 300
    assert state["target_shares"] == 168
    assert state["projected_shares"] == 168
    assert state["spy_price"] == pytest.approx(480.25)
    assert state["price_as_of"] == next_session - timedelta(seconds=5)
    assert state["last_rebalance"] == _state()["last_rebalance"]


def _truth_for(
    *,
    order_id="broker-1",
    client_id="core-order-1",
    status="partially_filled",
    cumulative=10,
    quantity=100,
    side="buy",
    filled_at=None,
):
    return {
        "broker_order_id": order_id,
        "broker_client_order_id": client_id,
        "broker_status": status,
        "broker_qty": quantity,
        "broker_side": side,
        "broker_limit_price": 500.02,
        "broker_filled_avg_price": 500.01 if cumulative else None,
        "broker_filled_qty": cumulative,
        "broker_filled_at": filled_at,
        "broker_created_at": NOW - timedelta(hours=1),
        "broker_updated_at": NOW,
    }


_INVALID_REPORTS = [
    pytest.param("overfill", "filled", 101, {}, {}, "overfill"),
    pytest.param(
        "oversell", "filled", 60,
        {"side": "sell", "shares": 60},
        {"current_shares": 50},
        "oversell",
    ),
    pytest.param(
        "broker-identity", "partially_filled", 10, {},
        {}, "conflicting_broker_identity",
    ),
    pytest.param(
        "client-identity", "partially_filled", 10, {},
        {}, "conflicting_client_identity",
    ),
    pytest.param(
        "side", "partially_filled", 10, {},
        {}, "conflicting_order_side",
    ),
    pytest.param(
        "quantity", "partially_filled", 10, {},
        {}, "conflicting_broker_quantity",
    ),
    pytest.param("short-fill", "filled", 60, {}, {}, "shortfill_conflict"),
    pytest.param("accepted-positive", "accepted", 1, {}, {}, "impossible_status_fill"),
    pytest.param("new-positive", "new", 1, {}, {}, "impossible_status_fill"),
    pytest.param(
        "partial-zero", "partially_filled", 0, {},
        {}, "partial_status_zero_fill",
    ),
    pytest.param(
        "partial-full", "partially_filled", 100, {},
        {}, "partial_status_full_fill",
    ),
]


@pytest.mark.parametrize(
    ("case", "broker_status", "cumulative", "order_overrides",
     "state_overrides", "reason"),
    _INVALID_REPORTS,
    ids=lambda value: str(value),
)
def test_invalid_broker_reports_degrade_without_invented_holdings(
    case,
    broker_status,
    cumulative,
    order_overrides,
    state_overrides,
    reason,
):
    """Every invalidity branch is explicit, bounded, and non-creating."""
    order = _order(**order_overrides)
    state = _state(**state_overrides)
    columns = _sync_columns(
        order,
        state,
    )
    truth = _truth_for(
        status=broker_status,
        cumulative=cumulative,
        side=order["side"],
        order_id="b2" if case == "broker-identity" else "broker-1",
        client_id=(
            None if case == "broker-identity"
            else "other-client" if case == "client-identity"
            else "core-order-1"
        ),
        quantity=(
            order["shares"] if case == "oversell"
            else 99 if case == "quantity"
            else 100
        ),
    )
    if case == "side":
        truth["broker_side"] = "sell"

    result = core_sleeve.reconcile_core_fill(
        client_order_id="core-order-1",
        broker_order_id="broker-1",
        cumulative_filled_qty=cumulative,
        broker_status=broker_status,
        filled_at=None,
        now=NOW,
        state_col=columns["core_state"],
        orders_col=columns["orders"],
        positions_col=columns["positions"],
        broker_truth=truth,
    )

    assert result["ok"] is False, case
    assert result["reason"] == reason
    persisted_state = columns["core_state"].find_one({"_id": "core"})
    persisted_order = columns["orders"].find_one({"_id": "order-1"})
    _assert_complete_state(persisted_state, status="degraded")
    assert persisted_state["current_shares"] == state.get(
        "current_shares", 0
    )
    assert persisted_state["applied_filled_qty"] == state.get(
        "applied_filled_qty", 0
    )
    assert persisted_state["last_rebalance"] == state["last_rebalance"]
    assert persisted_order["status"] == "degraded"
    assert persisted_order["degraded_reason"] == reason
    assert columns["positions"].find(
        {"ticker": "SPY", "sleeve": "core", "status": "OPEN"}
    ) == []


def test_contradictory_terminal_statuses_degrade_and_preserve_history():
    closed = {
        "_id": "closed-fill",
        "ticker": "SPY",
        "sleeve": "core",
        "status": "CLOSED",
        "qty": 73,
        "closedAt": FILL_AT - timedelta(days=1),
        "audit": {"immutable": True},
    }
    order = _order(
        status="filled",
        alpaca_status="filled",
        broker_status="filled",
        filled_qty=60,
        broker_filled_qty=60,
    )
    state = _state(
        status="filled",
        current_shares=60,
        cumulative_filled_qty=60,
        applied_filled_qty=60,
        last_rebalance=FILL_AT,
    )
    positions = MongoCollection([{
        "_id": "open-fill",
        "ticker": "SPY",
        "sleeve": "core",
        "status": "OPEN",
        "qty": 60,
    }, closed])
    columns = {
        "orders": MongoCollection([order]),
        "core_state": MongoCollection([state]),
        "positions": positions,
    }
    closed_before = deepcopy(closed)

    result = core_sleeve.reconcile_core_fill(
        client_order_id="core-order-1",
        broker_order_id="broker-1",
        cumulative_filled_qty=60,
        broker_status="canceled",
        filled_at=None,
        now=NOW,
        state_col=columns["core_state"],
        orders_col=columns["orders"],
        positions_col=positions,
        broker_truth=_truth_for(
            status="canceled",
            cumulative=60,
        ),
    )

    assert result["ok"] is False
    assert result["reason"] == "conflicting_terminal_status"
    persisted = columns["core_state"].find_one({"_id": "core"})
    _assert_complete_state(persisted, status="degraded")
    assert persisted["current_shares"] == 60
    assert persisted["applied_filled_qty"] == 60
    assert persisted["last_rebalance"] == FILL_AT
    assert positions.find_one({"_id": "open-fill"})["qty"] == 60
    assert positions.find_one({"_id": "closed-fill"}) == closed_before


def test_duplicate_and_out_of_order_reports_apply_one_monotonic_delta_each():
    columns = _sync_columns(
        _order(),
        _state(),
    )

    first = core_sleeve.reconcile_core_fill(
        client_order_id="core-order-1",
        broker_order_id="broker-1",
        cumulative_filled_qty=100,
        broker_status="filled",
        filled_at=FILL_AT,
        now=NOW,
        state_col=columns["core_state"],
        orders_col=columns["orders"],
        positions_col=columns["positions"],
        broker_truth=_truth_for(
            status="filled", cumulative=100, filled_at=FILL_AT
        ),
    )
    duplicate = core_sleeve.reconcile_core_fill(
        client_order_id="core-order-1",
        broker_order_id="broker-1",
        cumulative_filled_qty=100,
        broker_status="filled",
        filled_at=FILL_AT,
        now=NOW + timedelta(minutes=1),
        state_col=columns["core_state"],
        orders_col=columns["orders"],
        positions_col=columns["positions"],
        broker_truth=_truth_for(
            status="filled", cumulative=100, filled_at=FILL_AT
        ),
    )
    delayed = core_sleeve.reconcile_core_fill(
        client_order_id="core-order-1",
        broker_order_id="broker-1",
        cumulative_filled_qty=60,
        broker_status="partially_filled",
        filled_at=None,
        now=NOW + timedelta(minutes=2),
        state_col=columns["core_state"],
        orders_col=columns["orders"],
        positions_col=columns["positions"],
        broker_truth=_truth_for(cumulative=60),
    )

    assert first["applied_delta"] == 100
    assert duplicate["applied_delta"] == 0
    assert delayed["applied_delta"] == 0
    assert delayed["reason"] == "stale_fill_ignored"
    state = columns["core_state"].find_one({"_id": "core"})
    _assert_complete_state(state, status="filled")
    assert state["current_shares"] == 100
    assert state["cumulative_filled_qty"] == 100
    assert state["applied_filled_qty"] == 100
    assert state["last_rebalance"] == FILL_AT
    rows = columns["positions"].find(
        {"ticker": "SPY", "sleeve": "core", "status": "OPEN"}
    )
    assert len(rows) == 1 and rows[0]["qty"] == 100


def test_decreasing_report_is_flagged_without_regressing_durable_counters():
    order = _order(
        status="partial",
        alpaca_status="partially_filled",
        filled_qty=60,
        broker_filled_qty=60,
    )
    state = _state(
        status="partial",
        current_shares=60,
        cumulative_filled_qty=60,
        applied_filled_qty=60,
    )
    columns = _sync_columns(order, state)
    columns["positions"].docs = [{
        "_id": "open-decreasing",
        "ticker": "SPY",
        "sleeve": "core",
        "status": "OPEN",
        "qty": 60,
        "core_fill_cumulative": 60,
    }]
    position_before = deepcopy(columns["positions"].docs[0])

    result = core_sleeve.reconcile_core_fill(
        client_order_id="core-order-1",
        broker_order_id="broker-1",
        cumulative_filled_qty=40,
        broker_status="partially_filled",
        filled_at=None,
        now=NOW + timedelta(minutes=1),
        state_col=columns["core_state"],
        orders_col=columns["orders"],
        positions_col=columns["positions"],
        broker_truth=_truth_for(cumulative=40),
    )

    assert result == {
        "ok": False,
        "reason": "decreasing_fill_report",
        "applied_delta": 0,
        "terminal": False,
    }
    persisted_state = columns["core_state"].find_one({"_id": "core"})
    _assert_complete_state(persisted_state, status="degraded")
    assert persisted_state["current_shares"] == 60
    assert persisted_state["cumulative_filled_qty"] == 60
    assert persisted_state["applied_filled_qty"] == 60
    assert columns["positions"].docs[0] == position_before


def test_additive_sell_60_then_100_applies_only_the_unfilled_delta():
    columns = _sync_columns(
        _order(side="sell", shares=100),
        _state(current_shares=100, target_shares=0),
    )
    columns["positions"].docs = [{
        "_id": "open-sell",
        "ticker": "SPY",
        "sleeve": "core",
        "status": "OPEN",
        "qty": 100,
    }]
    closed_history = {
        "_id": "closed-history",
        "ticker": "SPY",
        "sleeve": "core",
        "status": "CLOSED",
        "qty": 17,
        "closedAt": FILL_AT - timedelta(days=1),
        "audit": {"immutable": "sell-sequence"},
    }
    columns["positions"].insert_one(closed_history)
    closed_before = deepcopy(closed_history)

    partial = core_sleeve.reconcile_core_fill(
        client_order_id="core-order-1",
        broker_order_id="broker-1",
        cumulative_filled_qty=60,
        broker_status="partially_filled",
        filled_at=None,
        now=NOW,
        state_col=columns["core_state"],
        orders_col=columns["orders"],
        positions_col=columns["positions"],
        broker_truth=_truth_for(
            status="partially_filled", cumulative=60, side="sell"
        ),
    )
    terminal = core_sleeve.reconcile_core_fill(
        client_order_id="core-order-1",
        broker_order_id="broker-1",
        cumulative_filled_qty=100,
        broker_status="filled",
        filled_at=FILL_AT,
        now=NOW + timedelta(minutes=1),
        state_col=columns["core_state"],
        orders_col=columns["orders"],
        positions_col=columns["positions"],
        broker_truth=_truth_for(
            status="filled", cumulative=100, side="sell", filled_at=FILL_AT
        ),
    )

    assert partial["applied_delta"] == -60
    assert terminal["applied_delta"] == -40
    state = columns["core_state"].find_one({"_id": "core"})
    _assert_complete_state(state, status="filled")
    assert state["current_shares"] == 0
    assert state["cumulative_filled_qty"] == 100
    assert state["applied_filled_qty"] == 100
    assert state["last_rebalance"] == FILL_AT
    order = columns["orders"].find_one({"_id": "order-1"})
    assert order["status"] == "filled"
    assert order["filled_qty"] == 100
    assert columns["positions"].find_one({"_id": "open-sell"})["status"] == "CLOSED"
    assert columns["positions"].find_one({"_id": "open-sell"})["qty"] == 0
    assert columns["positions"].find_one({"_id": "closed-history"}) == closed_before


def test_partial_then_cancel_preserves_applied_sell_and_prior_anchor():
    columns = _sync_columns(
        _order(side="sell", shares=60),
        _state(current_shares=100, target_shares=40),
    )
    columns["positions"].docs = [{
        "_id": "open-sell",
        "ticker": "SPY",
        "sleeve": "core",
        "status": "OPEN",
        "qty": 100,
    }]
    prior_anchor = columns["core_state"].docs[0]["last_rebalance"]

    partial = core_sleeve.reconcile_core_fill(
        client_order_id="core-order-1",
        broker_order_id="broker-1",
        cumulative_filled_qty=20,
        broker_status="partially_filled",
        filled_at=None,
        now=NOW,
        state_col=columns["core_state"],
        orders_col=columns["orders"],
        positions_col=columns["positions"],
        broker_truth=_truth_for(
            status="partially_filled", cumulative=20, side="sell",
            quantity=60,
        ),
    )
    canceled = core_sleeve.reconcile_core_fill(
        client_order_id="core-order-1",
        broker_order_id="broker-1",
        cumulative_filled_qty=20,
        broker_status="canceled",
        filled_at=None,
        now=NOW + timedelta(minutes=2),
        state_col=columns["core_state"],
        orders_col=columns["orders"],
        positions_col=columns["positions"],
        broker_truth=_truth_for(
            status="canceled", cumulative=20, side="sell", quantity=60,
        ),
    )

    assert partial["applied_delta"] == -20
    assert canceled["applied_delta"] == 0
    assert canceled["terminal"] is True
    state = columns["core_state"].find_one({"_id": "core"})
    _assert_complete_state(state, status="partial")
    assert state["current_shares"] == 80
    assert state["applied_filled_qty"] == 20
    assert state["last_rebalance"] == prior_anchor
    order = columns["orders"].find_one({"_id": "order-1"})
    assert order["status"] == "partial"
    assert order["broker_status"] == "canceled"
    assert order["degraded_reason"] == "terminal_canceled_partial"
    assert columns["positions"].find_one({"_id": "open-sell"})["qty"] == 80


def test_full_fill_without_authoritative_timestamp_applies_once_but_keeps_anchor():
    columns = _sync_columns(_order(), _state())
    prior_anchor = columns["core_state"].docs[0]["last_rebalance"]

    result = core_sleeve.reconcile_core_fill(
        client_order_id="core-order-1",
        broker_order_id="broker-1",
        cumulative_filled_qty=100,
        broker_status="filled",
        filled_at=None,
        now=NOW,
        state_col=columns["core_state"],
        orders_col=columns["orders"],
        positions_col=columns["positions"],
        broker_truth=_truth_for(
            status="filled", cumulative=100, filled_at=None
        ),
    )

    assert result["ok"] is True
    assert result["applied_delta"] == 100
    state = columns["core_state"].find_one({"_id": "core"})
    _assert_complete_state(state, status="degraded")
    assert state["degraded_reason"] == "missing_authoritative_filled_at"
    assert state["current_shares"] == 100
    assert state["applied_filled_qty"] == 100
    assert state["last_rebalance"] == prior_anchor
    order = columns["orders"].find_one({"_id": "order-1"})
    assert order["status"] == "degraded"
    assert order["filled_qty"] == 100
    assert columns["positions"].find_one(
        {"ticker": "SPY", "sleeve": "core", "status": "OPEN"}
    )["qty"] == 100
