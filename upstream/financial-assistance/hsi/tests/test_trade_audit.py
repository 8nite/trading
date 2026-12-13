"""Trade audit pure core — synthetic only."""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from trade_audit import regime_buckets, slippage_stats, spike_bucket  # noqa: E402


def test_spike_bucket_window():
    spikes = [date(2026, 12, 1)]
    assert spike_bucket(date(2026, 12, 1), spikes) == "post_spike"
    assert spike_bucket(date(2026, 12, 3), spikes) == "post_spike"   # +2d edge
    assert spike_bucket(date(2026, 12, 4), spikes) == "clean"        # +3d
    assert spike_bucket(date(2026, 11, 30), spikes) == "clean"       # before spike


def test_slippage_stats_tail():
    s = slippage_stats([-0.59, -0.02, -0.01, 0.0])
    assert s["n"] == 4 and s["worst"] == -0.59
    assert s["tail_beyond_-20pp"] == 1
    assert slippage_stats([]) == {"n": 0}


def test_regime_buckets_scaled_detection():
    rows = [
        {"date": "2026-12-01", "direction": "CALL", "weights": {"model": 0.035}},   # scaled, fired, correct
        {"date": "2026-12-02", "direction": "PUT", "weights": {"model": 0.14}},     # unscaled, fired, wrong (label up)
        {"date": "2026-12-03", "direction": "HOLD", "weights": {"model": 0.14}},    # unscaled, no fire
        {"date": "2026-12-04", "direction": "CALL", "weights": {"model": 0.07}},    # scaled, fired, correct
    ]
    labels = {"2026-12-01": True, "2026-12-02": True, "2026-12-03": False, "2026-12-04": True}
    out = regime_buckets(rows, labels)
    assert out["scaled"] == {"days": 2, "fired": 2, "fired_hit": 2, "fired_hit_rate": 1.0}
    assert out["unscaled"]["fired"] == 1 and out["unscaled"]["fired_hit_rate"] == 0.0
