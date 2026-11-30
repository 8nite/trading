"""Regime filter tests — pure scale math + journal loader."""
import json
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hsi.regime import model_weight_scale, trailing_model_pairs  # noqa: E402


def test_healthy_keeps_full_weight():
    probs = [0.7 if i % 2 == 0 else 0.3 for i in range(60)]
    outs = [1.0 if i % 2 == 0 else 0.0 for i in range(60)]
    r = model_weight_scale(probs, outs)
    assert (r.scale, r.applied) == (1.0, False)


def test_inverted_shrinks_with_floor():
    probs = [0.7 if i % 2 == 0 else 0.3 for i in range(60)]
    outs = [0.0 if i % 2 == 0 else 1.0 for i in range(60)]  # IC = -1
    r = model_weight_scale(probs, outs)
    assert r.applied and r.scale == 0.25  # 1+3*(-1) floored


def test_mildly_negative_partial():
    import random
    rng = random.Random(0)
    probs, outs = [], []
    for _ in range(200):
        p = rng.random()
        # weak negative link: outcome反对 p with prob 0.6
        o = 0.0 if rng.random() < (0.3 + 0.4 * p) else 1.0
        probs.append(p)
        outs.append(o)
    r = model_weight_scale(probs, outs)
    assert r.applied and 0.25 <= r.scale < 1.0


def test_cold_start_is_noop():
    r = model_weight_scale([0.9, 0.1], [0.0, 1.0])
    assert (r.scale, r.applied) == (1.0, False)


def test_no_variance_is_noop():
    r = model_weight_scale([0.5] * 60, [1.0] * 30 + [0.0] * 30)
    assert (r.scale, r.applied) == (1.0, False)


def test_trailing_pairs_from_journal(tmp_path):
    base = date(2026, 11, 1)
    for i in range(3):
        d = base + timedelta(days=i)
        rows = [{"kind": "decision", "date": d.isoformat(),
                 "signals": {"model": 0.6 + 0.01 * i}} for _ in range(5)]
        (tmp_path / f"trades-{d.isoformat()}.jsonl").write_text(
            "\n".join(json.dumps(r) for r in rows) + "\n")
    closes = {base + timedelta(days=i): 100.0 + i for i in range(5)}
    probs, outs = trailing_model_pairs(tmp_path, closes, window_sessions=20)
    assert len(probs) == 15
    assert outs == [1.0] * 15  # rising closes
