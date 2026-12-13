"""MiroFish gate audit pure core — synthetic rows only."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from mirofish_gate_audit import classify, evaluate, first_fired_per_day  # noqa: E402


def _row(date_, direction="CALL", mf=None, block_reason="No blackout"):
    r = {"date": date_, "direction": direction, "block_reason": block_reason}
    if mf is not None:
        r["mirofish"] = mf
    return r


def test_classify_precedence():
    assert classify(_row("2026-12-01")) == "uninstrumented"
    assert classify(_row("2026-12-01", mf={"applied": False, "status": "neutral"})) == "neutral"
    assert classify(_row("2026-12-01", mf={"applied": True})) == "applied"
    assert classify(_row("2026-12-01", mf={"applied": True},
                         block_reason="MIROFISH_BLOCK")) == "blocked"
    assert classify(_row("2026-12-01", block_reason="MIROFISH_BLOCK")) == "blocked"


def test_evaluate_groups_and_moves():
    rows = [
        _row("2026-12-01", "CALL", mf={"applied": True}),                    # aligned (up)
        _row("2026-12-02", "PUT", mf={"applied": True}),                     # miss (up)
        _row("2026-12-03", "PUT", mf={"applied": False, "status": "neutral"}),  # aligned (down)
        _row("2026-12-04", "CALL", mf={"applied": True},
             block_reason="MIROFISH_BLOCK"),                                  # blocked, aligned (up)
    ]
    labels = {"2026-12-01": True, "2026-12-02": True, "2026-12-03": False, "2026-12-04": True}
    moves = {"2026-12-01": 2.0, "2026-12-02": 1.0, "2026-12-03": 0.5, "2026-12-04": 3.0}
    out = evaluate(rows, labels, moves)
    assert out["applied"] == {"n_days": 2, "aligned_hit": 0.5, "avg_abs_nextday_move_pct": 1.5}
    assert out["neutral"]["aligned_hit"] == 1.0
    assert out["blocked"]["n_days"] == 1 and out["blocked"]["avg_abs_nextday_move_pct"] == 3.0


def test_first_fired_per_day_skips_holds_and_dupes():
    rows = [_row("2026-12-01", "HOLD"), _row("2026-12-01", "CALL"),
            _row("2026-12-01", "PUT"), _row("2026-12-02", "PUT")]
    out = first_fired_per_day(rows)
    assert [r["direction"] for r in out] == ["CALL", "PUT"]
