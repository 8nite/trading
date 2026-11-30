"""VAL-CORE-004 contract repair tests (audit of commit 3d47829).

Pins the audited gaps: (1) the installed alpaca-py TradingClient lookup
surface is `get_order_by_client_id` and broker not-found (HTTP 404) is
distinct from uncertain transport failure; (2) atomic unique client-order
identity — genuine thread concurrency, crash-before-submit, and
accepted-before-ack retries yield one durable intent and at most one accepted
broker order; (3) ET-session (not UTC-midnight) identity and same-session
dedup across the UTC boundary; (4) authoritative exchange-calendar sessions
with ACTUAL close times (holidays absent, half-days complete at their real
close), missing-calendar fail-closed — never a weekday approximation;
(5) adopted broker truth is persisted instead of invented local status.
All broker/Mongo access is stubbed — fixtures only, no live order, no
default-Mongo write.
"""

import json
import os
import sys
import threading
import uuid
from datetime import date, datetime, time, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
import requests
from alpaca.common.exceptions import APIError
from alpaca.trading.enums import OrderClass, OrderSide, OrderStatus, TimeInForce
from alpaca.trading.models import Order
from pymongo.errors import DuplicateKeyError

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from execution import core_sleeve

ET = timezone(timedelta(hours=-4))  # EDT on the 2026 fixture dates


def etdt(y, m, d, hh=13, mm=0):
    """UTC instant for an ET wall-clock time (EDT, UTC-4)."""
    return datetime(y, m, d, hh + 4, mm, tzinfo=timezone.utc)


# ── installed-SDK-shape fakes ───────────────────────────────────────────────

def _api_error_404():
    """APIError exactly as alpaca-py's REST client raises a 404 not-found."""
    resp = requests.Response()
    resp.status_code = 404
    resp._content = json.dumps(
        {"code": 40410000, "message": "order not found"}).encode()
    return APIError(resp.text, http_error=requests.HTTPError(response=resp))


def _api_error_422(msg):
    resp = requests.Response()
    resp.status_code = 422
    resp._content = json.dumps({"code": 42210000, "message": msg}).encode()
    return APIError(resp.text, http_error=requests.HTTPError(response=resp))


def _broker_order(coid, status=OrderStatus.ACCEPTED, filled_qty="0"):
    now = datetime(2026, 8, 28, 17, 0, tzinfo=timezone.utc)
    return Order(id=uuid.uuid4(), client_order_id=coid, status=status,
                 symbol="SPY", qty="100", filled_qty=filled_qty,
                 side=OrderSide.BUY, time_in_force=TimeInForce.DAY,
                 order_type="limit", limit_price="500.01", created_at=now,
                 updated_at=now, submitted_at=now, order_class=OrderClass.SIMPLE,
                 extended_hours=False)


class _SDKBroker:
    """Fake with the REAL installed method name and Alpaca duplicate-coid
    rejection semantics: one accepted order per client_order_id, duplicates
    raise APIError(422), lookup by client id returns the live order or 404."""

    def __init__(self, lookup_transport_error=False, lookup_not_found=True):
        self.accepted = {}          # coid -> Order (broker-accepted truth)
        self.submit_calls = []
        self.lookup_calls = []
        self.lookup_transport_error = lookup_transport_error
        self.lookup_not_found = lookup_not_found
        self._lock = threading.Lock()

    def submit_order(self, request):
        with self._lock:
            if request.client_order_id in self.accepted:
                raise _api_error_422(
                    f"client order id {request.client_order_id} already exists")
            order = _broker_order(request.client_order_id)
            self.accepted[request.client_order_id] = order
            self.submit_calls.append(request)
            return order

    def get_order_by_client_id(self, client_id):
        with self._lock:
            self.lookup_calls.append(client_id)
            if self.lookup_transport_error:
                raise ConnectionError("broker lookup transport failure")
            if client_id in self.accepted:
                return self.accepted[client_id]
            if self.lookup_not_found:
                raise _api_error_404()
            return None


class _UniqueCollection:
    """Thread-safe fake Mongo collection enforcing a REAL unique
    client_order_id index: create_index + index_information prove it, and
    insert_one raises the genuine pymongo DuplicateKeyError on conflict."""

    CORE_COID_IDX = "core_intent_coid_uidx"

    def __init__(self, docs=None):
        self.docs = list(docs or [])
        self.unique_fields = []
        self._indexes = {}
        self._lock = threading.RLock()
        self.fail_index_establishment = False

    def create_index(self, keys, unique=False, name=None):
        if self.fail_index_establishment:
            raise ConnectionError("Mongo index creation unavailable")
        self.unique_fields = [k for k, _ in keys] if isinstance(keys, list) else [keys]
        self._indexes[name or "idx"] = {
            "unique": bool(unique),
            "key": list(keys) if isinstance(keys, list) else [(keys, 1)],
        }

    def index_information(self):
        if self.fail_index_establishment:
            raise ConnectionError("Mongo index inspection unavailable")
        return {name: dict(spec) for name, spec in self._indexes.items()}

    def find(self, query=None, *a, **k):
        with self._lock:
            return [dict(d) for d in self.docs if _match(d, query)]

    def find_one(self, query=None, *a, **k):
        with self._lock:
            for d in self.docs:
                if _match(d, query):
                    return dict(d)
            return None

    def insert_one(self, doc):
        with self._lock:
            for d in self.docs:
                if all(d.get(k) == doc.get(k) for k in self.unique_fields):
                    raise DuplicateKeyError(
                        "E11000 duplicate key error collection: "
                        "core_order_intents index: client_order_id dup key")
            self.docs.append(dict(doc))
            return SimpleNamespace(inserted_id="i")

    def update_one(self, query, update, **k):
        with self._lock:
            n = 0
            for d in self.docs:
                if _match(d, query):
                    d.update(update.get("$set", {}))
                    n += 1
            return SimpleNamespace(modified_count=n)

    def replace_one(self, query, doc, upsert=False, **k):
        # Real replace_one semantics: replace the FIRST match; upsert appends
        # exactly one doc when nothing matches (atomic unique upsert by key).
        with self._lock:
            for i, d in enumerate(self.docs):
                if _match(d, query):
                    self.docs[i] = dict(doc)
                    return SimpleNamespace(modified_count=1, upserted_id=None)
            if upsert:
                self.docs.append(dict(doc))
                return SimpleNamespace(modified_count=0, upserted_id="u")
            return SimpleNamespace(modified_count=0, upserted_id=None)


class _PlainCollection(_UniqueCollection):
    pass


def _match(doc, query):
    for key, val in (query or {}).items():
        if isinstance(val, dict):
            if "$in" in val and doc.get(key) not in val["$in"]:
                return False
            continue
        if doc.get(key) != val:
            return False
    return True


def _collections():
    return {
        "positions": _PlainCollection(),
        "orders": _PlainCollection(),
        "core_state": _PlainCollection(),
        "core_order_intents": _PlainCollection(),
    }


# ── 1. installed-SDK lookup surface + not-found vs uncertain ────────────────

def test_lookup_uses_installed_get_order_by_client_id_not_a_ghost_method():
    broker = _SDKBroker()
    cols = _collections()
    now = etdt(2026, 8, 28, 13)
    assert not hasattr(broker, "get_order_by_client_order_id"), \
        "stub must mirror the installed SDK (no legacy method)"
    r = core_sleeve.submit_core_order_atomic(broker, "buy", 100, 500.01, now,
                                             cols["core_state"],
                                             cols["core_order_intents"],
                                             cols["orders"])
    assert r["status"] == "submitted"
    assert broker.lookup_calls == [r["client_order_id"]]
    assert broker.submit_calls and broker.submit_calls[0].client_order_id \
        == r["client_order_id"]


def test_broker_404_not_found_is_definitive_and_proceeds_to_submit():
    broker = _SDKBroker(lookup_not_found=True)  # get_order_by_client_id 404s
    cols = _collections()
    now = etdt(2026, 8, 28, 13)
    r = core_sleeve.submit_core_order_atomic(broker, "buy", 100, 500.01, now,
                                             cols["core_state"],
                                             cols["core_order_intents"],
                                             cols["orders"])
    # definitive not-found → the submit must proceed (never stuck pending)
    assert r["status"] == "submitted" and broker.submit_calls
    intent = cols["core_order_intents"].find_one({"status": "accepted"})
    assert intent and intent["broker_order_id"] == str(broker.accepted[
        intent["client_order_id"]].id)


def test_lookup_transport_failure_is_uncertain_and_never_submits():
    broker = _SDKBroker(lookup_transport_error=True)
    cols = _collections()
    now = etdt(2026, 8, 28, 13)
    r = core_sleeve.submit_core_order_atomic(broker, "buy", 100, 500.01, now,
                                             cols["core_state"],
                                             cols["core_order_intents"],
                                             cols["orders"])
    assert r["status"] == "pending_degraded"
    assert broker.submit_calls == []  # cannot prove absence → no order
    intent = cols["core_order_intents"].find_one({})
    assert intent and intent["status"] in ("pending_submit", "submitting") \
        and intent.get("broker_order_id") is None


def test_numeric_404_code_without_http_error_is_definitive_not_found():
    """Alpaca's numeric error code 40410000 (order not found) encodes the
    HTTP status in its leading digits: 40410000 // 100000 == 404. The old
    `// 10000` check produced 4041 and misclassified every numeric-404
    payload as uncertain transport failure, wedging the intent forever."""
    err = APIError(json.dumps({"code": 40410000, "message": "order not found"}))
    assert err.status_code is None, "precondition: no http_error attached"
    assert core_sleeve._is_broker_not_found(err)
    # plain HTTP-style 404 code also classified definitively
    assert core_sleeve._is_broker_not_found(
        APIError(json.dumps({"code": 404, "message": "not found"})))
    # a REAL numeric-404 lookup lets the submit proceed
    broker = _SDKBroker()

    def _numeric_404(client_id):
        broker.lookup_calls.append(client_id)
        raise APIError(json.dumps({"code": 40410000,
                                   "message": "order not found for coid"}))
    broker.get_order_by_client_id = _numeric_404
    cols = _collections()
    now = etdt(2026, 8, 28, 13)
    r = core_sleeve.submit_core_order_atomic(broker, "buy", 100, 500.01, now,
                                             cols["core_state"],
                                             cols["core_order_intents"],
                                             cols["orders"])
    assert r["status"] == "submitted" and len(broker.submit_calls) == 1
    # and the non-404 numeric family stays NOT not-found (uncertain)
    assert not core_sleeve._is_broker_not_found(
        APIError(json.dumps({"code": 42210000, "message": "exists"})))


def test_api_error_without_code_field_is_uncertain_and_never_raises():
    """An APIError whose JSON payload lacks `code` makes the SDK property
    raise KeyError — classification must absorb it (uncertain), never let
    the classification itself crash the submit path."""
    err = APIError(json.dumps({"message": "gateway puked"}))
    assert core_sleeve._is_broker_not_found(err) is False
    broker = _SDKBroker()

    def _codeless(client_id):
        broker.lookup_calls.append(client_id)
        raise APIError(json.dumps({"message": "gateway puked"}))
    broker.get_order_by_client_id = _codeless
    cols = _collections()
    now = etdt(2026, 8, 28, 13)
    r = core_sleeve.submit_core_order_atomic(broker, "buy", 100, 500.01, now,
                                             cols["core_state"],
                                             cols["core_order_intents"],
                                             cols["orders"])
    assert r["status"] == "pending_degraded"  # uncertain, never a blind submit
    assert broker.submit_calls == []


# ── 2. genuine concurrency: one intent, at most one accepted order ──────────

def test_concurrent_calls_produce_one_intent_and_one_accepted_order():
    broker = _SDKBroker()
    cols = _collections()
    now = etdt(2026, 8, 28, 13)
    results = [None] * 12
    errors = [None] * 12
    barrier = threading.Barrier(12)

    def worker(i):
        barrier.wait()
        try:
            results[i] = core_sleeve.submit_core_order_atomic(
                broker, "buy", 100, 500.01, now, cols["core_state"],
                cols["core_order_intents"], cols["orders"])
        except Exception as e:  # noqa: BLE001 — asserted below, never swallowed
            errors[i] = e

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # EVERY one of the 12 threads produced a coherent outcome — no hidden
    # crashes (the old fixture raised a FAKE DuplicateKeyError that real
    # pymongo exception handlers never caught, silently losing threads).
    for i in range(12):
        assert errors[i] is None, f"thread {i} raised {errors[i]!r}"
        assert results[i] is not None, f"thread {i} produced no result"
        assert results[i]["status"] in ("submitted", "adopted",
                                        "pending_degraded", "uncertain")
    intents = cols["core_order_intents"].docs
    assert len(intents) == 1, f"one durable intent, got {len(intents)}"
    accepted_ids = {str(o.id) for o in broker.accepted.values()}
    assert len(accepted_ids) <= 1, "at most one accepted broker order"
    assert len(broker.submit_calls) <= 1
    with_ids = [r.get("broker_order_id") for r in results
                if r.get("broker_order_id")]
    assert len(set(with_ids)) <= 1
    # every thread that saw an order saw THE one accepted order; losers are
    # coherent pending/degraded states, never a second order
    if accepted_ids:
        assert set(with_ids) == accepted_ids
        assert intents[0]["broker_order_id"] in accepted_ids


def test_full_production_path_concurrency_single_intent_order_broker():
    """12 concurrent run_core_pass calls (the real production path): exactly
    one durable intent, one local order document, at most one accepted broker
    order, and zero swallowed thread exceptions."""
    broker = _SDKBroker()
    cols = _collections()
    cols["positions"].docs = [{"ticker": "SPY", "sleeve": "core",
                               "status": "OPEN", "qty": 0,
                               "avg_entry_price": None}]
    outcomes = [None] * 12
    errors = [None] * 12
    barrier = threading.Barrier(12)

    def worker(i):
        barrier.wait()
        try:
            outcomes[i] = core_sleeve.run_core_pass(now=etdt(2026, 8, 28, 13))
        except Exception as e:  # noqa: BLE001 — asserted below
            errors[i] = e

    patches = [
        patch.object(core_sleeve, "core_enabled", return_value=True),
        patch.object(core_sleeve, "fetch_spx_closes_completed",
                     return_value=[5000.0 + i * 0.1 for i in range(210)]),
        patch.object(core_sleeve, "fetch_spy_nbbo",
                     return_value=(499.98, 500.02, etdt(2026, 8, 28, 12, 59))),
        patch.object(core_sleeve, "get_collection",
                     side_effect=lambda n: cols.get(n) or _PlainCollection()),
        patch("execution.risk.get_collection",
              side_effect=lambda n: cols.get(n) or _PlainCollection()),
        patch("execution.risk.get_account",
              return_value={"equity": 100000.0, "last_equity": 100000.0,
                            "buying_power": 300000.0}),
        patch.object(core_sleeve, "_get_broker", return_value=broker),
        patch("execution.day_trade_guard.assert_not_day_trade",
              return_value=(True, "ok")),
        patch("execution.risk.get_trading_client", return_value=broker),
        patch.object(core_sleeve, "fetch_exchange_sessions",
                     return_value=[
                         {"date": "2026-08-27", "close": time(16, 0)},
                         {"date": "2026-08-28", "close": time(16, 0)}]),
    ]
    with patches[0], patches[1], patches[2], patches[3], patches[4], \
            patches[5], patches[6], patches[7], patches[8], patches[9]:
        threads = [threading.Thread(target=worker, args=(i,))
                   for i in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    for i in range(12):
        assert errors[i] is None, f"thread {i} raised {errors[i]!r}"
        assert outcomes[i] is not None
        assert outcomes[i]["status"] in ("submitted", "skipped", "hold",
                                         "adopted", "uncertain",
                                         "pending_degraded", "degraded",
                                         "error")
    assert len(cols["core_order_intents"].docs) == 1, "exactly one intent"
    assert len(cols["orders"].docs) == 1, "exactly one local order document"
    assert len(broker.accepted) <= 1, "at most one accepted broker order"
    assert len(broker.submit_calls) <= 1
    # every thread that reported a submission reported THE single order
    # (run_core_pass maps submitted/adopted alike to its own "submitted")
    sub_coids = {o.get("client_order_id") for o in outcomes
                 if o["status"] == "submitted"}
    assert len(sub_coids) <= 1
    assert broker.accepted and len(cols["orders"].docs) == 1


def test_unique_index_establishment_failure_degrades_without_submission():
    broker = _SDKBroker()
    cols = _collections()
    cols["core_order_intents"].fail_index_establishment = True
    now = etdt(2026, 8, 28, 13)
    r = core_sleeve.submit_core_order_atomic(broker, "buy", 100, 500.01, now,
                                             cols["core_state"],
                                             cols["core_order_intents"],
                                             cols["orders"])
    assert r["status"] == "pending_degraded"
    assert broker.submit_calls == [], "no submit without a PROVEN unique index"
    assert broker.lookup_calls == []
    assert cols["core_order_intents"].docs == [], "no intent without the index"


def test_retry_uses_persisted_intent_values_not_recomputed_call_args():
    broker = _SDKBroker()
    cols = _collections()
    now = etdt(2026, 8, 28, 13)

    def _boom(req):
        raise ConnectionError("crash after intent insert, before submit")

    with patch.object(broker, "submit_order", side_effect=_boom):
        r1 = core_sleeve.submit_core_order_atomic(
            broker, "buy", 100, 500.01, now, cols["core_state"],
            cols["core_order_intents"], cols["orders"])
    assert r1["status"] == "uncertain"
    # retry recomputes DIFFERENT caller arguments — they must NOT win over
    # the immutable persisted intent (qty/side/limit)
    r2 = core_sleeve.submit_core_order_atomic(
        broker, "buy", 77, 999.0, now, cols["core_state"],
        cols["core_order_intents"], cols["orders"])
    assert r2["status"] == "submitted"
    assert r2["qty"] == 100 and r2["limit_price"] == 500.01
    req = broker.submit_calls[0]
    assert req.qty == 100 and float(req.limit_price) == 500.01
    intent = cols["core_order_intents"].find_one({})
    assert intent["qty"] == 100 and intent["limit_price"] == 500.01


def test_adopted_order_persists_complete_broker_truth():
    now = etdt(2026, 8, 28, 13)
    coid = core_sleeve.deterministic_client_order_id(now, "buy")
    live = _broker_order(coid, status=OrderStatus.PARTIALLY_FILLED,
                         filled_qty="40")
    live.filled_avg_price = "500.37"
    live.filled_at = datetime(2026, 8, 28, 17, 5, tzinfo=timezone.utc)
    broker = _SDKBroker()
    broker.accepted[coid] = live
    cols = _collections()
    r = core_sleeve.submit_core_order_atomic(broker, "buy", 100, 500.01, now,
                                             cols["core_state"],
                                             cols["core_order_intents"],
                                             cols["orders"])
    assert r["status"] == "adopted"
    # complete adopted truth: identity, status, qty, side, limit/fill price,
    # filled qty, fill timestamps — broker-reported, not invented
    assert r["broker_order_id"] == str(live.id)
    assert r["broker_status"] == "partially_filled"
    assert r["broker_qty"] == 100.0
    assert r["broker_side"] == "buy"
    assert r["broker_limit_price"] == 500.01
    assert r["broker_filled_avg_price"] == 500.37
    assert r["broker_filled_qty"] == 40
    assert r["broker_filled_at"] == datetime(2026, 8, 28, 17, 5,
                                             tzinfo=timezone.utc)
    assert r["broker_created_at"] is not None
    intent = cols["core_order_intents"].find_one({})
    assert intent["broker_filled_avg_price"] == 500.37
    assert intent["broker_filled_qty"] == 40
    assert intent["broker_filled_at"] == live.filled_at


def test_submitted_order_doc_atomic_upsert_by_client_identity():
    broker = _SDKBroker()
    cols = _collections()
    now = etdt(2026, 8, 28, 13)
    r1 = core_sleeve.submit_core_order_atomic(broker, "buy", 100, 500.01, now,
                                              cols["core_state"],
                                              cols["core_order_intents"],
                                              cols["orders"])
    coid = r1["client_order_id"]
    # first persist (production upsert) → exactly one doc keyed by identity
    core_sleeve.persist_core_order_doc(cols["orders"], coid, r1, "SPY", "buy",
                                       500.01, 100, etdt(2026, 8, 28, 12, 59),
                                       "leveraged", 1.35, 162, "drift_band:0.0600",
                                       now)
    # a duplicate/late persist of the SAME identity must not create a second
    core_sleeve.persist_core_order_doc(cols["orders"], coid, r1, "SPY", "buy",
                                       500.01, 100, etdt(2026, 8, 28, 12, 59),
                                       "leveraged", 1.35, 162, "drift_band:0.0600",
                                       now)
    docs = [d for d in cols["orders"].find({"client_order_id": coid})]
    assert len(docs) == 1, "atomic unique upsert by client_order_id"
    assert docs[0]["client_order_id"] == coid
    assert docs[0]["alpaca_status"] == "accepted"
    assert docs[0]["filled_qty"] == 0


def test_crash_before_submit_retry_submits_exactly_once():
    broker = _SDKBroker()
    cols = _collections()
    now = etdt(2026, 8, 28, 13)

    def _boom(req):
        raise ConnectionError("process crash before submit reaches broker")

    with patch.object(broker, "submit_order", side_effect=_boom):
        r1 = core_sleeve.submit_core_order_atomic(
            broker, "buy", 100, 500.01, now, cols["core_state"],
            cols["core_order_intents"], cols["orders"])
    assert r1["status"] == "uncertain"
    r2 = core_sleeve.submit_core_order_atomic(
        broker, "buy", 100, 500.01, now, cols["core_state"],
        cols["core_order_intents"], cols["orders"])
    assert r2["status"] == "submitted"
    assert len(broker.submit_calls) == 1
    assert len(cols["core_order_intents"].docs) == 1


def test_crash_after_accept_before_ack_adopts_broker_truth():
    broker = _SDKBroker()
    cols = _collections()
    now = etdt(2026, 8, 28, 13)
    original = broker.submit_order
    # broker accepts, then the ack is lost (crash before local update)
    def _accept_then_drop(req):
        order = original(req)
        raise ConnectionError("crash after broker acceptance, before ack")
    with patch.object(broker, "submit_order", side_effect=_accept_then_drop):
        r1 = core_sleeve.submit_core_order_atomic(
            broker, "buy", 100, 500.01, now, cols["core_state"],
            cols["core_order_intents"], cols["orders"])
    assert r1["status"] == "adopted"
    assert r1["broker_order_id"] == str(list(broker.accepted.values())[0].id)
    r2 = core_sleeve.submit_core_order_atomic(
        broker, "buy", 100, 500.01, now, cols["core_state"],
        cols["core_order_intents"], cols["orders"])
    assert r2["status"] == "adopted" and r2["broker_order_id"] \
        == r1["broker_order_id"]
    assert len(broker.submit_calls) == 1  # never a second order


# ── 3. ET-session identity and same-session dedup across UTC midnight ──────

def test_client_identity_and_dedup_survive_utc_midnight_inside_et_session():
    # 2026-08-28 20:30 ET == 2026-08-29 00:30 UTC (UTC day already rolled);
    # 19:00 ET Aug 28 == 23:00 UTC Aug 28 — same ET session.
    late_et = datetime(2026, 8, 29, 0, 30, tzinfo=timezone.utc)
    earlier = etdt(2026, 8, 28, 19, 0)       # 2026-08-28 23:00 UTC
    assert core_sleeve.deterministic_client_order_id(late_et, "buy") \
        == core_sleeve.deterministic_client_order_id(earlier, "buy")
    broker = _SDKBroker()
    cols = _collections()
    # order placed at 19:00 ET Aug 28 (UTC Aug 28) …
    r1 = core_sleeve.submit_core_order_atomic(broker, "buy", 100, 500.01,
                                              earlier, cols["core_state"],
                                              cols["core_order_intents"],
                                              cols["orders"])
    assert r1["status"] == "submitted"
    cols["orders"].insert_one({"ticker": "SPY", "sleeve": "core",
                               "side": "buy", "status": "submitted",
                               "createdAt": earlier,
                               "et_session": "2026-08-28"})
    # … retried at 20:30 ET the SAME ET session (UTC day already rolled over):
    # same client identity, no second accepted order.
    r2 = core_sleeve.submit_core_order_atomic(broker, "buy", 100, 500.01,
                                              late_et, cols["core_state"],
                                              cols["core_order_intents"],
                                              cols["orders"])
    assert r2["broker_order_id"] == r1["broker_order_id"]
    assert len(broker.accepted) == 1
    # the churn-guard dedup is ET-session keyed, not UTC-midnight keyed
    assert core_sleeve._core_order_exists_this_session(late_et, cols["orders"])
    next_session = etdt(2026, 8, 31, 13)
    assert not core_sleeve._core_order_exists_this_session(
        next_session, cols["orders"])


def test_order_doc_carries_et_session_for_dedup():
    cols = _collections()
    docs = [{
        "ticker": "SPY", "sleeve": "core", "side": "buy", "status": "submitted",
        "createdAt": datetime(2026, 8, 28, 23, 0, tzinfo=timezone.utc),
        "et_session": "2026-08-28",
    }]
    assert core_sleeve._core_order_exists_this_session(
        datetime(2026, 8, 29, 0, 30, tzinfo=timezone.utc),  # 20:30 ET same session
        _UniqueCollection(docs))
    # legacy docs without et_session still classify by createdAt in ET
    legacy = [{
        "ticker": "SPY", "sleeve": "core", "side": "buy", "status": "submitted",
        "createdAt": datetime(2026, 8, 28, 23, 0, tzinfo=timezone.utc),
    }]
    assert core_sleeve._core_order_exists_this_session(
        datetime(2026, 8, 29, 0, 30, tzinfo=timezone.utc),
        _UniqueCollection(legacy))


# ── 4. authoritative exchange calendar with actual close times ──────────────

# Authoritative NYSE-style calendar around Thanksgiving 2026 (Nov 26 holiday,
# Nov 27 half-day closing 13:00 ET). Weekday approximation over the same span
# would count the holiday — the exact 20-vs-21 discriminator.
CAL = [
    {"date": "2026-11-20", "close": time(16, 0)},
    {"date": "2026-11-23", "close": time(16, 0)},
    {"date": "2026-11-24", "close": time(16, 0)},
    {"date": "2026-11-25", "close": time(16, 0)},
    # 2026-11-26 Thanksgiving — closed (absent)
    {"date": "2026-11-27", "close": time(13, 0)},   # half day
    {"date": "2026-11-30", "close": time(16, 0)},
    {"date": "2026-12-01", "close": time(16, 0)},
]


def _et_wall(y, m, d, hh, mm=0):
    """True America/New_York wall clock (handles EST in November fixtures)."""
    return datetime(y, m, d, hh, mm, tzinfo=ZoneInfo("America/New_York"))


def test_half_day_completes_at_its_actual_close_not_16et():
    # 13:30 ET on the half-day: session already closed at 13:00 → completed
    assert core_sleeve._latest_completed_session(
        _et_wall(2026, 11, 27, 13, 30), CAL) == "2026-11-27"
    # 12:59 ET on the half-day: still incomplete
    assert core_sleeve._latest_completed_session(
        _et_wall(2026, 11, 27, 12, 59), CAL) == "2026-11-25"
    # full-day session incomplete until 16:00 ET
    assert core_sleeve._latest_completed_session(
        _et_wall(2026, 11, 30, 15, 59), CAL) == "2026-11-27"
    assert core_sleeve._latest_completed_session(
        _et_wall(2026, 11, 30, 16, 0), CAL) == "2026-11-30"


def test_holiday_excluded_exact_20_vs_21_interval_counts():
    # Authoritative June 2026 window with Jun 19 (Juneteenth) absent and the
    # Jul 3 observed holiday absent. Anchor: the Jun 1 session.
    win = [{"date": f"2026-06-{d:02d}", "close": time(16, 0)}
           for d in range(1, 31)
           if date(2026, 6, d).weekday() < 5 and d != 19] \
        + [{"date": "2026-07-01", "close": time(16, 0)},
           {"date": "2026-07-02", "close": time(16, 0)},
           {"date": "2026-07-06", "close": time(16, 0)}]
    anchor = etdt(2026, 6, 1, 13)
    # Through Jun 30 close: the weekday fallback would count 21 weekdays
    # (Jun 2..30) — but the authoritative calendar counts exactly 20 because
    # Jun 19 was a holiday. 20 < 21 → interval NOT elapsed.
    weekday_approx = sum(1 for d in range(2, 31) if date(2026, 6, d).weekday() < 5)
    assert weekday_approx == 21
    n20 = core_sleeve.count_completed_sessions_since(
        anchor, etdt(2026, 6, 30, 16, 1), win)
    assert n20 == 20
    # The next eligible session (Jul 1) completes → exactly 21 → trigger.
    n21 = core_sleeve.count_completed_sessions_since(
        anchor, etdt(2026, 7, 1, 16, 1), win)
    assert n21 == 21
    # Intraday Jul 1 (before any close): still 20 — incomplete session excluded.
    assert core_sleeve.count_completed_sessions_since(
        anchor, etdt(2026, 7, 1, 13), win) == 20


def test_missing_calendar_fails_closed_no_weekday_approximation():
    # no authoritative sessions → no interval count, never weekday guessing
    assert core_sleeve.count_completed_sessions_since(
        etdt(2026, 7, 1, 13), etdt(2026, 8, 28, 13), None) == 0
    assert core_sleeve.count_completed_sessions_since(
        etdt(2026, 7, 1, 13), etdt(2026, 8, 28, 13), []) == 0
    assert core_sleeve._latest_completed_session(etdt(2026, 8, 28, 13),
                                                 None) is None


def test_sdk_calendar_datetime_close_preserves_half_day():
    """The installed alpaca-py 0.43.2 Calendar model carries `close` as a
    NAIVE datetime (e.g. datetime(2026, 11, 27, 13, 0) on a half-day). The
    old code failed the isinstance(time) check and FABRICATED 16:00 for every
    such row, silently un-completing real half-days."""
    from alpaca.trading.models import Calendar
    half = Calendar(date="2026-11-27", open="09:30", close="13:00")
    full = Calendar(date="2026-11-30", open="09:30", close="16:00")
    assert isinstance(half.close, datetime) and not isinstance(
        half.close, time), "precondition: SDK close is a naive datetime"
    d, c = core_sleeve._session_date_close(half)
    assert d == "2026-11-27" and c == time(13, 0), \
        "SDK datetime close must be honored exactly"
    # 13:30 ET on the half-day → completed; 12:59 → not yet
    assert core_sleeve._latest_completed_session(
        _et_wall(2026, 11, 27, 13, 30), [half]) == "2026-11-27"
    assert core_sleeve._latest_completed_session(
        _et_wall(2026, 11, 27, 12, 59), [half]) is None
    # full-day SDK row completes at 16:00, not before
    assert core_sleeve._latest_completed_session(
        _et_wall(2026, 11, 30, 15, 59), [half, full]) == "2026-11-27"
    assert core_sleeve._latest_completed_session(
        _et_wall(2026, 11, 30, 16, 0), [half, full]) == "2026-11-30"
    # and a fetch from a broker serving real SDK rows keeps the real closes
    broker = SimpleNamespace(get_calendar=lambda req: [half, full])
    with patch.object(core_sleeve, "_get_broker", return_value=broker):
        sessions = core_sleeve.fetch_exchange_sessions(
            _et_wall(2026, 11, 27, 13, 30))
    half_row = next(s for s in sessions if s["date"] == "2026-11-27")
    assert half_row["close"] == time(13, 0), "half-day keeps its real close"


def test_malformed_close_metadata_fails_closed_never_16et():
    """A calendar row with MISSING or malformed close metadata must fail
    closed — never fabricate 16:00 (the old fallback)."""
    missing = {"date": "2026-11-27"}                       # close absent
    garbage = {"date": "2026-11-27", "close": "sometime"}  # unparseable
    # latest-completed answers None (fail closed) — not 16:00 completion
    assert core_sleeve._latest_completed_session(
        _et_wall(2026, 11, 27, 20, 0), [missing]) is None
    assert core_sleeve._latest_completed_session(
        _et_wall(2026, 11, 27, 20, 0), [garbage]) is None
    # interval counting fails closed to 0 across the malformed calendar
    ok_row = {"date": "2026-11-25", "close": time(16, 0)}
    assert core_sleeve.count_completed_sessions_since(
        etdt(2026, 11, 1, 13), _et_wall(2026, 11, 27, 20, 0),
        [ok_row, missing]) == 0
    assert core_sleeve.count_completed_sessions_since(
        etdt(2026, 11, 1, 13), _et_wall(2026, 11, 27, 20, 0),
        [ok_row, garbage]) == 0
    # fetch path: a malformed broker row raises — the caller degrades
    broker = SimpleNamespace(get_calendar=lambda req: [ok_row, missing])
    with patch.object(core_sleeve, "_get_broker", return_value=broker):
        with pytest.raises(ValueError):
            core_sleeve.fetch_exchange_sessions(_et_wall(2026, 11, 27, 13, 30))


def test_run_core_pass_degrades_when_calendar_unavailable():
    broker = _SDKBroker()
    cols = _collections()
    cols["positions"].docs = [{"ticker": "SPY", "sleeve": "core",
                               "status": "OPEN", "qty": 120,
                               "avg_entry_price": 500.0}]
    cols["core_state"].docs = [dict(_SEED_STATE)]
    # drift strongly exceeds the band, but the calendar fetch fails → degraded
    def _no_calendar(now, lookback_days=90):
        raise ConnectionError("exchange calendar unavailable")
    with patch.object(core_sleeve, "fetch_exchange_sessions",
                      side_effect=_no_calendar), \
         patch.object(core_sleeve, "core_enabled", return_value=True), \
         patch.object(core_sleeve, "fetch_spx_closes_completed",
                      return_value=[5000.0 + i * 0.1 for i in range(210)]), \
         patch.object(core_sleeve, "fetch_spy_nbbo",
                      return_value=(499.98, 500.02,
                                    etdt(2026, 8, 28, 12, 59))), \
         patch.object(core_sleeve, "get_collection",
                      side_effect=lambda n: cols.get(n) or _PlainCollection()), \
         patch("execution.risk.get_collection",
               side_effect=lambda n: cols.get(n) or _PlainCollection()), \
         patch("execution.risk.get_account",
               return_value={"equity": 100000.0, "buying_power": 300000.0}), \
         patch.object(core_sleeve, "_get_broker", return_value=broker), \
         patch("execution.day_trade_guard.assert_not_day_trade",
               return_value=(True, "ok")), \
         patch("execution.risk.get_trading_client", return_value=broker):
        result = core_sleeve.run_core_pass(now=etdt(2026, 8, 28, 13))
    assert result["status"] == "degraded"
    assert "session_calendar_unavailable" in (result.get("reason") or "")
    assert broker.submit_calls == []
    st = cols["core_state"].find_one({"_id": "core"})
    assert st["status"] == "degraded"
    # empty calendar payload is likewise unavailable, not "zero sessions"
    with patch.object(core_sleeve, "fetch_exchange_sessions",
                      return_value=[]), \
         patch.object(core_sleeve, "core_enabled", return_value=True), \
         patch.object(core_sleeve, "fetch_spx_closes_completed",
                      return_value=[5000.0 + i * 0.1 for i in range(210)]), \
         patch.object(core_sleeve, "fetch_spy_nbbo",
                      return_value=(499.98, 500.02,
                                    etdt(2026, 8, 28, 12, 59))), \
         patch.object(core_sleeve, "get_collection",
                      side_effect=lambda n: cols.get(n) or _PlainCollection()), \
         patch("execution.risk.get_collection",
               side_effect=lambda n: cols.get(n) or _PlainCollection()), \
         patch("execution.risk.get_account",
               return_value={"equity": 100000.0, "buying_power": 300000.0}), \
         patch.object(core_sleeve, "_get_broker", return_value=broker), \
         patch("execution.day_trade_guard.assert_not_day_trade",
               return_value=(True, "ok")), \
         patch("execution.risk.get_trading_client", return_value=broker):
        result = core_sleeve.run_core_pass(now=etdt(2026, 8, 28, 13, 30))
    assert result["status"] == "degraded" and broker.submit_calls == []


# ── 5. adopted broker truth, not invented local status ─────────────────────

def test_submitted_and_adopted_orders_persist_broker_reported_status():
    broker = _SDKBroker()
    cols = _collections()
    now = etdt(2026, 8, 28, 13)
    r = core_sleeve.submit_core_order_atomic(broker, "buy", 100, 500.01, now,
                                             cols["core_state"],
                                             cols["core_order_intents"],
                                             cols["orders"])
    live = broker.accepted[r["client_order_id"]]
    assert r["status"] == "submitted"
    assert r["broker_status"] == live.status.value  # broker-reported, verbatim
    intent = cols["core_order_intents"].find_one({})
    assert intent["broker_status"] == live.status.value

    # adoption path: a partially-filled live order under THIS retry's
    # deterministic client_order_id is adopted with its real status/identity/
    # quantities — nothing is invented locally
    broker2 = _SDKBroker()
    cols2 = _collections()
    coid2 = core_sleeve.deterministic_client_order_id(now, "buy")
    live2 = _broker_order(coid2, status=OrderStatus.PARTIALLY_FILLED,
                          filled_qty="40")
    broker2.accepted[coid2] = live2
    r2 = core_sleeve.submit_core_order_atomic(broker2, "buy", 100, 500.01,
                                              now, cols2["core_state"],
                                              cols2["core_order_intents"],
                                              cols2["orders"])
    assert r2["status"] == "adopted"
    assert r2["broker_order_id"] == str(live2.id)
    assert r2["broker_status"] == "partially_filled"
    assert r2.get("broker_filled_qty") == 40
    intent2 = cols2["core_order_intents"].find_one({})
    assert intent2["broker_status"] == "partially_filled"
    assert intent2["broker_order_id"] == str(live2.id)


_SEED_STATE = {
    "_id": "core", "status": "hold", "last_rebalance": etdt(2026, 7, 1, 13),
    "current_shares": 0, "cumulative_filled_qty": 0, "applied_filled_qty": 0,
    "client_order_id": None, "broker_order_id": None, "equity": 100000.0,
    "target_pct": 0.60, "regime": "leveraged", "lev_target": 1.35,
    "core_max_heat": 0.35, "heat_semantics": "incremental_margin_v1",
    "spy_price": 500.0,
}
