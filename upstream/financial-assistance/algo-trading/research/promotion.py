"""Promotion gate: proven shadow research feeds live signals, nothing else.

Fully automatic — no human approval. A model version + horizon opens the
gate only when ALL hold:
  1. Enough resolved, cohort-separated evidence (per-horizon bars below).
  2. Skill beats a coin flip with margin (Brier < baseline - 0.01,
     Brier <= 0.23, hit rate >= 0.55, mean alpha >= 0 with costs excluded
     noted as weak evidence).
  3. Persistence: bars pass on CONSECUTIVE_PASSES_REQUIRED separate
     refreshes, so one noisy evaluation can never open the gate alone.

The gate also closes itself: any failing refresh resets the streak to zero,
a status doc older than STATUS_FRESH_DAYS reads closed, and any error means
zero tilt. An emergency brake remains via FM_RESEARCH_SIGNALS_KILL=1.

Even open, the effect is a bounded additive tilt (+/-0.03, short horizon
only) inside process_candidate — never a veto override, never an order
instruction, never a risk bypass.

Usage:
  python -m research.promotion status    # recompute gates, print table
"""

from datetime import datetime, timedelta, timezone
import json
import os

from research.market_brief import HORIZONS, MODEL_VERSION, number, utc

STATUS_FRESH_DAYS = 7
CONSECUTIVE_PASSES_REQUIRED = 2
MAX_TILT = 0.03
TILT_SLOPE = 0.06  # tilt = clamp((prob_up - 0.5) * slope, +/-MAX_TILT)

# min_n / min_cohorts scale with maturation time: a short view resolves in a
# week so 60 forecasts across 20 entry sessions is one quarter of daily
# coverage; a long view needs a full year per observation, so the bar is
# fewer rows but still spread across 8+ cohorts (never one regime's luck).
GATES = {
    "short": {"min_n": 60, "min_cohorts": 20, "max_brier": 0.23,
              "min_hit_rate": 0.55, "min_alpha_pct": 0.0},
    "medium": {"min_n": 40, "min_cohorts": 12, "max_brier": 0.23,
               "min_hit_rate": 0.55, "min_alpha_pct": 0.0},
    "long": {"min_n": 20, "min_cohorts": 8, "max_brier": 0.23,
             "min_hit_rate": 0.55, "min_alpha_pct": 0.0},
}


def aggregate_metrics(outcome_rows):
    """Group resolved outcomes by model version + horizon (dashboard mirror)."""
    groups = {}
    for row in outcome_rows:
        if (row.get("status") != "resolved" or row.get("horizon") not in HORIZONS
                or number(row.get("brier")) is None
                or number(row.get("alpha_pct")) is None
                or not isinstance(row.get("direction_correct"), bool)):
            continue
        key = (str(row.get("model_version")), row.get("horizon"))
        groups.setdefault(key, []).append(row)
    metrics = []
    for (version, horizon), rows in sorted(groups.items()):
        brier = sum(r["brier"] for r in rows) / len(rows)
        baselines = [r["baseline_brier"] for r in rows
                     if number(r.get("baseline_brier")) is not None]
        metrics.append({
            "model_version": version, "horizon": horizon, "n": len(rows),
            "cohorts": len({r.get("entry_session") for r in rows}),
            "brier": brier,
            "baseline_brier": (sum(baselines) / len(baselines)) if baselines else None,
            "hit_rate": sum(r["direction_correct"] for r in rows) / len(rows),
            "mean_alpha_pct": sum(r["alpha_pct"] for r in rows) / len(rows),
        })
    return metrics


def promotion_gate(metric, now=None):
    """Pure gate check on statistics. Returns {"open": bool, "reasons": [...]}.

    No human input: the streak/persistence rule lives in
    refresh_promotion_status, which is the only caller that can open.
    """
    now = now or datetime.now(timezone.utc)
    reasons = []
    if not metric:
        return {"open": False, "reasons": ["no_resolved_evidence"]}
    bars = GATES.get(metric.get("horizon"))
    if bars is None:
        return {"open": False, "reasons": ["unknown_horizon"]}
    if metric.get("n", 0) < bars["min_n"]:
        reasons.append(f"n_below_min:{metric.get('n', 0)}<{bars['min_n']}")
    if metric.get("cohorts", 0) < bars["min_cohorts"]:
        reasons.append(f"cohorts_below_min:{metric.get('cohorts', 0)}<{bars['min_cohorts']}")
    brier = number(metric.get("brier"))
    baseline = number(metric.get("baseline_brier"))
    if brier is None or brier > bars["max_brier"]:
        reasons.append("brier_above_max")
    elif baseline is not None and not brier < baseline - 0.01:
        reasons.append("brier_no_margin_over_baseline")
    if number(metric.get("hit_rate")) is None or metric["hit_rate"] < bars["min_hit_rate"]:
        reasons.append("hit_rate_below_min")
    if number(metric.get("mean_alpha_pct")) is None or metric["mean_alpha_pct"] < bars["min_alpha_pct"]:
        reasons.append("alpha_below_min")
    if reasons:
        return {"open": False, "reasons": reasons}
    return {"open": True, "reasons": ["all_bars_passed"]}


def refresh_promotion_status(collection, now=None):
    """Recompute every gate and upsert the read model. Returns the table.

    Persistence replaces human approval: a version+horizon opens only after
    its bars pass on CONSECUTIVE_PASSES_REQUIRED separate refreshes. Any
    failing refresh resets that streak to zero and closes the gate at once.
    """
    now = now or datetime.now(timezone.utc)
    outcomes = list(collection("fm_research_outcomes").find({"status": "resolved"}))
    table = []
    for metric in aggregate_metrics(outcomes):
        gate = promotion_gate(metric, now)
        identity = f"{metric['model_version']}|{metric['horizon']}"
        prior = collection("fm_research_promotion_status").find_one({"_id": identity}) or {}
        streak = int(prior.get("consecutive_passes") or 0)
        streak = streak + 1 if gate["open"] else 0
        is_open = gate["open"] and streak >= CONSECUTIVE_PASSES_REQUIRED
        reasons = ([f"persistence:{streak}/{CONSECUTIVE_PASSES_REQUIRED}"]
                   if gate["open"] and not is_open else gate["reasons"])
        row = {
            "_id": identity,
            "model_version": metric["model_version"], "horizon": metric["horizon"],
            "open": is_open, "reasons": reasons, "metrics": metric,
            "consecutive_passes": streak,
            "checked_at": now.isoformat(),
        }
        collection("fm_research_promotion_status").update_one(
            {"_id": row["_id"]}, {"$set": row}, upsert=True)
        table.append(row)
    return table


def evaluate_tilt(ticker, collection, now=None):
    """Short-horizon tilt for one ticker. Fail-closed: any doubt means 0.0.

    Returns (tilt, attribution). Never raises on data problems.
    """
    inert = (0.0, {"status": "disabled", "reason": "research_signals_kill_switch"})
    try:
        if os.getenv("FM_RESEARCH_SIGNALS_KILL", "0") == "1":
            return inert
        now = now or datetime.now(timezone.utc)
        status = collection("fm_research_promotion_status").find_one(
            {"_id": f"{MODEL_VERSION}|short"})
        checked = utc((status or {}).get("checked_at"))
        if not status or not status.get("open") or checked is None \
                or now - checked > timedelta(days=STATUS_FRESH_DAYS):
            return 0.0, {"status": "closed", "reason": "promotion_gate_closed"}
        thesis = collection("fm_research_theses").find_one(
            {"ticker": ticker.upper(), "status": "ready",
             "model_version": MODEL_VERSION},
            sort=[("generated_at", -1)])
        views = (thesis or {}).get("views") or []
        view = next((v for v in views if v.get("horizon") == "short"
                     and v.get("status") == "forecast"), None)
        prob = number((view or {}).get("prob_up"))
        if prob is None or not 0 <= prob <= 1:
            return 0.0, {"status": "closed", "reason": "short_view_abstains"}
        tilt = round(max(-MAX_TILT, min(MAX_TILT, (prob - 0.5) * TILT_SLOPE)), 4)
        return tilt, {"status": "applied" if tilt else "neutral",
                      "model_version": MODEL_VERSION, "horizon": "short",
                      "prob_up": prob, "tilt": tilt,
                      "thesis_id": thesis["_id"],
                      "gate_checked_at": status["checked_at"]}
    except Exception as exc:
        return 0.0, {"status": "error", "reason": type(exc).__name__}


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", nargs="?", default="status",
                        choices=["status"],
                        help="recompute the gates and print the table")
    parser.parse_args(argv)
    from db.mongo import get_collection
    now = datetime.now(timezone.utc)
    print(json.dumps(refresh_promotion_status(get_collection, now),
                     default=str, indent=2))


if __name__ == "__main__":
    main()
