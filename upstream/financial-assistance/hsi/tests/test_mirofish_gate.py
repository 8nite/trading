"""MiroFish consumer contract: only current, delivered paper runs may apply."""
import copy
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hsi.mirofish_gate import evaluate_mirofish_gate  # noqa: E402

HKT = ZoneInfo("Asia/Hong_Kong")
NOW = datetime(2026, 11, 26, 10, 0, tzinfo=HKT)
BASE_CFG = {
    "enabled": True,
    "max_age_hours": 20,
    "panic_threshold": 0.6,
    "neg_sentiment": -0.4,
    "risk_off_factor": 0.5,
    "high_vol_factor": 0.7,
    "min_confidence": 0.0,
}


def _row(**over):
    generated = NOW - timedelta(hours=4)  # 06:00 HKT, before the target session
    row = {
        "schema_version": "hsi-mirofish-rehearsal/v1",
        "run_id": "run-1",
        "date": "2026-11-26",
        "run_session": "2026-11-26",
        "target_session": "2026-11-26",
        "generated_at": generated.isoformat(),
        "status": "ok",
        "synthetic": False,
        "decision_grade": True,
        "dashboard_delivered": True,
        "project_id": "project-1",
        "simulation_id": "sim-1",
        "seed": {"sha256": "a" * 64, "bytes": 1234, "stale_seed": False},
        "run": {"runner_status": "completed", "rounds": 6, "actions": 120, "completed": True},
        "verdict": {
            "sentiment": 0.1, "panic": 0.8, "volatility": "normal",
            "confidence": 0.8, "summary": "crowd panic",
        },
        "gate": {"action": "risk_off"},
        "errors": [],
    }
    row.update(over)
    return row


def _write(path: Path, rows: list[dict]) -> str:
    with open(path, "w") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")
    return str(path)


def _evaluate(tmp_path: Path, row: dict | None = None, *, now=NOW, mode="SIMULATE", **over):
    cfg = {**BASE_CFG, **over}
    if row is not None:
        cfg["runs_path"] = _write(tmp_path / "runs.jsonl", [row])
    return evaluate_mirofish_gate(cfg, mode=mode, now=now)


def test_disabled_and_missing_are_neutral(tmp_path):
    assert not _evaluate(tmp_path, _row(), enabled=False).applied
    assert not _evaluate(tmp_path, None, runs_path=str(tmp_path / "absent.jsonl")).applied


@pytest.mark.parametrize("verdict", [
    {"sentiment": 0.1, "panic": 0.8, "volatility": "normal", "confidence": 0.8, "summary": "panic"},
    {"sentiment": -0.6, "panic": 0.1, "volatility": "normal", "confidence": 0.8, "summary": "bearish"},
])
def test_risk_off_applies_with_provenance(tmp_path, verdict):
    result = _evaluate(tmp_path, _row(verdict=verdict))
    assert result.applied and result.factor == 0.5
    assert result.run_id == "run-1"
    assert result.simulation_id == "sim-1"
    assert result.seed_sha256 == "a" * 64
    assert result.target_session == "2026-11-26"
    assert result.as_dict()["status"] == "applied"


def test_high_vol_shrinks_and_calm_is_neutral(tmp_path):
    high = _row(verdict={"sentiment": 0.2, "panic": 0.1, "volatility": "high",
                         "confidence": 0.8, "summary": "high vol"})
    assert _evaluate(tmp_path, high).factor == 0.7
    calm = copy.deepcopy(high)
    calm["verdict"]["volatility"] = "normal"
    result = _evaluate(tmp_path, calm)
    assert (result.factor, result.applied) == (1.0, False)


@pytest.mark.parametrize(("field", "value"), [
    ("schema_version", "hsi-mirofish-rehearsal/v0"),
    ("run_id", ""),
    ("date", "2026-11-25"),
    ("project_id", None),
    ("simulation_id", ""),
    ("status", "error"),
    ("errors", ["simulation failed"]),
    ("synthetic", True),
    ("decision_grade", False),
    ("dashboard_delivered", False),
])
def test_bad_run_provenance_is_neutral(tmp_path, field, value):
    assert not _evaluate(tmp_path, _row(**{field: value})).applied


@pytest.mark.parametrize(("section", "field", "value"), [
    ("seed", "sha256", "not-a-hash"),
    ("seed", "bytes", 0),
    ("seed", "stale_seed", True),
    ("run", "runner_status", "stopped"),
    ("run", "rounds", 0),
    ("run", "actions", 0),
    ("verdict", "panic", float("nan")),
    ("verdict", "sentiment", 1.1),
    ("verdict", "confidence", -0.1),
    ("verdict", "volatility", "extreme"),
    ("verdict", "summary", ""),
])
def test_bad_seed_progress_or_verdict_is_neutral(tmp_path, section, field, value):
    row = _row()
    row[section][field] = value
    assert not _evaluate(tmp_path, row).applied


def test_missing_verdict_field_is_neutral(tmp_path):
    row = _row()
    del row["verdict"]["panic"]
    assert not _evaluate(tmp_path, row).applied


def test_malformed_seed_container_is_neutral(tmp_path):
    assert not _evaluate(tmp_path, _row(seed="not-a-dict")).applied


def test_dryrun_status_is_neutral(tmp_path):
    row = _row(status="dryrun", synthetic=True, decision_grade=False)
    assert not _evaluate(tmp_path, row).applied


def test_real_or_missing_mode_is_neutral(tmp_path):
    assert not _evaluate(tmp_path, _row(), mode="REAL").applied
    assert not _evaluate(tmp_path, _row(), mode=None).applied
    assert _evaluate(tmp_path, _row(), mode="paper").applied


def test_wrong_current_or_future_target_session_is_neutral(tmp_path):
    assert not _evaluate(tmp_path, _row(target_session="2026-11-27")).applied
    assert not _evaluate(tmp_path, _row(target_session="2026-11-25")).applied
    assert not _evaluate(tmp_path, _row(run_session="2026-11-25")).applied


def test_holiday_current_session_is_neutral(tmp_path):
    now = datetime(2026, 10, 19, 10, 0, tzinfo=HKT)  # Chung Yeung Festival
    row = _row(
        date="2026-10-16", run_session="2026-10-16", target_session="2026-10-19",
        generated_at="2026-10-16T18:00:00+08:00",
    )
    assert not _evaluate(tmp_path, row, now=now).applied


def test_stale_and_future_timestamps_are_neutral(tmp_path):
    stale = _row(
        date="2026-11-25", run_session="2026-11-25",
        generated_at=(NOW - timedelta(hours=21)).isoformat(),
    )
    assert not _evaluate(tmp_path, stale).applied

    now = datetime(2026, 11, 26, 8, 30, tzinfo=HKT)
    future = _row(generated_at="2026-11-26T09:00:00+08:00")
    result = _evaluate(tmp_path, future, now=now)
    assert not result.applied and "future" in result.detail


def test_latest_invalid_row_does_not_fall_back_to_older_valid(tmp_path):
    path = _write(tmp_path / "runs.jsonl", [_row(), _row(status="error", run_id="run-2")])
    result = evaluate_mirofish_gate({**BASE_CFG, "runs_path": path}, mode="SIMULATE", now=NOW)
    assert not result.applied and result.run_id == "run-2"


def test_corrupted_latest_line_is_neutral(tmp_path):
    path = tmp_path / "runs.jsonl"
    path.write_text(json.dumps(_row()) + "\n{partial")
    result = evaluate_mirofish_gate({**BASE_CFG, "runs_path": str(path)}, mode="SIMULATE", now=NOW)
    assert not result.applied and result.detail == "no verdict file"


def test_confidence_floor_is_060(tmp_path):
    row = _row()
    row["verdict"]["confidence"] = 0.59
    result = _evaluate(tmp_path, row, min_confidence=0.0)
    assert not result.applied and "low confidence" in result.detail


def test_factors_are_clamped(tmp_path):
    assert not _evaluate(tmp_path, _row(), risk_off_factor=2.0).applied
    assert _evaluate(tmp_path, _row(), risk_off_factor=-1.0).factor == 0.0


def test_force_bypass_is_attributed(tmp_path):
    result = evaluate_mirofish_gate(
        {**BASE_CFG, "runs_path": _write(tmp_path / "runs.jsonl", [_row()])},
        mode="SIMULATE", now=NOW, force=True,
    )
    assert not result.applied and result.factor == 1.0 and result.bypassed
    assert result.run_id == "run-1"
    assert result.as_dict()["status"] == "bypassed"
