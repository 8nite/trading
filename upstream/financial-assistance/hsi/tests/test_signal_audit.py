"""Signal audit pure core — synthetic rows only."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from signal_audit import corr_pairs, extreme_hit_rates, signal_variance  # noqa: E402


def _row(date_, **signals):
    return {"date": date_, "signals": signals}


def test_variance_flags_dead_and_pinned_signals():
    rows = [_row("2026-12-01", live=0.9, dead=0.5),
            _row("2026-12-02", live=0.1, dead=0.5),
            _row("2026-12-03", live=0.8, dead=0.5),
            _row("2026-12-04", live=0.2, dead=0.5)]
    v = signal_variance(rows)
    assert v["live"]["dead"] is False and v["live"]["sd"] > 0.3
    assert v["dead"]["dead"] is True and v["dead"]["share_at_0.5"] == 1.0


def test_corr_pairs_flags_duplicates_only():
    rows = [_row(f"2026-12-0{i}", a=0.5 + i * 0.05, b=0.5 + i * 0.05, c=0.9 - i * 0.1)
            for i in range(1, 7)]
    pairs = {(tuple(p["pair"])) for p in corr_pairs(rows)}
    assert ("a", "b") in pairs       # r = +1
    assert ("a", "c") in pairs       # r = -1
    assert corr_pairs(rows, threshold=1.1) == []


def test_extreme_hit_rates_aligned_direction():
    rows = [
        _row("2026-12-01", s=0.9),   # high, next day up -> aligned
        _row("2026-12-02", s=0.9),   # high, next day down -> miss
        _row("2026-12-03", s=0.1),   # low, next day down -> aligned
        _row("2026-12-04", s=0.5),   # neutral -> ignored
        _row("2026-12-05", s=0.9),   # no label -> ignored
    ]
    labels = {"2026-12-01": True, "2026-12-02": False, "2026-12-03": False, "2026-12-04": True}
    h = extreme_hit_rates(rows, labels)["s"]
    assert h["n_extreme"] == 3
    assert h["aligned_hit"] == round(2 / 3, 3)
