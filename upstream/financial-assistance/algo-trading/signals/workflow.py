"""Durable daily funnel and entry reservations. No broker calls or model logic."""

from collections import Counter
from datetime import datetime, time, timedelta, timezone
import hashlib
from zoneinfo import ZoneInfo

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

ET = ZoneInfo("America/New_York")
LEASE_SECONDS = 1200
ACCEPTED = {"submitted", "executed", "accepted", "new", "pending_new",
            "partially_filled", "partial", "filled", "reconciled"}

SKIP_REASON_TAXONOMY = frozenset({
    "bet", "no-edge", "market-agrees", "category-bar", "outside-view-veto",
    "wide-spread-veto", "data-unavailable", "screened-out", "hold",
    "deduplicated",
})


def funnel_to_skip_reason(status, reason):
    """Map an engine funnel (status, reason) to the skip-reason taxonomy.

    Pure helper — existing status/reason values are left untouched.
    """
    if status == "screened_out":
        return "screened-out"
    if status == "data_unavailable":
        return "data-unavailable"
    if status == "hold" and reason in ("below_threshold", "mirofish_downgrade"):
        return "no-edge"
    if status == "vetoed" and reason == "debate_veto":
        return "outside-view-veto"
    return reason


def session_bounds(now):
    day = now.astimezone(ET).date()
    start = datetime.combine(day, time.min, ET)
    end = datetime.combine(day + timedelta(days=1), time.min, ET)
    return day.isoformat(), start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def entry_identity(session, ticker):
    digest = hashlib.sha256(f"{session}|{ticker.upper()}".encode()).hexdigest()[:24]
    return f"fm-entry-{digest}"


def candidate_pools(candidates, held_symbols, lookup):
    """Holdings always precede new entries, even outside the ranked universe."""
    by_symbol = {c["ticker"]: c for c in candidates}
    held = []
    for ticker in sorted(held_symbols):
        candidate = by_symbol.get(ticker) or lookup(ticker)
        if candidate is None:
            candidate = {"ticker": ticker, "fundamental_score": None,
                         "data_quality": "missing_fundamentals"}
        held.append(candidate)
    return held, [c for c in candidates if c["ticker"] not in held_symbols]


class WorkflowRun:
    def __init__(self, run_id, collection, now=None, clock=None):
        self.run_id = run_id
        self.collection = collection
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.started_at = now or self.clock()
        self.session, self.start, self.end = session_bounds(self.started_at)
        self.outcomes = {}
        self.issues = []
        self.entry_block = None
        self.max_buys = 0

    def acquire(self, force=False):
        now = self.clock()
        lease = {"owner": self.run_id, "state": "running",
                 "lease_until": now + timedelta(seconds=LEASE_SECONDS)}
        col = self.collection("fm_workflow_sessions")
        try:
            col.insert_one({"_id": self.session, **lease})
        except DuplicateKeyError:
            states = ["partial", "failed"] + (["completed"] if force else [])
            doc = col.find_one_and_update(
                {"_id": self.session, "$or": [
                    {"state": {"$in": states}},
                    {"state": "running", "lease_until": {"$lte": now}},
                ]},
                {"$set": lease}, return_document=ReturnDocument.AFTER)
            if not doc:
                return False
        self.collection("run_logs").insert_one({
            "_id": self.run_id, "run_id": self.run_id, "session_date": self.session,
            "status": "running", "schema_version": 2, "createdAt": self.started_at,
            "candidates_processed": 0, "signals_generated": 0,
        })
        return True

    def heartbeat(self):
        now = self.clock()
        doc = self.collection("fm_workflow_sessions").find_one_and_update(
            {"_id": self.session, "owner": self.run_id, "state": "running",
             "lease_until": {"$gt": now}},
            {"$set": {"lease_until": now + timedelta(seconds=LEASE_SECONDS)}},
            return_document=ReturnDocument.AFTER)
        if not doc:
            raise RuntimeError("workflow_lease_lost")

    def record(self, ticker, status, reason, *, held=False, signal=None,
               scores=None, skip_reason=None, mirofish_tilt=None, llm_decision=None):
        self.heartbeat()
        row = {
            "run_id": self.run_id, "session_date": self.session, "ticker": ticker,
            "held": held, "status": status, "reason": reason,
            "skip_reason": skip_reason,
            "mirofish_tilt": mirofish_tilt if mirofish_tilt is not None
            else (signal.get("mirofish_tilt") if signal else None),
            "llm_decision": llm_decision if llm_decision is not None
            else (signal.get("llm_decision") if signal else None),
            "evaluated_at": self.clock(), "scores": scores or {},
            "signal_id": str(signal.get("_id", "")) if signal else None,
            "decision": signal.get("decision") if signal else None,
            "side": signal.get("side") if signal else None,
        }
        self.collection("fm_funnel").update_one(
            {"_id": f"{self.run_id}:{ticker}"}, {"$set": row}, upsert=True)
        self.outcomes[ticker] = row
        self.collection("run_logs").update_one(
            {"_id": self.run_id},
            {"$set": {"candidates_processed": len(self.outcomes),
                      "heartbeat_at": self.clock()}})

    def entry_usage(self):
        intents = list(self.collection("fm_entry_intents").find({
            "session_date": self.session,
            "status": {"$in": ["reserved", "submitted", "unknown"]},
        }))
        identities = {d["_id"] for d in intents}
        # Include pre-upgrade and other accepted satellite entry paths; never
        # count a hedge cover/core rebalance as a new satellite BUY.
        orders = self.collection("orders").find({
            "side": "buy", "decision": {"$in": ["BUY", "STRONG_BUY"]},
            "sleeve": {"$in": [None, "satellite"]},
            "createdAt": {"$gte": self.start, "$lt": self.end},
        })
        for order in orders:
            status = str(order.get("status", "")).lower()
            if status in ACCEPTED or float(order.get("filled_shares") or 0) > 0:
                identities.add(order.get("client_order_id")
                               or str(order.get("alpacaOrderId") or order["_id"]))
        return len(identities)

    def reserve_entry(self, ticker):
        self.heartbeat()
        if self.entry_block:
            return None, self.entry_block
        if self.entry_usage() >= self.max_buys:
            return None, "daily_entry_limit"
        identity = entry_identity(self.session, ticker)
        fields = {"session_date": self.session, "ticker": ticker,
                  "run_id": self.run_id, "status": "reserved",
                  "created_at": self.clock()}
        col = self.collection("fm_entry_intents")
        try:
            col.insert_one({"_id": identity, **fields})
        except DuplicateKeyError:
            doc = col.find_one_and_update(
                {"_id": identity, "status": "released"}, {"$set": fields},
                return_document=ReturnDocument.AFTER)
            if not doc:
                return None, "entry_already_reserved"
        return identity, None

    def settle_entry(self, identity, result):
        status = result.get("status")
        if status in ACCEPTED:
            state = "submitted"
        elif status in ("blocked", "skipped") or result.get("submission_attempted") is False:
            state = "released"
        else:
            # A timeout is not a rejection. Keep its capacity reserved until
            # broker reconciliation proves what happened.
            state = "unknown"
        self.collection("fm_entry_intents").update_one(
            {"_id": identity, "run_id": self.run_id},
            {"$set": {"status": state, "order_id": result.get("order_id"),
                      "updated_at": self.clock()}})
        if state == "unknown":
            self.entry_block = "entry_submission_unknown"
            self.issues.append("entry_submission_unknown")
        if result.get("persistence_error"):
            self.entry_block = "order_persistence_failed"
            self.issues.append("order_persistence_failed")

    def reconcile_entries(self, broker):
        """Resolve interrupted reservations from broker truth, never by timeout."""
        col = self.collection("fm_entry_intents")
        for intent in col.find({"status": {"$in": ["reserved", "unknown"]}}):
            self.heartbeat()
            try:
                order = broker.get_order_by_client_id(intent["_id"])
                status = str(getattr(order.status, "value", order.status)).lower()
                filled = float(order.filled_qty or 0)
                if status in ("rejected", "canceled", "cancelled", "expired") and filled == 0:
                    state = "released"
                elif status in ACCEPTED or filled > 0:
                    state = "submitted"
                else:
                    raise ValueError("unresolved_broker_state")
                col.update_one({"_id": intent["_id"]}, {"$set": {
                    "status": state, "order_id": str(order.id), "updated_at": self.clock()}})
            except Exception:
                # Even a 404 after an ambiguous submit is not evidence that a
                # delayed broker acceptance cannot arrive. Require review.
                self.entry_block = "entry_submission_unknown"
                self.issues.append("entry_submission_unknown")

    def finish(self, signals, market_context=None, *, failed=False):
        counts = dict(Counter(r["status"] for r in self.outcomes.values()))
        incomplete = self.issues or counts.get("error") or counts.get("data_unavailable")
        state = "failed" if failed else "partial" if incomplete else "completed"
        doc = {
            "status": state, "finished_at": self.clock(), "issues": self.issues,
            "candidates_processed": len(self.outcomes),
            "holdings_reviewed": sum(r["held"] for r in self.outcomes.values()),
            "signals_generated": len(signals), "funnel": counts,
            "mirofish_tilt": dict(Counter(
                (r.get("mirofish_tilt") or {}).get("status", "not_evaluated")
                for r in self.outcomes.values())),
            "decisions": dict(Counter(s["decision"] for s in signals)),
            "signal_tickers": [s["ticker"] for s in signals],
            "elapsed_seconds": round((self.clock() - self.started_at).total_seconds(), 2),
            "market_context": market_context or {},
        }
        self.collection("run_logs").update_one({"_id": self.run_id}, {"$set": doc})
        self.collection("fm_workflow_sessions").update_one(
            {"_id": self.session, "owner": self.run_id},
            {"$set": {"state": state, "finished_at": self.clock()}})
        return state
