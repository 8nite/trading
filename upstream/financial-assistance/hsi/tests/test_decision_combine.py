"""decision.combine logodds_debias mode + expanding biases — pure, no I/O."""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hsi.decision import decide, expanding_logit_biases  # noqa: E402

W = {"model": 0.5, "macro": 0.5, "ta": 0.5}


def test_logodds_debias_centers_structural_offset():
    # macro stuck at 0.9 (structural bullish bias = logit(0.9) ~= 2.197);
    # debiasing with its own trailing mean neutralizes it -> HOLD.
    bias = math.log(0.9 / 0.1)
    d = decide(model_prob=0.5, macro_prob=0.9, weights=W,
               combine_mode="logodds_debias", combine_biases={"macro": bias})
    assert d.direction == "HOLD"
    assert abs(d.final_prob - 0.5) < 0.05
    # Without biases the same inputs lean CALL.
    d2 = decide(model_prob=0.5, macro_prob=0.9, weights=W, combine_mode="logodds_debias")
    assert d2.final_prob > 0.6


def test_weighted_default_unchanged():
    d = decide(model_prob=0.5, macro_prob=0.9, weights=W)
    assert abs(d.final_prob - 0.7) < 1e-9  # (0.5*0.5 + 0.5*0.9)/1.0


def test_relative_mode_still_cancels_conflicts():
    d = decide(model_prob=0.9, macro_prob=0.1, weights=W, combine_mode="relative")
    assert abs(d.final_prob - 0.5) < 0.15


def test_expanding_biases_min_hist_and_none_skip():
    hist = [{"macro": 0.9, "ta": None}] * 12
    b = expanding_logit_biases(hist)
    assert abs(b["macro"] - math.log(0.9 / 0.1)) < 1e-9
    assert "ta" not in b  # None values never counted
    assert expanding_logit_biases(hist[:5]) == {}  # below min_hist=10
