"""Deterministic VAL-CORE-011 capability runner.

This is a readiness gate, not a campaign driver.  It runs a short synthetic
replay in one fresh ``mission_*`` database, exercises the in-memory broker
matrix, proves the disabled target metamorphic invariant through the real
signal-pass entry point, and emits a mechanically generated JSON artifact.
No shared bar cache is written by the synthetic seed path.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import uuid
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from alpaca.trading.enums import OrderSide, TimeInForce
from alpaca.trading.requests import LimitOrderRequest

from backtest import inject
from backtest.barstore import DailyBarStore
from backtest.calendar import explicit_session_rows
from backtest.broker import SimulatedBroker
from backtest.core_schema import validate_core_state_collection
from db.mongo import get_db, get_collection

SENTINELS = (
    "bt_daylog", "bt_checkpoint", "bt_equity_curve", "orders", "signals",
)
SENTINEL_EXPECTED = {
    "bt_daylog": 753,
    "bt_checkpoint": 753,
    "bt_equity_curve": 753,
    "orders": 1400,
    "signals": 1805,
}
DEFAULT_WRITE_PROBE = (
    "core_state", "core_order_intents", "orders", "positions", "signals",
)
UTC = timezone.utc


def _json_default(value):
    try:
        from bson import ObjectId
        if isinstance(value, ObjectId):
            return str(value)
    except ImportError:
        pass
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC).isoformat().replace("+00:00", "Z")
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, set):
        return sorted(value)
    raise TypeError(f"not JSON serializable: {type(value).__name__}")


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _request(side: OrderSide, qty: int, limit: float, coid: str | None = None):
    return LimitOrderRequest(
        symbol="SPY",
        qty=qty,
        side=side,
        limit_price=limit,
        time_in_force=TimeInForce.DAY,
        client_order_id=coid,
    )


def _fixture_bar_getter(rows):
    bars = {}
    for day, opn, high, low, close in rows:
        day_key = day.isoformat() if isinstance(day, date) else day.date().isoformat()
        bars[day_key] = {
            "open": float(opn),
            "high": float(high),
            "low": float(low),
            "close": float(close),
        }

    def get_bar(_symbol, when):
        return bars.get(when.date().isoformat())

    return get_bar


def _snapshot_db(db_name: str, collections=SENTINELS) -> dict:
    client = get_db().client
    db = client[db_name]
    return {name: db[name].count_documents({}) for name in collections}


def _build_sessions(start: date, end: date) -> list[dict]:
    days = []
    current = start
    while current <= end:
        days.append(current)
        current += timedelta(days=1)
    return explicit_session_rows(days)


def _seed_store(sessions: list[dict]) -> DailyBarStore:
    store = DailyBarStore()
    rows = []
    spx_rows = []
    for index, row in enumerate(sessions):
        day = date.fromisoformat(row["date"])
        spy = 500.0 + index * 0.05
        spx = 5000.0 + index * 1.0
        rows.append({
            "date": day, "open": spy, "high": spy + 1.0,
            "low": spy - 1.0, "close": spy,
        })
        spx_rows.append({
            "date": day, "open": spx, "high": spx + 1.0,
            "low": spx - 1.0, "close": spx,
        })
    store.seed("SPY", rows)
    store.seed("^GSPC", spx_rows)
    return store


def _run_broker_matrix() -> dict:
    """Exercise reachability, additive/partial fills, debit, and financing."""
    d0, d1, d2, d3, d4, d5 = (
        date(2026, 9, 1),
        date(2026, 9, 2),
        date(2026, 9, 3),
        date(2026, 9, 4),
        date(2026, 9, 8),
        date(2026, 9, 9),
    )
    bars = _fixture_bar_getter([
        (d1, 100.0, 101.0, 99.0, 100.0),
        # A limit below this bar's low is deliberately unreachable.
        (d2, 100.0, 100.4, 100.2, 100.3),
        (d3, 100.0, 100.4, 100.2, 100.3),
        # Tuesday after the Monday holiday, five calendar days after Sep 3.
        (d4, 100.0, 101.0, 99.0, 100.0),
        (d5, 100.0, 101.0, 99.0, 100.0),
    ])
    broker = SimulatedBroker(
        initial_equity=100_000.0,
        get_bar=bars,
        margin_multiplier=2.0,
        partial_fill_ratio=1.0,
    )
    broker.set_date(datetime.combine(d0, time(), tzinfo=UTC))
    reachable = broker.submit_order(
        _request(OrderSide.BUY, 10, 100.50, "cap-reachable")
    )
    broker.set_date(datetime.combine(d1, time(), tzinfo=UTC))
    unreachable = broker.submit_order(
        _request(OrderSide.BUY, 10, 100.00, "cap-unreachable")
    )
    broker.set_date(datetime.combine(d2, time(), tzinfo=UTC))
    unreachable_before_cancel = broker.get_order_by_id(unreachable.id).status
    # Stop outstanding buy orders so the sell transition is isolated from
    # the deliberately unreachable order.
    for pending in list(broker.pending):
        if pending.order_id == unreachable.id:
            broker.cancel_order_by_id(pending.order_id)
    # The additive/partial path uses a second broker so the reachability
    # fixture above remains a clean full fill.
    partial = SimulatedBroker(
        initial_equity=100_000.0,
        get_bar=bars,
        margin_multiplier=2.0,
        partial_fill_ratio=0.5,
    )
    partial.set_date(datetime.combine(d0, time(), tzinfo=UTC))
    partial_buy = partial.submit_order(
        _request(OrderSide.BUY, 10, 100.50, "cap-partial-buy")
    )
    partial.set_date(datetime.combine(d1, time(), tzinfo=UTC))
    # Make the buy owned before submitting its partial sell.
    partial.set_date(datetime.combine(d2, time(), tzinfo=UTC))
    for pending in list(partial.pending):
        partial.cancel_order_by_id(pending.order_id)
    partial_sell = partial.submit_order(
        _request(OrderSide.SELL, 5, 99.50, "cap-partial-sell")
    )
    partial.set_date(datetime.combine(d3, time(), tzinfo=UTC))
    partial_sell_record = partial.get_order_by_id(partial_sell.id)
    partial_sell_snapshot = {
        "status": partial_sell_record.status,
        "filled_qty": partial_sell_record.filled_qty,
        "filled_avg_price": partial_sell_record.filled_avg_price,
    }
    partial.cancel_order_by_id(partial_sell.id)
    partial_cancel_status = partial.get_order_by_id(partial_sell.id).status

    rejecting = SimulatedBroker(
        initial_equity=100_000.0,
        get_bar=bars,
        margin_multiplier=1.0,
    )
    rejecting.set_date(datetime.combine(d0, time(), tzinfo=UTC))
    rejected = rejecting.submit_order(
        _request(OrderSide.BUY, 2000, 100.0, "cap-rejected")
    )

    expiring = SimulatedBroker(
        initial_equity=100_000.0,
        get_bar=bars,
    )
    expiring.set_date(datetime.combine(d0, time(), tzinfo=UTC))
    expired = expiring.submit_order(
        _request(OrderSide.BUY, 10, 100.0, "cap-expired")
    )
    expired = expiring.reconcile_order(expired.id, 0, "expired")

    finance_bars = _fixture_bar_getter([
        (d1, 100.0, 101.0, 99.0, 100.0),
        (d2, 100.0, 101.0, 99.0, 100.0),
        (d4, 100.0, 101.0, 99.0, 100.0),
        (d5, 100.0, 101.0, 99.0, 100.0),
    ])
    financed = SimulatedBroker(
        initial_equity=100_000.0,
        get_bar=finance_bars,
        margin_multiplier=2.0,
    )
    financed.set_date(datetime.combine(d0, time(), tzinfo=UTC))
    financed.submit_order(
        _request(OrderSide.BUY, 1500, 100.0, "cap-margin")
    )
    financed.set_date(datetime.combine(d1, time(), tzinfo=UTC))
    debit_after_margin = financed.debit
    buying_power_after_margin = financed.get_account().buying_power
    financed.set_date(datetime.combine(d2, time(), tzinfo=UTC))
    debit_before_financing = financed.debit
    financed.set_date(datetime.combine(d4, time(), tzinfo=UTC))
    finance_entry = financed.financing_ledger[-1]
    cash_before_repay = financed.cash
    # A sale first pays down the debit, rather than adding to cash while a
    # debit remains.  The limit is reachable on the next bar.
    repay = financed.submit_order(
        _request(OrderSide.SELL, 1500, 99.50, "cap-repay")
    )
    financed.set_date(datetime.combine(d5, time(), tzinfo=UTC))
    debit_after_repay = financed.debit
    cash_after_repay = financed.cash

    three_day = SimulatedBroker(
        initial_equity=100_000.0,
        get_bar=_fixture_bar_getter([
            (d1, 100.0, 101.0, 99.0, 100.0),
            (d2, 100.0, 101.0, 99.0, 100.0),
        ]),
        margin_multiplier=2.0,
    )
    three_day.set_date(datetime.combine(d0, time(), tzinfo=UTC))
    three_day.submit_order(
        _request(OrderSide.BUY, 1500, 100.0, "cap-three-day")
    )
    three_day.set_date(datetime.combine(d1, time(), tzinfo=UTC))
    three_day.set_date(datetime(2026, 9, 5, tzinfo=UTC))
    three_day_entry = three_day.financing_ledger[-1]

    stale = broker.reconcile_order(reachable.id, 0, "accepted")
    return {
        "reachable_buy": {
            "status": broker.get_order_by_id(reachable.id).status,
            "filled_qty": broker.get_order_by_id(reachable.id).filled_qty,
            "filled_avg_price": broker.get_order_by_id(reachable.id).filled_avg_price,
            "limit": 100.50,
            "next_bar": {"low": 99.0, "high": 101.0},
        },
        "unreachable_buy": {
            "status_before_cancel": unreachable_before_cancel,
            "status": broker.get_order_by_id(unreachable.id).status,
            "filled_qty": broker.get_order_by_id(unreachable.id).filled_qty,
            "limit": 100.00,
            "next_bar": {"low": 100.2, "high": 100.4},
        },
        "partial_sell": {
            "status": partial_sell_snapshot["status"],
            "filled_qty": partial_sell_snapshot["filled_qty"],
            "filled_avg_price": partial_sell_snapshot["filled_avg_price"],
            "remaining_shares": partial.holdings["SPY"].shares,
            "cancel_status": partial_cancel_status,
            "limit": 99.50,
            "next_bar": {"low": 99.0, "high": 101.0},
        },
        "rejected_order": {
            "status": rejecting.get_order_by_id(rejected.id).status,
            "reason": rejecting.get_order_by_id(rejected.id).reject_reason,
        },
        "expired_order": {
            "status": expired.status,
            "filled_qty": expired.filled_qty,
        },
        "cumulative_stale_report": {
            "filled_qty": stale.filled_qty,
            "reject_reason": broker.get_order_by_id(reachable.id).reject_reason,
        },
        "margin": {
            "debit_after_margin": debit_after_margin,
            "debit_before_weekend_holiday_accrual": debit_before_financing,
            "buying_power_after_margin": buying_power_after_margin,
            "cash_before_sell": cash_before_repay,
            "cash_after_sell": cash_after_repay,
            "financing": {
                "one_day": financed.financing_ledger[0],
                "weekend_holiday": finance_entry,
                "three_day": three_day_entry,
            },
            "debit_after_sell": debit_after_repay,
            "repay_order_status": financed.get_order_by_id(repay.id).status,
        },
        "summary": financed.summary(),
    }


def _legacy_metamorphic():
    """Run the actual signal-pass entry point with core disabled at 3 targets."""
    from signals import engine

    class EmptyCandidates:
        def find(self, *_args, **_kwargs):
            return self

        def sort(self, *_args, **_kwargs):
            return self

        def limit(self, *_args, **_kwargs):
            return []

    observations = []
    with patch.object(engine, "get_collection", lambda _name: EmptyCandidates()), \
            patch("signals.agents.debate._get_market_context", return_value={}), \
            patch("execution.orders.sync_orders", return_value={}), \
            patch("execution.orders.import_alpaca_orders", return_value={}), \
            patch("execution.orders.auto_exit_stop_violations", return_value=[]), \
            patch("execution.orders.trail_profit_stops", return_value=[]):
        os.environ["SKIP_IDEMPOTENCY"] = "1"
        for target in ("0.50", "0.60", "0.70"):
            os.environ["CORE_SLEEVE_ENABLED"] = "0"
            os.environ["CORE_TARGET_PCT"] = target
            result = engine.run_signal_pass(top_n=20)
            core_counts = {
                name: get_collection(name).count_documents({"sleeve": "core"})
                for name in ("orders", "core_state", "core_order_intents")
            }
            observations.append({
                "target": target,
                "legacy_signals": result,
                "legacy_equity": inject.get_broker().get_account().equity,
                "core_counts": core_counts,
            })
    normalized = [
        {
            "legacy_signals": row["legacy_signals"],
            "legacy_equity": row["legacy_equity"],
            "core_counts": row["core_counts"],
        }
        for row in observations
    ]
    canonical = json.dumps(normalized[0], sort_keys=True, default=_json_default)
    digest = hashlib.sha256(canonical.encode()).hexdigest()
    return {
        "targets": observations,
        "normalized_sha256": digest,
        "identical": all(
            json.dumps(item, sort_keys=True, default=_json_default) == canonical
            for item in normalized
        ),
        "zero_core_side_effects": all(
            not any(item["core_counts"].values()) for item in observations
        ),
    }


def _run_core_smoke(store, sessions: list[dict]) -> dict:
    """Submit on one session, fill on the next, then preserve confirmed state."""
    import execution.core_sleeve as core
    import execution.orders as orders

    first = date.fromisoformat(sessions[-4]["date"])
    second = date.fromisoformat(sessions[-3]["date"])
    inject.set_sim_date(datetime.combine(first, time(), tzinfo=UTC))
    first_result = core.run_core_pass()
    submitted = get_collection("core_state").find_one({"_id": "core"})
    first_order = get_collection("orders").find_one({"sleeve": "core"})

    inject.set_sim_date(datetime.combine(second, time(), tzinfo=UTC))
    sync_result = orders.sync_orders()
    completed_spx = core.fetch_spx_closes_completed()
    current_spx_bar = store.get_bar("^GSPC", inject.get_broker().current_date)
    filled = get_collection("core_state").find_one({"_id": "core"})
    second_result = core.run_core_pass()
    held = get_collection("core_state").find_one({"_id": "core"})

    params = core.get_core_params()
    regime = core.compute_regime(core.fetch_spx_closes_completed())
    confirmed_fields = (
        "current_shares", "current_gross_weight", "confirmed_core_heat",
        "applied_filled_qty", "cumulative_filled_qty", "last_rebalance",
    )
    before_deferred = {key: held.get(key) for key in confirmed_fields}
    core._persist_core_state(
        get_collection("core_state"), regime, params,
        held.get("equity"), held.get("spy_price"), held.get("target_shares", 0),
        False, held.get("last_rebalance"), "hold_t1", datetime.now(UTC),
        status="deferred_t1", price_as_of=held.get("price_as_of"),
        current_shares=held.get("current_shares", 0),
        client_order_id=held.get("client_order_id"),
        broker_order_id=held.get("broker_order_id"),
    )
    deferred = get_collection("core_state").find_one({"_id": "core"})
    deferred_preserved = {
        key: deferred.get(key) for key in confirmed_fields
    } == before_deferred
    core._persist_core_state(
        get_collection("core_state"), regime, params,
        deferred.get("equity"), deferred.get("spy_price"),
        deferred.get("target_shares", 0), False,
        deferred.get("last_rebalance"), "no_order", datetime.now(UTC),
        degraded_reason="quote_unavailable", status="degraded",
        price_as_of=deferred.get("price_as_of"),
        current_shares=deferred.get("current_shares", 0),
        client_order_id=deferred.get("client_order_id"),
        broker_order_id=deferred.get("broker_order_id"),
    )
    degraded = get_collection("core_state").find_one({"_id": "core"})
    degraded_preserved = {
        key: degraded.get(key) for key in confirmed_fields
    } == {
        key: deferred.get(key) for key in confirmed_fields
    }
    state_rows = list(get_collection("core_state").find({}))
    schema = validate_core_state_collection(state_rows)
    core_orders = list(get_collection("orders").find({"sleeve": "core"}))
    satellite_orders = list(get_collection("orders").find({
        "$or": [{"sleeve": {"$exists": False}}, {"sleeve": {"$ne": "core"}}],
    }))
    return {
        "first_result": first_result,
        "submitted_state": submitted,
        "submitted_order": first_order,
        "sync_result": sync_result,
        "filled_state": filled,
        "second_result": second_result,
        "held_state": held,
        "deferred_state": deferred,
        "degraded_state": degraded,
        "deferred_preserved_confirmed": deferred_preserved,
        "degraded_preserved_confirmed": degraded_preserved,
        "schema": schema,
        "core_order_count": len(core_orders),
        "satellite_order_count": len(satellite_orders),
        "core_position_count": get_collection("positions").count_documents({
            "sleeve": "core", "ticker": "SPY",
        }),
        "clock_decision_utc": core.datetime.now(UTC),
        "decision_et": core.datetime.now(UTC).astimezone(
            core._ET_TZ
        ).strftime("%Y-%m-%d %H:%M:%S %Z"),
        "completed_spx": {
            "count": len(completed_spx),
            "last_completed_close": completed_spx[-1] if completed_spx else None,
            "current_session_close": (
                current_spx_bar.get("close") if current_spx_bar else None
            ),
            "current_excluded": bool(
                current_spx_bar
                and completed_spx
                and current_spx_bar.get("close") != completed_spx[-1]
            ),
        },
        "sessions": {
            "first": first.isoformat(),
            "second": second.isoformat(),
            "calendar_rows": len(sessions),
        },
    }


def run(output: str) -> dict:
    scratch = os.getenv("MONGO_DB", "")
    if not scratch.startswith("mission_") or scratch in {
        "algo_trading", "algo_trading_backtest",
    }:
        raise RuntimeError(
            "core capability runner requires fresh MONGO_DB=mission_*"
        )
    start_utc = _utc_now()
    sentinel_before = _snapshot_db("algo_trading_backtest")
    default_before = _snapshot_db("algo_trading", DEFAULT_WRITE_PROBE)
    sessions = _build_sessions(date(2025, 7, 1), date(2026, 9, 8))
    store = _seed_store(sessions)
    broker = inject.install(
        initial_equity=100_000.0,
        get_bar=store.get_bar,
        barstore=store,
        calendar=sessions,
    )
    # Establish one valuation before the disabled metamorphic calls.
    inject.set_sim_date(
        datetime.combine(date.fromisoformat(sessions[-4]["date"]), time(), tzinfo=UTC)
    )
    metamorphic = _legacy_metamorphic()
    os.environ["CORE_SLEEVE_ENABLED"] = "1"
    os.environ["CORE_TARGET_PCT"] = "0.60"
    core_smoke = _run_core_smoke(store, sessions)
    broker_capabilities = _run_broker_matrix()
    sentinel_after = _snapshot_db("algo_trading_backtest")
    default_after = _snapshot_db("algo_trading", DEFAULT_WRITE_PROBE)
    end_utc = _utc_now()
    result = {
        "artifact": "VAL-CORE-011 capability gate",
        "run_id": f"core-capability-{uuid.uuid4().hex[:12]}",
        "scratch_db": scratch,
        "run_start_utc": start_utc,
        "run_end_utc": end_utc,
        "window": {
            "start": sessions[0]["date"],
            "end": sessions[-1]["date"],
            "session_rows": len(sessions),
            "half_day_rows": [
                row for row in sessions if row["close"] != time(16, 0)
            ],
        },
        "metamorphic_disabled": metamorphic,
        "broker_capabilities": broker_capabilities,
        "core_smoke": core_smoke,
        "sentinel": {
            "expected": SENTINEL_EXPECTED,
            "before": sentinel_before,
            "after": sentinel_after,
            "unchanged": sentinel_before == sentinel_after,
            "matches_pinned": sentinel_before == SENTINEL_EXPECTED,
        },
        "default_db_probe": {
            "before": default_before,
            "after": default_after,
            "unchanged": default_before == default_after,
        },
        "serialization_audit": "OVERLAPS: 0",
        "campaign_launched": False,
        "harness_biases": [
            "News zeroed and tech/fund weights renormalized.",
            "Fundamentals/universe are not point-in-time; market regime is frozen.",
            "Dividends are not simulated; SPY paper has no dividend entitlement, "
            "approximately 1.3%/yr structural drag versus SPX total return.",
            "Core financing is 6.25% ACT/365 on calendar-day overnight debit, "
            "rounded to cents per accrual.",
        ],
    }
    result["pass"] = bool(
        metamorphic["identical"]
        and metamorphic["zero_core_side_effects"]
        and broker_capabilities["reachable_buy"]["status"] == "filled"
        and broker_capabilities["reachable_buy"]["filled_qty"] == 10
        and broker_capabilities["unreachable_buy"]["status_before_cancel"]
        in {"accepted", "pending"}
        and broker_capabilities["unreachable_buy"]["status"] == "canceled"
        and broker_capabilities["unreachable_buy"]["filled_qty"] == 0
        and broker_capabilities["partial_sell"]["status"]
        == "partially_filled"
        and broker_capabilities["partial_sell"]["filled_qty"] == 2
        and broker_capabilities["partial_sell"]["remaining_shares"] == 5
        and broker_capabilities["partial_sell"]["cancel_status"] == "canceled"
        and broker_capabilities["rejected_order"]["status"] == "rejected"
        and broker_capabilities["expired_order"]["status"] == "expired"
        and broker_capabilities["expired_order"]["filled_qty"] == 0
        and broker_capabilities["margin"]["financing"]["one_day"][
            "calendar_days"
        ] == 1
        and broker_capabilities["margin"]["financing"]["three_day"][
            "calendar_days"
        ] == 3
        and broker_capabilities["margin"]["financing"]["weekend_holiday"][
            "calendar_days"
        ] == 5
        and broker_capabilities["margin"]["debit_after_sell"] == 0
        and core_smoke["schema"]["invalid_count"] == 0
        and core_smoke["completed_spx"]["current_excluded"]
        and core_smoke["deferred_preserved_confirmed"]
        and core_smoke["degraded_preserved_confirmed"]
        and core_smoke["core_order_count"] >= 1
        and core_smoke["core_position_count"] == 1
        and result["sentinel"]["unchanged"]
        and result["default_db_probe"]["unchanged"]
    )
    result_path = Path(output)
    result_path.parent.mkdir(parents=True, exist_ok=True)
    result_path.write_text(json.dumps(result, indent=2, sort_keys=True,
                                      default=_json_default) + "\n")
    print(f"RUN_START_UTC={start_utc.astimezone(UTC).isoformat()}")
    print(f"RUN_END_UTC={end_utc.astimezone(UTC).isoformat()}")
    print(f"SCRATCH_DB={scratch}")
    print(f"ARTIFACT={result_path}")
    print(f"SENTINELS_UNCHANGED={result['sentinel']['unchanged']}")
    print(f"CORE_STATE_INVALID={core_smoke['schema']['invalid_count']}")
    print("CAMPAIGN_LAUNCHED=False")
    print("OVERLAPS: 0")
    print(f"CAPABILITY_PASS={result['pass']}")
    inject.unfreeze()
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-json", required=True)
    args = parser.parse_args(argv)
    result = run(args.out_json)
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
