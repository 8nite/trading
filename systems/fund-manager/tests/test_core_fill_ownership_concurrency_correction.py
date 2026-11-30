"""Production-faithful ownership/fill concurrency regressions.

The collection below intentionally implements Mongo's logical predicates,
partial unique indexes, and atomic ``find_one_and_update`` behavior.  These
tests do not provide a compatibility fallback for a weak fixture: a passing
result must come from the ownership identity and fill CAS protocol.
"""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from threading import Barrier, Lock, Thread
from types import SimpleNamespace

import pytest
from pymongo.errors import DuplicateKeyError

from execution import core_sleeve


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
            if "$type" in expected:
                if expected["$type"] == "string" and not isinstance(actual, str):
                    return False
            if "$eq" in expected and actual != expected["$eq"]:
                return False
            if "$lt" in expected and not (
                actual is not None and actual < expected["$lt"]
            ):
                return False
            if "$lte" in expected and not (
                actual is not None and actual <= expected["$lte"]
            ):
                return False
            continue
        if actual != expected:
            return False
    return True


class MongoCollection:
    """Small Mongo-like collection with real predicate/index semantics."""

    def __init__(self, docs=None):
        self.docs = [deepcopy(doc) for doc in (docs or [])]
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
        "alpacaOrderId": "broker-1",
        "broker_order_id": "broker-1",
        "status": "submitted",
        "alpaca_status": "accepted",
        "filled_qty": 0,
        "broker_filled_qty": 0,
        "createdAt": NOW,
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
        "client_order_id": "core-order-1",
        "broker_order_id": "broker-1",
    }
    value.update(overrides)
    return value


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
    assert order["filled_qty"] == 100
    assert len(rows) == 1 and rows[0]["qty"] == 100
    assert state["last_rebalance"] == FILL_AT
