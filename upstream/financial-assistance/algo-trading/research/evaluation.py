"""Horizon-matched shadow evaluation. Forecast returns are not trading P&L."""

from datetime import datetime, timedelta, timezone
import json
import os
from statistics import mean

from pymongo.errors import DuplicateKeyError

from research.market_brief import HORIZONS, calendar_rows, number, price_rows, utc


def evaluate_view(thesis, view, sessions, prices, benchmark, now):
    """Next-session-open to Nth-session-close, with no flat fills or lookahead."""
    horizon = view.get("horizon")
    if horizon not in HORIZONS or view.get("sessions") != HORIZONS[horizon]:
        return {"status": "invalid", "reason": "horizon_mismatch"}
    forecast_at = utc(thesis.get("generated_at"))
    as_of = utc(thesis.get("as_of"))
    if not forecast_at or not as_of or forecast_at < as_of or forecast_at > now:
        return {"status": "deferred", "reason": "forecast_time_unavailable"}
    if view.get("status") == "abstain" or view.get("prob_up") is None:
        return {"status": "abstain", "reason": "no_probability_forecast"}
    probability = number(view.get("prob_up"))
    if probability is None or not 0 <= probability <= 1:
        return {"status": "invalid", "reason": "invalid_probability"}
    dates = [s["date"] for s in sessions]
    if dates != sorted(set(dates)):
        return {"status": "invalid", "reason": "calendar_not_unique_sorted"}
    eligible = []
    for session in sessions:
        opened, closed = utc(session.get("open")), utc(session.get("close"))
        if not opened or not closed or opened >= closed:
            return {"status": "deferred", "reason": "calendar_unavailable"}
        if opened > forecast_at:
            eligible.append(session)
    horizon_sessions = HORIZONS[horizon]
    if len(eligible) < horizon_sessions:
        return {"status": "pending", "reason": "horizon_not_mature"}
    first, last = eligible[0], eligible[horizon_sessions - 1]
    if utc(last["close"]) > now:
        return {"status": "pending", "reason": "horizon_not_mature"}
    price_map = {r["date"]: r for r in prices}
    benchmark_map = {r["date"]: r for r in benchmark}
    observed = []
    for rows in (price_map, benchmark_map):
        entry = number(rows.get(first["date"], {}).get("open"))
        exit_price = number(rows.get(last["date"], {}).get("close"))
        if entry is None or exit_price is None or entry <= 0 or exit_price <= 0:
            return {"status": "deferred", "reason": "price_or_benchmark_unavailable"}
        observed.append(exit_price / entry - 1)
    actual, bench_return = observed
    up = actual > 0
    expected = number(view.get("expected_return_pct"))
    return {
        "status": "resolved", "ticker": thesis["ticker"], "horizon": horizon,
        "thesis_id": thesis["_id"], "snapshot_id": thesis["snapshot_id"],
        "model_version": thesis["model_version"], "forecast_at": forecast_at.isoformat(),
        "entry_session": first["date"], "end_session": last["date"],
        "resolved_at": now.isoformat(), "sessions": horizon_sessions,
        "prob_up": probability, "realized_up": up,
        "return_pct": actual * 100, "benchmark_return_pct": bench_return * 100,
        "alpha_pct": (actual - bench_return) * 100,
        "brier": (probability - int(up)) ** 2,
        "baseline_brier": .25, "direction_correct": (probability >= .5) == up,
        "expected_return_error_pct": expected - actual * 100 if expected is not None else None,
        "price_basis": "yfinance_adjusted_ohlc_proxy", "benchmark": "SPY",
        "pnl_kind": "counterfactual_forecast_not_executed_trade",
        "costs_included": False, "promotion_eligible": False,
    }


def summarize(outcomes):
    """Descriptive metrics only: overlapping forecasts are not independent."""
    summaries = []
    for horizon in HORIZONS:
        rows = [r for r in outcomes if r.get("status") == "resolved"
                and r.get("horizon") == horizon and number(r.get("brier")) is not None]
        summaries.append({
            "horizon": horizon, "n": len(rows),
            "cohorts": len({r.get("entry_session") for r in rows}),
            "brier": mean(r["brier"] for r in rows) if rows else None,
            "baseline_brier": .25 if rows else None,
            "hit_rate": mean(r["direction_correct"] for r in rows) if rows else None,
            "mean_alpha_pct": mean(r["alpha_pct"] for r in rows) if rows else None,
            "promotion_eligible": False,
            "caveat": "Overlapping forecast observations; not independent trades or net returns.",
        })
    return summaries


def evaluate_pending(*, limit=100, collection=None, broker=None):
    if os.getenv("FM_RESEARCH_ENABLED", "0") != "1":
        return {"status": "disabled"}
    from db.mongo import get_collection
    from execution.risk import get_trading_client
    import yfinance as yf

    collection = collection or get_collection
    broker = broker or get_trading_client()
    now = datetime.now(timezone.utc)
    # Oldest unresolved forecasts first. Resolved rows are immutable.
    theses = list(collection("fm_research_theses").find(
        {"status": "ready", "evaluation_complete": {"$ne": True}})
        .sort("generated_at", 1).limit(max(1, min(limit, 500))))
    stats = {"resolved": 0, "pending": 0, "deferred": 0, "abstain": 0, "invalid": 0}
    history_cache = {}
    for thesis in theses:
        complete = True
        for view in thesis.get("views", []):
            identity = f"{thesis['_id']}:{view['horizon']}"
            if collection("fm_research_outcomes").find_one({"_id": identity}):
                continue
            try:
                start = utc(thesis["generated_at"]).date()
                sessions = calendar_rows(broker, start, now.date())
                if len(sessions) < HORIZONS[view["horizon"]]:
                    # evaluate_view still checks exact opens and closes below.
                    prices = benchmark = []
                else:
                    def load(symbol):
                        key = (symbol, start)
                        if key not in history_cache:
                            frame = yf.Ticker(symbol).history(
                                start=start.isoformat(), end=(now.date() + timedelta(days=1)).isoformat(),
                                auto_adjust=True, timeout=8)
                            history_cache[key] = price_rows(frame)
                        return history_cache[key]
                    prices, benchmark = load(thesis["ticker"]), load("SPY")
                result = evaluate_view(thesis, view, sessions, prices, benchmark, now)
            except Exception:
                result = {"status": "deferred", "reason": "evaluation_data_unavailable"}
            stats[result["status"]] += 1
            if result["status"] == "resolved":
                try:
                    collection("fm_research_outcomes").insert_one({"_id": identity, **result})
                except DuplicateKeyError:
                    pass
            elif result["status"] not in ("abstain", "invalid"):
                complete = False
            collection("fm_research_evaluation_status").update_one(
                {"_id": identity}, {"$set": {
                    "thesis_id": thesis["_id"], "horizon": view["horizon"],
                    "status": result["status"], "reason": result.get("reason"),
                    "checked_at": now.isoformat(),
                }}, upsert=True)
        if complete:
            collection("fm_research_theses").update_one(
                {"_id": thesis["_id"]}, {"$set": {"evaluation_complete": True}})
    return stats


if __name__ == "__main__":
    print(json.dumps(evaluate_pending()))
