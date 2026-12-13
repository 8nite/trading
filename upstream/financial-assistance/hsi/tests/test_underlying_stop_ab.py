"""Underlying-stop A/B pure core — synthetic bars only."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from underlying_stop_ab import atr_series, stop_index, summarize  # noqa: E402


def _bars(closes, h=110.0, l=90.0):
    return [{"date": f"2026-12-{i + 1:02d}", "high": h, "low": l, "close": c}
            for i, c in enumerate(closes)]


def test_atr_series_needs_full_window():
    bars = _bars([100.0] * 20)  # TR = max(20, 10, 10) = 20 each bar
    atr = atr_series(bars, window=14)
    assert len(atr) == 20 - 14
    assert abs(list(atr.values())[0] - 20.0) < 1e-9


def test_stop_index_direction_and_threshold():
    fut = [100.0, 98.0, 95.0, 99.0]
    assert stop_index(100.0, "CALL", fut, 4.0) == 2       # -5 adverse
    assert stop_index(100.0, "PUT", [101.0, 104.0, 90.0], 4.0) == 1   # +4 adverse
    assert stop_index(100.0, "CALL", [100.0, 101.0], 4.0) is None
    assert stop_index(100.0, "PUT", [90.0, 80.0], 4.0) is None        # favorable, never triggers


def test_summarize_groups():
    rows = [
        {"group": "stops", "actual_pts": -50.0, "est_pts": -30.0},
        {"group": "stops", "actual_pts": -40.0, "est_pts": None},
        {"group": "winners", "actual_pts": 80.0, "est_pts": None},
    ]
    out = summarize(rows)
    assert out["stops"]["would_fire"] == 1
    assert out["stops"]["delta_avg_pts_fired"] == 20.0
    assert out["winners"]["would_fire"] == 0
    assert out["winners"]["est_avg_pts_fired"] is None
