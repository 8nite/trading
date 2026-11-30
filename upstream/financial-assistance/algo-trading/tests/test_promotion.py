from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pytest

from research.promotion import (
    CONSECUTIVE_PASSES_REQUIRED, aggregate_metrics, evaluate_tilt,
    promotion_gate, refresh_promotion_status,
)
from test_workflow import Store

NOW = datetime(2026, 9, 18, 21, tzinfo=timezone.utc)


def rows(n=70, cohorts=25, brier=.18, hit=True, alpha=1.5, version="evidence-brief-v1"):
    return [{
        "_id": f"r{i}", "status": "resolved", "horizon": "short",
        "model_version": version, "entry_session": f"2026-05-{1 + (i % cohorts):02d}",
        "brier": brier, "baseline_brier": .25, "alpha_pct": alpha,
        "direction_correct": hit,
    } for i in range(n)]


def metric(**over):
    base = {"model_version": "evidence-brief-v1", "horizon": "short",
            "n": 70, "cohorts": 25, "brier": .18, "baseline_brier": .25,
            "hit_rate": .6, "mean_alpha_pct": 1.5}
    return {**base, **over}


def test_empty_history_keeps_gate_closed():
    assert aggregate_metrics([]) == []
    gate = promotion_gate(None, NOW)
    assert gate == {"open": False, "reasons": ["no_resolved_evidence"]}


@pytest.mark.parametrize("field,value,reason", [
    ("n", 10, "n_below_min"), ("cohorts", 2, "cohorts_below_min"),
    ("brier", .30, "brier_above_max"), ("hit_rate", .5, "hit_rate_below_min"),
    ("mean_alpha_pct", -1.0, "alpha_below_min"),
])
def test_each_failed_bar_is_named(field, value, reason):
    gate = promotion_gate(metric(**{field: value}), NOW)
    assert gate["open"] is False
    assert any(r.startswith(reason) for r in gate["reasons"])


def test_brier_needs_margin_below_a_low_baseline():
    gate = promotion_gate(metric(brier=.22, baseline_brier=.20), NOW)
    assert gate["open"] is False
    assert "brier_no_margin_over_baseline" in gate["reasons"]


def test_bars_passing_is_not_yet_open():
    gate = promotion_gate(metric(), NOW)
    assert gate == {"open": True, "reasons": ["all_bars_passed"]}


def seeded(rows_list):
    store = Store()
    for row in rows_list:
        store("fm_research_outcomes").insert_one(row)
    return store


def test_one_noisy_refresh_cannot_open_the_gate():
    store = seeded(rows())
    table = refresh_promotion_status(store, NOW)
    assert table[0]["open"] is False
    assert table[0]["consecutive_passes"] == 1
    assert table[0]["reasons"] == [
        f"persistence:1/{CONSECUTIVE_PASSES_REQUIRED}"]


def test_gate_opens_on_consecutive_passes_and_closes_on_decay():
    store = seeded(rows())
    refresh_promotion_status(store, NOW)
    table = refresh_promotion_status(store, NOW + timedelta(hours=1))
    assert table[0]["open"] is True
    assert table[0]["consecutive_passes"] == 2
    for row in rows(n=70, cohorts=25, brier=.40):
        store("fm_research_outcomes").insert_one(
            {**row, "_id": "bad" + row["_id"]})
    table = refresh_promotion_status(store, NOW + timedelta(hours=2))
    assert table[0]["open"] is False
    assert table[0]["consecutive_passes"] == 0
    assert "brier_above_max" in table[0]["reasons"]


def test_refresh_is_scoped_per_version_and_horizon():
    other = [{**r, "_id": "v9-" + r["_id"]} for r in rows(version="other-v9")]
    store = seeded(rows() + other)
    table = refresh_promotion_status(store, NOW)
    assert sorted(t["_id"] for t in table) == [
        "evidence-brief-v1|short", "other-v9|short"]


def thesis(prob_up=.7):
    return {"_id": "thesis", "ticker": "ONE", "status": "ready",
            "model_version": "evidence-brief-v1",
            "generated_at": NOW.isoformat(),
            "views": [{"horizon": "short", "status": "forecast",
                       "sessions": 5, "prob_up": prob_up}]}


def live_store(prob_up=.7, checked_at=NOW, consecutive=2):
    store = Store()
    store("fm_research_promotion_status").insert_one({
        "_id": "evidence-brief-v1|short", "open": True,
        "consecutive_passes": consecutive, "checked_at": checked_at.isoformat()})
    store("fm_research_theses").insert_one(thesis(prob_up))
    return store


def test_kill_switch_is_the_only_off_ramp(monkeypatch):
    monkeypatch.setenv("FM_RESEARCH_SIGNALS_KILL", "1")
    tilt, attr = evaluate_tilt(
        "ONE", lambda name: pytest.fail("must not touch DB"), NOW)
    assert (tilt, attr["status"]) == (0.0, "disabled")


def test_tilt_applies_with_no_flag_to_set(monkeypatch):
    monkeypatch.delenv("FM_RESEARCH_SIGNALS_KILL", raising=False)
    tilt, attr = evaluate_tilt("ONE", live_store(), NOW)
    assert tilt == pytest.approx(.012)
    assert attr["thesis_id"] == "thesis"


@pytest.mark.parametrize("setup,reason", [
    ("no_status", "promotion_gate_closed"),
    ("closed", "promotion_gate_closed"),
    ("stale", "promotion_gate_closed"),
    ("abstain", "short_view_abstains"),
])
def test_tilt_fails_closed(monkeypatch, setup, reason):
    monkeypatch.delenv("FM_RESEARCH_SIGNALS_KILL", raising=False)
    store = Store()
    if setup in ("closed", "stale", "abstain"):
        checked = NOW - timedelta(days=30) if setup == "stale" else NOW
        store("fm_research_promotion_status").insert_one({
            "_id": "evidence-brief-v1|short",
            "open": setup != "closed", "checked_at": checked.isoformat()})
    if setup == "abstain":
        doc = thesis(None)
        doc["views"][0]["status"] = "abstain"
        store("fm_research_theses").insert_one(doc)
    elif setup != "no_status":
        store("fm_research_theses").insert_one(thesis())
    tilt, attr = evaluate_tilt("ONE", store, NOW)
    assert tilt == 0.0 and attr["reason"] == reason


@pytest.mark.parametrize("prob,expected", [(.7, .012), (.2, -.018), (1.0, .03), (0.0, -.03), (.5, 0.0)])
def test_tilt_is_proportional_and_capped(monkeypatch, prob, expected):
    monkeypatch.delenv("FM_RESEARCH_SIGNALS_KILL", raising=False)
    tilt, attr = evaluate_tilt("ONE", live_store(prob), NOW)
    assert tilt == pytest.approx(expected)
    assert attr["thesis_id"] == "thesis"
    assert attr["gate_checked_at"] == NOW.isoformat()


def test_tilt_survives_broken_inputs(monkeypatch):
    monkeypatch.delenv("FM_RESEARCH_SIGNALS_KILL", raising=False)
    tilt, attr = evaluate_tilt("ONE", lambda name: (_ for _ in ()).throw(IOError()), NOW)
    assert tilt == 0.0 and attr["status"] == "error"
