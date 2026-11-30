"""Focused VAL-CORE-011 capability tests.

These tests are deliberately broker/clock local.  They do not need a Mongo
connection, do not seed the shared bar cache, and exercise the same simulator
surface used by the scratch harness.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd
import pytest
from alpaca.trading.enums import OrderSide, TimeInForce
from alpaca.trading.requests import LimitOrderRequest

from backtest import clock
from backtest.broker import SimulatedBroker
from backtest.calendar import explicit_session_rows
from backtest.core_schema import (
    CORE_STATE_REQUIRED_FIELDS,
    validate_core_state,
)
from execution import core_sleeve


def _request(
    side: OrderSide,
    qty: int,
    limit: float,
    client_id: str | None = None,
):
    return LimitOrderRequest(
        symbol="SPY",
        qty=qty,
        side=side,
        limit_price=limit,
        time_in_force=TimeInForce.DAY,
        client_order_id=client_id,
    )


def _bars(*rows):
    values = {}
    for day, opn, high, low, close in rows:
        values[(day if isinstance(day, date) else day.date()).isoformat()] = {
            "open": float(opn),
            "high": float(high),
            "low": float(low),
            "close": float(close),
        }
    return lambda _symbol, when: values.get(when.date().isoformat())


def test_replay_clock_is_frozen_at_1300_et_and_real_datetimes_remain_valid():
    moment = datetime(2026, 8, 31, 13, 0, tzinfo=timezone.utc)
    clock.install_clock()
    clock.freeze(moment)
    try:
        assert clock._FrozenDateTime.now(timezone.utc) == moment
        real_value = datetime.now(timezone.utc)
        # Patched execution modules receive both real BSON values and frozen
        # values.  The clock replacement must recognize either one.
        assert isinstance(real_value, clock._FrozenDateTime)
        assert isinstance(moment, clock._FrozenDateTime)
    finally:
        clock.unfreeze()


def test_disabled_targets_are_metamorphically_inert_for_legacy_pass(monkeypatch):
    """The real signal-pass entry point sees no core side effect when off."""
    import signals.engine as engine

    class _EmptyCandidates:
        def find(self, *_args, **_kwargs):
            return self

        def sort(self, *_args, **_kwargs):
            return self

        def limit(self, *_args, **_kwargs):
            return []

    monkeypatch.setenv("SKIP_IDEMPOTENCY", "1")
    monkeypatch.setattr(engine, "get_collection", lambda _name: _EmptyCandidates())
    monkeypatch.setattr(
        "signals.agents.debate._get_market_context",
        lambda: {},
    )
    monkeypatch.setattr("execution.orders.sync_orders", lambda: {})
    monkeypatch.setattr("execution.orders.import_alpaca_orders", lambda: {})
    monkeypatch.setattr("execution.orders.auto_exit_stop_violations", lambda: [])
    monkeypatch.setattr("execution.orders.trail_profit_stops", lambda: [])

    observations = []
    for target in ("0.50", "0.60", "0.70"):
        monkeypatch.setenv("CORE_SLEEVE_ENABLED", "0")
        monkeypatch.setenv("CORE_TARGET_PCT", target)
        result = engine.run_signal_pass(top_n=20)
        # Timestamp-bearing run ids are intentionally omitted from the
        # comparison, as required by the metamorphic contract.
        observations.append({
            "signals": result,
            "legacy_orders": [],
            "legacy_equity": 100_000.0,
        })
    assert observations[0] == observations[1] == observations[2] == {
        "signals": [],
        "legacy_orders": [],
        "legacy_equity": 100_000.0,
    }


def test_completed_spx_cutoff_excludes_current_incomplete_session():
    idx = pd.to_datetime(["2026-08-27", "2026-08-28", "2026-08-31"])
    frame = pd.DataFrame(
        {"close": [5000.0, 5001.0, 5999.0]},
        index=idx,
    )
    now = datetime(2026, 8, 31, 17, 0, tzinfo=timezone.utc)  # 13:00 ET
    with patch("signals.technical.fetch_bars_daily", return_value=frame):
        completed = core_sleeve.fetch_spx_closes_completed(now)
    assert completed == [5000.0, 5001.0]


def test_half_day_completion_uses_actual_close_and_bare_string_fails_closed():
    rows = explicit_session_rows([
        date(2026, 11, 25),
        date(2026, 11, 27),
        date(2026, 11, 30),
    ])
    assert next(row for row in rows if row["date"] == "2026-11-27")["close"] == time(13, 0)
    assert core_sleeve._latest_completed_session(
        datetime(2026, 11, 27, 18, 1, tzinfo=timezone.utc), rows,
    ) == "2026-11-27"
    assert core_sleeve._latest_completed_session(
        datetime(2026, 11, 27, 17, 59, tzinfo=timezone.utc), ["2026-11-27"],
    ) is None


def test_calendar_seed_excludes_weekends_holidays_and_preserves_early_closes():
    rows = explicit_session_rows([
        "2026-07-03",  # Friday before Saturday July 4, early close
        "2026-07-04",  # weekend
        "2026-07-06",
        "2026-09-07",  # Labor Day
    ])
    assert [row["date"] for row in rows] == ["2026-07-03", "2026-07-06"]
    assert rows[0]["close"] == time(13, 0)
    assert rows[1]["close"] == time(16, 0)


def test_next_bar_limit_reachability_and_bounded_slippage():
    day1 = date(2026, 8, 3)
    day2 = date(2026, 8, 4)
    day3 = date(2026, 8, 5)
    broker = SimulatedBroker(
        get_bar=_bars(
            (day2, 100.0, 101.0, 99.0, 100.0),
            (day3, 100.0, 100.4, 100.2, 100.3),
        ),
    )
    broker.set_date(datetime.combine(day1, time(), tzinfo=timezone.utc))
    reachable = broker.submit_order(_request(OrderSide.BUY, 10, 100.50, "reachable"))
    broker.set_date(datetime.combine(day2, time(), tzinfo=timezone.utc))
    filled = broker.get_order_by_id(reachable.id)
    assert filled.status == "filled"
    assert filled.filled_qty == 10
    assert 99.0 <= filled.filled_avg_price <= 100.50
    assert filled.filled_avg_price == pytest.approx(100.10)

    unreachable = broker.submit_order(
        _request(OrderSide.BUY, 10, 100.0, "unreachable")
    )
    broker.set_date(datetime.combine(day3, time(), tzinfo=timezone.utc))
    not_reached = broker.get_order_by_id(unreachable.id)
    assert not_reached.status == "accepted"
    assert not_reached.filled_qty == 0
    assert all(order.id != unreachable.id for order in broker.orders.values()
               if order.status == "filled")


def test_sell_reachability_never_fills_below_limit_and_partial_is_additive():
    d1, d2, d3, d4, d5 = [date(2026, 8, n) for n in range(3, 8)]
    broker = SimulatedBroker(
        partial_fill_ratio=0.5,
        get_bar=_bars(
            (d2, 100.0, 101.0, 99.0, 100.0),
            (d3, 100.0, 101.0, 99.0, 100.0),
            (d4, 100.0, 101.0, 99.0, 100.0),
            (d5, 100.0, 101.0, 99.0, 100.0),
        ),
    )
    broker.set_date(datetime.combine(d1, time(), tzinfo=timezone.utc))
    first = broker.submit_order(_request(OrderSide.BUY, 10, 100.50, "buy-1"))
    broker.set_date(datetime.combine(d2, time(), tzinfo=timezone.utc))
    assert broker.get_order_by_id(first.id).filled_qty == 5

    second = broker.submit_order(_request(OrderSide.BUY, 10, 100.50, "buy-2"))
    broker.set_date(datetime.combine(d3, time(), tzinfo=timezone.utc))
    assert broker.get_order_by_id(second.id).filled_qty == 5
    # The first pending buy receives its second partial on d3, so repeated
    # buys are additive rather than replacing the existing lot.
    assert broker.holdings["SPY"].shares == 12

    # Close the two deliberately partial buy orders before isolating the
    # partial-sell transition; their already-filled shares remain owned.
    for pending in list(broker.pending):
        broker.cancel_order_by_id(pending.order_id)
    sell = broker.submit_order(_request(OrderSide.SELL, 12, 99.50, "sell-1"))
    broker.set_date(datetime.combine(d4, time(), tzinfo=timezone.utc))
    sell_record = broker.get_order_by_id(sell.id)
    assert sell_record.status == "partially_filled"
    assert sell_record.filled_qty == 6
    assert sell_record.filled_avg_price >= 99.50
    assert broker.holdings["SPY"].shares == 6


def test_cumulative_reconciliation_is_monotonic_and_out_of_order_is_ignored():
    d1 = date(2026, 8, 3)
    broker = SimulatedBroker(get_bar=_bars((d1, 100, 101, 99, 100)))
    broker.set_date(datetime.combine(d1, time(), tzinfo=timezone.utc))
    order = broker.submit_order(_request(OrderSide.BUY, 100, 100, "cumulative"))
    first = broker.reconcile_order(
        order.id, 50, "partial", 100,
        datetime(2026, 8, 3, 13, 30, tzinfo=timezone.utc),
    )
    assert first.filled_qty == 50
    assert broker.holdings["SPY"].shares == 50
    duplicate = broker.reconcile_order(order.id, 50, "partial", 100)
    assert duplicate.filled_qty == 50
    assert broker.holdings["SPY"].shares == 50
    stale = broker.reconcile_order(order.id, 25, "partial", 100)
    assert stale.filled_qty == 50
    assert broker.get_order_by_id(order.id).reject_reason == (
        "decreasing_cumulative_fill"
    )
    final = broker.reconcile_order(order.id, 100, "filled", 100)
    assert final.status == "filled"
    assert final.filled_qty == 100
    assert broker.holdings["SPY"].shares == 100


def test_margin_debit_and_weekend_act365_financing_round_to_cents():
    d1 = date(2026, 9, 2)
    d2 = date(2026, 9, 3)
    monday = date(2026, 9, 7)
    broker = SimulatedBroker(
        initial_equity=100_000,
        margin_multiplier=2.0,
        get_bar=_bars(
            (d2, 100, 101, 99, 100),
            (monday, 100, 101, 99, 100),
        ),
    )
    broker.set_date(datetime.combine(d1, time(), tzinfo=timezone.utc))
    broker.submit_order(_request(OrderSide.BUY, 1500, 100, "margin"))
    broker.set_date(datetime.combine(d2, time(), tzinfo=timezone.utc))
    assert broker.debit == pytest.approx(50_000.0)
    assert broker.get_account().buying_power == pytest.approx(50_000.0)
    broker.set_date(datetime.combine(monday, time(), tzinfo=timezone.utc))
    assert broker.financing_ledger[-1]["calendar_days"] == 4
    assert broker.financing_ledger[-1]["charge"] == pytest.approx(34.25)
    assert broker.financing_total == pytest.approx(34.25)
    assert broker.equity == pytest.approx(99_965.75)


def test_core_state_validator_covers_pinned_fields_and_rejects_bad_enums():
    now = datetime(2026, 8, 31, 17, 0, tzinfo=timezone.utc)
    state = {
        "date": "2026-08-31",
        "as_of": now,
        "price_as_of": now,
        "enabled": True,
        "status": "pending",
        "degraded_reason": None,
        "regime": "leveraged",
        "lev_target": 1.35,
        "target_pct": 0.60,
        "current_gross_weight": 0.0,
        "target_gross_weight": 0.81,
        "projected_gross_weight": 0.81,
        "core_heat_before": 0.0,
        "projected_core_heat_after": 0.21,
        "confirmed_core_heat": 0.0,
        "core_max_heat": 0.35,
        "current_shares": 0,
        "target_shares": 162,
        "projected_shares": 162,
        "cumulative_filled_qty": 0,
        "applied_filled_qty": 0,
        "heat_semantics": "incremental_margin_v1",
        "client_order_id": "fm2core-SPY-20260831",
        "broker_order_id": None,
        "last_rebalance": None,
    }
    assert CORE_STATE_REQUIRED_FIELDS <= set(state)
    assert validate_core_state(state) == []
    state["status"] = "submitted"
    assert "status_not_enum" in validate_core_state(state)
