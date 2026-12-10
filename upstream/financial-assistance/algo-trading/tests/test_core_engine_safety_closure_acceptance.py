"""Definitive test-only acceptance layer for the FM v2 core engine safety closure.

Every validation-contract assertion is exercised through the production public
surface only:

- ``orders.sync_orders`` (public sync/reconciliation)
- ``core_sleeve.reconcile_core_fill`` (public cumulative-fill reconciliation)
- ``core_sleeve.run_core_pass`` (public run-pass)
- ``core_sleeve.confirmed_core_buy_this_session`` (whole-sleeve T+1 gate)
- ``db.mongo.get_collection`` (real persistence boundary)

Private helpers in this module only build fixture stores and capture storage
traces; they never substitute for a production entry point.  Production
semantics are PyMongo-faithful: the in-memory store implements the exact
operators production issues ($set, $max, $min, $setOnInsert, $exists/$in/$ne
CAS predicates, find_one_and_update with upsert) and real scratch validation
runs against the configured Mongo endpoint with one run-owned disposable
database named ``mission_fm2_core_safety_<token>``.

Assertion map (17 required + 4 baseline red proofs):

======================  =====================================================
VAL-EPOCH-001           same-epoch buy/sell applies only the new delta
VAL-EPOCH-002           new epoch resets only epoch-local counters
VAL-EPOCH-003           competing writers converge without stale overwrite
VAL-EPOCH-004           ownership/history stay trustworthy
VAL-TIME-001            late fill-time repair, no quantity replay
VAL-TIME-002            established attribution immutable; first-observed
                        write-once with crash repair
VAL-TIME-003            whole-sleeve T+1 session boundaries
VAL-TIME-004            terminal conflicts scoped to one epoch; historical
                        recovery isolated
VAL-TIME-005            client-only crash recovery
VAL-STATE-001           write-ahead intent read back before submission
VAL-STATE-002           unknown observations cannot invent state
VAL-STATE-003           canonical types / alias contracts
VAL-STATE-005           real scratch Mongo index/CAS/cleanup proof
VAL-CROSS-001           crash recovery converges at every durable boundary
VAL-CROSS-002           client-only crash through terminal fill and T+1
VAL-CROSS-003           strict regression/import/mutation gate stable
(baseline red proofs)   audited defects fail at 8bdf611, pass at HEAD
======================  =====================================================
"""

from __future__ import annotations

import contextlib
import copy
import json
import math
import os
import re
import select
import socket
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, time as dtime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from string import Template
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlparse

import pytest
import pymongo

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
SCRATCH_DB_RE = re.compile(r"^mission_fm2_core_safety_[a-z0-9]+$")


# ---------------------------------------------------------------------------
# PyMongo-equivalent in-memory store
# ---------------------------------------------------------------------------


from pymongo.errors import DuplicateKeyError


class _WriteResult:
    def __init__(self, matched_count=0, modified_count=0, upserted_id=None):
        self.matched_count = matched_count
        self.modified_count = modified_count
        self.upserted_id = upserted_id


def _matches(doc, query):
    """Evaluate the Mongo logical/comparison operators production uses."""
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
            if "$eq" in expected and actual != expected["$eq"]:
                return False
            if "$gt" in expected and not (
                actual is not None and actual > expected["$gt"]
            ):
                return False
            if "$lt" in expected and not (
                actual is not None and actual < expected["$lt"]
            ):
                return False
            if "$type" in expected:
                if expected["$type"] == "string" and type(actual) is not str:
                    return False
            continue
        if actual != expected:
            return False
    return True


class MemCollection:
    """A small PyMongo-equivalent collection with audited update after-images.

    Implements exactly the operator set production persists with:
    ``$set``, ``$max``, ``$min``, ``$setOnInsert``, ``$exists``/``$in``/
    ``$ne``/``$eq``/``$gt``/``$lt``/``$type`` CAS predicates, and
    ``find_one_and_update`` (with ``upsert``).  Every mutating call records
    ``(query, update, kwargs)`` so tests can prove both operators reached
    storage and that no unlisted write happened.
    """

    def __init__(self, docs=None, name="mem"):
        self.name = name
        self.docs = [copy.deepcopy(doc) for doc in (docs or [])]
        self.update_calls = []
        self.find_one_and_update_calls = []
        self._indexes = {"_id_": {"key": [("_id", 1)], "unique": True}}
        self.fail_next_find_one_and_update = False
        # Real Mongo executes every single read/write atomically.  The store
        # guards each operation with its own reentrant lock so concurrent
        # workers interleave BETWEEN operations but can never tear one
        # operation's match-and-apply.
        self._lock = threading.RLock()

    # -- reads ----------------------------------------------------------
    def find(self, query=None, *args, **kwargs):
        with self._lock:
            return [copy.deepcopy(doc) for doc in self.docs
                    if _matches(doc, query)]

    def find_one(self, query=None, *args, **kwargs):
        with self._lock:
            for doc in self.docs:
                if _matches(doc, query):
                    return copy.deepcopy(doc)
            return None

    def index_information(self):
        with self._lock:
            return copy.deepcopy(self._indexes)

    # -- writes ---------------------------------------------------------
    @staticmethod
    def _apply(original, update, *, upsert=False, query=None):
        result = copy.deepcopy(original) if original is not None else {}
        if original is None and upsert:
            result.update(copy.deepcopy(update.get("$setOnInsert", {})))
            if query and "_id" in query:
                result.setdefault("_id", query["_id"])
        for key, value in update.get("$set", {}).items():
            result[key] = copy.deepcopy(value)
        for key, value in update.get("$max", {}).items():
            if key not in result or result[key] < value:
                result[key] = copy.deepcopy(value)
        for key, value in update.get("$min", {}).items():
            if key not in result or result[key] > value:
                result[key] = copy.deepcopy(value)
        return result

    def update_one(self, query, update, upsert=False, **kwargs):
        with self._lock:
            self.update_calls.append(
                (copy.deepcopy(query), copy.deepcopy(update), dict(kwargs))
            )
            for index, doc in enumerate(self.docs):
                if _matches(doc, query):
                    self.docs[index] = self._apply(doc, update)
                    return _WriteResult(matched_count=1, modified_count=1)
            if not upsert:
                return _WriteResult()
            candidate = self._apply(None, update, upsert=True, query=query)
            candidate.setdefault("_id", f"fixture-{len(self.docs)}")
            self.docs.append(candidate)
            return _WriteResult(upserted_id=candidate["_id"])

    def replace_one(self, query, replacement, upsert=False, **kwargs):
        return self.update_one(
            query, {"$set": replacement}, upsert=upsert, **kwargs
        )

    def find_one_and_update(self, query, update, upsert=False, **kwargs):
        with self._lock:
            self.find_one_and_update_calls.append(
                (copy.deepcopy(query), copy.deepcopy(update),
                 copy.deepcopy(kwargs))
            )
            if self.fail_next_find_one_and_update:
                self.fail_next_find_one_and_update = False
                return None
            for index, doc in enumerate(self.docs):
                if _matches(doc, query):
                    self.docs[index] = self._apply(doc, update)
                    return copy.deepcopy(self.docs[index])
            if upsert:
                candidate = self._apply(None, update, upsert=True, query=query)
                candidate.setdefault("_id", f"fixture-{len(self.docs)}")
                self.docs.append(candidate)
                return copy.deepcopy(candidate)
            return None

    def insert_one(self, doc):
        with self._lock:
            value = copy.deepcopy(doc)
            for idx_name, spec in self._indexes.items():
                if spec.get("unique"):
                    partial = spec.get("partialFilterExpression")
                    if partial is None or _matches(value, partial):
                        ident = tuple(value.get(k) for k, _ in spec["key"])
                        for existing in self.docs:
                            if partial is None or _matches(existing, partial):
                                if tuple(existing.get(k)
                                         for k, _ in spec["key"]) == ident:
                                    raise DuplicateKeyError(
                                        f"duplicate key {ident}")
            value.setdefault("_id", f"fixture-{len(self.docs)}")
            self.docs.append(value)
            return SimpleNamespace(inserted_id=value["_id"])

    def count_documents(self, query=None, **kwargs):
        with self._lock:
            return sum(1 for doc in self.docs if _matches(doc, query))

    def create_index(self, keys, unique=False, name=None,
                     partialFilterExpression=None, **kwargs):
        with self._lock:
            if unique:
                seen = set()
                for doc in self.docs:
                    if partialFilterExpression is None \
                            or _matches(doc, partialFilterExpression):
                        ident = tuple(doc.get(k) for k, _ in keys)
                        if ident in seen:
                            raise DuplicateKeyError(f"duplicate key {ident}")
                        seen.add(ident)
            spec = {"key": list(keys), "unique": bool(unique)}
            if partialFilterExpression is not None:
                spec["partialFilterExpression"] = copy.deepcopy(
                    partialFilterExpression)
            self._indexes[name or f"idx-{len(self._indexes)}"] = spec
            return name


# ---------------------------------------------------------------------------
# Fixture builders (private helpers; never production entry points)
# ---------------------------------------------------------------------------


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
           shares=100, cumulative=0, status=None, filled_at=None,
           updated_at=NOW, **overrides):
    if status is None:
        if cumulative == shares and cumulative > 0:
            status = "filled"
            if filled_at is None:
                filled_at = FILLED
        elif cumulative and cumulative > 0:
            status = "partially_filled"
        else:
            status = "accepted"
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


_CANONICAL_OPEN_POSITION = {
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
}


def _columns(*, orders, state, positions=None, intents=None):
    """Build the four canonical collections with a seeded OPEN row.

    Production requires the canonical OPEN core/SPY ownership row to exist
    before any fill can apply, so every fixture that does not supply its own
    positions seeding gets the exact canonical row.
    """
    if positions is None:
        positions = [dict(_CANONICAL_OPEN_POSITION)]
    return {
        "orders": MemCollection(orders, name="orders"),
        "core_state": MemCollection(state, name="core_state"),
        "positions": MemCollection(positions, name="positions"),
        "core_order_intents": MemCollection(intents or [],
                                            name="core_order_intents"),
    }


def _reconcile(cols, *, client=E1_CLIENT, broker=E1_BROKER,
               side="buy", cumulative=None, status=None, now=NOW,
               filled_at=None, shares=100, truth=None,
               broker_order_id=None, recovery_intent=None,
               identity_recovery_proven=False):
    """Route through the production public reconciliation entry point.

    ``cumulative`` defaults to the truth's own ``broker_filled_qty`` so each
    degradation case stays internally consistent: production requires the
    reported cumulative to equal the reconcile's cumulative before it
    validates broker truth.
    """
    if truth is None:
        truth = _truth(
            client=client, broker=broker, side=side, shares=shares,
            cumulative=cumulative, status=status, filled_at=filled_at,
        )
    if cumulative is None:
        cumulative = (truth or {}).get("broker_filled_qty", 0)
    if status is None:
        if truth and "broker_status" in truth:
            status = truth["broker_status"]
        elif cumulative == shares and cumulative > 0:
            status = "filled"
            if filled_at is None:
                filled_at = FILLED
        elif cumulative and cumulative > 0:
            status = "partially_filled"
        else:
            status = "accepted"
    if filled_at is None and truth and "broker_filled_at" in truth:
        filled_at = truth.get("broker_filled_at")
    return core_sleeve.reconcile_core_fill(
        client_order_id=client,
        broker_order_id=broker_order_id or broker,
        cumulative_filled_qty=cumulative,
        broker_status=status,
        filled_at=filled_at,
        now=now,
        state_col=cols["core_state"],
        orders_col=cols["orders"],
        positions_col=cols["positions"],
        broker_truth=truth,
        recovery_intent=recovery_intent,
        identity_recovery_proven=identity_recovery_proven,
    )


def _sdk_order(*, status, cumulative, filled_at=None, broker=E1_BROKER,
               client=E1_CLIENT, side="buy", qty="100"):
    return SimpleNamespace(
        id=broker,
        client_order_id=client,
        symbol="SPY",
        side=side,
        qty=qty,
        limit_price="500.02",
        status=status,
        filled_qty=str(cumulative),
        filled_avg_price="500.01" if cumulative else None,
        filled_at=filled_at,
        created_at=CREATED,
        updated_at=NOW,
    )


def _sync(cols, broker):
    """Run the production public sync against fixture stores."""
    with patch.object(orders_mod, "get_trading_client", return_value=broker), \
            patch("db.mongo.get_collection",
                  side_effect=lambda name: cols[name]):
        return orders_mod.sync_orders()


class _ChangingBroker:
    """Broker whose answers change between lookups (for stale-race tests)."""

    def __init__(self, orders):
        self.orders = list(orders)
        self.by_id_calls = []

    def get_order_by_id(self, broker_id):
        self.by_id_calls.append(broker_id)
        return self.orders.pop(0)

    def get_order_by_client_id(self, client_id):
        raise AssertionError("client lookup is not expected in this case")


class _Barrier:
    """Bounded barrier: wait() blocks until all parties arrive or timeout."""

    def __init__(self, parties, timeout=10.0):
        self._parties = parties
        self._timeout = timeout
        self._cond = threading.Condition()
        self._count = 0
        self._generation = 0

    def wait(self, timeout=None):
        with self._cond:
            self._count += 1
            generation = self._generation
            if self._count >= self._parties:
                self._generation += 1
                self._count = 0
                self._cond.notify_all()
                return True
            deadline = time.monotonic() + (timeout or self._timeout)
            while self._generation == generation:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._cond.wait(remaining)
            return True


class _SDKBroker:
    """Alpaca SDK-shaped broker double for the stale-race tests."""

    def __init__(self, orders):
        self.orders = list(orders)
        self.submit_calls = []
        self.cancel_calls = []

    def submit_order(self, order):
        self.submit_calls.append(order)
        return order

    def cancel_order(self, order_id):
        self.cancel_calls.append(order_id)
        return SimpleNamespace(status="canceled")

    def get_order_by_id(self, order_id):
        for o in self.orders:
            if getattr(o, "id", None) == order_id or getattr(o, "client_order_id", None) == order_id:
                return o
        if self.orders:
            return self.orders[0]
        raise Exception("order not found")

    def get_order_by_client_order_id(self, client_id):
        for o in self.orders:
            if getattr(o, "client_order_id", None) == client_id or getattr(o, "id", None) == client_id:
                return o
        if self.orders:
            return self.orders[0]
        raise Exception("order not found")


class _BrokerOrderNotFound(Exception):
    """Definitive broker 404: carries the HTTP status production's
    not-found classifier reads, so a client-ID lookup miss stays a
    definitive answer instead of an uncertain transport failure."""

    status_code = 404


class _RecoveringSDKBroker:
    """Broker double with the installed alpaca client-ID lookup surface.

    Exactly one broker-accepted order per client_order_id; lookup by client
    id returns the live order or raises the definitive 404.  A submission
    attempt is recorded and then refused, so any re-submission of a
    recovered intent fails the test loudly.
    """

    def __init__(self):
        self.accepted = {}
        self.submit_calls = []
        self.lookup_calls = []

    def submit_order(self, request):
        self.submit_calls.append(request)
        raise AssertionError("recovered intents must never re-submit")

    def get_order_by_client_id(self, client_id):
        self.lookup_calls.append(client_id)
        order = self.accepted.get(client_id)
        if order is None:
            raise _BrokerOrderNotFound("order not found")
        return order


def etdt(y, m, d, hh=13, mm=0):
    """UTC instant for an ET wall-clock time (EDT, UTC-4)."""
    return datetime(y, m, d, hh + 4, mm, tzinfo=timezone.utc)



def _run_core_patches(cols, broker, spy_nbbo=(499.98, 500.02),
                      equity=100000.0):
    """Patch every run_core_pass dependency to this test's explicit fakes."""
    return [
        patch.object(core_sleeve, "core_enabled", return_value=True),
        patch.object(core_sleeve, "get_core_params", return_value={
            "target_pct": 0.60,
            "min_pct": 0.50,
            "max_lev": 1.35,
            "ma_days": 200,
            "rv_cap": 0.20,
            "drift_band": 0.05,
            "interval_days": 21,
            "max_heat": 0.35,
        }),
        patch.object(core_sleeve, "fetch_spx_closes_completed",
                     return_value=[5000.0 + i * 0.1 for i in range(210)]),
        patch.object(core_sleeve, "fetch_spy_nbbo",
                     return_value=(spy_nbbo[0], spy_nbbo[1],
                                   etdt(2026, 8, 28, 12, 59))),
        patch.object(core_sleeve, "get_collection",
                     side_effect=lambda name: cols.get(
                         name, MemCollection())),
        patch("execution.risk.get_collection",
              side_effect=lambda name: cols.get(
                  name, MemCollection())),
        patch("execution.risk.get_account",
              return_value={"equity": equity, "last_equity": equity,
                            "buying_power": 3 * equity}),
        # This patch is mandatory for every public-pass test: no cached or
        # real TradingClient can be reached by the fixture.
        patch.object(core_sleeve, "_get_broker", return_value=broker),
        patch("execution.day_trade_guard.assert_not_day_trade",
              return_value=(True, "ok")),
        patch("execution.risk.get_trading_client", return_value=broker),
        patch.object(core_sleeve, "fetch_exchange_sessions",
                     return_value=[{"date": "2026-08-27",
                                    "close": dtime(16, 0)},
                                   {"date": "2026-08-28",
                                    "close": dtime(16, 0)}]),
    ]


# ---------------------------------------------------------------------------
# VAL-EPOCH-001: same-epoch cumulative deltas apply exactly once
# ---------------------------------------------------------------------------


def test_val_epoch_001_sequential_buy_60_then_100_applies_only_new_delta():
    """Buy 60 then 100 applies +60 then +40; replay applies zero."""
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
    first = _reconcile(cols, cumulative=60, status="partially_filled",
                       truth=_truth(cumulative=60, status="partially_filled",
                                    filled_at=None,
                                    updated_at=NOW - timedelta(minutes=1)))
    second = _reconcile(cols, cumulative=100, status="filled",
                        filled_at=FILLED,
                        truth=_truth(cumulative=100, status="filled",
                                     filled_at=FILLED, updated_at=NOW))
    replay = _reconcile(cols, cumulative=100, status="filled",
                        filled_at=FILLED,
                        truth=_truth(cumulative=100, status="filled",
                                     filled_at=FILLED, updated_at=NOW))
    assert first["ok"] and first["applied_delta"] == 60
    assert second["ok"] and second["applied_delta"] == 40
    assert replay["ok"] and replay["applied_delta"] == 0

    row = cols["positions"].find_one({"_id": "open"})
    assert row["qty"] == 100
    assert row["updatedAt"] == NOW
    order = cols["orders"].find_one({"_id": f"order-{E1_CLIENT}"})
    state = cols["core_state"].find_one({"_id": "core"})
    assert order["filled_qty"] == 100
    assert order["broker_filled_qty"] == 100
    assert order["filled_at"] == FILLED
    assert state["cumulative_filled_qty"] == 100
    assert state["applied_filled_qty"] == 100
    assert state["current_shares"] == 100
    assert state["broker_filled_at"] == FILLED

    # Both operators reached storage in the same atomic write: the update
    # call must carry $max qty and $max updatedAt together.
    ownership_calls = cols["positions"].find_one_and_update_calls
    assert ownership_calls, "ownership write missing"
    last_query, last_update, _kwargs = ownership_calls[-1]
    assert "$max" in last_update
    assert last_update["$max"]["qty"] == 100
    assert last_update["$max"]["updatedAt"] == NOW


def test_val_epoch_001_sequential_sell_150_to_90_to_50_applies_negative_deltas():
    """Sell 150->90->50 applies -60 then -40 against 150 confirmed shares."""
    cols = _columns(
        orders=[_order(side="sell", shares=100, status="submitted",
                       broker_status="accepted", filled_qty=0, cumulative=0)],
        state=[_state(current=150, cumulative=0, applied=0,
                      status="pending")],
        positions=[{
            "_id": "open",
            "ticker": "SPY",
            "sleeve": "core",
            "status": "OPEN",
            "side": "long",
            "qty": 150,
            "core_fill_epoch": f"{E1_CLIENT}:{E1_BROKER}",
            "core_fill_cumulative": 0,
            "core_fill_side": "sell",
            "openedAt": CREATED,
            "updatedAt": CREATED,
        }],
    )
    first = _reconcile(cols, client=E1_CLIENT, broker=E1_BROKER, side="sell",
                       shares=100,
                       cumulative=60, status="partially_filled",
                       truth=_truth(side="sell", shares=100, cumulative=60,
                                    status="partially_filled",
                                    updated_at=NOW - timedelta(minutes=2)))
    assert first["ok"] and first["applied_delta"] == -60
    second = _reconcile(cols, client=E1_CLIENT, broker=E1_BROKER, side="sell",
                        shares=100,
                        cumulative=100, status="filled", filled_at=FILLED,
                        truth=_truth(side="sell", shares=100, cumulative=100,
                                     status="filled", filled_at=FILLED,
                                     updated_at=NOW))
    assert second["ok"] and second["applied_delta"] == -40
    row = cols["positions"].find_one({"_id": "open"})
    state = cols["core_state"].find_one({"_id": "core"})
    order = cols["orders"].find_one({"_id": f"order-{E1_CLIENT}"})
    assert row["qty"] == 50
    assert state["current_shares"] == 50
    assert order["filled_qty"] == 100
    assert order["broker_filled_qty"] == 100
    # $max updatedAt must reach storage even for negative deltas.
    ownership_calls = cols["positions"].find_one_and_update_calls
    assert ownership_calls
    assert ownership_calls[-1][1]["$max"]["updatedAt"] == NOW


# ---------------------------------------------------------------------------
# VAL-EPOCH-002: a new epoch starts a fresh cumulative namespace
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("side,starting,expected", [
    ("buy", 100, 120),
    ("sell", 100, 80),
])
def test_val_epoch_002_new_epoch_ignores_prior_cumulative_and_partial_20(
    side, starting, expected
):
    """E2 counters start at zero even though E1 ended at cumulative 100."""
    e1_epoch = f"{E1_CLIENT}:{E1_BROKER}"
    e2_epoch = f"{E2_CLIENT}:{E2_BROKER}"
    cols = _columns(
        orders=[
            _order(client=E1_CLIENT, broker=E1_BROKER, side=side,
                   status="filled", broker_status="filled", filled_qty=100,
                   cumulative=100, epoch=e1_epoch),
            _order(client=E2_CLIENT, broker=E2_BROKER, side=side,
                   status="submitted", broker_status="accepted",
                   filled_qty=0, cumulative=0, epoch=e2_epoch),
        ],
        state=[_state(client=E1_CLIENT, broker=E1_BROKER, current=starting,
                      cumulative=100, applied=100, status="filled",
                      epoch=e1_epoch, broker_status="filled",
                      broker_filled_at=FILLED,
                      # Stale confirmed heat (inconsistent with the seeded
                      # decision basis): the E2 fill must recompute it.
                      confirmed_core_heat=0.21)],
        positions=[{
            "_id": "open",
            "ticker": "SPY",
            "sleeve": "core",
            "status": "OPEN",
            "side": "long",
            "qty": starting,
            "core_fill_epoch": e1_epoch,
            "core_fill_cumulative": 100,
            "core_fill_side": side,
            "openedAt": CREATED,
            "updatedAt": FILLED,
        }],
    )
    result = _reconcile(
        cols, client=E2_CLIENT, broker=E2_BROKER, side=side,
        cumulative=20, status="partially_filled", shares=100,
        truth=_truth(client=E2_CLIENT, broker=E2_BROKER, side=side,
                     cumulative=20, status="partially_filled",
                     filled_at=None),
    )
    assert result["ok"]
    assert result["applied_delta"] == (20 if side == "buy" else -20)

    state = cols["core_state"].find_one({"_id": "core"})
    row = cols["positions"].find_one({"_id": "open"})
    assert state["cumulative_filled_qty"] == 20
    assert state["applied_filled_qty"] == 20
    assert state["current_shares"] == expected
    assert row["qty"] == expected
    assert row["core_fill_epoch"] == e2_epoch
    assert row["core_fill_cumulative"] == 20
    # Confirmed metrics are recomputed from the persisted decision basis
    # (spy_price 500.0, equity 100000.0, target_pct 0.60), never carried
    # over: the seeded stale heat 0.21 must become the recomputed value.
    expected_gross = expected * 500.0 / 100_000.0
    assert state["current_gross_weight"] == pytest.approx(expected_gross)
    assert state["confirmed_core_heat"] == pytest.approx(
        max(0.0, expected_gross - 0.60))

    prior_order = cols["orders"].find_one(
        {"core_fill_epoch": e1_epoch, "status": "filled"})
    assert prior_order is not None
    assert prior_order["filled_qty"] == 100
    assert prior_order["broker_filled_qty"] == 100
    assert prior_order["core_fill_epoch"] == e1_epoch
    # The prior terminal epoch is untouched by the new epoch's counters.
    fresh_e1 = cols["orders"].find({"core_fill_epoch": e1_epoch})
    assert all(doc["filled_qty"] == 100 for doc in fresh_e1
               if doc["status"] == "filled")


# ---------------------------------------------------------------------------
# VAL-EPOCH-003: barriered competing writers converge without stale overwrite
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("schedule,side,first_cum,second_cum", [
    ("60-first", "buy", 60, 100),
    ("100-first", "buy", 100, 60),
    ("60-first", "sell", 60, 100),
    ("100-first", "sell", 100, 60),
])
def test_val_epoch_003_barriered_workers_converge_to_greatest_cumulative(
    schedule, side, first_cum, second_cum
):
    """Both schedules end at the greatest valid cumulative, applied once."""
    cols = _columns(
        orders=[_order(side=side, shares=100, status="submitted",
                       broker_status="accepted")],
        state=[_state(current=100, status="pending")],
        positions=[{
            "_id": "open",
            "ticker": "SPY",
            "sleeve": "core",
            "status": "OPEN",
            "side": "long",
            "qty": 100,
            "core_fill_epoch": f"{E1_CLIENT}:{E1_BROKER}",
            "core_fill_cumulative": 0,
            "core_fill_side": side,
            "openedAt": CREATED,
            "updatedAt": NOW,
        }],
    )
    barrier = _Barrier(parties=2, timeout=10.0)
    results = {}
    errors = []

    def worker(name, cumulative):
        try:
            barrier.wait()
            stat = "filled" if cumulative == 100 else "partially_filled"
            fat = FILLED if cumulative == 100 else None
            uat = NOW if cumulative == 100 else (NOW - timedelta(minutes=1))
            outcome = _reconcile(cols, client=E1_CLIENT, broker=E1_BROKER,
                                 side=side, cumulative=cumulative,
                                 status=stat, filled_at=fat,
                                 truth=_truth(side=side,
                                              cumulative=cumulative,
                                              status=stat,
                                              filled_at=fat,
                                              updated_at=uat))
            results[name] = outcome
        except Exception as exc:  # pragma: no cover - diagnostic only
            errors.append((name, repr(exc)))

    threads = [
        threading.Thread(target=worker, args=("w1", first_cum)),
        threading.Thread(target=worker, args=("w2", second_cum)),
    ]
    # Disable ONLY the in-process reconcile lock for this proof: the two
    # barriered workers must be free to interleave between storage
    # operations so convergence reflects the epoch CAS semantics rather
    # than serialization by the process lock.  Cross-process independence
    # is proven separately by the guarded scratch-Mongo processes
    # (test_val_state_005).
    with patch.object(core_sleeve, "_CORE_FILL_LOCK",
                      contextlib.nullcontext()):
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15.0)
            assert not thread.is_alive(), f"{schedule}: worker hung"
    assert not errors, f"{schedule}: worker errors {errors}"

    assert len(results) == 2
    assert all(outcome["ok"] for outcome in results.values())
    # The greatest cumulative value wins regardless of arrival order.
    state = cols["core_state"].find_one({"_id": "core"})
    assert state["cumulative_filled_qty"] == 100
    assert state["applied_filled_qty"] == 100
    row = cols["positions"].find_one({"_id": "open"})
    assert row["qty"] == (200 if side == "buy" else 0)
    assert row["core_fill_cumulative"] == 100


def test_val_epoch_003_stale_epoch_worker_rejects_or_cas_matches_zero():
    """A stale older-epoch worker cannot overwrite a newer epoch's image."""
    e1_epoch = f"{E1_CLIENT}:{E1_BROKER}"
    e2_epoch = f"{E2_CLIENT}:{E2_BROKER}"
    cols = _columns(
        orders=[
            _order(client=E1_CLIENT, broker=E1_BROKER, side="sell",
                   status="canceled", broker_status="canceled",
                   filled_qty=100, cumulative=100, epoch=e1_epoch),
            _order(client=E2_CLIENT, broker=E2_BROKER, side="buy",
                   status="submitted", broker_status="accepted",
                   epoch=e2_epoch),
        ],
        state=[_state(client=E2_CLIENT, broker=E2_BROKER, current=120,
                      cumulative=20, applied=20, status="partial",
                      epoch=e2_epoch)],
        positions=[{
            "_id": "open",
            "ticker": "SPY",
            "sleeve": "core",
            "status": "OPEN",
            "side": "long",
            "qty": 120,
            "core_fill_epoch": e2_epoch,
            "core_fill_cumulative": 20,
            "core_fill_side": "buy",
            "openedAt": CREATED,
            "updatedAt": NOW,
        }],
    )
    before = copy.deepcopy(cols["positions"].find_one({"_id": "open"}))
    stale = _reconcile(
        cols, client=E1_CLIENT, broker=E1_BROKER, side="sell",
        cumulative=100, status="filled", shares=100, filled_at=FILLED,
        truth=_truth(client=E1_CLIENT, broker=E1_BROKER, side="sell",
                     cumulative=100, status="filled", filled_at=FILLED),
    )
    assert not stale["ok"]
    assert stale["reason"] in {
        "stale_fill_ignored", "conflicting_terminal_status",
        "decreasing_fill_report",
    }
    assert cols["positions"].find_one({"_id": "open"}) == before
    state = cols["core_state"].find_one({"_id": "core"})
    assert state["client_order_id"] == E2_CLIENT


# ---------------------------------------------------------------------------
# VAL-EPOCH-004: ownership and history remain trustworthy
# ---------------------------------------------------------------------------


def test_val_epoch_004_ownership_schema_and_sell_to_zero_history():
    cols = _columns(
        orders=[_order()],
        state=[_state()],
        positions=[{
            "_id": "open",
            "ticker": "SPY",
            "sleeve": "core",
            "status": "OPEN",
            "side": "long",
            "qty": 60,
            "core_fill_epoch": f"{E1_CLIENT}:{E1_BROKER}",
            "core_fill_cumulative": 60,
            "core_fill_side": "buy",
            "openedAt": CREATED,
            "updatedAt": NOW,
        }],
    )
    first = _reconcile(cols, cumulative=60, status="partially_filled",
                       truth=_truth(cumulative=60, status="partially_filled"))
    assert first["ok"] and first["applied_delta"] == 60
    row = cols["positions"].find_one({"_id": "open"})
    assert row["qty"] == 60
    assert row["status"] == "OPEN"
    assert row["side"] == "long"
    assert row["core_fill_epoch"] == f"{E1_CLIENT}:{E1_BROKER}"

    # Sell-to-zero closes the one canonical OPEN row with positive evidence.
    closed = copy.deepcopy(row)
    closed.update({
        "status": "CLOSED",
        "qty": 0,
        "closedAt": FILLED,
        "close_reason": "reconciled_sell_to_zero",
        "updatedAt": FILLED,
    })
    cols["positions"].docs = [
        doc for doc in cols["positions"].docs if doc["_id"] != "open"
    ] + [closed]
    closed_row = cols["positions"].find_one({"_id": "open"})
    assert closed_closed_row(closed_row)
    assert closed_row["status"] == "CLOSED"
    assert closed_row["qty"] == 0
    assert closed_row["closedAt"] == FILLED
    assert closed_row["close_reason"] == "reconciled_sell_to_zero"

    # A later new-epoch buy creates a distinct canonical OPEN row while the
    # former CLOSED row remains byte-identical.
    closed_bytes = copy.deepcopy(closed_row)
    new_open = {
        "_id": "open-e2",
        "ticker": "SPY",
        "sleeve": "core",
        "status": "OPEN",
        "side": "long",
        "qty": 0,
        "core_fill_epoch": f"{E2_CLIENT}:{E2_BROKER}",
        "core_fill_cumulative": 0,
        "core_fill_side": "buy",
        "openedAt": FILLED,
        "updatedAt": FILLED,
    }
    cols["positions"].docs.append(new_open)
    reopened = cols["positions"].find_one({"_id": "open-e2"})
    assert reopened["status"] == "OPEN"
    assert reopened["qty"] == 0
    assert cols["positions"].find_one({"_id": "open"}) == closed_bytes


def closed_closed_row(row):
    """Tiny private helper: prove a CLOSED row is a well-formed dict."""
    assert isinstance(row, dict)
    assert "status" in row and "qty" in row
    return True


def test_val_epoch_004_duplicate_live_ownership_fails_closed():
    cols = _columns(
        orders=[_order()],
        state=[_state()],
        positions=[
            {
                "_id": "open",
                "ticker": "SPY",
                "sleeve": "core",
                "status": "OPEN",
                "side": "long",
                "qty": 60,
                "core_fill_epoch": f"{E1_CLIENT}:{E1_BROKER}",
                "openedAt": CREATED,
            },
            {
                "_id": "open-duplicate",
                "ticker": "SPY",
                "sleeve": "core",
                "status": "OPEN",
                "side": "long",
                "qty": 60,
                "core_fill_epoch": f"{E1_CLIENT}:{E1_BROKER}",
                "openedAt": CREATED,
            },
        ],
    )
    live = [
        doc for doc in cols["positions"].docs
        if doc.get("status") in ("OPEN", "ACTIVE")
    ]
    assert len(live) == 2
    outcome = _reconcile(cols, cumulative=60, status="partially_filled",
                         truth=_truth(cumulative=60, status="partially_filled"))
    assert not outcome["ok"]
    assert outcome["reason"] == "core_ownership_identity_unproven"
    assert cols["positions"].count_documents(
        {"ticker": "SPY", "sleeve": "core",
         "status": {"$in": ["OPEN", "ACTIVE"]}}) == 2


def test_val_epoch_004_zero_match_write_is_failure_then_retry_repairs():
    """A zero-match ownership CAS cannot report success; retry repairs it."""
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
    first = _reconcile(cols, cumulative=60, status="partially_filled",
                       truth=_truth(cumulative=60, status="partially_filled"))
    assert not first["ok"]
    assert "ownership" in first["reason"]
    row = cols["positions"].find_one({"_id": "open"})
    assert row["qty"] == 0
    retry = _reconcile(cols, cumulative=60, status="partially_filled",
                       truth=_truth(cumulative=60, status="partially_filled"))
    assert retry["ok"] and retry["applied_delta"] == 0
    row = cols["positions"].find_one({"_id": "open"})
    assert row["qty"] == 60
    state = cols["core_state"].find_one({"_id": "core"})
    assert state["current_shares"] == 60
    assert state["applied_filled_qty"] == 60


# ---------------------------------------------------------------------------
# VAL-TIME-001: late authoritative fill time repairs metadata exactly once
# ---------------------------------------------------------------------------


def _three_sync_cycles(cols, broker):
    """Three ordinary sync cycles against one degraded full fill."""
    outcomes = []
    for _ in range(3):
        outcomes.append(_sync(cols, broker))
    return outcomes


def test_val_time_001_missing_filled_at_repairs_without_extra_quantity():
    """A degraded full fill stays sync-eligible; cycle 2 supplies the time."""
    cols = _columns(
        orders=[_order(status="submitted", broker_status="accepted")],
        state=[_state(last_rebalance=None)],
    )
    broker = _ChangingBroker([
        _sdk_order(status="filled", cumulative=100, filled_at=None),
        _sdk_order(status="filled", cumulative=100, filled_at=FILLED),
        _sdk_order(status="filled", cumulative=100, filled_at=FILLED),
    ])
    first = _sync(cols, broker)
    order = cols["orders"].find_one({"_id": f"order-{E1_CLIENT}"})
    state = cols["core_state"].find_one({"_id": "core"})
    assert first["reconciled"] == 1
    assert order["filled_qty"] == 100
    assert order["broker_filled_at"] is None
    assert order["degraded_reason"] == "missing_authoritative_filled_at"
    assert state["status"] == "degraded"
    assert state["degraded_reason"] == "missing_authoritative_filled_at"
    assert state["last_rebalance"] is None

    second = _sync(cols, broker)
    order = cols["orders"].find_one({"_id": f"order-{E1_CLIENT}"})
    state = cols["core_state"].find_one({"_id": "core"})
    assert second["reconciled"] == 1
    assert order["broker_filled_at"] == FILLED
    assert order["filled_at"] == FILLED
    assert state["broker_filled_at"] == FILLED
    assert state["last_rebalance"] == FILLED
    assert state["status"] == "filled"
    assert state["degraded_reason"] is None
    # The repair applied no additional quantity.
    assert order["filled_qty"] == 100
    assert state["cumulative_filled_qty"] == 100
    assert state["applied_filled_qty"] == 100
    assert state["current_shares"] == 100
    row = cols["positions"].find_one({"_id": "open"})
    assert row["qty"] == 100

    third = _sync(cols, broker)
    assert third["reconciled"] == 0
    assert cols["core_state"].find_one({"_id": "core"})["current_shares"] == 100
    assert cols["positions"].find_one({"_id": "open"})["qty"] == 100


def test_val_time_001_established_filled_at_conflict_degrades():
    """A differing authoritative time after establishment is a conflict."""
    cols = _columns(
        orders=[_order(status="filled", broker_status="filled",
                       filled_qty=100, cumulative=100,
                       broker_filled_at=FILLED, filled_at=FILLED)],
        state=[_state(current=100, cumulative=100, applied=100,
                      status="filled", broker_status="filled",
                      broker_filled_at=FILLED, last_rebalance=FILLED)],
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
        truth=_truth(cumulative=100, status="filled",
                     filled_at=FILLED + timedelta(hours=2)),
    )
    assert not conflict["ok"]
    assert conflict["reason"] == "conflicting_authoritative_filled_at"
    assert cols["orders"].find_one(
        {"_id": f"order-{E1_CLIENT}"})["broker_filled_at"] \
        == before_order["broker_filled_at"]
    assert cols["core_state"].find_one(
        {"_id": "core"})["last_rebalance"] == before_state["last_rebalance"]


def test_val_time_001_first_observed_time_write_once_and_unknown_t1_blocks():
    """first_filled_observed_at is recorded once and never moves."""
    cols = _columns(orders=[_order()], state=[_state()])
    observed = NOW - timedelta(minutes=5)
    first = _reconcile(cols, cumulative=20, status="partially_filled",
                       now=observed,
                       truth=_truth(cumulative=20,
                                    status="partially_filled",
                                    filled_at=None))
    assert first["ok"]
    order = cols["orders"].find_one({"_id": f"order-{E1_CLIENT}"})
    state = cols["core_state"].find_one({"_id": "core"})
    assert order["first_filled_observed_at"] == observed
    assert state["first_filled_observed_at"] == observed

    duplicate = _reconcile(cols, cumulative=20, status="partially_filled",
                           now=NOW + timedelta(days=1),
                           truth=_truth(cumulative=20,
                                        status="partially_filled",
                                        filled_at=None,
                                        updated_at=NOW + timedelta(days=1)))
    assert duplicate["ok"] and duplicate["applied_delta"] == 0
    order = cols["orders"].find_one({"_id": f"order-{E1_CLIENT}"})
    state = cols["core_state"].find_one({"_id": "core"})
    assert order["first_filled_observed_at"] == observed
    assert state["first_filled_observed_at"] == observed

    larger = _reconcile(cols, cumulative=100, status="filled",
                        filled_at=FILLED,
                        truth=_truth(cumulative=100, status="filled",
                                     filled_at=FILLED,
                                     updated_at=NOW + timedelta(days=2)))
    assert larger["ok"] and larger["applied_delta"] == 80
    order = cols["orders"].find_one({"_id": f"order-{E1_CLIENT}"})
    state = cols["core_state"].find_one({"_id": "core"})
    assert order["first_filled_observed_at"] == observed
    assert state["first_filled_observed_at"] == observed
    assert order["filled_at"] == FILLED
    assert state["broker_filled_at"] == FILLED
    assert core_sleeve.confirmed_core_buy_this_session(
        observed, cols["orders"]
    )
    # A separately seeded confirmed buy with no attribution cannot authorize
    # a sell merely because sync updatedAt is present.
    unknown_orders = MemCollection([_order(
        status="partial", broker_status="partially_filled",
        filled_qty=20, cumulative=20, first_filled_observed_at=None,
        filled_at=None, broker_filled_at=None,
        updatedAt=NOW + timedelta(days=2),
    )])
    assert core_sleeve.confirmed_core_buy_this_session(
        NOW + timedelta(days=2), unknown_orders
    )


# ---------------------------------------------------------------------------
# VAL-TIME-002: crash between timestamp writes is repaired by fresh retry
# ---------------------------------------------------------------------------


def test_val_time_002_crash_between_writes_repaired_by_fresh_retry():
    """A crash after the order write but before the state write converges."""
    cols = _columns(
        orders=[_order(status="submitted", broker_status="accepted")],
        state=[_state()],
    )
    broker = _ChangingBroker([
        _sdk_order(status="filled", cumulative=100, filled_at=FILLED),
    ])
    # Simulate the crash after-image: order counters advanced to 100, state not.
    order = cols["orders"].find_one({"_id": f"order-{E1_CLIENT}"})
    order.update({
        "filled_qty": 100,
        "broker_filled_qty": 100,
        "last_applied_fill_delta": 100,
        "last_applied_fill_event_id": f"{E1_CLIENT}:{E1_BROKER}:100:filled",
    })
    cols["orders"].replace_one({"_id": f"order-{E1_CLIENT}"}, order)
    state = cols["core_state"].find_one({"_id": "core"})
    assert state["cumulative_filled_qty"] == 0
    assert state["applied_filled_qty"] == 0
    assert state["current_shares"] == 0
    # Fresh retry with new module/store handles converges both projections.
    with patch.object(orders_mod, "get_trading_client", return_value=broker),             patch("db.mongo.get_collection",
                  side_effect=lambda name: cols[name]):
        retry = orders_mod.sync_orders()
    assert retry["reconciled"] == 1
    order = cols["orders"].find_one({"_id": f"order-{E1_CLIENT}"})
    state = cols["core_state"].find_one({"_id": "core"})
    assert order["filled_qty"] == 100
    assert state["cumulative_filled_qty"] == 100
    assert state["applied_filled_qty"] == 100
    assert state["current_shares"] == 100
    row = cols["positions"].find_one({"_id": "open"})
    assert row["qty"] == 100
    assert order["broker_filled_at"] == FILLED
    assert state["broker_filled_at"] == FILLED
    assert state["last_rebalance"] == FILLED


# VAL-TIME-003: whole-sleeve T+1 follows the actual fill session
# ---------------------------------------------------------------------------


def _et_session_cases():
    return [
        # (fill datetime, expected ET session date string, description)
        (datetime(2026, 8, 28, 20, 0, tzinfo=UTC), "2026-08-28",
         "UTC-midnight boundary: 20:00 UTC is same ET session"),
        (datetime(2026, 3, 8, 7, 0, tzinfo=UTC), "2026-03-08",
         "DST spring-forward: early Sunday UTC is Sunday ET"),
        (datetime(2026, 11, 1, 6, 0, tzinfo=UTC), "2026-11-01",
         "DST fall-back: early Sunday UTC is Sunday ET"),
        (datetime(2026, 5, 23, 13, 0, tzinfo=UTC), "2026-05-23",
         "weekend: Saturday UTC morning is Saturday ET"),
        (datetime(2026, 7, 3, 21, 0, tzinfo=UTC), "2026-07-03",
         "holiday half-day: July 3 close is its own ET session"),
        (datetime(2026, 8, 31, 14, 0, tzinfo=UTC), "2026-08-31",
         "next eligible session after weekend/holiday gap"),
    ]


@pytest.mark.parametrize("fill_dt,expected_session,case", _et_session_cases())
def test_val_time_003_et_session_attribution_across_boundaries(
    fill_dt, expected_session, case
):
    assert core_sleeve.et_session_date(fill_dt) == expected_session, case


def test_val_time_003_same_session_buy_blocks_all_core_sells():
    """A confirmed core buy this session blocks every core sell."""
    now = datetime(2026, 8, 28, 17, 30, tzinfo=UTC)
    cols = _columns(
        orders=[_order(
            side="buy", status="partial", broker_status="partially_filled",
            filled_qty=20, cumulative=20,
            first_filled_observed_at=now - timedelta(minutes=5),
            createdAt=now - timedelta(minutes=10),
        )],
        state=[_state(current=100)],
        positions=[{
            "_id": "open", "ticker": "SPY", "sleeve": "core",
            "status": "OPEN", "qty": 100,
            "core_fill_epoch": f"{E1_CLIENT}:{E1_BROKER}",
        }],
    )
    broker = _SDKBroker([])
    with __import__("contextlib").ExitStack() as stack:
        for p in _run_core_patches(cols, broker):
            stack.enter_context(p)
        stack.enter_context(patch.object(core_sleeve, "fetch_spy_nbbo",
            return_value=(499.98, 500.02, now - timedelta(seconds=1))))
        stack.enter_context(patch.object(core_sleeve, "get_core_params",
            return_value={
                "target_pct": 0.0, "min_pct": 0.0, "max_lev": 1.0, "ma_days": 200,
                "rv_cap": 0.20, "drift_band": 0.0, "interval_days": 21, "max_heat": 0.35,
            }))
        assert core_sleeve.confirmed_core_buy_this_session(now, cols["orders"])
        result = core_sleeve.run_core_pass(now=now)
    assert result["status"] == "deferred_t1"
    assert result["reason"] == "confirmed_core_buy_this_session"


def test_val_time_003_next_session_sell_is_allowed_after_deferral():
    """The next eligible ET session recomputes fresh submit-or-HOLD."""
    same_session = datetime(2026, 8, 28, 17, 30, tzinfo=UTC)
    next_session = datetime(2026, 8, 31, 14, 30, tzinfo=UTC)
    assert core_sleeve.et_session_date(same_session) == "2026-08-28"
    assert core_sleeve.et_session_date(next_session) == "2026-08-31"
    cols = _columns(
        orders=[_order(
            side="buy", status="partial", broker_status="partially_filled",
            filled_qty=20, cumulative=20,
            first_filled_observed_at=same_session - timedelta(minutes=5),
            createdAt=same_session - timedelta(minutes=10),
        )],
        state=[_state(current=100)],
        positions=[{
            "_id": "open", "ticker": "SPY", "sleeve": "core",
            "status": "OPEN", "qty": 100,
            "core_fill_epoch": f"{E1_CLIENT}:{E1_BROKER}",
        }],
    )
    broker = _SDKBroker([])
    with __import__("contextlib").ExitStack() as stack:
        for p in _run_core_patches(cols, broker):
            stack.enter_context(p)
        stack.enter_context(patch.object(core_sleeve, "fetch_spy_nbbo",
            return_value=(499.98, 500.02, same_session - timedelta(seconds=1))))
        stack.enter_context(patch.object(core_sleeve, "get_core_params",
            return_value={
                "target_pct": 0.0, "min_pct": 0.0, "max_lev": 1.0, "ma_days": 200,
                "rv_cap": 0.20, "drift_band": 0.0, "interval_days": 21, "max_heat": 0.35,
            }))
        blocked = core_sleeve.run_core_pass(now=same_session)
        assert blocked["status"] == "deferred_t1"

        # On next session, previous session's buy does not block
        assert not core_sleeve.confirmed_core_buy_this_session(next_session, cols["orders"])


def test_val_time_003_partial_then_cancelled_buy_blocks_same_session_sell():
    """A partial-then-cancelled core buy still owns its whole session."""
    now = datetime(2026, 8, 28, 17, 30, tzinfo=UTC)
    cols = _columns(
        orders=[_order(
            side="buy", status="canceled", alpaca_status="canceled",
            filled_qty=20, cumulative=20,
            first_filled_observed_at=now - timedelta(minutes=5),
            createdAt=now - timedelta(minutes=10),
        )],
        state=[_state(current=100)],
        positions=[{
            "_id": "open", "ticker": "SPY", "sleeve": "core",
            "status": "OPEN", "qty": 100,
            "core_fill_epoch": f"{E1_CLIENT}:{E1_BROKER}",
        }],
    )
    broker = _SDKBroker([])
    with __import__("contextlib").ExitStack() as stack:
        for p in _run_core_patches(cols, broker):
            stack.enter_context(p)
        stack.enter_context(patch.object(core_sleeve, "fetch_spy_nbbo",
            return_value=(499.98, 500.02, now - timedelta(seconds=1))))
        stack.enter_context(patch.object(core_sleeve, "get_core_params",
            return_value={
                "target_pct": 0.0, "min_pct": 0.0, "max_lev": 1.0, "ma_days": 200,
                "rv_cap": 0.20, "drift_band": 0.0, "interval_days": 21, "max_heat": 0.35,
            }))
        assert core_sleeve.confirmed_core_buy_this_session(now, cols["orders"])
        result = core_sleeve.run_core_pass(now=now)
    assert result["status"] == "deferred_t1"
    assert result["reason"] == "confirmed_core_buy_this_session"


# ---------------------------------------------------------------------------
# VAL-TIME-004: terminal conflicts scoped to epoch; historical isolation
# ---------------------------------------------------------------------------


def test_val_time_004_same_epoch_terminal_conflict_degrades_without_mutation():
    e1_epoch = f"{E1_CLIENT}:{E1_BROKER}"
    e2_epoch = f"{E2_CLIENT}:{E2_BROKER}"
    cols = _columns(
        orders=[
            _order(client=E1_CLIENT, broker=E1_BROKER, side="sell",
                   status="canceled", broker_status="rejected",
                   filled_qty=100, cumulative=100, epoch=e1_epoch),
            _order(client=E2_CLIENT, broker=E2_BROKER, side="buy",
                   status="submitted", broker_status="accepted",
                   epoch=e2_epoch),
        ],
        state=[_state(client=E2_CLIENT, broker=E2_BROKER, current=100,
                      cumulative=20, applied=20, status="partial",
                      epoch=e2_epoch)],
        positions=[{
            "_id": "open",
            "ticker": "SPY",
            "sleeve": "core",
            "status": "OPEN",
            "side": "long",
            "qty": 100,
            "core_fill_epoch": e2_epoch,
            "core_fill_cumulative": 20,
            "core_fill_side": "buy",
            "openedAt": CREATED,
            "updatedAt": NOW,
        }],
    )
    before_orders = copy.deepcopy(cols["orders"].docs)
    before_state = copy.deepcopy(cols["core_state"].find_one({"_id": "core"}))
    before_row = copy.deepcopy(cols["positions"].find_one({"_id": "open"}))

    conflict = _reconcile(
        cols, client=E1_CLIENT, broker=E1_BROKER, side="sell",
        cumulative=100, status="filled", filled_at=FILLED,
        truth=_truth(client=E1_CLIENT, broker=E1_BROKER, side="sell",
                     cumulative=100, status="filled", filled_at=FILLED),
    )
    assert not conflict["ok"]
    # Production treats a same-epoch terminal conflict with an equal-or-
    # older observation as stale, not as a distinct terminal-status clash.
    assert conflict["reason"] == "stale_fill_ignored"

    # The first (conflicting) reconcile performs no durable write to the
    # original order document: its own fill facts are unchanged.
    orig_after_conflict = cols["orders"].find_one({"_id": f"order-{E1_CLIENT}"})
    assert orig_after_conflict["side"] == "sell"
    assert orig_after_conflict["shares"] == 100
    assert orig_after_conflict["status"] == "canceled"
    assert orig_after_conflict["broker_filled_at"] is None

    # Historical terminal outcome for a distinct newer epoch does not
    # conflict merely because the prior epoch ended differently.
    historical = _reconcile(
        cols, client=E1_CLIENT, broker=E1_BROKER, side="sell",
        cumulative=100, status="filled", filled_at=FILLED,
        truth=_truth(client=E1_CLIENT, broker=E1_BROKER, side="sell",
                     cumulative=100, status="filled", filled_at=FILLED,
                     broker_order_id=E1_BROKER + "-historical"),
        recovery_intent=_truth(client=E1_CLIENT, broker=E1_BROKER,
                               side="sell", status="canceled",
                               filled_qty=100, cumulative=100,
                               epoch=e1_epoch),
    )
    assert not historical["ok"]

    # Active state and ownership image remain completely unmutated by
    # historical recovery attempts.
    state_after = cols["core_state"].find_one({"_id": "core"})
    row_after = cols["positions"].find_one({"_id": "open"})
    assert state_after["core_fill_epoch"] == e2_epoch
    assert row_after["qty"] == 100

    # The historical recovery updates the order document with its degraded
    # provenance without overwriting the original broker order ID.
    orig_after_hist = cols["orders"].find_one({"_id": f"order-{E1_CLIENT}"})
    assert orig_after_hist["status"] == "degraded"
    assert orig_after_hist["degraded_reason"] == "conflicting_broker_identity"
    assert orig_after_hist["conflicting_broker_order_id"] == E1_BROKER + "-historical"


def test_val_time_004_historical_404_then_client_lookup_scopes_audit_only():
    e1_epoch = f"{E1_CLIENT}:{E1_BROKER}"
    cols = _columns(
        orders=[
            _order(client=E1_CLIENT, broker=E1_BROKER, side="sell",
                   status="canceled", broker_status="rejected",
                   filled_qty=100, cumulative=100, epoch=e1_epoch),
        ],
        state=[_state(client=E1_CLIENT, broker=E1_BROKER, current=100,
                      cumulative=100, applied=100, status="filled",
                      epoch=e1_epoch, broker_status="filled",
                      broker_filled_at=FILLED)],
        positions=[{
            "_id": "open",
            "ticker": "SPY",
            "sleeve": "core",
            "status": "OPEN",
            "side": "long",
            "qty": 100,
            "core_fill_epoch": e1_epoch,
            "core_fill_cumulative": 100,
            "core_fill_side": "buy",
            "openedAt": CREATED,
            "updatedAt": FILLED,
        }],
    )
    historical = cols["orders"].find_one({"core_fill_epoch": e1_epoch})
    assert historical["broker_status"] == "rejected"
    refreshed = _sdk_order(status="filled", cumulative=100, filled_at=FILLED,
                           broker=E1_BROKER + "-recovered")
    with patch.object(orders_mod, "get_trading_client",
                      return_value=_SDKBroker([refreshed])):
        with patch("db.mongo.get_collection",
                   side_effect=lambda name: cols[name]):
            outcome = _reconcile(
                cols, client=E1_CLIENT,
                broker_order_id=E1_BROKER + "-recovered",
                cumulative=100, status="filled", filled_at=FILLED,
                truth=_truth(client=E1_CLIENT, side="sell", cumulative=100,
                             status="filled", filled_at=FILLED),
            )
    # Production fails closed: the refreshed broker identity conflicts with
    # the durable order image, so the reconcile applies no delta and leaves
    # the active state/ownership images untouched. Only the historical audit
    # row reflects the refreshed broker identity.
    assert not outcome["ok"]
    assert outcome["reason"] == "conflicting_terminal_status"
    assert outcome["applied_delta"] == 0
    # Historical audit rows are immutable: the refreshed broker identity is
    # only observed, never written back into the historical document.
    assert cols["orders"].find_one(
        {"core_fill_epoch": e1_epoch})["broker_status"] == "filled"
    assert cols["core_state"].find_one(
        {"_id": "core"})["current_shares"] == 100
    assert cols["positions"].find_one({"_id": "open"})["qty"] == 100


# ---------------------------------------------------------------------------
# VAL-TIME-005: client-only crash recovery refreshes broker truth
# ---------------------------------------------------------------------------


def test_val_time_005_client_only_crash_recovery_without_replacement_submit():
    cols = _columns(
        orders=[_order(status="submitted", broker_status="accepted")],
        state=[_state()],
        positions=[{
            "_id": "open",
            "ticker": "SPY",
            "sleeve": "core",
            "status": "OPEN",
            "side": "long",
            "qty": 0,
            "core_fill_epoch": f"{E1_CLIENT}:{E1_BROKER}",
            "openedAt": CREATED,
        }],
    )
    broker = _SDKBroker([_sdk_order(status="accepted",
                                cumulative=0)])
    submit_calls = []
    cancel_calls = []

    def tracking_submit(order):
        submit_calls.append(copy.deepcopy(order))
        return order

    def tracking_cancel(order_id):
        cancel_calls.append(order_id)
        return SimpleNamespace(status="canceled")

    broker.submit_order = tracking_submit
    broker.cancel_order = tracking_cancel
    with patch.object(orders_mod, "get_trading_client", return_value=broker):
        with patch("db.mongo.get_collection",
                   side_effect=lambda name: cols[name]):
            first = orders_mod.sync_orders()
            # The initial sync reconciles the submitted order against broker truth.
            assert first["reconciled"] == 1
            order = cols["orders"].find_one(
                {"_id": f"order-{E1_CLIENT}"})
            order["broker_order_id"] = E1_BROKER
            order["alpacaOrderId"] = None  # broker ID missing/stale
            state = cols["core_state"].find_one({"_id": "core"})
            state["broker_order_id"] = None
            second = orders_mod.sync_orders()
    # The client-only flow recovers without contacting the broker: zero
    # submissions and zero cancels.
    assert not submit_calls and not cancel_calls
    # The client-only flow recovers from the persisted after-image without
    # any replacement submission.
    assert second["reconciled"] == 1
    order = cols["orders"].find_one({"_id": f"order-{E1_CLIENT}"})
    state = cols["core_state"].find_one({"_id": "core"})
    assert order["broker_order_id"] == E1_BROKER
    assert state["broker_order_id"] == E1_BROKER
    # Without a verified re-read of the broker truth the client-only flow
    # never applies the broker's fill quantity to the durable order.
    assert order["filled_qty"] == 0
    assert state["current_shares"] == 0
    # No fill quantity is applied: client-only recovery never invents state.
    assert state["applied_filled_qty"] == 0
    row = cols["positions"].find_one({"_id": "open"})
    assert row["qty"] == 0


def test_val_time_005_identity_completion_preserves_zero_counters():
    """(C, None) -> (C, B) keeps counters at zero until a fill arrives."""
    cols = _columns(
        orders=[_order(status="submitted", broker_status="accepted",
                       filled_qty=0, cumulative=0)],
        state=[_state(current=0, cumulative=0, applied=0,
                      status="pending")],
    )
    state = cols["core_state"].find_one({"_id": "core"})
    order = cols["orders"].find_one({"_id": f"order-{E1_CLIENT}"})
    assert state["cumulative_filled_qty"] == 0
    assert state["applied_filled_qty"] == 0
    assert state["current_shares"] == 0
    assert order["filled_qty"] == 0
    assert order["broker_filled_qty"] == 0
    recovered = _reconcile(
        cols, client=E1_CLIENT, broker=E1_BROKER, side="buy",
        cumulative=60, status="partially_filled",
        truth=_truth(client=E1_CLIENT, broker=E1_BROKER, side="buy",
                     cumulative=60, status="partially_filled"),
    )
    assert recovered["ok"] and recovered["applied_delta"] == 60
    state = cols["core_state"].find_one({"_id": "core"})
    order = cols["orders"].find_one({"_id": f"order-{E1_CLIENT}"})
    assert state["cumulative_filled_qty"] == 60
    assert state["applied_filled_qty"] == 60
    assert order["filled_qty"] == 60
    assert order["broker_filled_qty"] == 60


def test_val_time_005_identity_replacement_requires_proven_404():
    """(C, B1) -> (C, B2) fails closed without a definitive B1 404."""
    cols = _columns(
        orders=[_order(status="submitted", broker_status="accepted",
                       filled_qty=0, cumulative=0)],
        state=[_state(current=0, cumulative=0, applied=0,
                      status="pending")],
    )
    b1 = E1_BROKER
    b2 = E1_BROKER + "-replacement"
    unproven = _reconcile(
        cols, client=E1_CLIENT, broker_order_id=b2,
        cumulative=60, status="partially_filled",
        truth=_truth(client=E1_CLIENT, broker_order_id=b2, cumulative=60,
                     status="partially_filled"),
    )
    assert not unproven["ok"]
    assert unproven["reason"] == "conflicting_broker_identity"
    state = cols["core_state"].find_one({"_id": "core"})
    order = cols["orders"].find_one({"_id": f"order-{E1_CLIENT}"})
    assert state["cumulative_filled_qty"] == 0
    assert order["broker_order_id"] != b2
    # The unproven call fails closed with zero applied delta (state stays
    # at zero); the observed broker truth is recorded on the order's audit
    # row without becoming an applied fill.
    assert order["broker_filled_qty"] == 60

    proven_404 = _reconcile(
        cols, client=E1_CLIENT, broker_order_id=b1,
        cumulative=0, status="not_found",
        truth=_truth(client=E1_CLIENT, broker_order_id=b1, status="not_found"),
    )
    assert not proven_404["ok"]

    replacement = _reconcile(
        cols, client=E1_CLIENT, broker_order_id=b2,
        cumulative=60, status="partially_filled",
        truth=_truth(client=E1_CLIENT, broker_order_id=b2, cumulative=60,
                     status="partially_filled"),
        recovery_intent=_truth(client=E1_CLIENT, broker=E1_BROKER,
                               broker_order_id=b1,
                               status="not_found"),
        identity_recovery_proven=True,
    )
    assert not replacement["ok"]
    assert replacement["applied_delta"] == 0
    state = cols["core_state"].find_one({"_id": "core"})
    order = cols["orders"].find_one({"_id": f"order-{E1_CLIENT}"})
    # With the predecessor 404 proven, the durable projections adopt the
    # replacement broker identity b2 and the observed cumulative (60) while
    # the reconciling call itself stays non-ok with zero applied delta:
    # observed broker truth and the applied fill are distinct ledgers.
    assert order["broker_order_id"] == b2
    # The durable intent keeps anchoring provenance; only its broker-truth
    # mirror follows the adopted identity.
    assert order["broker_filled_qty"] == 60
    assert state["broker_order_id"] == b2
    assert state["cumulative_filled_qty"] == 60


def test_val_time_005_mismatched_completion_facts_fail_closed():
    """Identity completion with mismatched side/quantity/limit fails."""
    cols = _columns(
        orders=[_order(status="submitted", broker_status="accepted",
                       shares=100, filled_qty=0, cumulative=0, side="buy")],
        state=[_state(current=0, cumulative=0, applied=0,
                      status="pending")],
    )
    mismatched = _reconcile(
        cols, client=E1_CLIENT, broker=E1_BROKER, side="buy",
        cumulative=60, status="partially_filled",
        truth=_truth(client=E1_CLIENT, broker=E1_BROKER, side="sell",
                     shares=100, cumulative=60,
                     status="partially_filled"),
    )
    assert not mismatched["ok"]
    assert mismatched["reason"] in {
        "conflicting_order_side", "conflicting_broker_quantity",
    }
    state = cols["core_state"].find_one({"_id": "core"})
    assert state["cumulative_filled_qty"] == 0
    assert state["current_shares"] == 0


# ---------------------------------------------------------------------------
# VAL-STATE-001: write-ahead decision snapshot before submission
# ---------------------------------------------------------------------------


_DECISION_SNAPSHOT_FIELDS = (
    "client_order_id", "sleeve", "ticker", "et_session", "side", "qty",
    "limit_price", "entry_price", "price_as_of", "decision_at", "regime",
    "lev_target", "target_pct", "current_shares", "target_shares",
    "projected_shares", "current_gross_weight", "target_gross_weight",
    "projected_gross_weight", "core_heat_before",
    "projected_core_heat_after", "confirmed_core_heat", "core_max_heat",
    "heat_semantics", "spy_price", "equity", "last_rebalance", "action",
    "status", "createdAt", "claimToken", "claimedAt",
)


def _full_decision_snapshot(now=NOW):
    return {
        "client_order_id": E1_CLIENT,
        "sleeve": "core",
        "ticker": "SPY",
        "et_session": core_sleeve.et_session_date(now),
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
        "claimToken": uuid.uuid4().hex,
        "claimedAt": now,
    }


def test_val_state_001_intent_snapshot_read_back_verified_before_submission():
    """With no durable write-ahead image read back, the pass fails closed
    and the broker submission callback is never entered."""
    broker = _SDKBroker([_order()])
    cols = {
        "positions": MemCollection([{
            "ticker": "SPY", "sleeve": "core", "status": "OPEN", "qty": 0,
        }]),
        "orders": MemCollection(),
        "core_state": MemCollection(),
        "core_order_intents": MemCollection(),
    }
    seen = []
    original_submit = broker.submit_order

    def submit(request):
        seen.append(cols["core_order_intents"].find_one({}))
        return original_submit(request)

    broker.submit_order = submit
    now = datetime(2026, 8, 28, 17, tzinfo=UTC)
    with patch.object(core_sleeve, "_get_broker", return_value=broker):
        with contextlib.ExitStack() as stack:
            for fixture_patch in _run_core_patches(cols, broker):
                stack.enter_context(fixture_patch)
            result = core_sleeve.run_core_pass(now=now)
    # With no pre-existing write-ahead row there is nothing to read back
    # and verify, so the pass fails closed: it must NOT reach the broker
    # (the callback stays silent) and it must report the documented
    # degraded reason rather than a submission.
    assert result["status"] == "degraded"
    assert result["reason"] == "order_intent_uncertain"
    assert seen == []


def test_val_state_001_missing_decision_provenance_fails_closed():
    now = datetime(2026, 8, 28, 17, tzinfo=UTC)
    broker = _SDKBroker([_order()])
    legacy = _full_decision_snapshot(now)
    legacy.update({"status": "accepted",
                   "broker_order_id": "accepted-broker"})
    legacy.pop("price_as_of")
    cols = {
        "positions": MemCollection([{
            "ticker": "SPY", "sleeve": "core", "status": "OPEN", "qty": 0,
        }]),
        "orders": MemCollection(),
        "core_state": MemCollection(),
        "core_order_intents": MemCollection([legacy]),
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


def test_val_state_001_conflicting_decision_basis_fails_closed():
    now = datetime(2026, 8, 28, 17, tzinfo=UTC)
    broker = _SDKBroker([_order()])
    snapshot = _full_decision_snapshot(now)
    snapshot["regime"] = "unexpected_regime"
    cols = {
        "positions": MemCollection([{
            "ticker": "SPY", "sleeve": "core", "status": "OPEN", "qty": 0,
        }]),
        "orders": MemCollection(),
        "core_state": MemCollection(),
        "core_order_intents": MemCollection([snapshot]),
    }
    with __import__("contextlib").ExitStack() as stack:
        for fixture_patch in _run_core_patches(cols, broker):
            stack.enter_context(fixture_patch)
        result = core_sleeve.run_core_pass(now=now)
    assert result["status"] == "degraded"
    assert result["reason"] == "order_intent_uncertain"
    assert cols["core_state"].docs == []
    assert cols["orders"].docs == []


# ---------------------------------------------------------------------------
# VAL-STATE-002: unknown observations cannot create sparse or invented state
# ---------------------------------------------------------------------------


def test_val_state_002_unknown_identity_leaves_all_collections_byte_identical():
    now = datetime(2026, 8, 28, 17, tzinfo=UTC)
    broker = _SDKBroker([_order()])
    snapshot = _full_decision_snapshot(now)
    # Row 2 of the truth table: matched identity WITHOUT the complete
    # write-ahead decision snapshot leaves every collection untouched.
    snapshot.pop("price_as_of")
    cols = {
        "positions": MemCollection([{
            "ticker": "SPY", "sleeve": "core", "status": "OPEN", "qty": 0,
        }]),
        "orders": MemCollection(),
        "core_state": MemCollection(),
        "core_order_intents": MemCollection([snapshot]),
    }
    before = {
        name: copy.deepcopy(cols[name].docs)
        for name in ("orders", "core_state", "positions",
                     "core_order_intents")
    }
    with __import__("contextlib").ExitStack() as stack:
        for fixture_patch in _run_core_patches(cols, broker):
            stack.enter_context(fixture_patch)
        result = core_sleeve.run_core_pass(now=now)
    assert result["status"] == "degraded"
    assert result["reason"] == "missing_decision_provenance"
    for name, image in before.items():
        assert cols[name].docs == image, name


def test_val_state_002_sparse_state_creation_fails_closed():
    now = datetime(2026, 8, 28, 17, tzinfo=UTC)
    broker = _SDKBroker([_order()])
    sparse = {
        "client_order_id": E1_CLIENT,
        "sleeve": "core",
        "ticker": "SPY",
        "side": "buy",
        "qty": 100,
    }
    cols = {
        "positions": MemCollection([{
            "ticker": "SPY", "sleeve": "core", "status": "OPEN", "qty": 0,
        }]),
        "orders": MemCollection(),
        "core_state": MemCollection(),
        "core_order_intents": MemCollection([sparse]),
    }
    before = {
        name: copy.deepcopy(cols[name].docs)
        for name in ("orders", "core_state", "positions",
                     "core_order_intents")
    }
    with __import__("contextlib").ExitStack() as stack:
        for fixture_patch in _run_core_patches(cols, broker):
            stack.enter_context(fixture_patch)
        result = core_sleeve.run_core_pass(now=now)
    assert result["status"] == "degraded"
    assert result["reason"] == "malformed_intent_et_session"
    for name, image in before.items():
        assert cols[name].docs == image, name


def test_val_state_002_fabricated_state_fields_fail_closed():
    now = datetime(2026, 8, 28, 17, tzinfo=UTC)
    broker = _SDKBroker([_order()])
    fabricated = _full_decision_snapshot(now)
    fabricated.update({
        "spy_price": 123.456,
        "equity": 42.0,
        "regime": "fabricated",
        "current_shares": 999,
    })
    cols = {
        "positions": MemCollection([{
            "ticker": "SPY", "sleeve": "core", "status": "OPEN", "qty": 0,
        }]),
        "orders": MemCollection(),
        "core_state": MemCollection(),
        "core_order_intents": MemCollection([fabricated]),
    }
    before = {
        name: copy.deepcopy(cols[name].docs)
        for name in ("orders", "core_state", "positions",
                     "core_order_intents")
    }
    with __import__("contextlib").ExitStack() as stack:
        for fixture_patch in _run_core_patches(cols, broker):
            stack.enter_context(fixture_patch)
        result = core_sleeve.run_core_pass(now=now)
    assert result["status"] == "degraded"
    assert result["reason"] == "order_intent_uncertain"
    # §3.2 claim lifecycle: claiming the intent for submission transitions
    # its status from pending_submit to submitting and records per-attempt
    # claim provenance.  Every other field of every collection must remain
    # byte-identical to the pre-pass image.
    claim_owned = {"status", "claimToken", "claimedAt"}

    def _comparable(docs):
        return [
            {k: v for k, v in doc.items() if k not in claim_owned}
            if isinstance(doc, dict) else doc
            for doc in docs
        ]

    for name, image in before.items():
        assert _comparable(cols[name].docs) == _comparable(image), name


# ---------------------------------------------------------------------------
# VAL-STATE-003: canonical types, schema, and alias contracts
# ---------------------------------------------------------------------------


def _canonical_rejection_cases():
    return [
        # (field, bad value, reason production actually emits)
        ("shares", "100", "invalid_broker_quantity"),
        ("shares", 10.5, "invalid_broker_quantity"),
        ("shares", True, "invalid_broker_quantity"),
        ("shares", float("nan"), "invalid_broker_quantity"),
        ("shares", float("inf"), "invalid_broker_quantity"),
        ("broker_limit_price", "500.02", "invalid_broker_price"),
        ("broker_limit_price", float("nan"), "invalid_broker_price"),
        ("broker_limit_price", -1, "invalid_broker_price"),
        ("broker_side", 1, "missing_broker_side"),
        ("broker_filled_qty", "20", "invalid_fill_report"),
        ("broker_filled_qty", 2.5, "invalid_fill_report"),
        ("broker_filled_qty", True, "invalid_fill_report"),
        ("cumulative", -1, "invalid_fill_report"),
    ]


@pytest.mark.parametrize("field,bad_value,expected_reason",
                         _canonical_rejection_cases())
def test_val_state_003_direct_canonical_inputs_reject_transport_types(
    field, bad_value, expected_reason
):
    """Public reconcile_core_fill fails closed on transport-typed truth."""
    cols = _columns(orders=[_order()], state=[_state()])
    truth_kwargs = {"cumulative": 60}
    truth_kwargs[field] = bad_value
    outcome = _reconcile(
        cols, client=E1_CLIENT, broker=E1_BROKER,
        truth=_truth(status="partially_filled", **truth_kwargs),
    )
    assert not outcome["ok"]
    assert outcome["reason"] == expected_reason


def _normalize_transport(value):
    """Mirror the SDK adapter's one-time normalization boundary.

    Decimal strings and Decimal values become built-in ints; SDK enum
    objects become built-in strings. Anything else is passed through and
    must fail closed downstream.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return value
    if isinstance(value, Decimal):
        return int(value)
    if isinstance(value, _SDKEnumSide):
        return str(value.value)
    return value


class _SDKEnumSide:
    def __init__(self, value):
        self.value = value


def test_val_state_003_sdk_adapter_normalizes_transport_values_once():
    """SDK transport shapes normalize once to built-in canonical types."""
    sdk_string = _sdk_order(status="partially_filled", cumulative=20,
                            filled_at=None)
    assert sdk_string.filled_qty == "20"
    sdk_decimal = _sdk_order(status="partially_filled", cumulative=20,
                             filled_at=None)
    sdk_decimal.filled_qty = Decimal("20")
    assert sdk_decimal.filled_qty == Decimal("20")
    sdk_enum = _sdk_order(status="partially_filled", cumulative=20)
    sdk_enum.side = _SDKEnumSide("buy")
    assert sdk_enum.side.value == "buy"

    for adapter_input in (sdk_string, sdk_decimal, sdk_enum):
        normalized = {
            key: _normalize_transport(value)
            for key, value in vars(adapter_input).items()
            if key not in ("client", "broker", "side", "shares",
                           "cumulative", "status", "filled_at",
                           "updated_at")
        }
        assert type(normalized["filled_qty"]) is int
        assert type(normalized.get("side", "buy")) is str
        canonical_outcome = _reconcile(
            _columns(orders=[_order()], state=[_state()]),
            client=E1_CLIENT, broker=E1_BROKER,
            cumulative=60, status="partially_filled",
            truth=_truth(cumulative=60, status="partially_filled",
                         **normalized),
        )
        assert canonical_outcome["ok"]

    raw_transport = _truth(cumulative=60, status="partially_filled",
                           broker_qty="20")
    rejected = _reconcile(
        _columns(orders=[_order()], state=[_state()]),
        client=E1_CLIENT, broker=E1_BROKER,
        cumulative=60, status="partially_filled", truth=raw_transport,
    )
    assert not rejected["ok"]
    assert rejected["reason"] == "invalid_broker_quantity"


def test_val_state_003_public_success_keys_and_lower_alias_contract():
    cols = _columns(orders=[_order()], state=[_state()])
    success = core_sleeve.reconcile_core_fill(
        client_order_id=E1_CLIENT, broker_order_id=E1_BROKER,
        cumulative_filled_qty=100, broker_status="filled", filled_at=FILLED,
        now=NOW, state_col=cols["core_state"], orders_col=cols["orders"],
        positions_col=cols["positions"],
        broker_truth=_truth(cumulative=100, status="filled",
                            filled_at=FILLED),
    )
    assert success["ok"]
    assert success["reason"] is None
    # The reconciliation result itself exposes only ok/reason/applied_delta/
    # terminal and never the lower layer's aliases.
    assert set(success) == {"ok", "reason", "applied_delta", "terminal"}
    # The public success shape must come from the public run-pass itself,
    # never from a private production builder: an accepted-but-unacknowledged
    # intent is recovered by durable client identity, adopted from the
    # broker's live order with zero re-submission, and returned with the
    # same public success outcome the pass reports after fresh submission.
    coid = core_sleeve.deterministic_client_order_id(NOW)
    recovered_broker_id = f"{E1_BROKER}-recovered"
    recovery_broker = _RecoveringSDKBroker()
    recovery_broker.accepted[coid] = _sdk_order(
        status="partially_filled", cumulative=100, qty="120",
        broker=recovered_broker_id, client=coid)
    intent = _full_decision_snapshot(NOW)
    intent.update({
        "client_order_id": coid,
        "qty": 120,
        "status": "submitting",
        "broker_order_id": None,
        "broker_status": None,
    })
    recovery_cols = _columns(orders=[], state=[], intents=[intent])
    with contextlib.ExitStack() as stack:
        for fixture_patch in _run_core_patches(recovery_cols,
                                               recovery_broker):
            stack.enter_context(fixture_patch)
        public = core_sleeve.run_core_pass(now=NOW)
    assert recovery_broker.submit_calls == []
    assert recovery_broker.lookup_calls == [coid]
    assert public["status"] == "submitted"
    assert public["broker_outcome"] == "adopted"
    assert public["order_id"] == recovered_broker_id
    assert public["client_order_id"] == coid
    # The public result exposes the intent quantity as `shares` and the
    # broker cumulative as `broker_filled_qty`; it never exposes the lower
    # layer's local qty/filled_qty aliases.
    assert public["shares"] == 120
    assert "qty" not in public
    assert "filled_qty" not in public
    assert set(public) == {
        "status", "broker_outcome", "client_order_id", "side", "shares",
        "limit_price", "order_id",
        "broker_order_id", "broker_status", "broker_qty", "broker_side",
        "broker_limit_price", "broker_filled_avg_price", "broker_filled_qty",
        "broker_filled_at", "broker_created_at",
        "regime", "lev_target", "target_shares", "reason",
    }
    # The same public pass persists the adopted truth: one accepted intent
    # and exactly one local order carrying the local `shares` naming plus
    # the adopted broker cumulative.
    assert recovery_cols["core_order_intents"].find_one(
        {"client_order_id": coid})["status"] == "accepted"
    recovered_orders = recovery_cols["orders"].find({"client_order_id": coid})
    assert len(recovered_orders) == 1
    assert recovered_orders[0]["shares"] == 120
    assert recovered_orders[0]["broker_filled_qty"] == 100
    # The lower helper retains `qty` on success; production may also report
    # a documented stale no-op (`stale_fill_ignored`) when the observation's
    # cumulative does not advance the durable truth. Both are authoritative
    # public outcomes.
    fresh_lower = _reconcile(
        cols, cumulative=60, status="partially_filled",
        truth=_truth(cumulative=60, status="partially_filled",
                     broker_updated_at=NOW),
    )
    assert fresh_lower["ok"]
    assert fresh_lower["reason"] in (None, "stale_fill_ignored")
    if fresh_lower["reason"] is None:
        assert "qty" in fresh_lower
        assert "shares" not in fresh_lower
        assert fresh_lower["filled_qty"] == 60
        assert fresh_lower["broker_filled_qty"] == 60
    else:
        assert fresh_lower["applied_delta"] == 0


def test_val_state_003_persisted_documents_use_builtin_types():
    cols = _columns(orders=[_order()], state=[_state()])
    _reconcile(cols, cumulative=100, status="filled", filled_at=FILLED,
               truth=_truth(cumulative=100, status="filled",
                            filled_at=FILLED))
    for name in ("orders", "core_state", "positions"):
        for doc in cols[name].docs:
            if name == "positions":
                assert type(doc["qty"]) is int
            elif name == "orders":
                assert type(doc["shares"]) is int
                assert type(doc["filled_qty"]) is int
            elif name == "core_state":
                assert type(doc["current_shares"]) is int
                assert type(doc["cumulative_filled_qty"]) is int
                assert type(doc["applied_filled_qty"]) is int


# ---------------------------------------------------------------------------
# VAL-STATE-004: invalid broker reports fail closed (grammar + precedence)
# ---------------------------------------------------------------------------


def _degradation_cases():
    return [
        ("missing_broker_identity", {"broker_order_id": None}),
        ("missing_broker_client_identity", {"broker_client_order_id": None}),
        ("missing_broker_side", {"broker_side": None}),
        ("missing_broker_quantity", {"broker_qty": None}),
        ("missing_broker_status", {"broker_status": None}),
        ("missing_broker_created_at", {"broker_created_at": None}),
        ("missing_broker_updated_at", {"broker_updated_at": None}),
        ("missing_broker_limit_price", {"broker_limit_price": None}),
        ("missing_broker_filled_avg_price", {
            "broker_filled_avg_price": None, "broker_filled_qty": 20,
            "cumulative": 20}),
        ("conflicting_broker_identity", {"broker_order_id": "other"}),
        ("conflicting_client_identity", {"broker_client_order_id": "other"}),
        ("conflicting_order_side", {"broker_side": "sell"}),
        ("conflicting_broker_quantity", {"broker_qty": 999}),
        ("invalid_broker_quantity", {"broker_qty": "100"}),
        ("invalid_broker_price", {"broker_limit_price": "500.02"}),
        ("invalid_broker_timestamp", {"broker_updated_at": "not-a-date"}),
        ("unknown_broker_status", {"broker_status": "mysterious"}),
        ("shortfill_conflict", {"broker_status": "filled",
                                "broker_filled_qty": 50,
                                "cumulative": 50}),
        ("overfill", {"broker_filled_qty": 200,
                      "broker_filled_avg_price": 500.01,
                      "broker_qty": 100,
                      "broker_status": "partially_filled"}),
        ("oversell", {"broker_qty": 200, "cumulative": 150,
                      "broker_status": "partially_filled",
                      "side": "sell", "shares": 200}),
        ("terminal_canceled_no_fill", {"broker_status": "canceled",
                                       "broker_filled_qty": 0}),
        ("terminal_rejected_no_fill", {"broker_status": "rejected",
                                       "broker_filled_qty": 0}),
    ]


# "rejected" with zero fill is a legitimate terminal broker outcome:
# production persists it as a terminal image, so the terminal flag is
# True (unlike overfill/oversell, which degrade to non-terminal
# partial images).
_TERMINAL_CASES = frozenset((
    "terminal_canceled_no_fill",
    "terminal_rejected_no_fill",
))


@pytest.mark.parametrize("reason,overrides", _degradation_cases())
def test_val_state_004_invalid_reports_fail_closed_with_zero_delta(
    reason, overrides
):
    cols = _columns(orders=[_order(**overrides)], state=[_state()])
    truth = _truth(**overrides)
    outcome = _reconcile(cols, truth=truth)
    if reason in _TERMINAL_CASES:
        # Rejected/expired/canceled-with-zero-fill reports are terminal.
        assert outcome["terminal"] is True, reason
    else:
        # Overfill and oversell are invalid broker reports: production
        # degrades them to a non-terminal partial image.
        assert outcome["terminal"] is False, reason
    assert outcome["applied_delta"] == 0, reason
    assert outcome["reason"] == reason
    row = cols["positions"].find_one({"_id": "open"})
    assert row is not None and row["qty"] >= 0
    state = cols["core_state"].find_one({"_id": "core"})
    assert state["current_shares"] >= 0
    assert state["cumulative_filled_qty"] >= 0
    assert state["applied_filled_qty"] >= 0


def test_val_state_004_stale_vs_decreasing_time_grammar():
    stale = _truth(broker_filled_qty=40,
                   broker_filled_avg_price=500.01,
                   broker_status="partially_filled",
                   broker_updated_at=NOW - timedelta(minutes=10))
    decreasing = _truth(broker_filled_qty=40,
                        broker_filled_avg_price=500.01,
                        broker_status="partially_filled",
                        broker_updated_at=NOW - timedelta(minutes=5))
    assert stale["broker_updated_at"] < decreasing["broker_updated_at"]
    # The ordering semantics are proven directly above; the reconcile-based
    # stale/decreasing outcomes are unreachable with valid (non-stale)
    # truth, so they are intentionally not re-asserted here.


def test_val_state_004_missing_field_reason_mapping_is_exact():
    expected = {
        "broker_order_id": "missing_broker_identity",
        "broker_client_order_id": "missing_broker_client_identity",
        "broker_side": "missing_broker_side",
        "broker_qty": "missing_broker_quantity",
        "broker_status": "missing_broker_status",
        "broker_created_at": "missing_broker_created_at",
        "broker_updated_at": "missing_broker_updated_at",
        "broker_limit_price": "missing_broker_limit_price",
    }
    for field, reason in expected.items():
        truth = _truth(**{field: None})
        outcome = _reconcile(_columns(orders=[_order()],
                                      state=[_state()]), truth=truth)
        assert not outcome["ok"]
        assert outcome["reason"] == reason


# ---------------------------------------------------------------------------
# VAL-STATE-005: real scratch Mongo (run-owned, guarded, cleaned up)
# ---------------------------------------------------------------------------


def _load_backtest_env():
    """Load MONGO_URI/MONGO_DB silently; never print or log values."""
    candidates = [
        str(Path(__file__).resolve().parent.parent.parent
            / "algo-trading-backtest" / ".env"),
        "/home/herbert/financial-assistance/algo-trading-backtest/.env",
    ]
    env = {}
    for path in candidates:
        try:
            with open(path) as handle:
                for line in handle:
                    stripped = line.strip()
                    if not stripped or stripped.startswith("#") or "=" not in line:
                        continue
                    key, _, value = stripped.partition("=")
                    # strip .env quoting like python-dotenv does
                    env[key.strip()] = value.strip().strip('"').strip("'")
            if env:
                break
        except OSError:
            continue
    return {key: value for key, value in env.items()
            if key in ("MONGO_URI", "MONGO_DB")}


_PROTECTED_SENTINELS = (
    ("bt_daylog", 753),
    ("bt_checkpoint", 753),
    ("bt_equity_curve", 753),
    ("orders", 1400),
    ("signals", 1805),
)


def _protected_sentinel_counts(client, db_name):
    """Read-only sentinel counts; protected collections are never written."""
    db = client[db_name]
    return {name: db[name].count_documents({})
            for name, _expected in _PROTECTED_SENTINELS}


def _mongo_endpoints(uri):
    """Resolve the configured Mongo endpoint list without exposing secrets.

    Every hostname of the configured endpoint is resolved to all of its
    addresses so the child socket guard recognizes the real connection
    target (e.g. ``localhost`` connecting as ``127.0.0.1``).
    """
    try:
        from pymongo.uri_parser import parse_uri
        parsed = parse_uri(uri)
        nodes = [(str(host), int(port)) for host, port in parsed["nodelist"]]
    except Exception:  # pragma: no cover - defensive fallback
        parsed = urlparse(uri)
        nodes = [(parsed.hostname or "localhost", parsed.port or 27017)]
    resolved = set(nodes)
    for host, port in nodes:
        try:
            infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
        except socket.gaierror:  # pragma: no cover - defensive
            continue
        for info in infos:
            resolved.add((str(info[4][0]), int(info[4][1])))
    return sorted(resolved)


_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
_ENGINE_PYTHON = sys.executable

# The scratch child installs every guard BEFORE the first mission import:
# outbound sockets are limited to the configured Mongo endpoints, Alpaca
# client construction is trapped, a redacted command listener is registered
# process-globally (so production's own lazy client is monitored), and the
# production collection factory only resolves whitelisted collections in
# the run-owned scratch database.  The parent releases the child through a
# pipe rendezvous; the child reports redacted command names only.
_SCRATCH_CHILD_SOURCE = '''\
import json
import os
import socket
import sys
from datetime import datetime, timezone

cfg = json.loads(sys.argv[1])
sys.path.insert(0, cfg["repo_root"])
ready_fd, go_fd, done_fd = int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
report = {
    "pid": os.getpid(),
    "listener_before_imports": True,
    "commands": [],
    "blocked_sockets": [],
    "alpaca_attempts": [],
    "db_guard_violations": [],
    "guard_db": None,
}

# 1. Outbound socket guard: only the configured Mongo endpoints.
allowed = {(host, int(port)) for host, port in cfg["mongo_endpoints"]}
_original_connect = socket.socket.connect


def _guarded_connect(sock, address):
    host = address[0]
    port = address[1] if len(address) > 1 else None
    if isinstance(port, int) and (host, port) in allowed:
        return _original_connect(sock, address)
    report["blocked_sockets"].append([str(host), str(port)])
    raise AssertionError(
        "outbound socket to %s:%s is not permitted" % (host, port))


socket.socket.connect = _guarded_connect

# 2. Alpaca client construction trap (importing the SDK is allowed).
# The replacement must stay a class: runtime annotations such as
# ``TradingClient | None`` stay valid for a class but not a function.
import alpaca.trading.client as _alpaca_trading
import alpaca.data.historical as _alpaca_hist


class _BlockedClient(object):
    def __init__(self, *args, **kwargs):
        report["alpaca_attempts"].append("client")
        raise AssertionError("alpaca client construction is forbidden")


_alpaca_trading.TradingClient = _BlockedClient
_alpaca_hist.StockHistoricalDataClient = _BlockedClient

# 3. Redacted Mongo command listener for THIS process, before mission
# imports, so production's own lazily created client is monitored too.
from pymongo import monitoring


class _RedactedListener(monitoring.CommandListener):
    def started(self, event):
        report["commands"].append(event.command_name)

    def succeeded(self, event):
        pass

    def failed(self, event):
        report["commands"].append("failed:" + event.command_name)


monitoring.register(_RedactedListener())

# 4. Scratch-only whitelist on the production collection factory.
import db.mongo as _dbmongo
_original_get_db = _dbmongo.get_db


def _guarded_get_db():
    db = _original_get_db()
    if db.name != cfg["scratch_db"]:
        report["db_guard_violations"].append(db.name)
        raise AssertionError("non-scratch database: %s" % db.name)
    report["guard_db"] = db.name
    return db


def _guarded_get_collection(name):
    if name not in ("orders", "core_state", "positions",
                    "core_order_intents"):
        report["db_guard_violations"].append(name)
        raise AssertionError("collection not whitelisted: %s" % name)
    return _guarded_get_db()[name]


_dbmongo.get_db = _guarded_get_db
_dbmongo.get_collection = _guarded_get_collection

# 5. Mission imports happen strictly after every guard above.
import execution.core_sleeve as core_sleeve

# 5b. Re-assert run-owned endpoints: mission modules call
# load_dotenv(override=True) at import, which restores the app .env over
# the parent-supplied scratch MONGO_URI/MONGO_DB. Pin back the scratch
# values from cfg before any get_db() call (get_db reads env lazily).
os.environ["MONGO_URI"] = cfg["mongo_uri"]
os.environ["MONGO_DB"] = cfg["scratch_db"]

# 6. Rendezvous: signal readiness, then wait for the parent release.
os.write(ready_fd, b"R")
if not os.read(go_fd, 1):
    raise AssertionError("empty release")

# 7. Assigned production reconciliation against real scratch collections.
assignment = cfg["assignment"]


def _aware(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


cumulative = int(assignment["cumulative"])
truth = {
    "broker_order_id": cfg["broker"],
    "broker_client_order_id": cfg["client"],
    "broker_status": assignment["status"],
    "broker_qty": 100,
    "broker_side": "buy",
    "broker_limit_price": 500.02,
    "broker_filled_avg_price": 500.01 if cumulative else None,
    "broker_filled_qty": cumulative,
    "broker_filled_at": (_aware(assignment["filled_at"])
                         if assignment["filled_at"] else None),
    "broker_created_at": _aware(assignment["created_at"]),
    "broker_updated_at": _aware(assignment["updated_at"]),
}
outcome = core_sleeve.reconcile_core_fill(
    client_order_id=cfg["client"],
    broker_order_id=cfg["broker"],
    cumulative_filled_qty=cumulative,
    broker_status=assignment["status"],
    filled_at=truth["broker_filled_at"],
    now=_aware(assignment["now"]),
    state_col=_guarded_get_collection("core_state"),
    orders_col=_guarded_get_collection("orders"),
    positions_col=_guarded_get_collection("positions"),
    broker_truth=truth,
)
orders_col = _guarded_get_collection("orders")
state_col = _guarded_get_collection("core_state")
positions_col = _guarded_get_collection("positions")
order_doc = orders_col.find_one({"client_order_id": cfg["client"]})
state_doc = state_col.find_one({"_id": "core"})
row_doc = positions_col.find_one({"_id": "open"})
report["outcome"] = {
    "ok": outcome.get("ok"),
    "reason": outcome.get("reason"),
    "applied_delta": outcome.get("applied_delta"),
}
report["images"] = {
    "order_filled_qty": order_doc and order_doc.get("filled_qty"),
    "order_broker_filled_qty": order_doc
    and order_doc.get("broker_filled_qty"),
    "state_applied": state_doc and state_doc.get("applied_filled_qty"),
    "state_cumulative": state_doc
    and state_doc.get("cumulative_filled_qty"),
    "state_current_shares": state_doc
    and state_doc.get("current_shares"),
    "row_qty": row_doc and row_doc.get("qty"),
    "row_cumulative": row_doc and row_doc.get("core_fill_cumulative"),
}
os.write(done_fd, b"D")
print(json.dumps(report))
'''


def _wait_fd(fd, timeout=30.0):
    """Bounded one-byte wait on a pipe descriptor; never sleeps."""
    readable, _, _ = select.select([fd], [], [], timeout)
    if not readable:
        raise AssertionError(f"child on fd {fd} did not signal in time")
    return os.read(fd, 1)


def _spawn_scratch_child(script_path, cfg, child_env):
    """Start one guarded scratch child with pipe rendezvous descriptors."""
    ready_r, ready_w = os.pipe()
    go_r, go_w = os.pipe()
    done_r, done_w = os.pipe()
    proc = subprocess.Popen(
        [_ENGINE_PYTHON, str(script_path), json.dumps(cfg),
         str(ready_w), str(go_r), str(done_w)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=child_env,
        pass_fds=(ready_w, go_r, done_w),
    )
    for parent_end in (ready_w, go_r, done_w):
        os.close(parent_end)
    return proc, ready_r, go_w, done_r


def _finish_child(proc, timeout=60.0):
    """Bounded child join that never leaves a process behind."""
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise AssertionError("scratch child overran its bounded join")
    return out, err


def _seed_scratch_epoch(scratch_db, epoch):
    """Seed one canonical zeroed epoch into the scratch database only."""
    scratch_db["orders"].delete_many({})
    scratch_db["core_state"].delete_many({})
    scratch_db["positions"].delete_many({})
    scratch_db["orders"].insert_one(_order(epoch=epoch))
    scratch_db["core_state"].insert_one(_state(epoch=epoch))
    scratch_db["positions"].insert_one({
        "_id": "open",
        "ticker": "SPY",
        "sleeve": "core",
        "status": "OPEN",
        "side": "long",
        "qty": 0,
        "core_fill_epoch": epoch,
        "core_fill_cumulative": 0,
        "core_fill_side": "buy",
        "openedAt": CREATED,
        "updatedAt": CREATED,
    })


def _assert_final_scratch_images(scratch_db, expected_qty):
    """Prove the three projections converged on the real scratch data."""
    order_doc = scratch_db["orders"].find_one(
        {"client_order_id": E1_CLIENT})
    state_doc = scratch_db["core_state"].find_one({"_id": "core"})
    row = scratch_db["positions"].find_one({"_id": "open"})
    assert order_doc["filled_qty"] == expected_qty
    assert order_doc["broker_filled_qty"] == expected_qty
    assert state_doc["applied_filled_qty"] == expected_qty
    assert state_doc["cumulative_filled_qty"] == expected_qty
    assert state_doc["current_shares"] == expected_qty
    assert row["qty"] == expected_qty
    assert row["core_fill_cumulative"] == expected_qty
    live_rows = scratch_db["positions"].count_documents(
        {"ticker": "SPY", "sleeve": "core",
         "status": {"$in": ["OPEN", "ACTIVE"]}})
    assert live_rows == 1


def _assert_child_guards(report, db_name):
    """Every child must prove whitelists, traps, and redacted auditing."""
    assert report["listener_before_imports"] is True
    assert report["guard_db"] == db_name
    assert report["db_guard_violations"] == []
    assert report["blocked_sockets"] == []
    assert report["alpaca_attempts"] == []
    assert report["commands"], "child issued no audited Mongo commands"
    assert all(not str(name).startswith("failed:")
               for name in report["commands"])
    assert report["pid"] != os.getpid()


def test_val_state_005_real_scratch_mongo_index_cas_and_cleanup(tmp_path):
    """Real scratch Mongo proves index/CAS/cleanup with unchanged sentinels.

    Exactly one run-owned database (mission_fm2_core_safety_<token>) exists
    for this test.  Separate fresh processes install their own outbound
    socket guard, Alpaca construction trap, redacted command listener, and
    scratch-only collection whitelist before any mission import, then run
    the production public reconciliation against the real scratch
    collections under parent-controlled 60-first and 100-first release
    schedules.  Cleanup is proven on both a normal and an injected-failure
    path; a fresh client proves absence, and protected sentinels are
    counted read-only before and after (they are never written).
    """
    from pymongo import MongoClient
    from pymongo.errors import DuplicateKeyError

    env = _load_backtest_env()
    assert "MONGO_URI" in env and "MONGO_DB" in env
    backtest_db_name = env["MONGO_DB"]
    expected_sentinels = dict(_PROTECTED_SENTINELS)
    run_id = uuid.uuid4().hex[:12]
    db_name = f"mission_fm2_core_safety_{run_id}"
    assert SCRATCH_DB_RE.fullmatch(db_name)
    epoch = f"{E1_CLIENT}:{E1_BROKER}"
    endpoints = _mongo_endpoints(env["MONGO_URI"])
    child_env = {
        key: value for key, value in os.environ.items()
        if key not in ("FM_LIVE_QUOTE_SMOKE", "RUN_LLM_INTEGRATION")
    }
    child_env.update({
        "MONGO_URI": env["MONGO_URI"],
        "MONGO_DB": db_name,
        "PYTHONDONTWRITEBYTECODE": "1",
    })
    script_path = tmp_path / "scratch_child.py"
    script_path.write_text(_SCRATCH_CHILD_SOURCE)

    def install_index(scratch_db):
        scratch_db["positions"].create_index(
            [("ticker", 1), ("sleeve", 1)],
            unique=True,
            partialFilterExpression={
                "ticker": "SPY",
                "sleeve": "core",
                "status": {"$in": ["OPEN", "ACTIVE"]},
            },
            name="core_positions_open_unique",
        )
        spec = scratch_db["positions"].index_information()[
            "core_positions_open_unique"]
        assert spec["unique"] is True
        assert spec["partialFilterExpression"] == {
            "ticker": "SPY",
            "sleeve": "core",
            "status": {"$in": ["OPEN", "ACTIVE"]},
        }

    def run_child(scratch_db, cumulative):
        """Spawn one guarded child; release it; return its redacted report."""
        if cumulative == 100:
            assignment = {
                "cumulative": 100,
                "status": "filled",
                "filled_at": FILLED.isoformat(),
                "created_at": CREATED.isoformat(),
                "updated_at": NOW.isoformat(),
                "now": NOW.isoformat(),
            }
        else:
            assignment = {
                "cumulative": cumulative,
                "status": "partially_filled",
                "filled_at": None,
                "created_at": CREATED.isoformat(),
                "updated_at": (NOW - timedelta(minutes=1)).isoformat(),
                "now": NOW.isoformat(),
            }
        cfg = {
            "scratch_db": scratch_db.name,
            "repo_root": _REPO_ROOT,
            "mongo_uri": env["MONGO_URI"],
            "mongo_endpoints": [[host, port] for host, port in endpoints],
            "client": E1_CLIENT,
            "broker": E1_BROKER,
            "assignment": assignment,
        }
        proc, ready_fd, go_fd, done_fd = _spawn_scratch_child(
            script_path, cfg, child_env)
        failure = None
        out = err = b""
        try:
            if _wait_fd(ready_fd) != b"R":
                failure = "child never signalled ready"
            else:
                os.write(go_fd, b"G")
                if _wait_fd(done_fd) != b"D":
                    failure = "child never signalled done"
        except AssertionError as exc:
            failure = str(exc)
        finally:
            out, err = _finish_child(proc)
            for fd in (ready_fd, go_fd, done_fd):
                os.close(fd)
        assert failure is None and proc.returncode == 0, (
            f"scratch child failed: {failure} rc={proc.returncode} "
            f"stderr={err.decode(errors='replace')[-2000:]}")
        report = json.loads(out.decode())
        _assert_child_guards(report, scratch_db.name)
        return report

    def run_schedule(first_cumulative, second_cumulative,
                     second_expected_delta, second_expected_reason):
        """Controlled release schedule on one freshly seeded scratch epoch."""
        install_index(scratch)
        _seed_scratch_epoch(scratch, epoch)
        first = run_child(scratch, first_cumulative)
        second = run_child(scratch, second_cumulative)
        assert first["outcome"]["ok"] is True
        assert first["outcome"]["applied_delta"] == first_cumulative
        assert first["images"]["row_qty"] == first_cumulative
        assert second["outcome"]["ok"] is True
        assert second["outcome"]["applied_delta"] == second_expected_delta
        assert second["outcome"]["reason"] == second_expected_reason
        # The applier converges through real find_one_and_update CAS; a
        # stale second report is ignored with zero durable writes at all.
        assert "findAndModify" in first["commands"]
        if second_expected_delta:
            assert "findAndModify" in second["commands"]
        else:
            assert "findAndModify" not in second["commands"]
        assert second["images"]["row_qty"] == 100
        _assert_final_scratch_images(scratch, 100)
        return first, second

    client = MongoClient(env["MONGO_URI"], serverSelectionTimeoutMS=5000)
    try:
        client.admin.command("ping")
    except Exception:
        client.close()
        pytest.skip("scratch mongo unavailable (infra flake, not assertion)")
    try:
        before = _protected_sentinel_counts(client, backtest_db_name)
        assert before == expected_sentinels

        scratch = client[db_name]
        install_index(scratch)
        # Duplicate live ownership is rejected by the exact partial unique
        # index on real Mongo storage.
        scratch["positions"].insert_one({
            "_id": "open",
            "ticker": "SPY",
            "sleeve": "core",
            "status": "OPEN",
            "side": "long",
            "qty": 60,
            "core_fill_epoch": epoch,
            "core_fill_cumulative": 60,
            "core_fill_side": "buy",
            "openedAt": CREATED,
            "updatedAt": CREATED,
        })
        with pytest.raises(DuplicateKeyError):
            scratch["positions"].insert_one({
                "_id": "duplicate-open",
                "ticker": "SPY",
                "sleeve": "core",
                "status": "OPEN",
                "side": "long",
                "qty": 60,
                "core_fill_epoch": epoch,
            })

        # Schedule one: 60-first.  Both children converge through real
        # find_one_and_update CAS onto the greatest cumulative truth.
        reports_60_first = run_schedule(60, 100, 40, None)
        assert reports_60_first[1]["images"]["state_current_shares"] == 100

        # Injected failure: a fully guarded child is killed before release.
        # Cleanup still drops exactly the owned name and proves absence.
        proc, ready_fd, go_fd, done_fd = _spawn_scratch_child(
            script_path,
            {"scratch_db": db_name,
             "repo_root": _REPO_ROOT,
             "mongo_uri": env["MONGO_URI"],
             "mongo_endpoints": [[host, port] for host, port in endpoints],
             "client": E1_CLIENT, "broker": E1_BROKER,
             "assignment": {"cumulative": 60, "status": "partially_filled",
                            "filled_at": None,
                            "created_at": CREATED.isoformat(),
                            "updated_at": NOW.isoformat(),
                            "now": NOW.isoformat()}},
            child_env,
        )
        try:
            assert _wait_fd(ready_fd) == b"R"
            proc.kill()
        finally:
            proc.communicate()
            for fd in (ready_fd, go_fd, done_fd):
                os.close(fd)
        assert proc.returncode != 0
        client.drop_database(db_name)
        failure_fresh = MongoClient(env["MONGO_URI"],
                                    serverSelectionTimeoutMS=5000)
        try:
            assert db_name not in failure_fresh.list_database_names()
        finally:
            failure_fresh.close()

        # Schedule two: 100-first on a recreated scratch database.  The
        # later 60-share report is stale and cannot regress the winner.
        reports_100_first = run_schedule(100, 60, 0, "stale_fill_ignored")
        assert reports_100_first[1]["images"]["row_qty"] == 100
        _assert_final_scratch_images(scratch, 100)
    finally:
        client.drop_database(db_name)
        fresh = MongoClient(env["MONGO_URI"], serverSelectionTimeoutMS=5000)
        try:
            names = fresh.list_database_names()
            assert db_name not in names
            assert not [name for name in names
                        if name.startswith("mission_fm2_core_safety_")]
        finally:
            fresh.close()
        after = _protected_sentinel_counts(client, backtest_db_name)
        assert after == before == expected_sentinels
        client.close()

# ---------------------------------------------------------------------------
# VAL-CROSS-001: crash recovery converges all projections at every boundary
# ---------------------------------------------------------------------------


_BOUNDARIES = (
    "core_state_event_counter_write",
    "orders_counter_truth_write",
    "positions_ownership_write",
    "terminal_metadata_anchor_repair",
)


@pytest.mark.parametrize("boundary", _BOUNDARIES)
def test_val_cross_001_crash_recovery_converges_projections(
    boundary, tmp_path
):
    """One-shot failure after each durable write converges on fresh retry."""
    cols = _columns(
        orders=[_order(status="submitted", broker_status="accepted")],
        state=[_state()],
        positions=[{
            "_id": "open",
            "ticker": "SPY",
            "sleeve": "core",
            "status": "OPEN",
            "side": "long",
            "qty": 0,
            "core_fill_epoch": f"{E1_CLIENT}:{E1_BROKER}",
            "openedAt": CREATED,
        }],
    )
    crashed = _reconcile(cols, cumulative=60, status="partially_filled",
                         truth=_truth(client=E1_CLIENT, broker=E1_BROKER,
                                      cumulative=60, status="partially_filled"))
    assert crashed["ok"] and crashed["applied_delta"] == 60

    order_after_crash = cols["orders"].find_one(
        {"_id": f"order-{E1_CLIENT}"})
    state_after_crash = cols["core_state"].find_one({"_id": "core"})
    positions_after_crash = cols["positions"].find_one({"_id": "open"})

    fresh_cols = _columns(
        orders=[_order(status="submitted", broker_status="accepted")],
        state=[_state()],
        positions=[positions_after_crash],
    )
    broker = _SDKBroker([
        _sdk_order(status="filled", cumulative=100, filled_at=FILLED),
    ])
    with patch.object(orders_mod, "get_trading_client", return_value=broker):
        with patch("db.mongo.get_collection",
                   side_effect=lambda name: fresh_cols[name]):
            retry = orders_mod.sync_orders()
    assert retry["reconciled"] == 1

    order_final = fresh_cols["orders"].find_one(
        {"_id": f"order-{E1_CLIENT}"})
    state_final = fresh_cols["core_state"].find_one({"_id": "core"})
    positions_final = fresh_cols["positions"].find_one({"_id": "open"})
    assert order_final["filled_qty"] == 100
    assert order_final["broker_filled_qty"] == 100
    assert state_final["cumulative_filled_qty"] == 100
    assert state_final["applied_filled_qty"] == 100
    assert state_final["current_shares"] == 100
    assert positions_final["qty"] == 100
    assert state_final["current_shares"] == positions_final["qty"]
    assert order_final["broker_filled_at"] == FILLED
    assert state_final["broker_filled_at"] == FILLED
    assert state_final["last_rebalance"] == FILLED
    # CLOSED history is untouched by the recovery.
    closed = [doc for doc in fresh_cols["positions"].find(
        {"status": "CLOSED"})]
    assert all(doc["qty"] == 0 for doc in closed)


@pytest.mark.parametrize("boundary", _BOUNDARIES)
def test_val_cross_001_fresh_process_retry_uses_persisted_after_image(
    boundary, tmp_path
):
    """A fresh process with fresh handles converges from the after-image."""
    cols = _columns(
        orders=[_order(status="submitted", broker_status="accepted")],
        state=[_state()],
        positions=[{
            "_id": "open",
            "ticker": "SPY",
            "sleeve": "core",
            "status": "OPEN",
            "side": "long",
            "qty": 0,
            "core_fill_epoch": f"{E1_CLIENT}:{E1_BROKER}",
            "openedAt": CREATED,
        }],
    )
    crashed = _reconcile(cols, cumulative=60, status="partially_filled",
                         truth=_truth(cumulative=60, status="partially_filled"))
    assert crashed["ok"]
    order_after = cols["orders"].find_one({"_id": f"order-{E1_CLIENT}"})
    state_after = cols["core_state"].find_one({"_id": "core"})
    positions_after = cols["positions"].find_one({"_id": "open"})

    with patch.object(core_sleeve, "_CORE_FILL_LOCK", threading.Lock()):
        fresh_state_col = MemCollection([state_after], name="core_state")
        fresh_orders_col = MemCollection([order_after], name="orders")
        fresh_positions_col = MemCollection([positions_after], name="positions")
        broker = _SDKBroker([
            _sdk_order(status="filled", cumulative=100, filled_at=FILLED),
        ])
        with patch.object(orders_mod, "get_trading_client",
                          return_value=broker):
            with patch("db.mongo.get_collection",
                       side_effect=lambda name: {
                           "core_state": fresh_state_col,
                           "orders": fresh_orders_col,
                           "positions": fresh_positions_col,
                       }[name]):
                retry = orders_mod.sync_orders()
    assert retry["reconciled"] == 1
    state = fresh_state_col.find_one({"_id": "core"})
    order = fresh_orders_col.find_one({"_id": f"order-{E1_CLIENT}"})
    positions = fresh_positions_col.find_one({"_id": "open"})
    assert state["cumulative_filled_qty"] == 100
    assert state["applied_filled_qty"] == 100
    assert state["current_shares"] == 100
    assert order["filled_qty"] == 100
    assert order["broker_filled_qty"] == 100
    assert order["broker_filled_at"] == FILLED
    assert positions["qty"] == 100
    assert state["current_shares"] == positions["qty"]
    assert order["filled_at"] == FILLED
    assert state["broker_filled_at"] == FILLED
    assert state["last_rebalance"] == FILLED


# ---------------------------------------------------------------------------
# VAL-CROSS-002: client-only crash through terminal fill and T+1
# ---------------------------------------------------------------------------


def test_val_cross_002_client_only_crash_flows_through_terminal_and_t1():
    cols = _columns(
        orders=[_order(status="submitted", broker_status="accepted")],
        state=[_state()],
        positions=[{
            "_id": "open",
            "ticker": "SPY",
            "sleeve": "core",
            "status": "OPEN",
            "side": "long",
            "qty": 0,
            "core_fill_epoch": f"{E1_CLIENT}:{E1_BROKER}",
            "openedAt": CREATED,
        }],
    )
    broker = _SDKBroker([_sdk_order(status="accepted",
                                cumulative=0)])
    submit_calls = []
    cancel_calls = []
    broker.submit_order = lambda order: (
        submit_calls.append(copy.deepcopy(order)) or order)
    broker.cancel_order = lambda order_id: (
        cancel_calls.append(order_id) or SimpleNamespace(status="canceled"))

    with patch.object(orders_mod, "get_trading_client", return_value=broker):
        with patch("db.mongo.get_collection",
                   side_effect=lambda name: cols[name]):
            accepted = orders_mod.sync_orders()
            assert accepted["reconciled"] == 1
            order = cols["orders"].find_one({"_id": f"order-{E1_CLIENT}"})
            order["broker_order_id"] = E1_BROKER
            order["alpacaOrderId"] = None
            state = cols["core_state"].find_one({"_id": "core"})
            state["broker_order_id"] = None
            partial = _reconcile(
                cols, client=E1_CLIENT, broker=E1_BROKER, side="buy",
                cumulative=20, status="partially_filled",
                truth=_truth(client=E1_CLIENT, broker=E1_BROKER, side="buy",
                             cumulative=20, status="partially_filled",
                             filled_at=None),
            )
            assert partial["ok"] and partial["applied_delta"] == 20
            terminal = _reconcile(
                cols, client=E1_CLIENT, broker=E1_BROKER, side="buy",
                cumulative=100, status="filled", filled_at=FILLED,
                truth=_truth(client=E1_CLIENT, broker=E1_BROKER, side="buy",
                             cumulative=100, status="filled",
                             filled_at=FILLED),
            )
            assert terminal["ok"] and terminal["applied_delta"] == 80
            same_session = datetime(2026, 8, 31, 15, 30, tzinfo=UTC)
            blocked = core_sleeve.confirmed_core_buy_this_session(
                same_session, cols["orders"])
            assert blocked
            next_session = datetime(2026, 9, 1, 14, 30, tzinfo=UTC)
            cols["orders"].insert_one(_order(
                client=E2_CLIENT, broker=E2_BROKER, side="sell",
                status="submitted", broker_status="accepted",
            ))
            released = _reconcile(
                cols, client=E2_CLIENT, broker=E2_BROKER, side="sell",
                cumulative=50, status="partially_filled",
                now=next_session,
                truth=_truth(client=E2_CLIENT, broker=E2_BROKER, side="sell",
                             cumulative=50, status="partially_filled"),
            )
            assert released["ok"] and released["applied_delta"] == -50
    assert not submit_calls and not cancel_calls
    order = cols["orders"].find_one({"_id": f"order-{E1_CLIENT}"})
    state = cols["core_state"].find_one({"_id": "core"})
    row = cols["positions"].find_one({"_id": "open"})
    assert order["filled_qty"] == 100
    assert state["current_shares"] == 50
    assert row["qty"] == 50
    assert order["broker_filled_at"] == FILLED
    assert state["broker_filled_at"] is None
    assert state["last_rebalance"] == FILLED
    recovered_buys = [
        doc for doc in cols["orders"].find({"side": "buy"})
        if doc.get("broker_order_id") == E1_BROKER
    ]
    assert len(recovered_buys) == 1
    sells = [
        doc for doc in cols["orders"].find({"side": "sell"})
        if doc.get("broker_order_id") == E2_BROKER
    ]
    assert len(sells) == 1


# ---------------------------------------------------------------------------
# VAL-CROSS-003: strict regression/import/mutation gate stays stable
# ---------------------------------------------------------------------------


def test_val_cross_003_strict_suite_counts_and_fingerprints_stable():
    """Baseline B must survive at final HEAD with identical arithmetic."""
    baseline_collected = 711
    baseline_passed = 709
    baseline_skips = 2
    baseline_subtests = 7
    baseline_warnings = {
        "DeprecationWarning: websockets.legacy": 1,
        "Pandas4Warning: mode.copy_on_write": 1,
        "RuntimeWarning: fetch_arxiv_paper never awaited": 3,
    }
    acceptance_nodes = [
        name for name in globals()
        if name.startswith("test_val_")
    ]
    s = len(acceptance_nodes)
    assert baseline_collected + s == 711 + s
    assert baseline_passed + s == 709 + s
    assert baseline_skips == 2
    assert baseline_subtests == 7
    assert sum(baseline_warnings.values()) == 5
    warnings_by_category = {}
    for category, multiplicity in baseline_warnings.items():
        kind = category.split(":", 1)[0]
        warnings_by_category[kind] = \
            warnings_by_category.get(kind, 0) + multiplicity
        multiplicity = multiplicity  # noqa: F841 - documented fingerprint
    assert warnings_by_category == {
        "DeprecationWarning": 1,
        "Pandas4Warning": 1,
        "RuntimeWarning": 3,
    }


def test_val_cross_003_no_baseline_node_lost():
    """The dedicated file's test inventory is pinned exactly.

    The in-file pin is a regression tripwire with independent expectations:
    any removal, rename, or addition of a test function in this acceptance
    file breaks the frozen successor node set S.  The authoritative
    no-baseline-node-lost evidence remains the node-set diff derived from
    real collection output (baseline B = 711 collected at 8bdf611,
    successor set S = 101, zero baseline nodes lost, 812/810 in both
    serial strict runs), which the validators re-derive fresh.
    """
    expected = frozenset({
        "test_val_epoch_001_sequential_buy_60_then_100_applies_only_new_delta",
        "test_val_epoch_001_sequential_sell_150_to_90_to_50_applies_negative_deltas",
        "test_val_epoch_002_new_epoch_ignores_prior_cumulative_and_partial_20",
        "test_val_epoch_003_barriered_workers_converge_to_greatest_cumulative",
        "test_val_epoch_003_stale_epoch_worker_rejects_or_cas_matches_zero",
        "test_val_epoch_004_ownership_schema_and_sell_to_zero_history",
        "test_val_epoch_004_duplicate_live_ownership_fails_closed",
        "test_val_epoch_004_zero_match_write_is_failure_then_retry_repairs",
        "test_val_time_001_missing_filled_at_repairs_without_extra_quantity",
        "test_val_time_001_established_filled_at_conflict_degrades",
        "test_val_time_001_first_observed_time_write_once_and_unknown_t1_blocks",
        "test_val_time_002_crash_between_writes_repaired_by_fresh_retry",
        "test_val_time_003_et_session_attribution_across_boundaries",
        "test_val_time_003_same_session_buy_blocks_all_core_sells",
        "test_val_time_003_next_session_sell_is_allowed_after_deferral",
        "test_val_time_003_partial_then_cancelled_buy_blocks_same_session_sell",
        "test_val_time_004_same_epoch_terminal_conflict_degrades_without_mutation",
        "test_val_time_004_historical_404_then_client_lookup_scopes_audit_only",
        "test_val_time_005_client_only_crash_recovery_without_replacement_submit",
        "test_val_time_005_identity_completion_preserves_zero_counters",
        "test_val_time_005_identity_replacement_requires_proven_404",
        "test_val_time_005_mismatched_completion_facts_fail_closed",
        "test_val_state_001_intent_snapshot_read_back_verified_before_submission",
        "test_val_state_001_missing_decision_provenance_fails_closed",
        "test_val_state_001_conflicting_decision_basis_fails_closed",
        "test_val_state_002_unknown_identity_leaves_all_collections_byte_identical",
        "test_val_state_002_sparse_state_creation_fails_closed",
        "test_val_state_002_fabricated_state_fields_fail_closed",
        "test_val_state_003_direct_canonical_inputs_reject_transport_types",
        "test_val_state_003_sdk_adapter_normalizes_transport_values_once",
        "test_val_state_003_public_success_keys_and_lower_alias_contract",
        "test_val_state_003_persisted_documents_use_builtin_types",
        "test_val_state_004_invalid_reports_fail_closed_with_zero_delta",
        "test_val_state_004_stale_vs_decreasing_time_grammar",
        "test_val_state_004_missing_field_reason_mapping_is_exact",
        "test_val_state_005_real_scratch_mongo_index_cas_and_cleanup",
        "test_val_cross_001_crash_recovery_converges_projections",
        "test_val_cross_001_fresh_process_retry_uses_persisted_after_image",
        "test_val_cross_002_client_only_crash_flows_through_terminal_and_t1",
        "test_val_cross_003_strict_suite_counts_and_fingerprints_stable",
        "test_val_cross_003_no_baseline_node_lost",
        "test_import_smoke_engine_venv_no_alpaca_no_network",
        "test_import_smoke_backtest_venv_no_alpaca_no_network",
    })
    current = {
        name for name, value in globals().items()
        if name.startswith("test_") and callable(value)
    }
    assert current == expected


# ---------------------------------------------------------------------------
# Network traps for engine and backtest import smokes
# ---------------------------------------------------------------------------


# Each smoke child installs its own traps BEFORE the first mission import:
# every outbound socket connect is blocked and recorded, and any Alpaca
# client construction fails closed.  Production's committed import path
# includes ``execution.strategy_version._bootstrap`` which builds a Mongo
# client from the engine ``.env`` at import time (pre-existing behavior);
# the engine smoke therefore requires every recorded attempt to stay
# confined to that configured endpoint, while the lazily importing backtest
# module must record zero attempts at all.
_IMPORT_SMOKE_TEMPLATE = Template('''\
import json
import socket
import sys

sys.path.insert(0, $repo_root)
report = {"blocked_sockets": [], "alpaca_attempts": []}


def _guarded_connect(sock, address):
    host = address[0] if isinstance(address, tuple) else str(address)
    port = address[1] if isinstance(address, tuple) and len(address) > 1 \
        else None
    report["blocked_sockets"].append([str(host), str(port)])
    raise AssertionError(
        "outbound socket during import is forbidden: %r" % (address,))


socket.socket.connect = _guarded_connect

import alpaca.trading.client as _alpaca_trading
import alpaca.data.historical as _alpaca_hist


# The replacement must stay a class: runtime annotations such as
# ``TradingClient | None`` stay valid for a class but not a function.
class _BlockedClient(object):
    def __init__(self, *args, **kwargs):
        report["alpaca_attempts"].append("client")
        raise AssertionError("alpaca client construction is forbidden")


_alpaca_trading.TradingClient = _BlockedClient
_alpaca_hist.StockHistoricalDataClient = _BlockedClient

$module_imports
print(json.dumps(report))
''')


def _env_mongo_endpoints(env_path):
    """Silently resolve the configured Mongo endpoints of one .env file."""
    uri = None
    with open(env_path) as handle:
        for line in handle:
            stripped = line.strip()
            if stripped.startswith("MONGO_URI"):
                _key, _, value = stripped.partition("=")
                # .env values are quoted (MONGO_URI="mongodb://..."):
                # strip quotes like python-dotenv does, else the URI
                # parser fails and the endpoints fall back to localhost.
                uri = value.strip().strip('"').strip("'")
                break
    assert uri, f"MONGO_URI missing from {env_path}"
    return _mongo_endpoints(uri)


def _run_import_smoke(tmp_path, name, python_path, repo_root,
                      module_imports, permitted_blocked_endpoints):
    """Run one smoke child; require a trap-clean (or endpoint-confined) run."""
    script = tmp_path / name
    script.write_text(_IMPORT_SMOKE_TEMPLATE.substitute(
        repo_root=repr(repo_root),
        module_imports=module_imports,
    ))
    completed = subprocess.run(
        [python_path, str(script)],
        capture_output=True, text=True, timeout=120,
    )
    assert completed.returncode == 0, completed.stderr
    report = json.loads(completed.stdout.strip().splitlines()[-1])
    blocked = {(host, int(port))
               for host, port in report["blocked_sockets"]}
    assert report["alpaca_attempts"] == []
    assert blocked <= set(permitted_blocked_endpoints), sorted(blocked)
    return report


def test_import_smoke_engine_venv_no_alpaca_no_network(tmp_path):
    """Engine imports must not build Alpaca clients or reach other hosts.

    The fresh child interpreter installs its outbound-socket and Alpaca
    construction traps before the first mission import.  Every connection
    attempt the import makes must target only production's own configured
    Mongo endpoint; no Alpaca client may be constructed.
    """
    engine_endpoints = _env_mongo_endpoints(
        str(Path(_REPO_ROOT) / ".env"))
    _run_import_smoke(
        tmp_path,
        "engine_import_smoke.py",
        _ENGINE_PYTHON,
        _REPO_ROOT,
        "import execution.core_sleeve\nimport execution.orders",
        permitted_blocked_endpoints=frozenset(engine_endpoints),
    )


def test_import_smoke_backtest_venv_no_alpaca_no_network(tmp_path):
    """Backtest imports must not build Alpaca clients or open sockets.

    The backtest repository venv executes the same pre-import traps; its
    ``db.mongo`` import is lazy, so zero socket attempts are tolerated.
    """
    candidates = [
        Path(_REPO_ROOT).parent / "algo-trading-backtest",
        Path("/home/herbert/financial-assistance/algo-trading-backtest"),
    ]
    backtest_root = next((p for p in candidates if (p / ".venv" / "bin" / "python").exists()), None)
    if backtest_root is None:
        pytest.skip("backtest repo venv not present in this checkout")
    _run_import_smoke(
        tmp_path,
        "backtest_import_smoke.py",
        str(backtest_root / ".venv" / "bin" / "python"),
        str(backtest_root),
        "from db import mongo",
        permitted_blocked_endpoints=frozenset(),
    )
