from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pytest
from pymongo.errors import DuplicateKeyError

from signals.workflow import WorkflowRun, candidate_pools, session_bounds

NOW = datetime(2026, 9, 18, 17, tzinfo=timezone.utc)


class Cursor(list):
    def sort(self, key, direction=None):
        keys = key if isinstance(key, list) else [(key, direction or 1)]
        for field, order in reversed(keys):
            super().sort(key=lambda d: (d.get(field) is not None, d.get(field)),
                         reverse=order == -1)
        return self

    def limit(self, n):
        return Cursor(self[:n])


def matches(doc, query):
    for key, wanted in query.items():
        if key == "$or":
            if not any(matches(doc, branch) for branch in wanted):
                return False
            continue
        value = doc.get(key)
        if not isinstance(wanted, dict):
            if value != wanted:
                return False
            continue
        for op, bound in wanted.items():
            if op == "$in" and value not in bound:
                return False
            if op == "$nin" and value in bound:
                return False
            if op == "$ne" and value == bound:
                return False
            if op == "$gte" and (value is None or value < bound):
                return False
            if op == "$gt" and (value is None or value <= bound):
                return False
            if op == "$lte" and (value is None or value > bound):
                return False
            if op == "$lt" and (value is None or value >= bound):
                return False
            if op == "$exists" and (key in doc) != bound:
                return False
    return True


class Collection:
    def __init__(self):
        self.docs = []

    def insert_one(self, doc):
        doc = deepcopy(doc)
        doc.setdefault("_id", str(len(self.docs) + 1))
        if any(d["_id"] == doc["_id"] for d in self.docs):
            raise DuplicateKeyError("duplicate fixture identity")
        self.docs.append(doc)
        return NS(inserted_id=doc["_id"])

    def find(self, query=None, *args, **kwargs):
        return Cursor(deepcopy(d) for d in self.docs if matches(d, query or {}))

    def find_one(self, query=None, *args, **kwargs):
        rows = self.find(query)
        if kwargs.get("sort"):
            rows.sort(kwargs["sort"])
        return rows[0] if rows else None

    def update_one(self, query, update, upsert=False, **kwargs):
        for doc in self.docs:
            if matches(doc, query):
                doc.update(deepcopy(update.get("$set", {})))
                return NS(matched_count=1, modified_count=1)
        if upsert:
            self.insert_one({**query, **update.get("$setOnInsert", {}),
                             **update.get("$set", {})})
        return NS(matched_count=0, modified_count=0)

    def find_one_and_update(self, query, update, **kwargs):
        doc = self.find_one(query)
        if doc is None:
            return None
        self.update_one({"_id": doc["_id"]}, update)
        return self.find_one({"_id": doc["_id"]})

    def distinct(self, key, query=None):
        return list({d[key] for d in self.find(query) if key in d})

    def create_index(self, *args, **kwargs):
        return "fixture-index"

    def count_documents(self, query):
        return len(self.find(query))


class Store(dict):
    def __call__(self, name):
        return self.setdefault(name, Collection())


def run(store=None, run_id="run", now=NOW):
    store = store if store is not None else Store()
    workflow = WorkflowRun(run_id, store, now, clock=lambda: now)
    assert workflow.acquire()
    workflow.max_buys = 1
    return workflow, store


def test_veto_does_not_consume_entry_capacity():
    wf, store = run()
    wf.record("BAD", "vetoed", "debate_veto")
    assert wf.entry_usage() == 0
    identity, reason = wf.reserve_entry("GOOD")
    assert identity and reason is None
    wf.settle_entry(identity, {"status": "submitted", "order_id": "broker"})
    assert wf.reserve_entry("NEXT")[1] == "daily_entry_limit"


def test_known_rejection_releases_but_timeout_does_not():
    wf, store = run()
    identity, _ = wf.reserve_entry("ONE")
    wf.settle_entry(identity, {"status": "blocked"})
    assert wf.entry_usage() == 0
    identity, _ = wf.reserve_entry("TWO")
    wf.settle_entry(identity, {"status": "error", "submission_attempted": True})
    assert wf.entry_usage() == 1
    assert wf.reserve_entry("THREE")[1] == "entry_submission_unknown"


def test_acceptance_count_does_not_double_count_intent_and_order():
    wf, store = run()
    identity, _ = wf.reserve_entry("ONE")
    wf.settle_entry(identity, {"status": "submitted", "order_id": "broker"})
    store("orders").insert_one({
        "ticker": "ONE", "side": "buy", "decision": "BUY",
        "client_order_id": identity, "status": "submitted", "createdAt": NOW,
    })
    assert wf.entry_usage() == 1


def test_session_claim_blocks_overlap_and_completed_rerun():
    wf, store = run()
    other = WorkflowRun("other", store, NOW, clock=lambda: NOW)
    assert other.acquire() is False
    wf.finish([])
    assert other.acquire() is False
    assert other.acquire(force=True) is True


def test_partial_run_resumes_without_losing_prior_reservations():
    wf, store = run()
    wf.reserve_entry("ONE")
    wf.issues.append("interrupted")
    wf.finish([])
    next_run, _ = run(store, "next")
    assert next_run.entry_usage() == 1
    assert store("run_logs").find_one({"_id": "run"})["status"] == "partial"


def test_expired_worker_cannot_submit_after_lease_takeover():
    wf, store = run()
    later = NOW + timedelta(hours=1)
    next_run = WorkflowRun("next", store, later, clock=lambda: later)
    assert next_run.acquire()
    with pytest.raises(RuntimeError, match="lease_lost"):
        wf.reserve_entry("ONE")


def test_holdings_outside_top_n_keep_their_own_pool():
    held, entries = candidate_pools(
        [{"ticker": "NEW"}], {"HELD", "MISSING"},
        lambda t: {"ticker": t, "fundamental_score": -.8} if t == "HELD" else None)
    assert [c["ticker"] for c in held] == ["HELD", "MISSING"]
    assert held[1]["fundamental_score"] is None
    assert [c["ticker"] for c in entries] == ["NEW"]


@pytest.mark.parametrize("day,hours", [(8, 23), (1, 25)])
def test_session_day_follows_dst(day, hours):
    month = 3 if hours == 23 else 11
    _, start, end = session_bounds(datetime(2026, month, day, 17, tzinfo=timezone.utc))
    assert (end - start).total_seconds() == hours * 3600


def test_every_disposition_survives_and_summary_uses_actual_counts():
    wf, store = run()
    wf.record("H", "hold", "below_threshold", held=True)
    wf.record("N", "data_unavailable", "stale_candidate")
    wf.finish([])
    doc = store("run_logs").find_one({"_id": "run"})
    assert doc["status"] == "partial"
    assert doc["candidates_processed"] == 2
    assert doc["holdings_reviewed"] == 1
    assert doc["funnel"] == {"hold": 1, "data_unavailable": 1}


def test_mirofish_tilt_attribution_persists_in_funnel_and_summary():
    wf, store = run()
    attr = {"status": "applied", "applied": True, "tilt": -0.02,
            "pre_tilt_decision": "BUY", "post_tilt_decision": "HOLD"}
    wf.record("BUY", "hold", "mirofish_downgrade", mirofish_tilt=attr)
    wf.record("HELD", "hold", "holding_no_rebuy", held=True,
              mirofish_tilt={"status": "skipped", "reason": "held", "applied": False})
    wf.finish([])
    rows = store("fm_funnel").find()
    assert next(r for r in rows if r["ticker"] == "BUY")["mirofish_tilt"] == attr
    assert store("run_logs").find_one({"_id": "run"})["mirofish_tilt"] == {
        "applied": 1, "skipped": 1}


def test_engine_reviews_holdings_when_no_entry_candidates(monkeypatch):
    import db.mongo
    import execution.orders as orders
    import execution.core_sleeve as core
    import signals.agents.debate as debate
    import signals.engine as engine
    store = Store()
    monkeypatch.setattr(db.mongo, "get_collection", store)
    monkeypatch.setattr(engine, "get_collection", store)
    monkeypatch.setattr(engine, "FM_DECISION_JOURNAL", False)
    monkeypatch.setattr(engine, "CALIBRATION_MODE", False)
    monkeypatch.setattr(engine, "_fm_tracked_symbols", lambda **kw: {"HELD"})
    monkeypatch.setattr(engine, "get_trading_client",
                        lambda: NS(get_all_positions=lambda: [NS(symbol="HELD")]))
    monkeypatch.setattr(debate, "_get_market_context",
                        lambda: {"macro_regime": "TRANSITION"})
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(core, "fetch_exchange_sessions",
                        lambda *a, **kw: [{"date": session_bounds(now)[0]}])
    monkeypatch.setattr(core, "run_core_pass", lambda: {"status": "disabled"})
    for name in ("auto_exit_stop_violations", "trail_profit_stops"):
        monkeypatch.setattr(orders, name, lambda: [])
    monkeypatch.setattr(orders, "sync_orders", lambda: {"errors": 0})
    monkeypatch.setattr(orders, "import_alpaca_orders", lambda: {})
    monkeypatch.setattr(orders, "maintain_hedge", lambda: {"status": "disabled"})
    monkeypatch.setattr(engine, "log_portfolio_snapshot", lambda: None)
    store("candidates").insert_one({
        "ticker": "HELD", "eligible": False, "fundamental_score": -.9,
    })
    reviewed = []

    def process(candidate, run_id, **kw):
        assert kw["held"] is True
        reviewed.append(candidate["ticker"])
        kw["workflow"].record(candidate["ticker"], "hold", "fixture", held=True)

    monkeypatch.setattr(engine, "process_candidate", process)
    monkeypatch.setenv("MAX_BUYS_PER_DAY", "0")
    assert engine.run_signal_pass() == []
    assert reviewed == ["HELD"]
    assert store("run_logs").docs[0]["holdings_reviewed"] == 1
