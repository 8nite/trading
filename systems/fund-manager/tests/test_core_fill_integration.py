"""Core fill/state production-flow integration tests (FM v2, VAL-CORE-005/006).

Pins the production leaf: the real daily order-sync path invokes cumulative
core-fill reconciliation; confirmed FM fills bootstrap/durably update the
sleeve=core ownership row (never broker-only SPY); cumulative/applied counters
reset per broker order identity; additive buys and multi-stage partial sells
apply each cumulative delta exactly once through terminal full fill; invalid
terminal transitions degrade without mutating holdings; whole-sleeve T+1 keys
on the confirmed fill's ET session; confirmed fields survive non-terminal
refreshes. Fixtures only — no live order, no live Mongo, no default-DB writes.
"""

import math
import os
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from execution import core_sleeve
from execution import orders as orders_mod

ET = timezone(timedelta(hours=-4))  # America/New_York EDT offset for 2026 fixtures


def etdt(y, m, d, hh=13, mm=0):
    """UTC instant for an ET wall-clock time (EDT, UTC-4)."""
    return datetime(y, m, d, hh + 4, mm, tzinfo=timezone.utc)


def _match(doc, query):
    for key, val in (query or {}).items():
        if isinstance(val, dict):
            continue
        if doc.get(key) != val:
            return False
    return True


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
        n = 0
        for d in self.docs:
            if _match(d, query):
                d.update(update.get("$set", {}))
                n += 1
        return SimpleNamespace(modified_count=n)

    def replace_one(self, query, doc, **k):
        self.docs = [doc]
        return SimpleNamespace(modified_count=1)

    def create_index(self, keys, unique=False, name=None):
        self._indexes = getattr(self, "_indexes", {})
        self._indexes[name or "idx"] = {"unique": bool(unique)}

    def index_information(self):
        return dict(getattr(self, "_indexes", {}))


def _cols(positions=None, orders=None, state=None):
    return {
        "positions": Collection(positions or []),
        "orders": Collection(orders or []),
        "core_state": state if state is not None else Collection(),
        "core_order_intents": Collection(),
    }


def _order(**over):
    o = {"_id": "o1", "ticker": "SPY", "sleeve": "core", "side": "buy",
         "shares": 100, "client_order_id": "c1", "alpacaOrderId": "b1",
         "status": "submitted", "limit_price": 500.01,
         "createdAt": etdt(2026, 8, 28, 13)}
    o.update(over)
    return o


def _state(**over):
    st = {"_id": "core", "status": "pending", "current_shares": 0,
          "cumulative_filled_qty": 0, "applied_filled_qty": 0,
          "last_rebalance": etdt(2026, 7, 1, 13), "client_order_id": "c1",
          "broker_order_id": "b1", "target_shares": 100,
          "as_of": etdt(2026, 8, 28, 13), "price_as_of": etdt(2026, 8, 28, 13),
          "spy_price": 500.0, "equity": 100000.0, "target_pct": 0.60,
          "regime": "capped_at_1x", "lev_target": 1.0, "core_max_heat": 0.35,
          "heat_semantics": "incremental_margin_v1", "sleeve": "core",
          "enabled": True, "date": "2026-08-28",
          "current_gross_weight": 0.0, "target_gross_weight": 0.0,
          "projected_gross_weight": 0.0, "confirmed_core_heat": 0.0,
          "core_heat_before": 0.0, "projected_core_heat_after": 0.0,
          "projected_shares": 0}
    st.update(over)
    return st


def _reconcile(cols, cumulative, broker_status, now=None, side="buy",
               shares=100, coid="c1", boid=None, filled_at=None):
    now = now or etdt(2026, 8, 28, 14)
    return core_sleeve.reconcile_core_fill(
        client_order_id=coid, broker_order_id=boid,
        cumulative_filled_qty=cumulative, broker_status=broker_status,
        filled_at=filled_at, now=now,
        state_col=cols["core_state"], orders_col=cols["orders"],
        positions_col=cols["positions"])


# ── 1. Production sync → reconcile → next pass ─────────────────────────────

def test_daily_sync_reconciles_core_fill_then_next_pass_holds():
    cols = _cols()
    cols["orders"].docs = [_order(shares=120)]
    cols["core_state"].docs = [_state(target_shares=120)]
    broker_order = SimpleNamespace(
        id="b1", client_order_id="c1", symbol="SPY", side="buy",
        qty="120", limit_price="500.01", status="filled",
        filled_qty="120", filled_avg_price="500.0",
        filled_at=etdt(2026, 8, 28, 14),
        created_at=etdt(2026, 8, 28, 13),
        updated_at=etdt(2026, 8, 28, 14),
    )
    fake_client = SimpleNamespace(get_order_by_id=lambda oid: broker_order)

    class _Collections:
        def __init__(self, c):
            self.c = c

        def __call__(self, name):
            return self.c[name]

    getcoll = _Collections(cols)
    with patch.object(orders_mod, "get_trading_client", return_value=fake_client), \
            patch("db.mongo.get_collection", getcoll):
        stats = orders_mod.sync_orders()

    assert stats["reconciled"] == 1 and stats["filled"] == 1 and stats["errors"] == 0
    st = cols["core_state"].docs[0]
    assert st["current_shares"] == 120 and st["applied_filled_qty"] == 120
    assert st["cumulative_filled_qty"] == 120 and st["status"] == "filled"
    od = cols["orders"].docs[0]
    assert od["status"] == "filled" and od["filled_at"] == etdt(2026, 8, 28, 14)
    # terminal full fill advanced the anchor off the seeded value (real sync now);
    # anchor = confirmation instant, order filled_at = broker fill event
    assert isinstance(st["last_rebalance"], datetime)
    assert st["last_rebalance"] != etdt(2026, 7, 1, 13)
    assert st["last_rebalance"] >= od["filled_at"]
    anchor_after_fill = st["last_rebalance"]
    # ownership row bootstrapped from the confirmed FM core fill
    row = cols["positions"].find_one({"ticker": "SPY", "sleeve": "core"})
    assert row is not None and row["qty"] == 120 and row["status"] == "OPEN"
    # duplicate sync of the same terminal order → no double-apply, no re-stamp
    cols["orders"].docs[0]["status"] = "partial"  # re-enter the sync query
    with patch.object(orders_mod, "get_trading_client", return_value=fake_client), \
            patch("db.mongo.get_collection", getcoll):
        orders_mod.sync_orders()
    st = cols["core_state"].docs[0]
    assert st["current_shares"] == 120 and st["applied_filled_qty"] == 120
    assert st["last_rebalance"] == anchor_after_fill
    # next pass: drift is zero at the confirmed 120 → hold, no new order
    with patch.object(core_sleeve, "get_collection", getcoll), \
            patch.object(core_sleeve, "core_enabled", return_value=True), \
            patch.object(core_sleeve, "compute_regime",
                         return_value={"ok": True, "regime": "capped_at_1x",
                                       "lev_target": 1.0}), \
            patch.object(core_sleeve, "fetch_spx_closes_completed", return_value=[]), \
            patch.object(core_sleeve, "fetch_exchange_sessions",
                         return_value=[{"session_date": "2026-08-28"}]), \
            patch.object(core_sleeve, "capture_decision_quote",
                         return_value={"ok": True, "mid": 500.0, "bid": 499.98,
                                       "ask": 500.02, "as_of": etdt(2026, 8, 28, 13, 30)}), \
            patch.object(core_sleeve, "classify_core_ownership",
                         return_value={"classification": "known", "shares": 120,
                                       "reason": None}):
        class _Acct:
            def get(self, k, d=None):
                return 100000.0 if k == "equity" else d
        with patch("execution.risk.get_account", return_value=_Acct()):
            result = core_sleeve.run_core_pass(now=etdt(2026, 8, 28, 15))
    assert result["status"] == "hold"
    st = cols["core_state"].docs[0]
    assert st["current_shares"] == 120 and st["status"] == "hold"
    assert st["last_rebalance"] == anchor_after_fill  # anchor intact


# ── 2. Bootstrap: confirmed fill creates sleeve=core row only ──────────────

def test_bootstrap_fill_creates_core_row_without_claiming_broker_only():
    cols = _cols(positions=[{"ticker": "SPY", "qty": 700, "status": "OPEN",
                             "source": "ai-team", "sleeve": None}])
    cols["orders"].docs = [_order()]
    cols["core_state"].docs = [_state()]
    r = _reconcile(cols, 50, "partially_filled")
    assert r["ok"] and r["applied_delta"] == 50
    rows = [d for d in cols["positions"].docs if d.get("sleeve") == "core"]
    assert len(rows) == 1 and rows[0]["qty"] == 50 and rows[0]["status"] == "OPEN"
    # broker-only SPY row untouched and never claimed
    assert cols["positions"].docs[0]["qty"] == 700
    # durable update of the same row on the next applied delta
    _reconcile(cols, 100, "filled", now=etdt(2026, 8, 28, 15))
    rows = [d for d in cols["positions"].docs if d.get("sleeve") == "core"]
    assert len(rows) == 1 and rows[0]["qty"] == 100


# ── 3. Second order after a filled first order: counters reset per order ───

def test_second_order_after_filled_first_resets_counters_exactly_once():
    cols = _cols()
    cols["orders"].docs = [_order()]  # c1/b1 buy 100
    cols["core_state"].docs = [_state()]
    _reconcile(cols, 100, "filled", now=etdt(2026, 8, 28, 15))
    st = cols["core_state"].docs[0]
    assert st["current_shares"] == 100 and st["applied_filled_qty"] == 100
    first_anchor = st["last_rebalance"]

    # a NEW broker order c2/b2 buy 50 next session: the submission path reset
    # the per-order counters to 0 (production submit behavior)
    cols["orders"].docs = [_order(client_order_id="c2", alpacaOrderId="b2",
                                  shares=50, status="submitted",
                                  createdAt=etdt(2026, 8, 31, 13))]
    cols["core_state"].docs[0]["client_order_id"] = "c2"
    cols["core_state"].docs[0]["broker_order_id"] = "b2"
    cols["core_state"].docs[0]["status"] = "pending"
    cols["core_state"].docs[0]["applied_filled_qty"] = 0
    cols["core_state"].docs[0]["cumulative_filled_qty"] = 0
    r1 = _reconcile(cols, 30, "partially_filled", coid="c2",
                    now=etdt(2026, 8, 31, 14))
    assert r1["ok"] and r1["applied_delta"] == 30  # NOT "decreasing" vs 100
    st = cols["core_state"].docs[0]
    assert st["current_shares"] == 130 and st["applied_filled_qty"] == 30
    assert st["cumulative_filled_qty"] == 30
    r2 = _reconcile(cols, 50, "filled", coid="c2", now=etdt(2026, 8, 31, 16))
    st = cols["core_state"].docs[0]
    assert r2["applied_delta"] == 20 and st["current_shares"] == 150
    assert st["applied_filled_qty"] == 50 and st["status"] == "filled"
    assert st["last_rebalance"] == etdt(2026, 8, 31, 16) != first_anchor
    # duplicate c2 report after terminal → no double-apply
    r3 = _reconcile(cols, 50, "filled", coid="c2", now=etdt(2026, 8, 31, 16, 30))
    st = cols["core_state"].docs[0]
    assert st["current_shares"] == 150 and st["applied_filled_qty"] == 50
    # delayed duplicate report for the OLD terminal order c1 → never re-applied
    cols["orders"].docs.append(_order(status="filled", filled_qty=100,
                                      updatedAt=etdt(2026, 8, 28, 15)))
    r4 = _reconcile(cols, 100, "filled", coid="c1", now=etdt(2026, 8, 31, 17))
    st = cols["core_state"].docs[0]
    assert not r4["ok"] and st["current_shares"] == 150


# ── 4. Multi-stage partial sell through terminal full fill ─────────────────

def test_partial_sell_multi_stage_applies_each_delta_exactly_once():
    cols = _cols(positions=[{"ticker": "SPY", "sleeve": "core", "qty": 150,
                             "status": "OPEN"}])
    cols["orders"].docs = [_order(side="sell", shares=60)]
    cols["core_state"].docs = [_state(current_shares=150, target_shares=90)]
    anchor = etdt(2026, 7, 1, 13)
    r1 = _reconcile(cols, 25, "partially_filled", side="sell")
    st = cols["core_state"].docs[0]
    assert r1["applied_delta"] == -25 and st["current_shares"] == 125
    assert st["last_rebalance"] == anchor  # partial: anchor preserved
    _reconcile(cols, 25, "partially_filled", side="sell")  # duplicate
    st = cols["core_state"].docs[0]
    assert st["current_shares"] == 125
    r2 = _reconcile(cols, 40, "partially_filled", side="sell",
                    now=etdt(2026, 8, 28, 15))
    st = cols["core_state"].docs[0]
    assert r2["applied_delta"] == -15 and st["current_shares"] == 110
    r3 = _reconcile(cols, 60, "filled", side="sell", now=etdt(2026, 8, 28, 16))
    st = cols["core_state"].docs[0]
    assert r3["applied_delta"] == -20 and st["current_shares"] == 90
    assert st["status"] == "filled" and st["last_rebalance"] == etdt(2026, 8, 28, 16)
    row = cols["positions"].find_one({"ticker": "SPY", "sleeve": "core"})
    assert row["qty"] == 90  # ledger durably tracks each applied delta


# ── 5. Delayed next-session fill: T+1 keys on fill session ─────────────────

def test_t1_blocks_on_fill_confirmation_session_not_submission():
    # buy submitted Fri Aug 28, fill CONFIRMED Mon Aug 31 (filled_at)
    doc = _order(createdAt=etdt(2026, 8, 28, 13), filled_at=etdt(2026, 8, 31, 14),
                 status="filled", filled_qty=100)
    cols = _cols(orders=[doc], state=Collection([_state()]))
    assert core_sleeve.confirmed_core_buy_this_session(
        etdt(2026, 8, 31, 13, 30), cols["orders"]) is True   # fill session
    assert core_sleeve.confirmed_core_buy_this_session(
        etdt(2026, 9, 1, 13), cols["orders"]) is False       # next session: free
    # fill-confirmed same session as submission → blocks only that session
    doc2 = _order(createdAt=etdt(2026, 8, 28, 13), filled_at=etdt(2026, 8, 28, 14),
                  status="filled", filled_qty=100)
    cols2 = _cols(orders=[doc2], state=Collection([_state()]))
    assert core_sleeve.confirmed_core_buy_this_session(
        etdt(2026, 8, 28, 15), cols2["orders"]) is True
    assert core_sleeve.confirmed_core_buy_this_session(
        etdt(2026, 8, 31, 13), cols2["orders"]) is False
    # legacy doc with no broker filled_at: use the immutable first-observed
    # cumulative-increase time, never the mutable sync updatedAt.
    doc3 = _order(createdAt=etdt(2026, 8, 28, 13), status="filled",
                  filled_qty=100,
                  first_filled_observed_at=etdt(2026, 8, 31, 14),
                  updatedAt=etdt(2026, 9, 1, 14))
    cols3 = _cols(orders=[doc3], state=Collection([_state()]))
    assert core_sleeve.confirmed_core_buy_this_session(
        etdt(2026, 8, 31, 13, 30), cols3["orders"]) is True


# ── 6. Invalid terminal transitions degrade without mutating holdings ──────

def test_invalid_terminal_transitions_degrade_without_mutating():
    anchor = etdt(2026, 7, 1, 13)
    # overfill on a second order: reported qty exceeds the NEW order's size
    cols = _cols()
    cols["orders"].docs = [_order(client_order_id="c2", alpacaOrderId="b2",
                                  shares=50, status="submitted")]
    cols["core_state"].docs = [_state(current_shares=100, applied_filled_qty=0,
                                      cumulative_filled_qty=0,
                                      client_order_id="c2", broker_order_id="b2")]
    r = _reconcile(cols, 60, "filled", coid="c2")
    st = cols["core_state"].docs[0]
    assert not r["ok"] and r["reason"] == "overfill"
    # no mutation: confirmed holdings and counters exactly as before
    assert st["current_shares"] == 100 and st["applied_filled_qty"] == 0
    assert st["cumulative_filled_qty"] == 0 and st["last_rebalance"] == anchor
    # oversell beyond confirmed ownership: never negative holdings
    cols2 = _cols()
    cols2["orders"].docs = [_order(side="sell", shares=60)]
    cols2["core_state"].docs = [_state(current_shares=50)]
    r2 = _reconcile(cols2, 60, "filled", side="sell")
    st2 = cols2["core_state"].docs[0]
    assert not r2["ok"] and r2["reason"] == "oversell"
    assert st2["current_shares"] == 50
    # conflicting identity while an order is active: degrade, no mutation
    cols3 = _cols()
    cols3["orders"].docs = [_order(), _order(client_order_id="c3",
                                             alpacaOrderId="b3", shares=40)]
    cols3["core_state"].docs = [_state(status="pending")]  # c1 active
    r3 = _reconcile(cols3, 10, "partially_filled", coid="c3")
    st3 = cols3["core_state"].docs[0]
    assert not r3["ok"] and r3["reason"] == "conflicting_order_identity"
    assert st3["current_shares"] == 0 and st3["applied_filled_qty"] == 0
    # impossible status/quantity: "filled" report with zero cumulative
    cols4 = _cols()
    cols4["orders"].docs = [_order()]
    cols4["core_state"].docs = [_state()]
    r4 = _reconcile(cols4, 0, "filled")
    st4 = cols4["core_state"].docs[0]
    assert not r4["ok"] and r4["reason"] == "shortfill_conflict"
    assert st4["current_shares"] == 0 and st4["last_rebalance"] == anchor
    # rejected/expired with no fill: truthful degraded terminal, anchor kept
    for status in ("rejected", "expired"):
        cols5 = _cols()
        cols5["orders"].docs = [_order()]
        cols5["core_state"].docs = [_state(current_shares=40,
                                           applied_filled_qty=0,
                                           cumulative_filled_qty=0)]
        r5 = _reconcile(cols5, 0, status, side="sell", shares=50)
        st5 = cols5["core_state"].docs[0]
        assert r5["ok"] and r5["terminal"] and r5["applied_delta"] == 0
        assert st5["status"] == "degraded" and st5["degraded_reason"]
        assert st5["current_shares"] == 40 and st5["last_rebalance"] == anchor


# ── 7. Confirmed schema complete and non-null after terminal full fill ─────

def test_terminal_fill_state_schema_complete_non_null():
    cols = _cols()
    cols["orders"].docs = [_order()]
    cols["core_state"].docs = [_state()]
    _reconcile(cols, 100, "filled", now=etdt(2026, 8, 28, 16))
    st = cols["core_state"].docs[0]
    assert st["status"] == "filled"
    assert isinstance(st["date"], str) and st["date"] == "2026-08-28"
    for k in ("as_of", "price_as_of", "last_rebalance"):
        assert isinstance(st[k], datetime) and st[k].tzinfo == timezone.utc
    assert st["enabled"] is True
    assert st["regime"] in ("leveraged", "capped_at_1x", "unavailable")
    for k in ("lev_target", "target_pct", "current_gross_weight",
              "target_gross_weight", "projected_gross_weight",
              "core_heat_before", "projected_core_heat_after",
              "confirmed_core_heat", "core_max_heat"):
        v = st[k]
        assert isinstance(v, (int, float)) and math.isfinite(float(v)) and v >= 0, k
    for k in ("current_shares", "target_shares", "projected_shares",
              "cumulative_filled_qty", "applied_filled_qty"):
        assert isinstance(st[k], int) and st[k] >= 0, k
    assert st["current_shares"] == 100 and st["applied_filled_qty"] == 100
    assert st["heat_semantics"] == "incremental_margin_v1"
    assert st["client_order_id"] == "c1" and st["broker_order_id"] == "b1"
    assert st["sleeve"] == "core" and st["degraded_reason"] is None


# ── 8. Unavailable refresh preserves every confirmed field ─────────────────

def test_unavailable_refresh_preserves_confirmed_fields_and_anchor():
    anchor = etdt(2026, 7, 1, 13)
    cols = _cols(state=Collection([_state(current_shares=40,
                                          applied_filled_qty=40,
                                          cumulative_filled_qty=40,
                                          current_gross_weight=0.2,
                                          confirmed_core_heat=0.0)]))
    core_sleeve._persist_core_state(
        cols["core_state"], {"regime": "unavailable", "lev_target": 1.0},
        {"target_pct": 0.60, "max_heat": 0.35}, None, None, 0, False,
        None, "no_order", etdt(2026, 8, 28, 15),
        degraded_reason="regime_data_unavailable", status="degraded",
        current_shares=40)
    st = cols["core_state"].docs[0]
    assert st["status"] == "degraded"
    assert st["current_shares"] == 40
    assert st["applied_filled_qty"] == 40 and st["cumulative_filled_qty"] == 40
    assert st["client_order_id"] == "c1" and st["broker_order_id"] == "b1"
    assert st["last_rebalance"] == anchor  # terminal anchor preserved
    # confirmed values preserved (not regressed to zero/None)
    assert st["confirmed_core_heat"] == 0.0 and st["current_gross_weight"] == 0.2
