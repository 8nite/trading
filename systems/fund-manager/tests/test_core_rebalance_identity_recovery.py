"""VAL-CORE-004 rebalance-identity recovery (bounded completion after the
independent audit of 88d2709).

Pins the audited gaps: (1) the deterministic client_order_id is a STABLE
per-ET-session rebalance identity — it cannot fork merely because a
crash-retry's recomputed target flips side (or changes qty/limit); a
side-flipping retry must resolve the original uncertain intent (adopt the
broker-accepted order or prove not-found) BEFORE any opposite-side intent
can exist; (2) the public run_core_pass outcome exposes the complete
authoritative broker truth plus the immutable persisted intent values — not
only order_id or the retry's recomputed locals; (3) one non-serialized
12-thread barrier race over the COMPLETE run_core_pass path proves every
thread outcome, one durable intent, one local order document, exactly one
submit call, and at most one broker order. Fixtures only — no live order,
no default-Mongo write.
"""

import ast
import contextlib
import inspect
import threading
import textwrap
from datetime import datetime, time, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from execution import core_sleeve
from test_core_intent_calendar_repair import _SDKBroker, etdt
from test_core_persistence_repair import (
    _accepted_order,
    _seed_crash_after_accept_state,
)

# Side-independent rebalance identity: sleeve + symbol + ET session.
COID = "fm2core-SPY-20260828"


@pytest.fixture(autouse=True)
def _core_sleeve_enabled(monkeypatch):
    """Enable the core sleeve flag for the duration of each test (env-flag-
    gated behavior, default OFF): without it run_core_pass returns the
    flag-off disabled outcome, which carries none of the broker truth keys
    the submission-path assertions read."""
    monkeypatch.setenv("CORE_SLEEVE_ENABLED", "1")


def _core_row(qty):
    return {"ticker": "SPY", "sleeve": "core", "status": "OPEN",
            "qty": qty, "avg_entry_price": None}


class _AtomicCollection:
    """Small Mongo-shaped fixture with real identity boundaries.

    Unique indexes are not implied by a fixture lock.  Index creation scans
    existing rows, insert/upsert checks the installed unique keys at the
    actual write boundary, and all reads use the query operators used by the
    production resolver.
    """

    def __init__(self, docs=None, *, upsert_barrier=None,
                 insert_barrier=None):
        self.docs = [dict(doc) for doc in (docs or [])]
        self._indexes = {}
        self._lock = threading.RLock()
        self.upsert_barrier = upsert_barrier
        self.insert_barrier = insert_barrier
        self.index_calls = []
        self.find_one_and_update_calls = []
        self.duplicate_key_errors = 0
        self.duplicate_errors = []
        self.conflicting_update_errors = 0

    @staticmethod
    def _matches(doc, query):
        if not query:
            return True
        if "$or" in query:
            return any(_AtomicCollection._matches(doc, part)
                       for part in query["$or"])
        if "$and" in query:
            return all(_AtomicCollection._matches(doc, part)
                       for part in query["$and"])
        for key, expected in query.items():
            if key.startswith("$"):
                continue
            actual = doc.get(key)
            if isinstance(expected, dict):
                if "$in" in expected and actual not in expected["$in"]:
                    return False
                if "$type" in expected:
                    if expected["$type"] == "string" and type(actual) is not str:
                        return False
                if "$eq" in expected and actual != expected["$eq"]:
                    return False
                continue
            if actual != expected:
                return False
        return True

    @staticmethod
    def _partial_matches(doc, partial):
        return _AtomicCollection._matches(doc, partial)

    def _unique_specs(self):
        return [
            spec for spec in self._indexes.values()
            if spec.get("unique")
        ]

    def _raise_duplicate(self, message):
        error = DuplicateKeyError(message)
        self.duplicate_key_errors += 1
        self.duplicate_errors.append(error)
        raise error

    def _violates_unique(self, candidate, *, ignore=None):
        for spec in self._unique_specs():
            if not self._partial_matches(candidate,
                                         spec.get("partialFilterExpression")):
                continue
            fields = [field for field, _direction in spec["key"]]
            for existing in self.docs:
                if existing is ignore:
                    continue
                if not self._partial_matches(
                        existing, spec.get("partialFilterExpression")):
                    continue
                if all(existing.get(field) == candidate.get(field)
                       for field in fields):
                    return spec
        return None

    def create_index(self, keys, unique=False, name=None,
                     partialFilterExpression=None):
        key_list = list(keys) if isinstance(keys, list) else [(keys, 1)]
        spec = {
            "key": key_list,
            "unique": bool(unique),
        }
        if partialFilterExpression is not None:
            spec["partialFilterExpression"] = dict(partialFilterExpression)
        with self._lock:
            # A one-document build is valid.  Only actual duplicate indexed
            # rows raise DuplicateKeyError, never synthetic DDL contention.
            if unique:
                seen = []
                for doc in self.docs:
                    if not self._partial_matches(doc, partialFilterExpression):
                        continue
                    identity = tuple(doc.get(field) for field, _ in key_list)
                    if identity in seen:
                        self._raise_duplicate(
                            "E11000 duplicate key during index build")
                    seen.append(identity)
            self._indexes[name or "idx"] = spec
            self.index_calls.append((key_list, bool(unique), name,
                                     partialFilterExpression))

    def index_information(self):
        with self._lock:
            return {name: dict(spec) for name, spec in self._indexes.items()}

    def find(self, query=None, *args, **kwargs):
        with self._lock:
            return [dict(doc) for doc in self.docs
                    if self._matches(doc, query)]

    def find_one(self, query=None, *args, **kwargs):
        with self._lock:
            for doc in self.docs:
                if self._matches(doc, query):
                    return dict(doc)
        return None

    def insert_one(self, doc):
        with self._lock:
            conflict = self._violates_unique(doc)
        if self.insert_barrier is not None and not conflict:
            # All concurrent writers meet at the actual insert boundary.  The
            # winner is selected by the unique-index check below.
            self.insert_barrier.wait(timeout=5)
        return self._insert_after_boundary(doc)

    def _insert_after_boundary(self, doc):
        with self._lock:
            if self._violates_unique(doc):
                self._raise_duplicate("E11000 duplicate key at insert")
            self.docs.append(dict(doc))
            return SimpleNamespace(inserted_id=doc.get("_id", "inserted"))

    def update_one(self, query, update, upsert=False, **kwargs):
        set_fields = dict(update.get("$set", {}))
        insert_fields = dict(update.get("$setOnInsert", {}))
        if set(set_fields).intersection(insert_fields):
            self.conflicting_update_errors += 1
            raise ValueError("conflicting $set/$setOnInsert update paths")

        coid = query.get("client_order_id")
        with self._lock:
            matched_before = next(
                (doc for doc in self.docs if self._matches(doc, query)), None)
        if upsert and self.upsert_barrier is not None and coid is not None \
                and matched_before is None:
            # All callers cross the actual update/upsert boundary.  The
            # unique check below, not a fixture-wide lock, decides the winner.
            self.upsert_barrier.wait(timeout=5)
        with self._lock:
            if matched_before is not None:
                doc = next(
                    (item for item in self.docs if self._matches(item, query)),
                    None)
                if doc is not None:
                    candidate = dict(doc)
                    candidate.update(set_fields)
                    if self._violates_unique(candidate, ignore=doc):
                        self._raise_duplicate("E11000 duplicate key at update")
                    doc.update(set_fields)
                    return SimpleNamespace(
                        matched_count=1, modified_count=1, upserted_id=None)
            if not upsert:
                return SimpleNamespace(
                    matched_count=0, modified_count=0, upserted_id=None)
            candidate = dict(insert_fields)
            candidate.update(set_fields)
            if self._violates_unique(candidate):
                self._raise_duplicate("E11000 duplicate key at upsert")
            self.docs.append(candidate)
            return SimpleNamespace(
                matched_count=0, modified_count=0,
                upserted_id=candidate.get("_id", "upserted"))

    def find_one_and_update(self, query, update, **kwargs):
        self.find_one_and_update_calls.append(
            (dict(query), dict(update), dict(kwargs)))
        with self._lock:
            for doc in self.docs:
                if not self._matches(doc, query):
                    continue
                before = dict(doc)
                doc.update(update.get("$set", {}))
                if kwargs.get("return_document") is ReturnDocument.AFTER:
                    return dict(doc)
                return before
        return None

    def replace_one(self, query, replacement, upsert=False, **kwargs):
        with self._lock:
            for index, doc in enumerate(self.docs):
                if self._matches(doc, query):
                    if self._violates_unique(replacement, ignore=doc):
                        self._raise_duplicate(
                            "E11000 duplicate key at replace")
                    self.docs[index] = dict(replacement)
                    return SimpleNamespace(
                        matched_count=1, modified_count=1, upserted_id=None)
            if upsert:
                if self._violates_unique(replacement):
                    self._raise_duplicate("E11000 duplicate key at replace")
                self.docs.append(dict(replacement))
                return SimpleNamespace(
                    matched_count=0, modified_count=0,
                    upserted_id=replacement.get("_id", "upserted"))
        return SimpleNamespace(matched_count=0, modified_count=0,
                               upserted_id=None)


def _collections(*, upsert_barrier=None, intent_insert_barrier=None,
                 intent_docs=None, orders=None):
    return {
        "positions": _AtomicCollection(),
        "orders": orders or _AtomicCollection(upsert_barrier=upsert_barrier),
        "core_state": _AtomicCollection(),
        "core_order_intents": _AtomicCollection(
            intent_docs, insert_barrier=intent_insert_barrier),
    }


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
                     side_effect=lambda name: cols.get(name, _AtomicCollection())),
        patch("execution.risk.get_collection",
              side_effect=lambda name: cols.get(name, _AtomicCollection())),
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
                                    "close": time(16, 0)},
                                   {"date": "2026-08-28",
                                    "close": time(16, 0)}]),
    ]


def test_client_order_id_is_side_independent_rebalance_identity():
    """The client identity derives from sleeve + SPY + ET session + the
    session's single rebalance slot — never from the recomputed side
    (nor qty/price): a side-flipping retry derives the SAME id and must
    resolve the original intent instead of forking a second one."""
    now = etdt(2026, 8, 28, 13)
    b = core_sleeve.deterministic_client_order_id(now, "buy")
    s = core_sleeve.deterministic_client_order_id(now, "sell")
    assert b == s == COID, "rebalance identity cannot fork on side"
    # same ET session across the UTC-midnight boundary, any side
    late_same_session = datetime(2026, 8, 29, 0, 30, tzinfo=timezone.utc)
    assert core_sleeve.deterministic_client_order_id(late_same_session, "sell") == b
    # a new ET session is a new rebalance identity
    monday = etdt(2026, 8, 31, 13)
    assert core_sleeve.deterministic_client_order_id(monday, "buy") != b


def test_side_flip_retry_adopts_original_intent_never_submits_opposite_side():
    """Broker accepted the original BUY (120 @ 500.02) and the worker crashed
    before any local acknowledgment. The retry's fresh recomputation (equity
    100k, mid 500.0, lev 1.35 → target 162 < owned 200) flips the side to
    SELL 38 @ 499.98: it must ADOPT the original intent and its accepted
    order — one durable intent, one local order document, no second (and
    never an opposite-side) broker submission."""
    broker = _SDKBroker()
    cols = _collections()
    now = etdt(2026, 8, 28, 13)
    cols["core_order_intents"].docs = [
        _valid_intent(status="submitting", claimedAt=now)
    ]
    broker.accepted[COID] = _accepted_order(COID, qty="120", filled_qty="100")
    accepted = broker.accepted[COID]
    cols["positions"].docs = [_core_row(200)]
    with contextlib.ExitStack() as st:
        for p in _run_core_patches(cols, broker, spy_nbbo=(499.98, 500.02),
                                     equity=100000.0):
            st.enter_context(p)
        outcome = core_sleeve.run_core_pass(now=now)
    assert broker.submit_calls == [], (
        "side-flipping retry must resolve the original uncertain intent, "
        "never submit an opposite-side order")
    assert broker.lookup_calls == [COID], "the explicit fake handled lookup"
    assert len(broker.accepted) == 1, "at most one broker order exists"
    assert outcome["status"] == "submitted"
    assert outcome["side"] == "buy", "immutable persisted intent side"
    assert outcome["shares"] == 120, "persisted intent shares, not recomputed 38"
    assert outcome["limit_price"] == 500.02, "intent limit, not recomputed 499.98"
    assert outcome["broker_order_id"] == str(accepted.id)
    assert outcome["broker_filled_qty"] == 100, "complete adopted broker truth"
    adopted_truth = core_sleeve._broker_truth_fields(accepted)
    _assert_public_success(
        outcome, provenance="adopted", shares=120,
        broker_truth=adopted_truth, regime="unavailable",
        lev_target=1.0, target_shares=0, reason="intent_recovery",
    )
    intents = cols["core_order_intents"].docs
    assert len(intents) == 1, "one durable intent — no opposite-side fork"
    assert intents[0]["side"] == "buy" and intents[0]["qty"] == 120
    assert intents[0]["status"] == "accepted"
    docs = [d for d in cols["orders"].find({"sleeve": "core"})]
    assert len(docs) == 1, "one unique local order document"
    doc = docs[0]
    assert doc["client_order_id"] == COID
    _assert_local_order(
        doc, provenance="adopted", shares=120, broker_truth=adopted_truth,
        entry_price=500.0, regime="unavailable", lev_target=1.0,
        target_shares=0, reason="intent_recovery",
    )


def test_side_flip_retry_before_submit_stays_on_original_intent():
    """Same fork hazard one crash earlier: the intent exists (original BUY)
    but was never submitted. The retry's recomputation flips to SELL — it
    must submit the ORIGINAL intent values (immutable), never the recomputed
    opposite side, and still end with one intent and one broker order."""
    broker = _SDKBroker()
    cols = _collections()
    now = etdt(2026, 8, 28, 13)
    cols["core_order_intents"].docs = [
        _valid_intent(status="pending_submit", claimedAt=None)
    ]
    cols["positions"].docs = [_core_row(200)]
    with contextlib.ExitStack() as st:
        for p in _run_core_patches(cols, broker, spy_nbbo=(499.98, 500.02),
                                     equity=100000.0):
            st.enter_context(p)
        outcome = core_sleeve.run_core_pass(now=now)
    assert outcome["status"] == "submitted"
    assert outcome["side"] == "buy" and outcome["shares"] == 120
    assert outcome["limit_price"] == 500.02
    assert len(broker.submit_calls) == 1
    assert broker.lookup_calls == [COID]
    req = broker.submit_calls[0]
    assert req.side.value == "buy" and int(req.qty) == 120
    assert req.client_order_id == COID
    submitted_truth = core_sleeve._broker_truth_fields(broker.accepted[COID])
    _assert_public_success(
        outcome, provenance="submitted", shares=120,
        broker_truth=submitted_truth, regime="unavailable",
        lev_target=1.0, target_shares=0, reason="intent_recovery",
    )
    assert len(cols["core_order_intents"].docs) == 1
    assert len(cols["orders"].docs) == 1
    _assert_local_order(
        cols["orders"].docs[0], provenance="submitted", shares=120,
        broker_truth=submitted_truth, entry_price=500.0,
        regime="unavailable", lev_target=1.0, target_shares=0,
        reason="intent_recovery",
    )


def test_run_core_pass_outcome_carries_complete_broker_truth_and_intent_values():
    """Fresh submission: the public outcome carries the immutable persisted
    intent values (side/shares/limit) AND every authoritative broker-reported
    truth field — not only order_id. This fixture's broker reports qty 100 /
    limit 500.01 regardless of the requested 162/500.02, proving truth is
    adopted from the broker, never echoed from request locals."""
    broker = _SDKBroker()
    cols = _collections()
    cols["positions"].docs = [_core_row(0)]
    with contextlib.ExitStack() as st:
        for p in _run_core_patches(cols, broker, spy_nbbo=(499.98, 500.02),
                                     equity=100000.0):
            st.enter_context(p)
        outcome = core_sleeve.run_core_pass(now=etdt(2026, 8, 28, 13))
    assert outcome["status"] == "submitted"
    assert outcome["broker_outcome"] == "submitted"
    assert outcome["client_order_id"] == COID
    assert outcome["side"] == "buy" and outcome["shares"] == 162
    assert outcome["limit_price"] == 500.02
    assert outcome["order_id"] == outcome["broker_order_id"]
    assert outcome["broker_status"] == "accepted"
    assert outcome["broker_qty"] == 100.0, "broker-reported, not the request"
    assert outcome["broker_side"] == "buy"
    assert outcome["broker_limit_price"] == 500.01, "broker-reported"
    assert outcome["broker_filled_qty"] == 0
    assert broker.lookup_calls == [COID]
    assert len(broker.submit_calls) == 1
    assert outcome["broker_filled_avg_price"] is None
    assert outcome["broker_filled_at"] is None
    assert isinstance(outcome["broker_created_at"], datetime)
    fresh_truth = core_sleeve._broker_truth_fields(broker.accepted[COID])
    _assert_public_success(
        outcome, provenance="submitted", shares=162,
        broker_truth=fresh_truth, regime="leveraged",
        lev_target=1.35, target_shares=162, reason="initial_entry",
    )
    doc = cols["orders"].docs[0]
    _assert_local_order(
        doc, provenance="submitted", shares=162, broker_truth=fresh_truth,
        entry_price=500.0, regime="leveraged", lev_target=1.35,
        target_shares=162, reason="initial_entry",
    )


def test_guard_order_side_flip_adopts_existing_intent_when_guards_never_fire():
    """Guard-order test: a crash-retry's recomputed target flips the side
    (buy 120 @ 500.02 → recomputed sell 38 @ 499.98) and every T+1/churn/
    heat/lot/risk guard sentinel would fail if called, yet the existing
    intent (COID) is adopted — one durable intent, one local order document,
    zero broker submit calls, and one broker order, with the adopted
    broker truth intact. Guards never fire: the retry resolves the original
    uncertain intent instead of submitting the recomputed opposite side."""
    broker = _SDKBroker()
    cols = _collections()
    now = etdt(2026, 8, 28, 13)
    _seed_crash_after_accept_state(cols, broker)
    cols["orders"].docs = [{"client_order_id": COID, "sleeve": "core",
                            "side": "buy", "shares": 120,
                            "limit_price": 500.02, "filled_qty": 0,
                            "broker_filled_qty": 0}]
    guard_names = (
        "params", "regime_data", "regime", "account", "quote", "ownership", "hold",
        "calendar", "t1_whole_sleeve", "churn", "heat", "lot_t1", "risk",
        "target", "limit",
    )
    guard_calls = {name: 0 for name in guard_names}

    def _guard_sentinel(kind):
        def _fail(*a, **k):
            guard_calls[kind] += 1
            raise AssertionError(
                f"{kind} guard sentinel must never fire on the adopted path")
        return _fail

    with contextlib.ExitStack() as st:
        for p in _run_core_patches(cols, broker, spy_nbbo=(499.98, 500.02),
                                     equity=100000.0):
            st.enter_context(p)
        # Existing-intent recovery is intentionally before every
        # side-dependent decision guard. Install sentinels for the complete
        # fresh-decision stack, including both T+1 checks and the
        # sleeve-aware risk stack, so a future reorder fails this acceptance.
        risk = __import__("execution.risk", fromlist=["get_account"])
        day_trade = __import__("execution.day_trade_guard",
                               fromlist=["assert_not_day_trade"])
        sentinels = {
            "params": (core_sleeve, "get_core_params"),
            "regime_data": (core_sleeve,
                            "fetch_spx_closes_completed"),
            "regime": (core_sleeve, "compute_regime"),
            "account": (risk, "get_account"),
            "quote": (core_sleeve, "capture_decision_quote"),
            "ownership": (core_sleeve, "classify_core_ownership"),
            "hold": (core_sleeve, "rebalance_reason"),
            "calendar": (core_sleeve, "fetch_exchange_sessions"),
            "t1_whole_sleeve": (core_sleeve,
                                "confirmed_core_buy_this_session"),
            "churn": (core_sleeve, "_core_order_exists_this_session"),
            "heat": (core_sleeve, "evaluate_core_heat_gate"),
            "lot_t1": (day_trade, "assert_not_day_trade"),
            "risk": (risk, "run_all_checks"),
            "target": (core_sleeve, "compute_target_shares"),
            "limit": (core_sleeve, "marketable_limit_from_quote"),
        }
        for kind, (owner, name) in sentinels.items():
            st.enter_context(patch.object(
                owner, name, side_effect=_guard_sentinel(kind)))
        outcome = core_sleeve.run_core_pass(now=now)
    # every guard sentinel would have failed if called — none ever fired
    assert guard_calls == {name: 0 for name in guard_names}, (
        "all fresh-decision guards bypassed on the adopted path")
    # the existing intent is adopted, never the recomputed opposite side
    # Public compatibility status is submitted for both paths; provenance is
    # carried separately and must remain broker-derived.
    assert outcome["status"] == "submitted"
    assert outcome["broker_outcome"] == "adopted"
    assert outcome["side"] == "buy", "immutable persisted intent side"
    assert outcome["shares"] == 120, "public persisted intent shares, not recomputed 38"
    assert outcome["limit_price"] == 500.02, "intent limit, not recomputed"
    assert outcome["client_order_id"] == COID
    assert len(broker.submit_calls) == 0, "one broker submit call"
    assert broker.lookup_calls == [COID]
    assert len(broker.accepted) == 1, "at most one broker order"
    intent = cols["core_order_intents"].find_one({})
    assert intent["side"] == "buy" and intent["qty"] == 120
    assert intent["status"] == "accepted"
    docs = [d for d in cols["orders"].find({"sleeve": "core"})]
    assert len(docs) == 1, "one local order document"
    doc = docs[0]
    assert doc["side"] == "buy" and doc["shares"] == 120
    assert doc["limit_price"] == 500.02
    assert doc["filled_qty"] == 0 and doc["filled_qty"] <= doc["shares"]
    assert doc["broker_filled_qty"] == 100


def test_12_thread_full_run_core_pass_race_single_order_everywhere():
    """12 barrier-released threads race the COMPLETE run_core_pass path with
    NO fixture serialization (genuine unique-index DuplicateKeyError
    semantics on both the intent insert and the order upsert): every thread
    outcome asserted, one durable intent, one local order document, exactly
    one submit call, and at most one accepted broker order."""
    broker = _SDKBroker()
    n = 12
    # Every worker must reach the actual initial intent insert boundary before
    # one can win. This is a deterministic barrier, not sleep-based timing.
    cols = _collections(intent_insert_barrier=threading.Barrier(n))
    cols["positions"].docs = [_core_row(0)]
    outcomes = [None] * n
    errors = [None] * n
    entered = [False] * n
    returned = [False] * n
    barrier = threading.Barrier(n)

    def worker(i):
        try:
            entered[i] = True
            barrier.wait(timeout=5)
            outcomes[i] = core_sleeve.run_core_pass(now=etdt(2026, 8, 28, 13))
        except Exception as e:  # noqa: BLE001 — asserted below, never swallowed
            errors[i] = e
        finally:
            returned[i] = True

    with contextlib.ExitStack() as st:
        for p in _run_core_patches(cols, broker, spy_nbbo=(499.98, 500.02),
                                     equity=100000.0):
            st.enter_context(p)
        threads = [threading.Thread(target=worker, args=(i,))
                   for i in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)

    assert entered == [True] * n, "all 12 workers reached the barrier"
    assert returned == [True] * n, "all 12 workers returned"
    assert all(not t.is_alive() for t in threads), "bounded joins completed"
    the_id = (str(next(iter(broker.accepted.values())).id)
              if broker.accepted else None)
    valid = {"submitted", "degraded"}
    submissions = 0
    fresh_truth = core_sleeve._broker_truth_fields(broker.accepted[COID])
    for i in range(n):
        assert errors[i] is None, f"thread {i} raised {errors[i]!r}"
        o = outcomes[i]
        assert o is not None and o["status"] in valid, f"thread {i}: {o!r}"
        if o["status"] == "submitted":
            submissions += 1
            # every submission outcome reports THE single order with the
            # immutable intent values and adopted broker truth
            _assert_public_success(
                o,
                provenance=o["broker_outcome"],
                shares=162,
                broker_truth=fresh_truth,
                regime="leveraged",
                lev_target=1.35,
                target_shares=162,
                reason="initial_entry",
            )
            assert o["broker_order_id"] == the_id, f"thread {i}"
        else:
            assert set(o) == {
                "status", "client_order_id", "reason",
            }, f"thread {i}: unexpected degraded shape {o!r}"
            assert o["reason"] in _RACE_DEGRADED_REASONS, \
                f"thread {i}: undocumented degraded reason {o!r}"
    assert submissions >= 1, "the race must produce the rebalance order"
    assert len(broker.submit_calls) == 1, "exactly one submit call"
    assert len(broker.accepted) == 1, "at most one broker order"
    assert len(broker.lookup_calls) >= 1, "the explicit fake handled lookups"
    assert cols["core_order_intents"].duplicate_key_errors >= 1, (
        "intent identity contention must be a real DuplicateKeyError")
    assert all(isinstance(error, DuplicateKeyError)
               for error in cols["core_order_intents"].duplicate_errors)
    assert {o["status"] for o in outcomes} <= valid, (
        "only documented submitted/degraded race outcomes are allowed")
    intents = cols["core_order_intents"].docs
    assert len(intents) == 1, "one durable intent"
    assert intents[0]["side"] == "buy" and intents[0]["qty"] == 162
    assert intents[0]["status"] == "accepted"
    docs = [d for d in cols["orders"].find({"sleeve": "core"})]
    assert len(docs) == 1, "one local order document"
    doc = docs[0]
    assert doc["broker_outcome"] in {"submitted", "adopted"}
    _assert_local_order(
        doc, provenance=doc["broker_outcome"], shares=162,
        broker_truth=fresh_truth,
        entry_price=500.0, regime="leveraged", lev_target=1.35,
        target_shares=162, reason="initial_entry",
    )


# ── Exact layer contracts and identity-boundary fixtures ────────────────────

_LOWER_SUCCESS_KEYS = {
    "status", "broker_outcome", "client_order_id", "side", "qty",
    "limit_price", *core_sleeve._BROKER_TRUTH_KEYS,
}

_PUBLIC_SUCCESS_KEYS = {
    "status", "broker_outcome", "client_order_id", "side", "shares",
    "limit_price", "order_id", *core_sleeve._BROKER_TRUTH_KEYS,
    "regime", "lev_target", "target_shares", "reason",
}

_LOCAL_ORDER_KEYS = {
    "ticker", "run_id", "client_order_id", "signal_id", "decision",
    "final_score", "side", "order_type", "limit_price", "shares",
    "filled_qty", "entry_price", "stop_price", "target_price", "sizing",
    "status", "et_session", "sleeve", "core_regime", "core_lev_target",
    "core_target_shares", "core_reason", "createdAt",
    *core_sleeve._BROKER_TRUTH_KEYS, "broker_outcome", "alpacaOrderId",
    "alpaca_status",
}

_RACE_DEGRADED_REASONS = {
    "intent_claim_conflict",
    "intent_claim_in_flight",
}


def _valid_intent(**overrides):
    intent = {
        "_id": "intent-1",
        "client_order_id": COID,
        "sleeve": "core",
        "ticker": "SPY",
        "side": "buy",
        "qty": 120,
        "limit_price": 500.02,
        "et_session": "2026-08-28",
        "status": "pending_submit",
        "broker_order_id": None,
        "broker_status": None,
        "entry_price": 500.0,
        "price_as_of": etdt(2026, 8, 28, 12, 59),
        "decision_at": etdt(2026, 8, 28, 13),
        "regime": "unavailable",
        "lev_target": 1.0,
        "target_pct": 0.60,
        "current_shares": 0,
        "target_shares": 0,
        "projected_shares": 0,
        "current_gross_weight": 0.0,
        "target_gross_weight": 0.0,
        "projected_gross_weight": 0.0,
        "core_heat_before": 0.0,
        "projected_core_heat_after": 0.0,
        "confirmed_core_heat": 0.0,
        "core_max_heat": 0.35,
        "heat_semantics": "incremental_margin_v1",
        "spy_price": 500.0,
        "equity": 100000.0,
        "last_rebalance": None,
        "action": "intent_recovery",
        "createdAt": etdt(2026, 8, 28, 13),
    }
    intent.update(overrides)
    return intent


def _assert_lower_success(result, *, provenance, broker_truth, side="buy",
                          qty=120, limit_price=500.02):
    assert set(result) == _LOWER_SUCCESS_KEYS
    assert result["status"] == provenance
    assert result["broker_outcome"] == provenance
    assert result["client_order_id"] == COID
    assert result["side"] == side
    assert result["qty"] == qty
    assert result["limit_price"] == limit_price
    assert "shares" not in result
    assert "order_id" not in result
    assert "filled_qty" not in result
    assert len(core_sleeve._BROKER_TRUTH_KEYS) == 9
    assert {
        key: result[key] for key in core_sleeve._BROKER_TRUTH_KEYS
    } == broker_truth


def _assert_public_success(result, *, provenance, shares, broker_truth,
                           regime, lev_target, target_shares, reason,
                           side="buy", limit_price=500.02):
    assert set(result) == _PUBLIC_SUCCESS_KEYS
    assert result["status"] == "submitted"
    assert result["broker_outcome"] == provenance
    assert result["client_order_id"] == COID
    assert result["side"] == side
    assert result["shares"] == shares
    assert result["limit_price"] == limit_price
    assert result["order_id"] == broker_truth["broker_order_id"]
    assert "qty" not in result
    assert "filled_qty" not in result
    assert {
        key: result[key] for key in core_sleeve._BROKER_TRUTH_KEYS
    } == broker_truth
    assert result["regime"] == regime
    assert result["lev_target"] == lev_target
    assert result["target_shares"] == target_shares
    assert result["reason"] == reason


def _assert_local_order(local, *, provenance, shares, broker_truth,
                        entry_price, regime, lev_target, target_shares,
                        reason, side="buy", limit_price=500.02):
    assert _LOCAL_ORDER_KEYS <= set(local)
    extra_snapshot_fields = set(local) - _LOCAL_ORDER_KEYS
    if extra_snapshot_fields:
        assert set(core_sleeve._DECISION_SNAPSHOT_FIELDS) <= set(local)
    expected = {
        "ticker": "SPY",
        "run_id": "core-sleeve",
        "client_order_id": COID,
        "signal_id": "",
        "decision": "BUY" if side == "buy" else "SELL",
        "final_score": None,
        "side": side,
        "order_type": "limit",
        "limit_price": limit_price,
        "shares": shares,
        "filled_qty": 0,
        "entry_price": entry_price,
        "stop_price": None,
        "target_price": None,
        "sizing": None,
        "status": "submitted",
        "et_session": "2026-08-28",
        "sleeve": "core",
        "core_regime": regime,
        "core_lev_target": lev_target,
        "core_target_shares": target_shares,
        "core_reason": reason,
        "createdAt": etdt(2026, 8, 28, 13),
        **broker_truth,
        "broker_outcome": provenance,
        "alpacaOrderId": broker_truth["broker_order_id"],
        "alpaca_status": broker_truth["broker_status"],
    }
    assert {
        key: local[key] for key in _LOCAL_ORDER_KEYS
    } == expected


def test_lower_success_shape_matrix_has_fresh_and_two_adoption_paths():
    """The lower helper always uses qty and nine broker truth keys.

    Fresh submission has submitted provenance. Persisted broker identity and
    broker lookup have adopted provenance. Changed caller values never replace
    the persisted intent values on either adoption path.
    """
    now = etdt(2026, 8, 28, 13)

    fresh_broker = _SDKBroker()
    fresh_cols = _collections()
    fresh = core_sleeve.submit_core_order_atomic(
        fresh_broker, "buy", 120, 500.02, now,
        fresh_cols["core_state"], fresh_cols["core_order_intents"],
        fresh_cols["orders"])
    fresh_truth = {
        "broker_order_id": str(fresh_broker.accepted[COID].id),
        "broker_status": "accepted",
        "broker_qty": 100.0,
        "broker_side": "buy",
        "broker_limit_price": 500.01,
        "broker_filled_avg_price": None,
        "broker_filled_qty": 0,
        "broker_filled_at": None,
        "broker_created_at": etdt(2026, 8, 28, 13),
    }
    _assert_lower_success(fresh, provenance="submitted",
                          broker_truth=fresh_truth)
    assert len(fresh_broker.lookup_calls) == 1
    assert len(fresh_broker.submit_calls) == 1

    persisted_broker = _SDKBroker()
    persisted_created = etdt(2026, 8, 28, 13, 5)
    persisted_cols = _collections(
        intent_docs=[_valid_intent(
            status="accepted",
            broker_order_id="persisted-broker-1",
            broker_status="partially_filled",
            broker_qty=120.0,
            broker_side="buy",
            broker_limit_price=500.02,
            broker_filled_avg_price=500.02,
            broker_filled_qty=100,
            broker_filled_at=persisted_created,
            broker_created_at=persisted_created,
        )])
    persisted = core_sleeve.submit_core_order_atomic(
        persisted_broker, "sell", 7, 498.10, now,
        persisted_cols["core_state"], persisted_cols["core_order_intents"],
        persisted_cols["orders"])
    persisted_truth = {
        "broker_order_id": "persisted-broker-1",
        "broker_status": "partially_filled",
        "broker_qty": 120.0,
        "broker_side": "buy",
        "broker_limit_price": 500.02,
        "broker_filled_avg_price": 500.02,
        "broker_filled_qty": 100,
        "broker_filled_at": persisted_created,
        "broker_created_at": persisted_created,
    }
    _assert_lower_success(persisted, provenance="adopted",
                          broker_truth=persisted_truth)
    assert persisted_broker.lookup_calls == []
    assert persisted_broker.submit_calls == []

    lookup_broker = _SDKBroker()
    lookup_order = _accepted_order(COID, qty="120", filled_qty="100")
    lookup_filled_at = etdt(2026, 8, 28, 13, 7)
    lookup_order.filled_avg_price = "500.33"
    lookup_order.filled_at = lookup_filled_at
    lookup_broker.accepted[COID] = lookup_order
    lookup_cols = _collections(intent_docs=[_valid_intent()])
    looked_up = core_sleeve.submit_core_order_atomic(
        lookup_broker, "sell", 7, 498.10, now,
        lookup_cols["core_state"], lookup_cols["core_order_intents"],
        lookup_cols["orders"])
    lookup_truth = {
        "broker_order_id": str(lookup_order.id),
        "broker_status": "partially_filled",
        "broker_qty": 120.0,
        "broker_side": "buy",
        "broker_limit_price": 500.02,
        "broker_filled_avg_price": 500.33,
        "broker_filled_qty": 100,
        "broker_filled_at": lookup_filled_at,
        "broker_created_at": etdt(2026, 8, 28, 13),
    }
    _assert_lower_success(looked_up, provenance="adopted",
                          broker_truth=lookup_truth)
    assert len(lookup_broker.lookup_calls) == 1
    assert lookup_broker.submit_calls == []


def test_public_success_shape_matrix_uses_shares_and_local_applied_fills():
    """Public run_core_pass maps lower qty to shares, while local orders keep
    shares plus an independent applied filled_qty counter. broker_filled_qty
    remains a separate authoritative broker field."""
    paths = ("fresh", "persisted", "lookup")
    for path in paths:
        broker = _SDKBroker()
        intent_docs = None
        persisted_created = etdt(2026, 8, 28, 13, 5)
        if path == "persisted":
            intent_docs = [_valid_intent(
                status="accepted",
                broker_order_id="persisted-broker-1",
                broker_status="partially_filled",
                broker_qty=120.0,
                broker_side="buy",
                broker_limit_price=500.02,
                broker_filled_avg_price=500.02,
                broker_filled_qty=100,
                broker_filled_at=persisted_created,
                broker_created_at=persisted_created,
            )]
        elif path == "lookup":
            lookup_order = _accepted_order(COID, qty="120", filled_qty="100")
            lookup_filled_at = etdt(2026, 8, 28, 13, 7)
            lookup_order.filled_avg_price = "500.33"
            lookup_order.filled_at = lookup_filled_at
            broker.accepted[COID] = lookup_order
            intent_docs = [_valid_intent()]
        cols = _collections(intent_docs=intent_docs)
        cols["positions"].docs = [_core_row(0)]
        with contextlib.ExitStack() as stack:
            for fixture_patch in _run_core_patches(cols, broker):
                stack.enter_context(fixture_patch)
            public = core_sleeve.run_core_pass(
                now=etdt(2026, 8, 28, 13))

        if path == "fresh":
            broker_truth = {
                "broker_order_id": str(broker.accepted[COID].id),
                "broker_status": "accepted",
                "broker_qty": 100.0,
                "broker_side": "buy",
                "broker_limit_price": 500.01,
                "broker_filled_avg_price": None,
                "broker_filled_qty": 0,
                "broker_filled_at": None,
                "broker_created_at": etdt(2026, 8, 28, 13),
            }
            provenance = "submitted"
            shares = 162
            regime, lev_target, target_shares, reason = (
                "leveraged", 1.35, 162, "initial_entry")
            entry_price = 500.0
        elif path == "persisted":
            broker_truth = {
                "broker_order_id": "persisted-broker-1",
                "broker_status": "partially_filled",
                "broker_qty": 120.0,
                "broker_side": "buy",
                "broker_limit_price": 500.02,
                "broker_filled_avg_price": 500.02,
                "broker_filled_qty": 100,
                "broker_filled_at": persisted_created,
                "broker_created_at": persisted_created,
            }
            provenance = "adopted"
            shares = 120
            regime, lev_target, target_shares, reason = (
                "unavailable", 1.0, 0, "intent_recovery")
            entry_price = 500.0
        else:
            broker_truth = {
                "broker_order_id": str(lookup_order.id),
                "broker_status": "partially_filled",
                "broker_qty": 120.0,
                "broker_side": "buy",
                "broker_limit_price": 500.02,
                "broker_filled_avg_price": 500.33,
                "broker_filled_qty": 100,
                "broker_filled_at": lookup_filled_at,
                "broker_created_at": etdt(2026, 8, 28, 13),
            }
            provenance = "adopted"
            shares = 120
            regime, lev_target, target_shares, reason = (
                "unavailable", 1.0, 0, "intent_recovery")
            entry_price = 500.0

        _assert_public_success(
            public, provenance=provenance, shares=shares,
            broker_truth=broker_truth, regime=regime,
            lev_target=lev_target, target_shares=target_shares,
            reason=reason,
        )
        local = cols["orders"].find_one({"client_order_id": COID})
        assert local is not None
        _assert_local_order(
            local, provenance=provenance, shares=shares,
            broker_truth=broker_truth, entry_price=entry_price,
            regime=regime, lev_target=lev_target,
            target_shares=target_shares, reason=reason,
        )
        if path == "fresh":
            assert len(broker.lookup_calls) == 1
            assert len(broker.submit_calls) == 1
        elif path == "persisted":
            assert broker.lookup_calls == [] and broker.submit_calls == []
        else:
            assert len(broker.lookup_calls) == 1
            assert broker.submit_calls == []
        assert local["broker_filled_qty"] != local["filled_qty"] or \
            local["broker_filled_qty"] == 0


def test_12_thread_run_core_pass_persisted_adoption_races_local_insert():
    """All twelve workers enter run_core_pass for a persisted-ID adoption.

    They converge on one broker identity and meet at the real local
    update/upsert boundary.  The unique index emits genuine DuplicateKeyError
    contention while every worker still returns a narrow public result.
    """
    n = 12
    broker = _SDKBroker()
    broker.accepted[COID] = _accepted_order(COID, qty="120", filled_qty="100")
    orders = _AtomicCollection(upsert_barrier=threading.Barrier(n))
    cols = _collections(
        intent_docs=[_valid_intent(
            status="accepted",
            broker_order_id=str(broker.accepted[COID].id),
            broker_status="accepted",
            broker_qty=120.0,
            broker_side="buy",
            broker_limit_price=500.02,
            broker_filled_avg_price=None,
            broker_filled_qty=100,
            broker_filled_at=None,
            broker_created_at=etdt(2026, 8, 28, 13),
        )],
        orders=orders,
    )
    outcomes = [None] * n
    errors = [None] * n
    entered = [False] * n
    returned = [False] * n
    start_barrier = threading.Barrier(n)

    def worker(index):
        entered[index] = True
        try:
            start_barrier.wait(timeout=5)
            outcomes[index] = core_sleeve.run_core_pass(
                now=etdt(2026, 8, 28, 13))
        except Exception as exc:  # noqa: BLE001 — asserted per worker
            errors[index] = exc
        finally:
            returned[index] = True

    with contextlib.ExitStack() as stack:
        for fixture_patch in _run_core_patches(cols, broker):
            stack.enter_context(fixture_patch)
        threads = [threading.Thread(target=worker, args=(index,))
                   for index in range(n)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)

    assert entered == [True] * n
    assert returned == [True] * n
    assert all(not thread.is_alive() for thread in threads)
    assert all(error is None for error in errors), errors
    assert all(result is not None for result in outcomes)
    assert {result["status"] for result in outcomes} == {"submitted"}
    assert {result["broker_outcome"] for result in outcomes} == {"adopted"}
    assert broker.lookup_calls == [] and broker.submit_calls == []
    assert len(broker.accepted) == 1
    assert len(cols["core_order_intents"].docs) == 1
    assert len(orders.docs) == 1
    assert orders.duplicate_key_errors >= 1
    assert all(isinstance(error, DuplicateKeyError)
               for error in orders.duplicate_errors)
    local = orders.docs[0]
    persisted_truth = {
        "broker_order_id": str(broker.accepted[COID].id),
        "broker_status": "accepted",
        "broker_qty": 120.0,
        "broker_side": "buy",
        "broker_limit_price": 500.02,
        "broker_filled_avg_price": None,
        "broker_filled_qty": 100,
        "broker_filled_at": None,
        "broker_created_at": etdt(2026, 8, 28, 13),
    }
    for result in outcomes:
        _assert_public_success(
            result, provenance="adopted", shares=120,
            broker_truth=persisted_truth, regime="unavailable",
            lev_target=1.0, target_shares=0, reason="intent_recovery",
        )
    _assert_local_order(
        local, provenance="adopted", shares=120,
        broker_truth=persisted_truth, entry_price=500.0,
        regime="unavailable", lev_target=1.0, target_shares=0,
        reason="intent_recovery",
    )


def test_ast_rejects_duplicate_dict_keys_and_public_adopted_literal():
    """Static acceptance guards prevent duplicate result keys and hardcoded
    public adopted provenance. Provenance must flow from the lower result."""
    source = inspect.getsource(core_sleeve)
    tree = ast.parse(textwrap.dedent(source))
    for dictionary in (node for node in ast.walk(tree)
                       if isinstance(node, ast.Dict)):
        literal_keys = [
            key.value for key in dictionary.keys
            if isinstance(key, ast.Constant) and isinstance(key.value, str)
        ]
        assert len(literal_keys) == len(set(literal_keys)), (
            f"duplicate literal dict key(s): {literal_keys}")

    public_source = ast.parse(textwrap.dedent(
        inspect.getsource(core_sleeve._public_success_result)))
    for dictionary in (node for node in ast.walk(public_source)
                       if isinstance(node, ast.Dict)):
        for key, value in zip(dictionary.keys, dictionary.values):
            if (isinstance(key, ast.Constant)
                    and key.value == "broker_outcome"):
                assert not (isinstance(value, ast.Constant)
                            and value.value == "adopted"), (
                    "public adopted provenance must not be hardcoded")

    lower = {
        "status": "adopted",
        "broker_outcome": "broker-derived",
        "client_order_id": COID,
        "side": "buy",
        "qty": 120,
        "limit_price": 500.02,
        **{key: None for key in core_sleeve._BROKER_TRUTH_KEYS},
    }
    lower["broker_order_id"] = "broker-1"
    public = core_sleeve._public_success_result(
        lower, regime={"regime": "leveraged", "lev_target": 1.35},
        target_shares=120, reason="identity_recovery")
    assert public["broker_outcome"] == "broker-derived"


def test_identity_fixture_enforces_index_scan_and_no_fake_ddl_contention():
    """A one-document unique index build succeeds; actual pre-existing
    duplicate rows fail at DDL, proving DuplicateKeyError is not synthesized
    merely because a one-document index is being built."""
    one = _AtomicCollection([{"client_order_id": COID}])
    one.create_index([("client_order_id", 1)], unique=True, name="one")
    assert one.index_information()["one"]["unique"] is True
    assert one.duplicate_key_errors == 0

    duplicate = _AtomicCollection([
        {"client_order_id": COID}, {"client_order_id": COID},
    ])
    with pytest.raises(DuplicateKeyError):
        duplicate.create_index([("client_order_id", 1)],
                               unique=True, name="duplicate")
    assert duplicate.duplicate_key_errors == 1


def test_identity_fixture_rejects_conflicting_update_paths_and_honors_after():
    """The fake enforces Mongo's mutually exclusive update paths and the
    production claim must request the post-update ReturnDocument.AFTER."""
    collection = _AtomicCollection([{"_id": "row", "status": "pending"}])
    with pytest.raises(ValueError):
        collection.update_one(
            {"_id": "row"},
            {"$set": {"status": "submitting"},
             "$setOnInsert": {"status": "pending"}},
            upsert=True,
        )
    assert collection.conflicting_update_errors == 1

    after = collection.find_one_and_update(
        {"_id": "row"}, {"$set": {"status": "submitting"}},
        return_document=ReturnDocument.AFTER)
    assert after["status"] == "submitting"
    assert collection.find_one({"_id": "row"})["status"] == "submitting"

    broker = _SDKBroker()
    intents = _AtomicCollection([_valid_intent()])
    result = core_sleeve.submit_core_order_atomic(
        broker, "buy", 120, 500.02, etdt(2026, 8, 28, 13),
        _AtomicCollection(), intents, _AtomicCollection())
    assert result["status"] == "submitted"
    assert result["broker_outcome"] == "submitted"
    assert intents.find_one_and_update_calls
    assert intents.find_one_and_update_calls[0][2]["return_document"] \
        is ReturnDocument.AFTER


def test_real_partial_insert_race_reports_duplicate_key_and_one_document():
    """Twelve workers meet at the real local order upsert boundary. The fake
    only raises DuplicateKeyError after the unique check sees a winner."""
    n = 12
    boundary = threading.Barrier(n)
    orders = _AtomicCollection(upsert_barrier=boundary)
    submit = {
        "status": "submitted",
        "broker_outcome": "submitted",
        "broker_order_id": "broker-1",
        "broker_status": "accepted",
        "broker_qty": 120.0,
        "broker_side": "buy",
        "broker_limit_price": 500.02,
        "broker_filled_avg_price": None,
        "broker_filled_qty": 0,
        "broker_filled_at": None,
        "broker_created_at": etdt(2026, 8, 28, 13),
        "side": "buy",
        "qty": 120,
        "limit_price": 500.02,
    }
    outcomes = [None] * n
    errors = [None] * n
    entered = [False] * n
    returned = [False] * n

    def worker(index):
        entered[index] = True
        try:
            outcomes[index] = core_sleeve.persist_core_order_doc(
                orders, COID, submit, "SPY", "buy", 500.02, 120, 500.0,
                "leveraged", 1.35, 162, "fresh", etdt(2026, 8, 28, 13))
        except Exception as exc:  # noqa: BLE001 — asserted for every worker
            errors[index] = exc
        finally:
            returned[index] = True

    threads = [threading.Thread(target=worker, args=(index,))
               for index in range(n)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
    assert entered == [True] * n, "all 12 workers reached the upsert"
    assert returned == [True] * n, "all 12 workers returned"
    assert all(not thread.is_alive() for thread in threads)
    assert all(error is None for error in errors), errors
    assert outcomes == [True] * n
    assert orders.duplicate_key_errors >= 1
    assert all(isinstance(error, DuplicateKeyError)
               for error in orders.duplicate_errors)
    assert len(orders.docs) == 1
    local_truth = {
        key: submit[key] for key in core_sleeve._BROKER_TRUTH_KEYS
    }
    _assert_local_order(
        orders.docs[0], provenance="submitted", shares=120,
        broker_truth=local_truth, entry_price=500.0,
        regime="leveraged", lev_target=1.35, target_shares=162,
        reason="fresh",
    )


class _AlternateIdRaceCollection(_AtomicCollection):
    """Two writers contend at the installed canonical-session indexes.

    The production writer and the alternate-ID writer both cross the same
    insertion barrier after the indexes are installed.  The alternate writer
    is deliberately allowed to insert first; the production writer then
    performs the real unique-index check and receives DuplicateKeyError from
    the insertion boundary, not from DDL.
    """

    def __init__(self):
        super().__init__(insert_barrier=threading.Barrier(2))
        self.alternate_doc = _valid_intent(
            _id="alternate", client_order_id="alternate-coid")
        self.alternate_inserted = threading.Event()

    def insert_one(self, doc):
        with self._lock:
            conflict = self._violates_unique(doc)
        if self.insert_barrier is not None and not conflict:
            self.insert_barrier.wait(timeout=5)
        if doc.get("_id") == "alternate":
            result = self._insert_after_boundary(doc)
            self.alternate_inserted.set()
            return result
        if not self.alternate_inserted.wait(timeout=5):
            raise RuntimeError("alternate writer did not reach insertion")
        return self._insert_after_boundary(doc)


def test_alternate_id_insert_race_is_rediscovered_before_broker_calls():
    """An alternate/missing-ID writer winning the canonical session race is
    rediscovered and fails closed, never causing a second intent or submit."""
    intents = _AlternateIdRaceCollection()
    assert core_sleeve._ensure_intent_identity_indexes(intents)
    index_info = intents.index_information()
    assert set(index_info) == {
        core_sleeve.CORE_INTENT_COID_IDX,
        core_sleeve.CORE_INTENT_SESSION_IDX,
    }
    assert all(spec["unique"] for spec in index_info.values())
    assert intents.duplicate_key_errors == 0, (
        "one-document index installation must not synthesize contention")
    writer_errors = []

    def alternate_writer():
        try:
            intents.insert_one(intents.alternate_doc)
        except Exception as exc:  # noqa: BLE001 — asserted below
            writer_errors.append(exc)

    writer = threading.Thread(target=alternate_writer)
    writer.start()
    broker = _SDKBroker()
    result = core_sleeve.submit_core_order_atomic(
        broker, "buy", 120, 500.02, etdt(2026, 8, 28, 13),
        _AtomicCollection(), intents, _AtomicCollection())
    writer.join(timeout=5)
    assert not writer.is_alive(), "alternate writer bounded join completed"
    assert writer_errors == []
    assert set(result) == {"status", "client_order_id", "reason"}
    assert result["status"] == "pending_degraded"
    assert result["reason"] == "malformed_intent_client_order_id"
    assert broker.lookup_calls == []
    assert broker.submit_calls == []
    assert len(intents.docs) == 1
    assert intents.docs[0]["client_order_id"] == "alternate-coid"
    assert len(intents.duplicate_errors) == 1
    assert isinstance(intents.duplicate_errors[0], DuplicateKeyError)
    assert "at insert" in str(intents.duplicate_errors[0])


@pytest.mark.parametrize("client_id_field", ("missing", "null"))
def test_partial_identity_indexes_allow_missing_null_ids_and_enforce_session(
        client_id_field):
    """The partial client-ID index ignores legacy missing/null IDs, while
    the composite canonical session index still rejects two core/SPY rows for
    one ET session at the real insertion boundary."""
    legacy = _valid_intent(
        _id=f"legacy-{client_id_field}",
        et_session="2026-08-27",
        status="accepted",
        broker_order_id=f"old-{client_id_field}",
    )
    if client_id_field == "missing":
        legacy.pop("client_order_id")
    else:
        legacy["client_order_id"] = None
    prior = _valid_intent(
        _id=f"prior-{client_id_field}",
        et_session="2026-08-26",
        status="accepted",
        broker_order_id=f"prior-{client_id_field}",
    )
    if client_id_field == "missing":
        prior.pop("client_order_id")
    else:
        prior["client_order_id"] = None

    intents = _AtomicCollection([legacy, prior])
    assert core_sleeve._ensure_intent_identity_indexes(intents)
    assert intents.duplicate_key_errors == 0

    current = _valid_intent(_id="current")
    intents.insert_one(current)
    assert len(intents.docs) == 3

    duplicate_session = _valid_intent(
        _id="duplicate-session", client_order_id="other-coid")
    with pytest.raises(DuplicateKeyError):
        intents.insert_one(duplicate_session)
    assert intents.duplicate_key_errors == 1
    assert len(intents.docs) == 3

    index_info = intents.index_information()
    assert index_info[core_sleeve.CORE_INTENT_COID_IDX][
        "partialFilterExpression"
    ] == {"client_order_id": {"$type": "string"}}
    assert index_info[core_sleeve.CORE_INTENT_SESSION_IDX][
        "partialFilterExpression"
    ] == {
        "sleeve": "core",
        "ticker": "SPY",
        "et_session": {"$type": "string"},
    }
