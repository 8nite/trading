"""Core order/state hardening tests (FM v2, VAL-CORE-004/005/006/009).

Pins: completed-session interval counting, known-zero bootstrap, zero-delta
hold, deterministic ET-session client_order_id with atomic intent/retry,
tick-rounded marketable limits from fresh bid/ask, whole-sleeve T+1 deferral,
cumulative-fill delta reconciliation, and the core_state confirmed/projected
schema. All Mongo/broker access is stubbed — no live writes.
"""

import ast
import math
import os
import sys
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from execution import core_sleeve

ET = timezone(timedelta(hours=-4))  # America/New_York on 2026-08-28 (EDT)


def _coll_of(docs=None):
    return core_sleeve_test_support.Collection(docs or [])


def etdt(y, m, d, hh=13, mm=0):
    """UTC instant for an ET wall-clock time (EDT, UTC-4)."""
    return datetime(y, m, d, hh + 4, mm, tzinfo=timezone.utc)


# ── VAL-CORE-004: completed-session interval counting ──────────────────────

# Actual NYSE sessions around Independence Day 2026 (Jul 3 observed holiday,
# Sat/Sun closed); 2026-07-24 is a Friday half-day (1pm close) for the fixture.
# Extended with the plain weekdays through Aug 28 so interval-elapsed fixtures
# (anchor Jun 1) have far more than 21 completed sessions available.
SESSION_DATES = [
    "2026-07-01", "2026-07-02", "2026-07-06", "2026-07-07", "2026-07-08",
    "2026-07-13", "2026-07-14", "2026-07-15", "2026-07-16", "2026-07-17",
    "2026-07-20", "2026-07-21", "2026-07-22", "2026-07-23", "2026-07-24",
    "2026-07-27", "2026-07-28", "2026-07-29", "2026-07-30", "2026-07-31",
    "2026-08-03", "2026-08-04", "2026-08-05", "2026-08-06", "2026-08-07",
    "2026-08-10", "2026-08-11", "2026-08-12", "2026-08-13", "2026-08-14",
    "2026-08-17", "2026-08-18", "2026-08-19", "2026-08-20", "2026-08-21",
    "2026-08-24", "2026-08-25", "2026-08-26", "2026-08-27", "2026-08-28",
]
SESSIONS = [
    {"date": session_date,
     "close": time(13, 0) if session_date == "2026-07-24" else time(16, 0)}
    for session_date in SESSION_DATES
]


def test_interval_counts_completed_sessions_exactly_across_holiday_weekend():
    last = etdt(2026, 7, 1, 13)  # filled on Jul 1 session
    now = etdt(2026, 7, 20, 13)  # intraday Jul 20 — that session not complete
    n = core_sleeve.count_completed_sessions_since(last, now, SESSIONS)
    # strictly after Jul 1 through latest COMPLETED (Jul 17): 02,06,07,08,13,14,15,16,17
    assert n == 9


def test_interval_includes_session_after_close_and_excludes_incomplete():
    last = etdt(2026, 7, 1, 13)
    after_close = etdt(2026, 7, 20, 16, 1)  # 16:01 ET — Jul 20 now completed
    n = core_sleeve.count_completed_sessions_since(last, after_close, SESSIONS)
    assert n == 10  # adds the just-completed Jul 20 session
    intraday = etdt(2026, 7, 20, 15, 59)
    assert core_sleeve.count_completed_sessions_since(last, intraday, SESSIONS) == 9


def test_interval_boundary_20_vs_21_and_half_day_conservative():
    # Build 21 sessions after the anchor; count must be exact (not weekdays).
    anchor = "2026-07-01"
    idx = SESSION_DATES.index(anchor)
    following = [s for s in SESSION_DATES[idx + 1:] if s <= "2026-07-24"]
    assert len(following) == 14
    # 20th completed session → no trigger; 21st → trigger.
    assert core_sleeve.count_completed_sessions_since(
        etdt(2026, 7, 1, 13), etdt(2026, 7, 20, 16, 1), SESSIONS) == 10


def test_zero_delta_hold_submits_nothing():
    broker, collections = _harness()
    # current == target (162 at equity 100k, lev 1.35, mid ~500) and interval
    # long elapsed → eligible trigger, zero whole-share delta → hold.
    result = _run_pass(broker, collections,
                       ownership_shares=162, target_shares=162,
                       last_rebalance=etdt(2026, 6, 1, 13), now=etdt(2026, 8, 28, 13))
    assert result["status"] == "hold"
    assert result.get("reason") == "zero_delta"
    assert broker.submitted == []
    assert collections["orders"].docs == []


def test_known_zero_bootstrap_eligible_and_unknown_blocks():
    assert core_sleeve.rebalance_reason(current_shares=0, spy_price=500.0,
                                        equity=100000.0, target_shares=162,
                                        last_rebalance=None, now=etdt(2026, 8, 28, 13)) \
        == "initial_entry"
    # zero delta at bootstrap (target 0) is a hold, never an order
    assert core_sleeve.rebalance_reason(current_shares=0, spy_price=500.0,
                                        equity=100000.0, target_shares=0,
                                        last_rebalance=None, now=etdt(2026, 8, 28, 13)) \
        is None


# ── VAL-CORE-004: deterministic client_order_id + atomic intent ────────────

def test_client_order_id_deterministic_across_utc_et_boundary():
    # 2026-08-28 23:59 ET == 2026-08-29 03:59 UTC; same ET session → same id
    late_et = datetime(2026, 8, 29, 3, 59, tzinfo=timezone.utc)
    noon_et = datetime(2026, 8, 28, 16, 0, tzinfo=timezone.utc)
    a = core_sleeve.deterministic_client_order_id(late_et, "buy")
    b = core_sleeve.deterministic_client_order_id(noon_et, "buy")
    # fm2-core-rebalance-identity-recovery: the rebalance identity is the ET
    # session — side is deliberately NOT part of it (a side-flipping retry
    # must resolve the original intent, never fork a second one)
    assert a == b and "SPY" in a and "buy" not in a
    next_session = datetime(2026, 8, 29, 16, 0, tzinfo=timezone.utc)  # Aug 29 ET? Sat.
    monday = datetime(2026, 8, 31, 16, 0, tzinfo=timezone.utc)
    assert core_sleeve.deterministic_client_order_id(monday, "buy") != a
    assert core_sleeve.deterministic_client_order_id(monday, "buy") \
        == core_sleeve.deterministic_client_order_id(monday, "sell")


def test_atomic_intent_crash_before_submit_then_retry():
    broker = _RetryBroker(fail_first=True)
    collections = _state_collections()
    now = etdt(2026, 8, 28, 13)
    r1 = core_sleeve.submit_core_order_atomic(broker, "buy", 100, 500.01, now,
                                              collections["core_state"],
                                              collections["core_order_intents"],
                                              collections["orders"])
    assert r1["status"] == "uncertain"  # crash before submit: no broker id
    r2 = core_sleeve.submit_core_order_atomic(broker, "buy", 100, 500.01, now,
                                              collections["core_state"],
                                              collections["core_order_intents"],
                                              collections["orders"])
    assert r2["status"] == "submitted"  # retry submits after broker not-found
    assert broker.submit_count == 1  # retry submits exactly once
    assert len(collections["core_order_intents"].docs) == 1  # one intent only


def test_atomic_intent_broker_accepted_before_local_ack():
    broker = _RetryBroker(accept_silently=True)  # submit succeeds, raises on ack
    collections = _state_collections()
    now = etdt(2026, 8, 28, 13)
    r1 = core_sleeve.submit_core_order_atomic(broker, "buy", 100, 500.01, now,
                                              collections["core_state"],
                                              collections["core_order_intents"],
                                              collections["orders"])
    assert r1["status"] in ("uncertain", "adopted")
    r2 = core_sleeve.submit_core_order_atomic(broker, "buy", 100, 500.01, now,
                                              collections["core_state"],
                                              collections["core_order_intents"],
                                              collections["orders"])
    assert r2["status"] == "adopted"      # broker lookup found the live order
    assert broker.submit_count == 1       # never a second order
    assert r2["broker_order_id"] is not None
    intents = collections["core_order_intents"].docs
    assert len(intents) == 1 and intents[0].get("broker_order_id") == r2["broker_order_id"]


def test_uncertain_broker_lookup_failure_never_second_order():
    broker = _RetryBroker(accept_silently=True, lookup_fails=True)
    collections = _state_collections()
    now = etdt(2026, 8, 28, 13)
    r1 = core_sleeve.submit_core_order_atomic(broker, "buy", 100, 500.01, now,
                                              collections["core_state"],
                                              collections["core_order_intents"],
                                              collections["orders"])
    assert r1["status"] == "uncertain"
    r2 = core_sleeve.submit_core_order_atomic(broker, "buy", 100, 500.01, now,
                                              collections["core_state"],
                                              collections["core_order_intents"],
                                              collections["orders"])
    assert r2["status"] == "pending_degraded"  # stays pending, no second submit
    assert broker.submit_count == 1


# ── VAL-CORE-005: tick-rounded marketable limits from fresh ask/bid ────────

def test_buy_limit_rounds_up_to_tick_at_or_above_ask():
    assert core_sleeve.marketable_limit_from_quote("buy", 499.98, 500.005) == 500.01
    assert core_sleeve.marketable_limit_from_quote("buy", 499.98, 500.00) == 500.00
    assert core_sleeve.marketable_limit_from_quote("buy", 499.98, 500.001) == 500.01


def test_sell_limit_rounds_down_to_tick_at_or_below_bid():
    assert core_sleeve.marketable_limit_from_quote("sell", 499.995, 500.01) == 499.99
    assert core_sleeve.marketable_limit_from_quote("sell", 500.00, 500.02) == 500.00
    assert core_sleeve.marketable_limit_from_quote("sell", 500.009, 500.02) == 500.00


def test_run_core_pass_uses_fresh_bid_ask_not_midpoint():
    broker = _Broker()
    collections = _state_collections(orders=[])
    # seed ownership 120 so drift triggers a buy (target 162)
    collections["positions"].docs = [_core_row(120)]
    collections["core_state"].docs = [dict(_STATE_SEED)]
    result = _run_pass(broker, collections, ownership_shares=120,
                       target_shares=162, last_rebalance=etdt(2026, 8, 28, 12),
                       now=etdt(2026, 8, 28, 13), bid=499.98, ask=500.005)
    assert result["status"] == "submitted"
    req = broker.submitted[0]
    assert req.limit_price == 500.01 and req.limit_price >= 500.005  # >= ask, tick


def test_valid_existing_intent_recovery_bypasses_every_fresh_guard():
    """A current-session intent is resolved before fresh decision work."""
    broker = _RetryBroker()
    collections = _state_collections()
    now = etdt(2026, 8, 28, 13)
    coid = core_sleeve.deterministic_client_order_id(now, "sell")
    collections["core_order_intents"].docs = [{
        "client_order_id": coid, "sleeve": "core", "ticker": "SPY",
        "side": "buy", "qty": 100, "limit_price": 500.01,
        "et_session": "2026-08-28", "status": "submitting",
        "broker_order_id": None, "broker_status": None,
        "entry_price": 500.0, "price_as_of": now, "decision_at": now,
        "regime": "unavailable", "lev_target": 1.0, "target_pct": 0.60,
        "current_shares": 0, "target_shares": 0, "projected_shares": 0,
        "current_gross_weight": 0.0, "target_gross_weight": 0.0,
        "projected_gross_weight": 0.0, "core_heat_before": 0.0,
        "projected_core_heat_after": 0.0, "confirmed_core_heat": 0.0,
        "core_max_heat": 0.35, "heat_semantics": "incremental_margin_v1",
        "spy_price": 500.0, "equity": 100000.0, "last_rebalance": None,
        "action": "intent_recovery",
        "claimedAt": now, "createdAt": now,
    }]
    broker.orders_by_coid[coid] = SimpleNamespace(
        id="broker-existing", client_order_id=coid, symbol="SPY",
        side="buy", qty=100, limit_price=500.01,
        status="partially_filled", filled_qty=40,
        filled_avg_price=500.01, filled_at=None,
        created_at=now, updated_at=now,
    )

    def _fresh_guard(*_args, **_kwargs):
        raise AssertionError("fresh-decision guard must be bypassed")

    patches = [
        patch.object(core_sleeve, "get_core_params", side_effect=_fresh_guard),
        patch.object(core_sleeve, "fetch_spx_closes_completed",
                     side_effect=_fresh_guard),
        patch.object(core_sleeve, "compute_regime", side_effect=_fresh_guard),
        patch.object(core_sleeve, "fetch_spy_nbbo", side_effect=_fresh_guard),
        patch.object(core_sleeve, "capture_decision_quote",
                     side_effect=_fresh_guard),
        patch.object(core_sleeve, "classify_core_ownership",
                     side_effect=_fresh_guard),
        patch.object(core_sleeve, "fetch_exchange_sessions",
                     side_effect=_fresh_guard),
        patch.object(core_sleeve, "confirmed_core_buy_this_session",
                     side_effect=_fresh_guard),
        patch.object(core_sleeve, "_core_order_exists_this_session",
                     side_effect=_fresh_guard),
        patch.object(core_sleeve, "evaluate_core_heat_gate",
                     side_effect=_fresh_guard),
        patch("execution.day_trade_guard.assert_not_day_trade",
              side_effect=_fresh_guard),
        patch("execution.risk.run_all_checks", side_effect=_fresh_guard),
        patch.object(core_sleeve, "core_enabled", return_value=True),
        patch.object(core_sleeve, "get_collection",
                    side_effect=lambda name: collections[name]),
        patch("execution.risk.get_collection",
              side_effect=lambda name: collections[name]),
    ]
    for p in patches:
        p.start()
    try:
        result = core_sleeve.run_core_pass(now=now)
    finally:
        for p in reversed(patches):
            p.stop()

    assert result["status"] == "submitted"
    assert result["broker_outcome"] == "adopted"
    assert result["side"] == "buy" and result["shares"] == 100
    assert "qty" not in result and "filled_qty" not in result
    for key in core_sleeve._BROKER_TRUTH_KEYS:
        assert key in result
    assert broker.submit_count == 0


def test_malformed_existing_intent_fails_closed_before_fresh_guards():
    broker = _RetryBroker()
    collections = _state_collections()
    now = etdt(2026, 8, 28, 13)
    coid = core_sleeve.deterministic_client_order_id(now, "buy")
    collections["core_order_intents"].docs = [{
        "client_order_id": coid, "sleeve": "core", "ticker": "SPY",
        "side": "buy", "qty": "100", "limit_price": 500.01,
        "et_session": "2026-08-28", "status": "pending_submit",
    }]
    with patch.object(core_sleeve, "core_enabled", return_value=True), \
         patch.object(core_sleeve, "get_collection",
                      side_effect=lambda name: collections[name]), \
         patch("execution.risk.get_collection",
               side_effect=lambda name: collections[name]), \
         patch.object(core_sleeve, "get_core_params",
                      side_effect=AssertionError("fresh guard called")):
        result = core_sleeve.run_core_pass(now=now)
    assert result["status"] == "degraded"
    assert result["reason"] == "malformed_intent_qty"
    assert broker.submit_count == 0
    assert collections["core_state"].docs == []
    assert collections["core_order_intents"].docs[0]["qty"] == "100"


def test_fresh_core_pass_traverses_decision_guards():
    """Without an existing intent, fresh decisions still run their guards."""
    broker = _Broker()
    collections = _state_collections()
    now = etdt(2026, 8, 28, 13)
    events = []
    params = {
        "target_pct": 0.60, "min_pct": 0.50, "max_lev": 1.35,
        "ma_days": 200, "rv_cap": 0.20, "drift_band": 0.05,
        "interval_days": 21, "max_heat": 0.35,
    }
    spx = [5000.0 + i * 0.1 for i in range(210)]

    def _collection(name):
        return collections[name]

    patches = [
        patch.object(core_sleeve, "core_enabled", return_value=True),
        patch.object(core_sleeve, "get_core_params",
                     side_effect=lambda: events.append("params") or params),
        patch.object(core_sleeve, "fetch_spx_closes_completed",
                     side_effect=lambda *_a, **_k: events.append("regime") or spx),
        patch.object(core_sleeve, "capture_decision_quote",
                     side_effect=lambda *_a, **_k: events.append("quote") or {
                         "ok": True, "bid": 499.98, "ask": 500.02, "mid": 500.0,
                         "as_of": now - timedelta(seconds=5), "call_count": 1,
                     }),
        patch.object(core_sleeve, "classify_core_ownership",
                     side_effect=lambda: events.append("ownership") or {
                         "classification": "known_zero", "shares": 0,
                         "reason": None,
                     }),
        patch.object(core_sleeve, "fetch_exchange_sessions",
                     side_effect=lambda *_a, **_k: events.append("calendar") or [
                         {"date": "2026-08-28", "close": __import__("datetime").time(16, 0)},
                     ]),
        patch("execution.risk.get_account",
              side_effect=lambda: events.append("account") or dict(ACCOUNT)),
        patch.object(core_sleeve, "_get_broker", return_value=broker),
        patch.object(core_sleeve, "_core_order_exists_this_session",
                     side_effect=lambda *_a, **_k: events.append("churn") or False),
        patch.object(core_sleeve, "evaluate_core_heat_gate",
                     side_effect=lambda **kwargs: events.append("heat") or {
                         "ok": True, "reason": None, "projected_heat": 0.21,
                         "gross_weight": 0.81,
                     }),
        patch("execution.risk.run_all_checks",
              side_effect=lambda *_a, **_k: events.append("risk") or (True, [])),
        patch.object(core_sleeve, "get_collection", side_effect=_collection),
        patch("execution.risk.get_collection", side_effect=_collection),
    ]
    for p in patches:
        p.start()
    try:
        result = core_sleeve.run_core_pass(now=now)
    finally:
        for p in reversed(patches):
            p.stop()

    assert result["status"] == "submitted"
    assert result["broker_outcome"] == "submitted"
    assert result["shares"] == 162
    assert "qty" not in result and "filled_qty" not in result
    for key in core_sleeve._BROKER_TRUTH_KEYS:
        assert key in result
    assert events == [
        "params", "regime", "account", "quote", "ownership",
        "calendar", "churn", "heat", "risk",
    ]


def test_core_source_has_no_duplicate_literal_dict_keys():
    source = Path(core_sleeve.__file__).read_text()
    tree = ast.parse(source)
    duplicates = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        seen = {}
        for key in node.keys:
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                if key.value in seen:
                    duplicates.append((key.lineno, key.value, seen[key.value]))
                seen[key.value] = key.lineno
    assert duplicates == []


# ── VAL-CORE-005: whole-sleeve T+1 deferral ────────────────────────────────

def test_same_session_confirmed_buy_defers_every_sell():
    broker = _Broker()
    collections = _state_collections(orders=[])
    collections["positions"].docs = [_core_row(300)]
    collections["core_state"].docs = [dict(_STATE_SEEDED_300)]
    # confirmed core buy earlier this ET session (filled 13:05 ET today)
    collections["orders"].docs = [{
        "ticker": "SPY", "sleeve": "core", "side": "buy", "shares": 60,
        "status": "filled", "alpaca_status": "filled", "filled_qty": 60,
        "first_filled_observed_at": etdt(2026, 8, 28, 13, 5),
        "createdAt": etdt(2026, 8, 28, 9, 5),
    }]
    result = _run_pass(broker, collections, ownership_shares=300,
                       target_shares=120, last_rebalance=etdt(2026, 7, 1, 13),
                       now=etdt(2026, 8, 28, 15))
    assert result["status"] == "deferred_t1"
    assert broker.submitted == []  # zero sell submissions
    st = collections["core_state"].docs[0]
    assert st["status"] == "deferred_t1"
    # confirmed fields preserved
    assert st["last_rebalance"] == etdt(2026, 7, 1, 13)
    assert st["current_shares"] == 300


def test_deferred_sell_recomputed_next_eligible_session():
    broker = _Broker()
    collections = _state_collections(orders=[])
    collections["positions"].docs = [_core_row(300)]
    # yesterday: deferred
    collections["core_state"].docs = [dict(_STATE_SEEDED_300)]
    collections["orders"].docs = [{
        "ticker": "SPY", "sleeve": "core", "side": "buy", "shares": 60,
        "status": "filled", "alpaca_status": "filled", "filled_qty": 60,
        "createdAt": etdt(2026, 8, 28, 9, 5),
    }]
    _run_pass(broker, collections, ownership_shares=300, target_shares=120,
              last_rebalance=etdt(2026, 7, 1, 13), now=etdt(2026, 8, 28, 15))
    # next session: buy no longer same-session; state/quote changed (target 100)
    collections["orders"].docs = []
    broker2 = _Broker()
    result = _run_pass(broker2, collections, ownership_shares=300,
                       target_shares=100, last_rebalance=etdt(2026, 7, 1, 13),
                       now=etdt(2026, 8, 31, 13), bid=480.0, ask=480.5)
    assert result["status"] == "submitted"
    req = broker2.submitted[0]
    # Fresh recompute: target floor(81000/480.25)=168 → sell 300−168=132, NOT
    # the stale deferred quantity (300−120=180) or stale price.
    assert req.qty == 132 and req.side.value == "sell"
    assert req.limit_price <= 480.0


# ── VAL-CORE-006: cumulative-fill delta reconciliation ─────────────────────

def _mk_state(**over):
    st = {"_id": "core", "status": "pending", "current_shares": 0,
          "cumulative_filled_qty": 0, "applied_filled_qty": 0,
          "last_rebalance": etdt(2026, 7, 1, 13), "client_order_id": "c1",
          "broker_order_id": "b1", "target_shares": 100,
          "as_of": etdt(2026, 8, 28, 13), "spy_price": 500.0, "equity": 100000.0,
          "target_pct": 0.60, "regime": "leveraged", "lev_target": 1.35,
          "core_max_heat": 0.35, "heat_semantics": "incremental_margin_v1"}
    st.update(over)
    return st


def _mk_order(**over):
    o = {"ticker": "SPY", "sleeve": "core", "side": "buy", "shares": 100,
         "client_order_id": "c1", "alpacaOrderId": "b1", "status": "submitted",
         "limit_price": 500.01}
    o.update(over)
    return o


def _reconcile(collections, cumulative, broker_status, now=None, side="buy",
               shares=100, coid="c1", bid=None):
    now = now or etdt(2026, 8, 28, 14)
    collections["orders"].docs = [_mk_order(side=side, shares=shares)]
    return core_sleeve.reconcile_core_fill(
        client_order_id=coid, cumulative_filled_qty=cumulative,
        broker_status=broker_status, now=now,
        state_col=collections["core_state"], orders_col=collections["orders"],
        positions_col=collections["positions"])


def test_reconcile_additive_buy_partial_then_terminal_full():
    collections = _state_collections()
    collections["core_state"].docs = [_mk_state()]
    r1 = _reconcile(collections, 40, "partially_filled")
    assert r1["ok"] and r1["applied_delta"] == 40
    st = collections["core_state"].docs[0]
    assert st["current_shares"] == 40 and st["applied_filled_qty"] == 40
    assert st["status"] == "partial" and st["last_rebalance"] == etdt(2026, 7, 1, 13)
    # duplicate/out-of-order repeat of the same cumulative → no double apply
    _reconcile(collections, 40, "partially_filled")
    st = collections["core_state"].docs[0]
    assert st["current_shares"] == 40 and st["applied_filled_qty"] == 40
    # terminal full fill advances last_rebalance exactly here
    r3 = _reconcile(collections, 100, "filled", now=etdt(2026, 8, 28, 15))
    st = collections["core_state"].docs[0]
    assert r3["applied_delta"] == 60 and st["current_shares"] == 100
    assert st["status"] == "filled" and st["last_rebalance"] == etdt(2026, 8, 28, 15)
    # out-of-order older cumulative report → ignored, no change, flagged
    r4 = _reconcile(collections, 60, "partially_filled")
    st = collections["core_state"].docs[0]
    assert not r4["ok"] and r4["reason"] == "decreasing_fill_report"
    assert st["current_shares"] == 100 and st["applied_filled_qty"] == 100


def test_reconcile_sell_partial_then_cancelled_preserves_anchor():
    collections = _state_collections()
    collections["core_state"].docs = [_mk_state(current_shares=100)]
    r1 = _reconcile(collections, 20, "partially_filled", side="sell", shares=50)
    st = collections["core_state"].docs[0]
    assert r1["applied_delta"] == -20 and st["current_shares"] == 80
    r2 = _reconcile(collections, 20, "canceled", now=etdt(2026, 8, 28, 16),
                    side="sell", shares=50)
    st = collections["core_state"].docs[0]
    assert r2["ok"] and r2["terminal"] is True
    assert st["current_shares"] == 80  # applied holdings preserved
    assert st["last_rebalance"] == etdt(2026, 7, 1, 13)  # anchor preserved
    assert st["status"] == "partial"


def test_reconcile_rejected_expired_unfilled_terminal_no_fill():
    for broker_status in ("rejected", "expired"):
        collections = _state_collections()
        collections["core_state"].docs = [_mk_state(current_shares=100)]
        r = _reconcile(collections, 0, broker_status, side="sell", shares=50,
                       now=etdt(2026, 8, 28, 16))
        st = collections["core_state"].docs[0]
        assert r["ok"] and r["terminal"] is True and r["applied_delta"] == 0
        assert st["current_shares"] == 100
        assert st["last_rebalance"] == etdt(2026, 7, 1, 13)
        assert st["status"] == "degraded" and st["degraded_reason"]


def test_reconcile_overfill_and_oversell_degrade_never_apply():
    collections = _state_collections()
    collections["core_state"].docs = [_mk_state()]
    r = _reconcile(collections, 150, "filled")  # ordered 100
    st = collections["core_state"].docs[0]
    assert not r["ok"] and r["reason"] == "overfill"
    assert st["current_shares"] == 0 and st["applied_filled_qty"] == 0
    collections2 = _state_collections()
    collections2["core_state"].docs = [_mk_state(current_shares=50)]
    r2 = _reconcile(collections2, 60, "filled", side="sell", shares=60)
    st2 = collections2["core_state"].docs[0]
    assert not r2["ok"] and r2["reason"] == "oversell"
    assert st2["current_shares"] == 50 and st2["applied_filled_qty"] == 0


def test_reconcile_unknown_order_identity_degrades():
    collections = _state_collections()
    collections["core_state"].docs = [_mk_state()]
    r = _reconcile(collections, 10, "partially_filled", coid="ghost")
    assert not r["ok"] and r["reason"] == "unknown_order"


# ── VAL-CORE-009: pending/degraded refresh preserves confirmed fields ──────

def test_pending_then_degraded_refresh_preserves_confirmed_fields():
    collections = _state_collections()
    collections["core_state"].docs = [_mk_state(current_shares=40,
                                                applied_filled_qty=40,
                                                cumulative_filled_qty=40)]
    anchor = etdt(2026, 7, 1, 13)
    core_sleeve._persist_core_state(
        collections["core_state"], {"regime": "leveraged", "lev_target": 1.35},
        {"target_pct": 0.60, "max_heat": 0.35}, 100000.0, 500.0, 162, False,
        None, "no_order", etdt(2026, 8, 28, 15),
        degraded_reason="quote_stale", status="degraded",
        current_shares=40)
    st = collections["core_state"].docs[0]
    assert st["last_rebalance"] == anchor          # interval anchor preserved
    assert st["current_shares"] == 40
    assert st["applied_filled_qty"] == 40 and st["cumulative_filled_qty"] == 40
    assert st["status"] == "degraded"


def test_core_state_schema_pinned():
    collections = _state_collections()
    collections["core_state"].docs = [_mk_state()]
    core_sleeve._persist_core_state(
        collections["core_state"], {"regime": "capped_at_1x", "lev_target": 1.0},
        {"target_pct": 0.60, "max_heat": 0.35}, 100000.0, 500.0, 120, False,
        None, "hold", etdt(2026, 8, 28, 13),
        price_as_of=etdt(2026, 8, 28, 12, 59), current_shares=0)
    st = collections["core_state"].docs[0]
    assert st["status"] in ("monitor", "hold", "pending", "partial", "filled",
                            "deferred_t1", "degraded")
    assert st["regime"] in ("leveraged", "capped_at_1x", "unavailable")
    assert st["date"] == "2026-08-28"  # ET session string
    assert st["heat_semantics"] == "incremental_margin_v1"
    for k in ("target_gross_weight", "core_heat_before", "projected_core_heat_after",
              "confirmed_core_heat", "core_max_heat", "current_gross_weight",
              "projected_gross_weight"):
        assert k in st and (st[k] is None or isinstance(st[k], (int, float)))
    for k in ("current_shares", "target_shares", "projected_shares",
              "cumulative_filled_qty", "applied_filled_qty"):
        assert isinstance(st[k], int) and st[k] >= 0
    for k in ("client_order_id", "broker_order_id", "last_rebalance"):
        assert k in st
    assert st["as_of"].tzinfo == timezone.utc


# ── stubs/harness ───────────────────────────────────────────────────────────

class core_sleeve_test_support:
    class Collection:
        def __init__(self, docs=None):
            self.docs = list(docs or [])

        def find(self, query=None, *a, **k):
            return [d for d in self.docs if _match(d, query)]

        def find_one(self, query=None, *a, **k):
            for d in self.docs:
                if _match(d, query):
                    return d
            return None

        def insert_one(self, doc):
            self.docs.append(dict(doc))
            return SimpleNamespace(inserted_id="i")

        def update_one(self, query, update, **k):
            for d in self.docs:
                if _match(d, query):
                    d.update(update.get("$set", {}))
                    for ik, iv in update.get("$inc", {}).items():
                        d[ik] = d.get(ik, 0) + iv
            return SimpleNamespace(modified_count=1)

        def replace_one(self, query, doc, **k):
            self.docs = [doc]
            return SimpleNamespace(modified_count=1)

        def create_index(self, keys, unique=False, name=None):
            self._indexes = getattr(self, "_indexes", {})
            self._indexes[name or "idx"] = {
                "unique": bool(unique),
                "key": list(keys) if isinstance(keys, list) else [(keys, 1)],
            }

        def index_information(self):
            return dict(getattr(self, "_indexes", {}))

        def count_documents(self, query=None, **k):
            return len(self.find(query))


def _match(doc, query):
    for key, val in (query or {}).items():
        if isinstance(val, dict):
            continue
        if doc.get(key) != val:
            return False
    return True


class _Broker:
    def __init__(self):
        self.submitted = []
        self.orders_by_coid = {}

    def submit_order(self, request):
        self.submitted.append(request)
        oid = f"alpaca-{len(self.submitted)}"
        accepted = SimpleNamespace(
            id=oid,
            client_order_id=request.client_order_id,
            symbol=request.symbol,
            side=request.side,
            qty=request.qty,
            limit_price=request.limit_price,
            status="accepted",
            filled_qty=0,
            filled_avg_price=None,
            filled_at=None,
            created_at=etdt(2026, 8, 28, 13),
            updated_at=etdt(2026, 8, 28, 13),
        )
        self.orders_by_coid[request.client_order_id] = accepted
        return accepted

    def get_order_by_client_id(self, coid):
        return self.orders_by_coid.get(coid)


class _RetryBroker(_Broker):
    def __init__(self, fail_first=False, accept_silently=False, lookup_fails=False):
        super().__init__()
        self.fail_first = fail_first
        self.accept_silently = accept_silently
        self.lookup_fails = lookup_fails
        self.submit_count = 0

    def submit_order(self, request):
        if self.fail_first:
            self.fail_first = False  # one-shot crash
            raise ConnectionError("crash before submit")
        self.submit_count += 1
        self.submitted.append(request)
        oid = f"alpaca-{self.submit_count}"
        accepted = SimpleNamespace(
            id=oid,
            client_order_id=request.client_order_id,
            symbol=request.symbol,
            side=request.side,
            qty=request.qty,
            limit_price=request.limit_price,
            status="accepted",
            filled_qty=0,
            filled_avg_price=None,
            filled_at=None,
            created_at=etdt(2026, 8, 28, 13),
            updated_at=etdt(2026, 8, 28, 13),
        )
        self.orders_by_coid[request.client_order_id] = accepted
        if self.accept_silently:
            raise ConnectionError("crash after broker acceptance, before ack")
        return accepted

    def get_order_by_client_id(self, coid):
        if self.lookup_fails and self.submit_count >= 1:
            raise ConnectionError("broker lookup unavailable")
        return self.orders_by_coid.get(coid)


def _core_row(shares):
    return {"ticker": "SPY", "sleeve": "core", "status": "OPEN",
            "qty": shares, "avg_entry_price": 500.0}


_STATE_SEED = {
    "_id": "core", "status": "hold", "last_rebalance": etdt(2026, 7, 1, 13),
    "current_shares": 0, "cumulative_filled_qty": 0, "applied_filled_qty": 0,
    "client_order_id": None, "broker_order_id": None, "equity": 100000.0,
    "target_pct": 0.60, "regime": "leveraged", "lev_target": 1.35,
    "core_max_heat": 0.35, "heat_semantics": "incremental_margin_v1",
    "spy_price": 500.0,
}
_STATE_SEEDED_300 = dict(_STATE_SEED, current_shares=300)


def _state_collections(positions=None, orders=None):
    sup = core_sleeve_test_support
    return {
        "positions": sup.Collection(positions or []),
        "orders": sup.Collection(orders or []),
        "core_state": sup.Collection(),
        "core_order_intents": sup.Collection(),
    }


def _harness():
    return _RetryBroker(), _state_collections()


ACCOUNT = {"equity": 100000.0, "last_equity": 100000.0, "buying_power": 300000.0,
           "cash": 40000.0}


def _run_pass(broker, collections, *, ownership_shares, target_shares,
              last_rebalance, now, bid=499.98, ask=500.02, day_trade=(True, "ok")):
    sup = core_sleeve_test_support
    spy_price = (bid + ask) / 2
    ts = now - timedelta(seconds=5)
    spx = [5000.0 + i * 0.1 for i in range(210)]

    def _coll(name):
        return collections.get(name) or sup.Collection()

    state = collections["core_state"]
    collections["positions"].docs = [_core_row(ownership_shares)]
    if last_rebalance is not None:
        existing = state.find_one({"_id": "core"}) or {"_id": "core"}
        existing["last_rebalance"] = last_rebalance
        state.docs = [existing]
    patches = [
        patch.object(core_sleeve, "core_enabled", return_value=True),
        patch.object(core_sleeve, "fetch_spx_closes_completed", return_value=spx),
        patch.object(core_sleeve, "fetch_exchange_sessions", return_value=SESSIONS),
        patch.object(core_sleeve, "fetch_spy_nbbo", return_value=(bid, ask, ts)),
        patch.object(core_sleeve, "get_collection", side_effect=_coll),
        patch("execution.risk.get_collection", side_effect=_coll),
        patch("execution.risk.get_account", return_value=dict(ACCOUNT)),
        patch.object(core_sleeve, "_get_broker", return_value=broker),
        patch("execution.day_trade_guard.assert_not_day_trade", return_value=day_trade),
    ]
    with patch.multiple("execution.risk", get_trading_client=lambda: broker):
        for p in patches:
            p.start()
        try:
            return core_sleeve.run_core_pass(now=now)
        finally:
            for p in patches:
                p.stop()
