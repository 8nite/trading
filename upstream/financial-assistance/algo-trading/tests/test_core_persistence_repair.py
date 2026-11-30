"""VAL-CORE-004 final persistence repair tests (independent audit of 880fba5).

Pins the audited gaps: (1) a crash-after-broker-accept retry with deliberately
changed caller side/qty/limit must surface the immutable persisted intent and
complete broker truth in BOTH the returned result and the local order
document — recomputed retry inputs never leak in, so a legitimate adopted
cumulative fill cannot be misclassified as an overfill; (2) local `orders`
persistence is unique at the database identity boundary — a proven unique
client_order_id index is established before upsert, and persistence fails
closed (no write, no durable-order claim) when uniqueness cannot be
established; (3) genuine concurrent initial order-doc upserts (no fixture
lock serializing the race) yield exactly one document with every thread
outcome asserted. Fixtures only — no live order, no default-Mongo write.
"""

import contextlib
import threading
import time
import uuid
from datetime import date, datetime, time as _time, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from alpaca.trading.enums import OrderClass, OrderSide, OrderStatus, TimeInForce
from alpaca.trading.models import Order
from bson import BSON
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from execution import core_sleeve
from test_core_intent_calendar_repair import (
    ET,
    _SDKBroker,
    _UniqueCollection,
    etdt,
)

# fm2-core-rebalance-identity-recovery: the client identity is the ET-session
# rebalance itself (sleeve + symbol + session) — side is deliberately not part
# of it, so a side-flipping crash-retry resolves this same intent.
COID = "fm2core-SPY-20260828"


def _accepted_order(coid, qty="120", filled_qty="100"):
    """Broker-accepted order COHERENT with the persisted intent (qty 120):
    the legit adopted cumulative fill is 100 of the intent's 120 shares."""
    now = datetime(2026, 8, 28, 17, 0, tzinfo=timezone.utc)
    filled_count = int(filled_qty or 0)
    status = (
        OrderStatus.PARTIALLY_FILLED
        if filled_count > 0 else OrderStatus.ACCEPTED
    )
    return Order(id=uuid.uuid4(), client_order_id=coid,
                 status=status, symbol="SPY", qty=qty,
                 filled_qty=filled_qty, side=OrderSide.BUY,
                 time_in_force=TimeInForce.DAY, order_type="limit",
                 limit_price="500.02", created_at=now, updated_at=now,
                 filled_avg_price=("500.02" if filled_count > 0 else None),
                 submitted_at=now, order_class=OrderClass.SIMPLE,
                 extended_hours=False)


class _PlainCollection:
    """State-capturing stub for collections the pass only writes."""

    def __init__(self, docs=None):
        self.docs = list(docs or [])
        self.updates = []

    def find(self, *a, **k):
        return list(self.docs)

    def find_one(self, *a, **k):
        return None

    def update_one(self, q, u, **k):
        self.updates.append((q, u))
        return SimpleNamespace(modified_count=1)

    def replace_one(self, q, d, **k):
        self.docs = [dict(d)]
        return SimpleNamespace(modified_count=1, upserted_id="u")


class _OrdersUniqueCollection:
    """Orders stub emulating real Mongo uniqueness semantics: a unique-key
    conflict is enforced ONLY while the proven unique index exists
    (create_index + index_information), and the check-then-insert window is
    deliberately NOT serialized, so concurrent initial upserts genuinely race
    into DuplicateKeyError — exactly what a real unique index produces."""

    IDX = "core_orders_coid_uidx"

    def __init__(self, fail_index_establishment=False):
        self.docs = []
        self._indexes = {}
        self._lock = threading.Lock()
        self.dupe_conflicts = 0
        self.create_index_calls = []
        self.update_calls = []
        self.replace_calls = []
        self.fail_index_establishment = fail_index_establishment

    def create_index(self, keys, unique=False, name=None):
        if self.fail_index_establishment:
            raise ConnectionError("Mongo index creation unavailable")
        self.create_index_calls.append(
            (list(keys) if isinstance(keys, list) else keys,
             bool(unique), name))
        self._indexes[name or "idx"] = {
            "unique": bool(unique),
            "key": list(keys) if isinstance(keys, list) else [(keys, 1)],
        }

    def index_information(self):
        if self.fail_index_establishment:
            raise ConnectionError("Mongo index inspection unavailable")
        return {n: dict(s) for n, s in self._indexes.items()}

    def find_one(self, query=None, *a, **k):
        with self._lock:
            for d in self.docs:
                if all(d.get(kk) == v for kk, v in (query or {}).items()):
                    return dict(d)
        return None

    def find(self, query=None, *a, **k):
        with self._lock:
            return [dict(d) for d in self.docs
                    if all(d.get(kk) == v for kk, v in (query or {}).items())]

    def replace_one(self, query, doc, upsert=False, **k):
        self.replace_calls.append((dict(query), dict(doc), bool(upsert)))
        coid = query.get("client_order_id")
        indexed = bool((self._indexes.get(self.IDX) or {}).get("unique"))
        # racy check (no lock) — the genuine concurrent-initial-upsert window
        exists = any(d.get("client_order_id") == coid for d in list(self.docs))
        if exists:
            with self._lock:
                for i, d in enumerate(self.docs):
                    if d.get("client_order_id") == coid:
                        self.docs[i] = dict(doc)
                        return SimpleNamespace(modified_count=1,
                                               upserted_id=None)
        if upsert:
            if not exists:
                # widen the genuine check-then-insert race window: every
                # concurrent racer reads not-exists BEFORE anyone inserts
                time.sleep(0.002)
            with self._lock:
                dup = any(d.get("client_order_id") == coid for d in self.docs)
                if dup and indexed:
                    self.dupe_conflicts += 1
                    raise DuplicateKeyError(
                        "E11000 duplicate key error collection: orders index: "
                        f"{self.IDX} dup key: {{ client_order_id: \"{coid}\" }}")
                self.docs.append(dict(doc))
                return SimpleNamespace(modified_count=0, upserted_id="u")
        return SimpleNamespace(modified_count=0, upserted_id=None)

    def update_one(self, query, update, upsert=False, **k):
        """Model Mongo's atomic $set/$setOnInsert upsert boundary.

        The pre-existing replace_one implementation remains available for
        tests that pin the old bug, but the repair must use this method so
        re-adoption can never replace local reconciliation state.
        """
        self.update_calls.append((dict(query), dict(update), bool(upsert)))
        coid = query.get("client_order_id")
        indexed = bool((self._indexes.get(self.IDX) or {}).get("unique"))
        exists = any(d.get("client_order_id") == coid for d in list(self.docs))
        if exists:
            with self._lock:
                for d in self.docs:
                    if d.get("client_order_id") == coid:
                        d.update(update.get("$set", {}))
                        return SimpleNamespace(modified_count=1,
                                               matched_count=1,
                                               upserted_id=None)
        if upsert:
            if not exists:
                # Preserve the genuine check-then-insert race window.
                time.sleep(0.002)
            with self._lock:
                dup = any(d.get("client_order_id") == coid for d in self.docs)
                if dup and indexed:
                    self.dupe_conflicts += 1
                    raise DuplicateKeyError(
                        "E11000 duplicate key error collection: orders index: "
                        f"{self.IDX} dup key: {{ client_order_id: \"{coid}\" }}")
                inserted = dict(update.get("$setOnInsert", {}))
                inserted.update(update.get("$set", {}))
                self.docs.append(inserted)
                return SimpleNamespace(modified_count=0, matched_count=0,
                                       upserted_id="u")
        return SimpleNamespace(modified_count=0, matched_count=0,
                               upserted_id=None)


def _collections(orders=None):
    return {
        "core_state": _PlainCollection(),
        "core_order_intents": _UniqueCollection(),
        "positions": _PlainCollection(),
        "orders": orders if orders is not None else _OrdersUniqueCollection(),
    }


def _production_patches(cols, broker, spy_nbbo=(499.98, 500.02),
                        equity=100000.0):
    return [
        patch.object(core_sleeve, "core_enabled", return_value=True),
        patch.object(core_sleeve, "fetch_spx_closes_completed",
                     return_value=[5000.0 + i * 0.1 for i in range(210)]),
        patch.object(core_sleeve, "fetch_spy_nbbo",
                     return_value=(spy_nbbo[0], spy_nbbo[1],
                                   etdt(2026, 8, 28, 12, 59))),
        patch.object(core_sleeve, "get_collection",
                     side_effect=lambda n: cols.get(n) or _PlainCollection()),
        patch("execution.risk.get_collection",
              side_effect=lambda n: cols.get(n) or _PlainCollection()),
        patch("execution.risk.get_account",
              return_value={"equity": equity, "last_equity": equity,
                            "buying_power": 3 * equity}),
        patch.object(core_sleeve, "_get_broker", return_value=broker),
        patch("execution.day_trade_guard.assert_not_day_trade",
              return_value=(True, "ok")),
        patch("execution.risk.get_trading_client", return_value=broker),
        patch.object(core_sleeve, "fetch_exchange_sessions",
                     return_value=[{"date": "2026-08-27",
                                    "close": _time(16, 0)},
                                   {"date": "2026-08-28",
                                    "close": _time(16, 0)}]),
    ]


def _seed_crash_after_accept_state(cols, broker, filled_qty="100"):
    """Worker crashed AFTER the broker accepted the original order but BEFORE
    the local acknowledgment: the intent stays 'submitting' with no broker id,
    the local order document was never persisted, and the broker holds the
    accepted order with a legitimate cumulative fill (100 of 120 shares)."""
    now = etdt(2026, 8, 28, 13)
    cols["core_order_intents"].docs = [{
        "client_order_id": COID, "sleeve": "core", "ticker": "SPY",
        "side": "buy", "qty": 120, "limit_price": 500.02,
        "et_session": "2026-08-28", "status": "submitting",
        "broker_order_id": None, "broker_status": None,
        "entry_price": 500.0, "price_as_of": now,
        "decision_at": now, "regime": "unavailable", "lev_target": 1.0,
        "target_pct": 0.60, "current_shares": 0, "target_shares": 0,
        "projected_shares": 0, "current_gross_weight": 0.0,
        "target_gross_weight": 0.0, "projected_gross_weight": 0.0,
        "core_heat_before": 0.0, "projected_core_heat_after": 0.0,
        "confirmed_core_heat": 0.0, "core_max_heat": 0.35,
        "heat_semantics": "incremental_margin_v1", "spy_price": 500.0,
        "equity": 100000.0, "last_rebalance": None,
        "action": "intent_recovery", "claimedAt": now, "createdAt": now}]
    broker.accepted[COID] = _accepted_order(COID, filled_qty=filled_qty)
    cols["positions"].docs = [{"ticker": "SPY", "sleeve": "core",
                               "status": "OPEN", "qty": 0,
                               "avg_entry_price": None}]
    return now


def _order_submit_result(coid=COID, *, side="buy", qty=120,
                         limit_price=500.02, broker_status="accepted",
                         broker_filled_qty=0, broker_order_id="broker-1",
                         broker_outcome="submitted",
                         broker_filled_avg_price=None,
                         broker_filled_at=None,
                         broker_created_at=None):
    """Build the lower success shape without touching a broker."""
    occurred = broker_created_at or etdt(2026, 8, 28, 13)
    return {
        "status": broker_outcome,
        "broker_outcome": broker_outcome,
        "client_order_id": coid,
        "side": side,
        "qty": qty,
        "limit_price": limit_price,
        "broker_order_id": broker_order_id,
        "broker_status": broker_status,
        "broker_qty": float(qty),
        "broker_side": side,
        "broker_limit_price": limit_price,
        "broker_filled_avg_price": broker_filled_avg_price,
        "broker_filled_qty": broker_filled_qty,
        "broker_filled_at": broker_filled_at,
        "broker_created_at": occurred,
    }


def test_initial_persist_separates_broker_cumulative_from_applied_fill():
    """An insert records broker cumulative 40 but starts local application at 0."""
    orders = _OrdersUniqueCollection()
    now = etdt(2026, 8, 28, 13)
    submit = _order_submit_result(broker_filled_qty=40,
                                  broker_status="partially_filled",
                                  broker_filled_avg_price=500.11,
                                  broker_filled_at=etdt(2026, 8, 28, 13, 2))

    assert core_sleeve.persist_core_order_doc(
        orders, COID, submit, "SPY", "buy", 500.02, 120, 500.0,
        "leveraged", 1.35, 120, "initial_entry", now)

    doc = orders.docs[0]
    assert doc["side"] == "buy" and doc["shares"] == 120
    assert doc["limit_price"] == 500.02
    assert doc["broker_outcome"] == "submitted"
    assert doc["broker_filled_qty"] == 40
    assert doc["filled_qty"] == 0
    assert orders.replace_calls == []


def test_re_adoption_updates_broker_truth_only_preserving_local_state():
    """Cumulative 70 re-adoption cannot erase applied/local reconciliation state."""
    orders = _OrdersUniqueCollection()
    first_now = etdt(2026, 8, 28, 13)
    first = _order_submit_result(broker_filled_qty=40,
                                 broker_status="partially_filled",
                                 broker_filled_avg_price=500.11,
                                 broker_filled_at=etdt(2026, 8, 28, 13, 2))
    assert core_sleeve.persist_core_order_doc(
        orders, COID, first, "SPY", "buy", 500.02, 120, 500.0,
        "leveraged", 1.35, 120, "initial_entry", first_now)

    created = etdt(2026, 8, 28, 12, 59)
    updated = etdt(2026, 8, 28, 13, 3)
    local_filled_at = etdt(2026, 8, 28, 13, 2)
    doc = orders.docs[0]
    doc.update({
        "filled_qty": 40,
        "status": "reconciled",
        "reconciliation_epoch": 7,
        "reconciliation_marker": "keep-local-marker",
        "createdAt": created,
        "updatedAt": updated,
        "filled_at": local_filled_at,
        "local_timestamp_sentinel": "do-not-touch",
        "core_reason": "confirmed-local-reason",
    })
    preserved = {
        key: doc[key]
        for key in (
            "side", "shares", "limit_price", "filled_qty", "status",
            "reconciliation_epoch", "reconciliation_marker", "createdAt",
            "updatedAt", "filled_at", "local_timestamp_sentinel",
            "core_reason",
        )
    }

    adopted = _order_submit_result(
        side="sell", qty=7, limit_price=498.10,
        broker_status="partially_filled", broker_filled_qty=70,
        broker_order_id="broker-1", broker_outcome="adopted",
        broker_filled_avg_price=500.33,
        broker_filled_at=etdt(2026, 8, 28, 13, 5),
        broker_created_at=etdt(2026, 8, 28, 13),
    )
    assert core_sleeve.persist_core_order_doc(
        orders, COID, adopted, "SPY", "sell", 498.10, 7, 498.05,
        "capped_at_1x", 1.0, 7, "recomputed-retry", etdt(2026, 8, 28, 13, 6))

    doc = orders.docs[0]
    assert {key: doc[key] for key in preserved} == preserved
    assert doc["broker_outcome"] == "adopted"
    assert doc["broker_order_id"] == "broker-1"
    assert doc["broker_status"] == "partially_filled"
    assert doc["broker_qty"] == 7.0
    assert doc["broker_side"] == "sell"
    assert doc["broker_limit_price"] == 498.10
    assert doc["broker_filled_avg_price"] == 500.33
    assert doc["broker_filled_qty"] == 70
    assert doc["alpacaOrderId"] == "broker-1"
    assert doc["alpaca_status"] == "partially_filled"
    assert len(orders.docs) == 1
    assert orders.replace_calls == []
    update = orders.update_calls[-1][1]
    assert set(update["$set"]) <= {
        "alpacaOrderId", "alpaca_status", "broker_outcome",
        *core_sleeve._BROKER_TRUTH_KEYS,
    }
    assert "filled_qty" not in update["$set"]
    assert "status" not in update["$set"]
    assert "createdAt" not in update["$set"]


def test_crash_after_accept_retry_changed_caller_inputs_use_persisted_intent():
    """Crash-after-accept retry with deliberately changed caller inputs
    (fresh equity 60000 + fresh NBBO 498.0/498.1 recompute side buy,
    qty 72, limit 498.10): both submit_core_order_atomic's returned result AND
    run_core_pass's result carry the PERSISTED intent (buy / 120 / 500.02)
    and the complete adopted broker truth — never the recomputed inputs."""
    broker = _SDKBroker()
    cols = _collections()
    _seed_crash_after_accept_state(cols, broker)
    retry_now = etdt(2026, 8, 28, 13)  # crash-retry moment; quote stays fresh
    with contextlib.ExitStack() as st:
        for p in _production_patches(cols, broker, spy_nbbo=(498.0, 498.1),
                                     equity=60000.0):
            st.enter_context(p)
        outcome = core_sleeve.run_core_pass(now=retry_now)
    assert broker.submit_calls == [], "retry must adopt, never submit again"
    # Crash-after-accept retry ADOPTS the live broker order — the immutable
    # persisted intent (side buy / qty 120 / limit 500.02) and the complete
    # broker truth surface through the adopt result's persisted order doc
    # (`broker_outcome: "adopted"`); the pass-level decision result stays the
    # ordinary "submitted" outcome (audit of 880fba5).
    assert outcome["status"] == "submitted"
    assert outcome["side"] == "buy", "persisted intent side, not recomputed"
    assert outcome["shares"] == 120, "persisted intent shares, not recomputed 72"
    assert "qty" not in outcome, "public run_core_pass must not expose lower qty"
    assert outcome["limit_price"] == 500.02, "intent limit, not recomputed"
    doc = cols["orders"].docs[0]
    assert doc["client_order_id"] == COID
    assert doc["side"] == "buy" and doc["shares"] == 120
    assert doc["limit_price"] == 500.02
    assert doc["broker_filled_qty"] == 100, "complete adopted broker truth"
    assert doc["broker_qty"] == 120.0 and doc["broker_order_id"] == str(broker.accepted[COID].id)
    # the overfill-invariant this repair exists for: a legitimate adopted
    # cumulative fill must never read as an overfill of the local record
    assert doc["filled_qty"] <= doc["shares"]


def test_submit_adopted_result_carries_persisted_intent_inputs():
    """submit_core_order_atomic itself (reconciler-adopt path): the returned
    result exposes the immutable persisted intent side/qty/limit_price
    alongside the broker truth, so callers never re-derive them."""
    broker = _SDKBroker()
    cols = _collections()
    now = _seed_crash_after_accept_state(cols, broker)
    r = core_sleeve.submit_core_order_atomic(
        broker, "buy", 72, 498.10, now, cols["core_state"],
        cols["core_order_intents"], cols["orders"])
    assert r["status"] == "adopted"
    assert r["side"] == "buy" and r["qty"] == 120 and r["limit_price"] == 500.02
    assert r["broker_filled_qty"] == 100 and r["broker_qty"] == 120.0


def test_orders_persistence_fails_closed_without_proven_unique_index():
    """When the orders unique client_order_id index cannot be established,
    local order persistence fails CLOSED: no write, no durable-order claim —
    the pass reports a degraded error instead of a submitted order."""
    broker = _SDKBroker()
    cols = _collections(
        orders=_OrdersUniqueCollection(fail_index_establishment=True))
    with contextlib.ExitStack() as st:
        for p in _production_patches(cols, broker):
            st.enter_context(p)
        outcome = core_sleeve.run_core_pass(now=etdt(2026, 8, 28, 13))
    assert outcome["status"] == "error"
    assert outcome["reason"] == "order_persistence_degraded"
    assert cols["orders"].docs == [], "no write without proven uniqueness"
    state = cols["core_state"].docs[0]
    assert state["status"] == "degraded"
    assert state["degraded_reason"] == "orders_unique_index_unavailable"


def test_persist_proves_unique_index_before_upsert():
    """persist_core_order_doc establishes AND proves the unique
    client_order_id index before the upsert and reports durable success."""
    orders = _OrdersUniqueCollection()
    cols = _collections(orders=orders)
    broker = _SDKBroker()
    now = _seed_crash_after_accept_state(cols, broker)
    submit = core_sleeve.submit_core_order_atomic(
        broker, "buy", 120, 500.02, now, cols["core_state"],
        cols["core_order_intents"], cols["orders"])
    persisted = core_sleeve.persist_core_order_doc(
        cols["orders"], COID, submit, "SPY", "buy", 500.02, 120, 500.0,
        "risk_on", 1.0, 120, "drift", now)
    assert persisted is True
    assert orders.create_index_calls == [
        ([("client_order_id", 1)], True, "core_orders_coid_uidx")]
    assert len(orders.docs) == 1


def test_concurrent_initial_persists_yield_exactly_one_document():
    """12 genuine concurrent initial order-doc upserts (barrier-released, no
    fixture lock serializing the race): every thread reports durable success,
    the unique index provably fires real DuplicateKeyError conflicts, and
    exactly ONE local order document survives."""
    orders = _OrdersUniqueCollection()
    cols = _collections(orders=orders)
    broker = _SDKBroker()
    now = _seed_crash_after_accept_state(cols, broker)
    submit = core_sleeve.submit_core_order_atomic(
        broker, "buy", 120, 500.02, now, cols["core_state"],
        cols["core_order_intents"], cols["orders"])
    results = [None] * 12
    errors = [None] * 12
    barrier = threading.Barrier(12)

    def worker(i):
        barrier.wait()
        try:
            results[i] = core_sleeve.persist_core_order_doc(
                cols["orders"], COID, submit, "SPY", "buy", 500.02, 120,
                500.0, "risk_on", 1.0, 120, "drift", now)
        except Exception as e:  # noqa: BLE001 — asserted below, never swallowed
            errors[i] = e

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for i in range(12):
        assert errors[i] is None, f"thread {i} raised {errors[i]!r}"
        assert results[i] is True, f"thread {i} did not durably persist"
    assert orders.dupe_conflicts >= 1, (
        "the unique index must have genuinely raced (no serialized fixture)")
    assert len(orders.docs) == 1, "exactly one local order document"
    assert orders.replace_calls == [], "duplicate retries never replace local state"
    assert orders.docs[0]["broker_filled_qty"] == 100
    assert orders.docs[0]["filled_qty"] == 0


# ── fm2-core-identity-lower-red-contract: lower-layer contract tests ──────
#
# These tests exercise submit_core_order_atomic DIRECTLY (never run_core_pass,
# never feature flags): the persistence layer's own contract for malformed
# persisted intents and for the exact shape of its success results.
# The source repair keeps these lower-layer contracts independent of the
# public run_core_pass decision surface.

# Exactly fifteen keys: the six contract keys plus the nine broker-truth keys.
_LOWER_RESULT_KEYS = {
    "status", "broker_outcome", "client_order_id", "side", "qty", "limit_price",
    "broker_order_id", "broker_status", "broker_qty", "broker_side",
    "broker_limit_price", "broker_filled_avg_price", "broker_filled_qty",
    "broker_filled_at", "broker_created_at",
}


class _IntentStore:
    """Fixture intent-collection stub with real Mongo query semantics.

    The collection deliberately does not implement any test-only alternate
    lookup alias: candidate discovery must use the same ``$or`` query shape
    that a real Mongo collection accepts.
    """

    def __init__(self, docs=None):
        self.docs = [dict(d) for d in (docs or [])]
        self._indexes = {}
        self.updates = []
        self.inserts = []
        self.create_index_calls = []
        self.index_information_calls = 0
        self.find_queries = []
        self.update_queries = []
        self.find_one_and_update_calls = []

    def create_index(self, keys, unique=False, name=None,
                     partialFilterExpression=None):
        call = (list(keys) if isinstance(keys, list) else keys,
                bool(unique), name)
        if partialFilterExpression is not None:
            call += (partialFilterExpression,)
        self.create_index_calls.append(call)
        self._indexes[name or "idx"] = {
            "unique": bool(unique),
            "key": list(keys) if isinstance(keys, list) else [(keys, 1)],
        }
        if partialFilterExpression is not None:
            self._indexes[name or "idx"]["partialFilterExpression"] = \
                dict(partialFilterExpression)

    def index_information(self):
        self.index_information_calls += 1
        return {n: dict(s) for n, s in self._indexes.items()}

    @staticmethod
    def _match(doc, query):
        if "$or" in (query or {}):
            return any(_IntentStore._match(doc, clause)
                       for clause in query["$or"])
        if "$and" in (query or {}):
            return all(_IntentStore._match(doc, clause)
                       for clause in query["$and"])
        for k, v in (query or {}).items():
            if k in ("$or", "$and"):
                continue
            if isinstance(v, dict) and "$in" in v:
                if doc.get(k) not in v["$in"]:
                    return False
            elif isinstance(v, dict) and "$eq" in v:
                if doc.get(k) != v["$eq"]:
                    return False
            elif doc.get(k) != v:
                return False
        return True

    def find(self, query=None, *a, **k):
        self.find_queries.append(dict(query or {}))
        return [dict(d) for d in self.docs if self._match(d, query)]

    def find_one(self, query=None, *a, **k):
        self.find_queries.append(dict(query or {}))
        for d in self.docs:
            if self._match(d, query):
                return dict(d)
        return None

    def insert_one(self, doc):
        self.inserts.append(dict(doc))
        self.docs.append(dict(doc))
        return SimpleNamespace(inserted_id=len(self.docs))

    def update_one(self, query, update, **k):
        self.update_queries.append((dict(query), dict(update)))
        self.updates.append((dict(query), dict(update)))
        n = 0
        for d in self.docs:
            if self._match(d, query):
                d.update(update.get("$set", {}))
                n = 1
                break
        return SimpleNamespace(modified_count=n, matched_count=n)

    def find_one_and_update(self, query, update, **kwargs):
        self.find_one_and_update_calls.append((dict(query), dict(update), kwargs))
        for d in self.docs:
            if self._match(d, query):
                d.update(update.get("$set", {}))
                return dict(d)
        return None


class _FreshSubmitBroker(_SDKBroker):
    """Broker whose freshly submitted order is ACCEPTED and UNFILLED: the
    broker reports no fill quantity at all (no fills yet)."""

    def submit_order(self, request):
        with self._lock:
            order = _accepted_order(request.client_order_id, qty="120",
                                    filled_qty=None)
            self.accepted[request.client_order_id] = order
            self.submit_calls.append(request)
            return order


def _intent_doc(**overrides):
    """Fully valid persisted intent for the 2026-08-28 ET session; each
    malformed-matrix case corrupts exactly ONE of the eight fields."""
    doc = {
        "client_order_id": COID, "sleeve": "core", "ticker": "SPY",
        "side": "buy", "qty": 120, "limit_price": 500.02,
        "et_session": "2026-08-28", "status": "pending_submit",
        "broker_order_id": None, "broker_status": None,
        "entry_price": 500.0,
        "price_as_of": etdt(2026, 8, 28, 12, 59),
        "decision_at": etdt(2026, 8, 28, 13),
        "regime": "unavailable",
        "lev_target": 1.0,
        "target_pct": 0.60,
        "current_shares": 0,
        "target_shares": 120,
        "projected_shares": 120,
        "current_gross_weight": 0.0,
        "target_gross_weight": 0.60,
        "projected_gross_weight": 0.60,
        "core_heat_before": 0.0,
        "projected_core_heat_after": 0.0,
        "confirmed_core_heat": 0.0,
        "core_max_heat": 0.35,
        "heat_semantics": "incremental_margin_v1",
        "spy_price": 500.0,
        "equity": 100000.0,
        "last_rebalance": None,
        "action": "initial_entry",
        "createdAt": etdt(2026, 8, 28, 13),
    }
    doc.update(overrides)
    return doc


# Field-specific degrade reasons (existing vocabulary preserved:
# malformed_intent_qty / malformed_intent_limit / malformed_intent_side).
_REASON_BY_FIELD = {
    "client_order_id": "malformed_intent_client_order_id",
    "sleeve": "malformed_intent_sleeve",
    "ticker": "malformed_intent_ticker",
    "et_session": "malformed_intent_et_session",
    "status": "malformed_intent_status",
    "side": "malformed_intent_side",
    "qty": "malformed_intent_qty",
    "limit_price": "malformed_intent_limit",
}

# (field, persisted value) — all eight persisted fields, missing AND malformed.
_MALFORMED_CASES = [
    ("client_order_id", None),
    ("client_order_id", 20260828),               # non-string identity
    ("client_order_id", "fm2core-SPY-20260101"),  # not the deterministic value
    ("sleeve", None),
    ("sleeve", "satellite"),                     # wrong scope
    ("ticker", None),
    ("ticker", "QQQ"),                           # not the core symbol
    ("et_session", None),
    ("et_session", date(2026, 8, 28)),     # same session, BSON/Python date
    ("et_session", 20260828),                    # not the YYYY-MM-DD string
    ("et_session", "2026-08-27"),                # wrong session
    ("et_session", "not-a-date"),                # malformed string
    ("status", None),
    ("status", ""),                              # empty
    ("status", "bogus_state"),                   # outside the allowed set
    ("side", None),
    ("side", 7),                                 # not a string
    ("side", "BUY"),                             # not exactly buy|sell
    ("side", "buy "),                            # not exactly buy|sell
    ("side", "hold"),                            # not exactly buy|sell
    ("qty", None),
    ("qty", True),                               # bool is not an int
    ("qty", "120"),                              # string, not a built-in int
    ("qty", 120.5),                              # float, not a built-in int
    ("qty", 0),                                  # not positive
    ("qty", -5),                                 # not positive
    ("limit_price", None),
    ("limit_price", True),                       # bool is not a number
    ("limit_price", "500.02"),                   # string, not a number
    ("limit_price", 0),                          # not positive
    ("limit_price", -1.0),                       # not positive
    ("limit_price", float("nan")),               # not finite
    ("limit_price", float("inf")),               # not finite
]


@pytest.mark.parametrize(("field", "bad_value"), _MALFORMED_CASES,
                         ids=[f"{f}-{v!r}" for f, v in _MALFORMED_CASES])
def test_malformed_persisted_intent_field_degrades_without_side_effects(
        field, bad_value):
    """Malformed/missing persisted-intent fields degrade field-specifically:
    status `pending_degraded` with the field's reason, NEVER a fallback to
    the caller's (differently-valued) inputs, and ZERO side effects — no
    broker lookup, no broker submit, no local writes."""
    intents = _IntentStore([_intent_doc(**{field: bad_value})])
    broker = _SDKBroker()
    state, orders = _PlainCollection(), _PlainCollection()
    r = core_sleeve.submit_core_order_atomic(
        broker, "sell", 77, 498.10, etdt(2026, 8, 28, 13), state, intents,
        orders)
    assert r["status"] == "pending_degraded", (
        f"{field}={bad_value!r} must degrade pending, got {r!r}")
    assert r.get("reason") == _REASON_BY_FIELD[field], (
        f"{field}={bad_value!r}: field-specific reason expected, got {r!r}")
    assert r.get("client_order_id") == COID
    # no caller-value fallback: none of the caller's inputs may surface
    assert r.get("side") != "sell" and r.get("qty") != 77 \
        and r.get("limit_price") != 498.10
    # zero broker side effects
    assert broker.lookup_calls == [], "malformed intent must never query the broker"
    assert broker.submit_calls == [], "malformed intent must never submit"
    # zero local writes
    assert intents.updates == [] and intents.inserts == []
    assert intents.create_index_calls == [], (
        "malformed intent must not create a collection index")
    assert intents.index_information_calls == 0, (
        "malformed intent must not inspect collection indexes")
    assert len(intents.docs) == 1, "the persisted intent must remain untouched"
    assert orders.docs == [], "no order document may be written"
    assert state.updates == [], "malformed intent must never write core_state"


def test_same_session_missing_or_wrong_client_id_is_not_fresh():
    """Canonical SPY/session discovery catches identity corruption without
    relying on a test-only lookup alias or the client-order index."""
    for bad_client_id in (None, "fm2core-SPY-20260101"):
        intents = _IntentStore([_intent_doc(
            _id=f"intent-{bad_client_id}", client_order_id=bad_client_id)])
        broker = _SDKBroker()
        state, orders = _PlainCollection(), _PlainCollection()
        result = core_sleeve.submit_core_order_atomic(
            broker, "sell", 77, 498.10, etdt(2026, 8, 28, 13),
            state, intents, orders)

        assert result["status"] == "pending_degraded"
        assert result["reason"] == "malformed_intent_client_order_id"
        assert broker.lookup_calls == [] and broker.submit_calls == []
        assert intents.create_index_calls == [] and intents.inserts == []
        assert intents.updates == [] and orders.docs == [] and state.updates == []


def test_multiple_current_session_candidates_fail_closed_before_side_effects():
    """Two canonical current-session candidates are ambiguous, even when
    both documents are individually valid. No index, data, or broker action
    may occur while choosing between them."""
    intents = _IntentStore([
        _intent_doc(_id="intent-one"),
        _intent_doc(_id="intent-two", qty=121),
    ])
    broker = _SDKBroker()
    state, orders = _PlainCollection(), _PlainCollection()

    result = core_sleeve.submit_core_order_atomic(
        broker, "buy", 77, 498.10, etdt(2026, 8, 28, 13),
        state, intents, orders)

    assert result == {
        "status": "pending_degraded",
        "client_order_id": COID,
        "reason": "ambiguous_intent_candidates",
    }
    assert broker.lookup_calls == [] and broker.submit_calls == []
    assert intents.create_index_calls == [] and intents.inserts == []
    assert intents.updates == [] and orders.docs == [] and state.updates == []


class _MutatesBeforeClaim(_IntentStore):
    """Inject a concurrent immutable-field mutation at the CAS boundary."""

    def find_one_and_update(self, query, update, **kwargs):
        if query.get("status") == "pending_submit":
            self.docs[0]["qty"] = self.docs[0]["qty"] + 1
        return super().find_one_and_update(query, update, **kwargs)


def test_claim_binds_all_validated_fields_and_detects_concurrent_mutation():
    """A mutation after validation makes the full immutable CAS miss, so the
    broker is never even queried and caller values cannot be submitted."""
    intent = _intent_doc(_id="intent-cas")
    intents = _MutatesBeforeClaim([intent])
    broker = _SDKBroker()
    state, orders = _PlainCollection(), _PlainCollection()

    result = core_sleeve.submit_core_order_atomic(
        broker, "buy", 77, 498.10, etdt(2026, 8, 28, 13),
        state, intents, orders)

    assert result["status"] == "pending_degraded"
    assert result["reason"] == "intent_claim_conflict"
    assert broker.lookup_calls == [] and broker.submit_calls == []
    claim_query = intents.find_one_and_update_calls[0][0]
    assert claim_query["_id"] == "intent-cas"
    assert claim_query["status"] == "pending_submit"
    for field in ("client_order_id", "sleeve", "ticker", "et_session",
                  "side", "qty", "limit_price"):
        assert claim_query[field] == intent[field]
    assert orders.docs == [] and state.updates == []


def test_valid_existing_intent_is_claimed_and_reread_before_broker_lookup():
    """The claim predicate contains the validated identity/value set and the
    broker sees only the re-read claimed intent's immutable values."""
    broker = _SDKBroker()
    broker.accepted[COID] = _accepted_order(COID, qty="120", filled_qty="40")
    intents = _IntentStore([_intent_doc(_id="intent-valid")])
    state, orders = _PlainCollection(), _PlainCollection()

    result = core_sleeve.submit_core_order_atomic(
        broker, "sell", 77, 498.10, etdt(2026, 8, 28, 13),
        state, intents, orders)

    assert result["status"] == "adopted"
    claim_query = intents.find_one_and_update_calls[0][0]
    assert claim_query["_id"] == "intent-valid"
    assert claim_query["status"] == "pending_submit"
    for field in ("client_order_id", "sleeve", "ticker", "et_session",
                  "side", "qty", "limit_price"):
        assert claim_query[field] == _intent_doc()[field]
    assert broker.submit_calls == []


def test_fresh_submit_result_is_exact_fifteen_key_contract():
    """Fresh submit (no persisted intent, no broker order): the result is
    EXACTLY the six contract keys plus the nine broker-truth keys — no
    `shares`/`order_id`/`filled_qty` aliases — with submitted provenance,
    the caller's intent values, and a TRUTHFUL zero broker_filled_qty for
    the accepted-but-unfilled order."""
    broker = _FreshSubmitBroker()
    intents, state, orders = _IntentStore(), _PlainCollection(), _PlainCollection()
    r = core_sleeve.submit_core_order_atomic(
        broker, "buy", 120, 500.02, etdt(2026, 8, 28, 13), state, intents,
        orders)
    assert set(r) == _LOWER_RESULT_KEYS, f"exact key set, got {sorted(r)}"
    assert r["status"] == "submitted" and r["broker_outcome"] == "submitted"
    assert r["client_order_id"] == COID
    assert r["side"] == "buy" and r["qty"] == 120 and r["limit_price"] == 500.02
    assert "shares" not in r and "order_id" not in r and "filled_qty" not in r
    assert r["broker_status"] == "accepted"
    assert r["broker_qty"] == 120.0 and r["broker_limit_price"] == 500.02
    assert r["broker_filled_qty"] == 0, "unfilled fresh order: truthfully zero"
    assert r["broker_filled_at"] is None
    assert r["broker_created_at"] is not None
    assert len(broker.lookup_calls) == 1 and len(broker.submit_calls) == 1


def test_persisted_broker_id_adoption_is_fifteen_key_adopted_no_broker_calls():
    """Persisted-intent adopt (broker_order_id already persisted): the result
    carries the SAME fifteen-key contract, `broker_outcome: "adopted"`, the
    immutable persisted intent values (never the caller's), and the persisted
    broker truth — with ZERO broker interactions and zero further writes."""
    occurred = etdt(2026, 8, 28, 13, 5)
    intents = _IntentStore([_intent_doc(
        broker_order_id="broker-fixed-1", broker_status="partially_filled",
        broker_qty=120.0, broker_side="buy", broker_limit_price=500.02,
        broker_filled_avg_price=500.02, broker_filled_qty=100,
        broker_filled_at=occurred, broker_created_at=occurred)])
    broker = _SDKBroker()
    state, orders = _PlainCollection(), _PlainCollection()
    r = core_sleeve.submit_core_order_atomic(
        broker, "sell", 77, 498.10, etdt(2026, 8, 28, 13), state, intents,
        orders)
    assert set(r) == _LOWER_RESULT_KEYS, f"exact key set, got {sorted(r)}"
    assert r["status"] == "adopted" and r["broker_outcome"] == "adopted"
    # immutable persisted intent values — never the caller's (sell/77/498.10)
    assert r["client_order_id"] == COID
    assert r["side"] == "buy" and r["qty"] == 120 and r["limit_price"] == 500.02
    assert "shares" not in r and "order_id" not in r and "filled_qty" not in r
    # persisted broker truth, verbatim
    assert r["broker_order_id"] == "broker-fixed-1"
    assert r["broker_status"] == "partially_filled" \
        and r["broker_qty"] == 120.0
    assert r["broker_filled_qty"] == 100 and r["broker_filled_at"] == occurred
    assert broker.lookup_calls == [] and broker.submit_calls == [], \
        "persisted-identity adoption must not touch the broker at all"
    assert intents.updates == [], "already-persisted truth is never rewritten"


def test_lookup_adoption_is_fifteen_key_adopted_without_resubmit():
    """Lookup adopt (crash after broker accept, before ack): the live broker
    order is adopted — never submitted again — and the result carries the
    fifteen-key contract with adopted provenance, the persisted intent's
    values, and the broker-reported truth."""
    broker = _SDKBroker()
    broker.accepted[COID] = _accepted_order(COID, qty="120", filled_qty="100")
    intents = _IntentStore([_intent_doc()])
    state, orders = _PlainCollection(), _PlainCollection()
    r = core_sleeve.submit_core_order_atomic(
        broker, "sell", 77, 498.10, etdt(2026, 8, 28, 13), state, intents,
        orders)
    assert set(r) == _LOWER_RESULT_KEYS, f"exact key set, got {sorted(r)}"
    assert r["status"] == "adopted" and r["broker_outcome"] == "adopted"
    assert r["client_order_id"] == COID
    assert r["side"] == "buy" and r["qty"] == 120 and r["limit_price"] == 500.02
    assert "shares" not in r and "order_id" not in r and "filled_qty" not in r
    assert r["broker_status"] == "partially_filled"
    assert r["broker_qty"] == 120.0 and r["broker_limit_price"] == 500.02
    assert r["broker_filled_qty"] == 100
    assert broker.submit_calls == [], "adoption never submits a second order"
    assert len(broker.lookup_calls) == 1
    # the adopted truth is persisted on the intent document
    assert intents.docs[0]["status"] == "accepted"
    assert intents.docs[0]["broker_order_id"] == r["broker_order_id"]


def test_bson_round_trip_naive_claimed_at_is_treated_as_utc():
    """PyMongo's default BSON decode returns a naive UTC datetime.

    Legacy submitting intents must not raise aware-minus-naive TypeError while
    checking the reclaim TTL.  The stale claim is reclaimed through the normal
    atomic claim path and the broker order is adopted without a second submit.
    """
    aware_claimed_at = etdt(2026, 8, 28, 11)
    naive_claimed_at = BSON.decode(
        BSON.encode({"claimedAt": aware_claimed_at})
    )["claimedAt"]
    assert naive_claimed_at.tzinfo is None

    broker = _SDKBroker()
    broker.accepted[COID] = _accepted_order(COID, filled_qty="40")
    intent = _intent_doc(status="submitting", claimedAt=naive_claimed_at)
    intents = _IntentStore([intent])
    state, orders = _PlainCollection(), _PlainCollection()

    result = core_sleeve.submit_core_order_atomic(
        broker, "buy", 120, 500.02, etdt(2026, 8, 28, 13), state, intents,
        orders)

    assert result["status"] == "adopted"
    assert broker.submit_calls == []
    assert intents.find_one_and_update_calls
    update = intents.find_one_and_update_calls[0][1]["$set"]
    assert isinstance(update["claimToken"], str) and update["claimToken"]


def test_claim_uses_fresh_token_and_after_image():
    """Ownership is proven by a fresh opaque token, not timestamp equality."""
    broker = _SDKBroker()
    broker.accepted[COID] = _accepted_order(COID, filled_qty="40")
    intents = _IntentStore([_intent_doc(status="pending_submit")])
    state, orders = _PlainCollection(), _PlainCollection()

    result = core_sleeve.submit_core_order_atomic(
        broker, "buy", 120, 500.02, etdt(2026, 8, 28, 13), state, intents,
        orders)

    assert result["status"] == "adopted"
    assert len(intents.find_one_and_update_calls) == 1
    query, update, kwargs = intents.find_one_and_update_calls[0]
    assert kwargs["return_document"] is ReturnDocument.AFTER
    assert query["status"] == "pending_submit"
    for field in ("client_order_id", "sleeve", "ticker", "et_session",
                  "side", "qty", "limit_price"):
        assert query[field] == _intent_doc()[field]
    token = update["$set"]["claimToken"]
    assert type(token) is str and token
    assert intents.docs[0]["claimToken"] == token


class _ClaimResultMutationStore(_IntentStore):
    """Return an invalid AFTER image to model replacement at the CAS edge."""

    def __init__(self, mutation):
        super().__init__([_intent_doc(status="pending_submit")])
        self.mutation = mutation

    def find_one_and_update(self, query, update, **kwargs):
        result = super().find_one_and_update(query, update, **kwargs)
        if result is None:
            return None
        if self.mutation == "token":
            result["claimToken"] = "replacement-token"
        elif self.mutation == "immutable":
            result["qty"] = result["qty"] + 1
        return result


@pytest.mark.parametrize("mutation", ("missing", "token", "immutable"))
def test_claim_after_image_missing_or_replaced_fails_before_broker(mutation):
    """Missing/token-mismatched/immutable-replaced AFTER images fail closed."""
    broker = _SDKBroker()
    if mutation == "missing":
        class _MissingStore(_ClaimResultMutationStore):
            def find_one_and_update(self, query, update, **kwargs):
                super().find_one_and_update(query, update, **kwargs)
                return None
        intents = _MissingStore(mutation)
    else:
        intents = _ClaimResultMutationStore(mutation)
    state, orders = _PlainCollection(), _PlainCollection()

    result = core_sleeve.submit_core_order_atomic(
        broker, "buy", 120, 500.02, etdt(2026, 8, 28, 13), state, intents,
        orders)

    assert result["status"] == "pending_degraded"
    assert result["reason"] == "intent_claim_conflict"
    assert broker.lookup_calls == [] and broker.submit_calls == []


def test_both_partial_identity_indexes_are_proven_before_existing_claim():
    """A valid existing current-session intent requires both DB boundaries."""
    broker = _SDKBroker()
    broker.accepted[COID] = _accepted_order(COID, filled_qty="40")
    intents = _IntentStore([_intent_doc(status="submitting")])
    state, orders = _PlainCollection(), _PlainCollection()

    result = core_sleeve.submit_core_order_atomic(
        broker, "buy", 120, 500.02, etdt(2026, 8, 28, 13), state, intents,
        orders)

    assert result["status"] == "adopted"
    calls = {call[2]: call for call in intents.create_index_calls}
    assert set(calls) == {
        "core_intent_coid_uidx", "core_intent_session_uidx",
    }
    assert calls["core_intent_coid_uidx"][0] == [("client_order_id", 1)]
    assert calls["core_intent_coid_uidx"][1] is True
    assert calls["core_intent_coid_uidx"][3] == {
        "client_order_id": {"$type": "string"},
    }
    assert calls["core_intent_session_uidx"][0] == [
        ("sleeve", 1), ("ticker", 1), ("et_session", 1),
    ]
    assert calls["core_intent_session_uidx"][1] is True
    assert calls["core_intent_session_uidx"][3] == {
        "sleeve": "core", "ticker": "SPY",
        "et_session": {"$type": "string"},
    }


def test_legacy_null_client_ids_are_outside_partial_index():
    """Old rows without a client ID do not poison future sessions."""
    for missing in (False, True):
        broker = _SDKBroker()
        legacy = _intent_doc(
            _id=f"legacy-{missing}", client_order_id=None,
            et_session="2026-08-27", status="accepted",
            broker_order_id="old-broker",
        )
        if missing:
            legacy.pop("client_order_id")
        intents = _IntentStore([legacy])
        state, orders = _PlainCollection(), _PlainCollection()

        result = core_sleeve.submit_core_order_atomic(
            broker, "buy", 120, 500.02, etdt(2026, 8, 28, 13), state,
            intents, orders)

        assert result["status"] == "submitted"
        assert len(intents.docs) == 2
        assert "client_order_id" not in intents.docs[0] or \
            intents.docs[0]["client_order_id"] is None
        assert any(d.get("client_order_id") == COID for d in intents.docs)


class _HistoricalDuplicateStore(_IntentStore):
    def create_index(self, keys, unique=False, name=None,
                     partialFilterExpression=None):
        if name == "core_intent_session_uidx":
            canonical = [
                d for d in self.docs
                if d.get("sleeve") == "core" and d.get("ticker") == "SPY"
                and type(d.get("et_session")) is str
            ]
            if len(canonical) > len({d["et_session"] for d in canonical}):
                raise DuplicateKeyError("historical canonical duplicate")
        return super().create_index(
            keys, unique=unique, name=name,
            partialFilterExpression=partialFilterExpression,
        )


def test_historical_canonical_duplicates_fail_closed_before_insert():
    """Duplicate historical canonical rows prevent DDL-dependent writes."""
    first = _intent_doc(_id="old-one", client_order_id="old-coid-one",
                        et_session="2026-08-26")
    second = _intent_doc(_id="old-two", client_order_id="old-coid-two",
                         et_session="2026-08-26")
    intents = _HistoricalDuplicateStore([first, second])
    broker = _SDKBroker()
    state, orders = _PlainCollection(), _PlainCollection()

    result = core_sleeve.submit_core_order_atomic(
        broker, "buy", 120, 500.02, etdt(2026, 8, 28, 13), state, intents,
        orders)

    assert result["status"] == "pending_degraded"
    assert result["reason"] == "intent_unique_index_unavailable"
    assert broker.lookup_calls == [] and broker.submit_calls == []
    assert not any(d.get("client_order_id") == COID for d in intents.docs)


def test_incompatible_existing_identity_index_fails_closed():
    """An existing same-name index with the wrong contract is not trusted."""
    intents = _IntentStore()
    intents._indexes["core_intent_session_uidx"] = {
        "unique": True,
        "key": [("ticker", 1), ("sleeve", 1), ("et_session", 1)],
        "partialFilterExpression": {
            "sleeve": "core", "ticker": "SPY",
            "et_session": {"$type": "string"},
        },
    }
    broker = _SDKBroker()
    state, orders = _PlainCollection(), _PlainCollection()

    result = core_sleeve.submit_core_order_atomic(
        broker, "buy", 120, 500.02, etdt(2026, 8, 28, 13), state, intents,
        orders)

    assert result["status"] == "pending_degraded"
    assert result["reason"] == "intent_unique_index_unavailable"
    assert broker.lookup_calls == [] and broker.submit_calls == []
    assert intents.inserts == [] and not any(
        d.get("client_order_id") == COID for d in intents.docs
    )


class _RereadReplacementStore(_IntentStore):
    """Replace the claimed document immediately before the ownership reread."""

    def __init__(self):
        super().__init__([_intent_doc(status="pending_submit")])

    def find_one(self, query=None, *args, **kwargs):
        result = super().find_one(query, *args, **kwargs)
        if result is not None and query.get(core_sleeve.CLAIM_TOKEN_FIELD, None):
            result["side"] = "sell"
        return result


def test_reread_replacement_after_claim_fails_before_broker():
    """A token-bound reread catches replacement after the atomic claim."""
    broker = _SDKBroker()
    intents = _RereadReplacementStore()
    state, orders = _PlainCollection(), _PlainCollection()

    result = core_sleeve.submit_core_order_atomic(
        broker, "buy", 120, 500.02, etdt(2026, 8, 28, 13), state, intents,
        orders)

    assert result == {
        "status": "pending_degraded",
        "client_order_id": COID,
        "reason": "intent_claim_conflict",
    }
    assert broker.lookup_calls == [] and broker.submit_calls == []


class _IndexRaceStore(_IntentStore):
    def create_index(self, keys, unique=False, name=None,
                     partialFilterExpression=None):
        if name == "core_intent_session_uidx":
            self.docs.append(_intent_doc(
                _id="alternate-id", client_order_id="alternate-coid"))
            raise DuplicateKeyError("alternate canonical intent won")
        return super().create_index(
            keys, unique=unique, name=name,
            partialFilterExpression=partialFilterExpression,
        )


class _InsertRaceStore(_IntentStore):
    def insert_one(self, doc):
        self.inserts.append(dict(doc))
        self.docs.append(_intent_doc(
            _id="alternate-id", client_order_id="alternate-coid"))
        raise DuplicateKeyError("alternate canonical intent won")


@pytest.mark.parametrize("store_type", (_IndexRaceStore, _InsertRaceStore))
def test_alternate_canonical_insertion_race_rediscover_fails_closed(store_type):
    """DDL/insert DuplicateKeyError races rediscover the alternate intent."""
    intents = store_type()
    broker = _SDKBroker()
    state, orders = _PlainCollection(), _PlainCollection()

    result = core_sleeve.submit_core_order_atomic(
        broker, "buy", 120, 500.02, etdt(2026, 8, 28, 13), state, intents,
        orders)

    assert result["status"] == "pending_degraded"
    assert result["reason"] == "malformed_intent_client_order_id"
    assert broker.lookup_calls == [] and broker.submit_calls == []
    assert not any(d.get("client_order_id") == COID for d in intents.docs)
    assert any(
        "$or" in query and
        {"sleeve": "core", "ticker": "SPY",
         "et_session": "2026-08-28"} in query["$or"]
        for query in intents.find_queries
    )
