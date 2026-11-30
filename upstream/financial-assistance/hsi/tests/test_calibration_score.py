"""Tests for hsi.calibration_score — Phil-inspired calibration ports."""
from hsi.calibration_score import brier, decision_to_pwin, threshold_sweep


def test_call_pwin_mapping():
    assert decision_to_pwin(0.7, "CALL") == 0.7


def test_brier_perfect_zero():
    assert brier([1.0, 0.0], [1, 0]) == 0.0


def test_sweep_empty_at_high_floor():
    rows = [{"final_prob": 0.6, "direction": "CALL", "win": True}]
    sw = threshold_sweep(rows, floors=[0.50])
    assert sw[0]["n"] == 0
