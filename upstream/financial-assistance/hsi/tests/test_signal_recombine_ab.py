"""Recombine A/B pure core — synthetic only."""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from signal_recombine_ab import combine, evaluate, expanding_biases  # noqa: E402

W = {"a": 0.5, "b": 0.5}


def test_weighted_mean_and_logodds_extremes():
    assert combine({"a": 0.9, "b": 0.9}, W, "weighted_mean") == 0.9
    assert combine({"a": 0.9, "b": 0.9}, W, "logodds") > 0.89
    # prob-space cancelation (0.9 vs 0.1) stays 0.5 in both spaces here
    assert abs(combine({"a": 0.9, "b": 0.1}, W, "logodds") - 0.5) < 1e-9


def test_debias_centers_structural_offset():
    # 'a' structurally bullish (always 0.9): debiasing removes its pull.
    hist = [{"a": 0.9, "b": 0.5}] * 12
    biases = expanding_biases(hist)
    assert biases["a"] > 2.0  # logit(0.9) ~= 2.197
    out = combine({"a": 0.9, "b": 0.5}, W, "logodds_debias", biases)
    assert abs(out - 0.5) < 0.05
    # too little history -> no bias applied
    assert expanding_biases(hist[:3]) == {}


def test_evaluate_counts_fired_and_hit():
    finals = [0.6, 0.4, 0.5, 0.7]
    labels = [True, False, True, False]
    r = evaluate(finals, labels)
    assert r["fired_days"] == 3
    assert r["fired_hit"] == round(2 / 3, 3)
    assert r["brier"] is not None and math.isfinite(r["brier"])
