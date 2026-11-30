"""Tests for signals/calibration_score.py + signals/replay.py (Phil ports)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from signals import calibration_score as cs
from signals import replay as rp


class TestCalibrationScore(unittest.TestCase):
    def test_perfect_preds_brier_zero(self):
        self.assertEqual(cs.brier([1.0, 0.0, 1.0, 0.0], [1, 0, 1, 0]), 0.0)

    def test_buckets_sum_to_n(self):
        preds, wins = [0.1, 0.4, 0.6, 0.9], [0, 0, 1, 1]
        buckets = cs.calibration_buckets(preds, wins, n=10)
        self.assertEqual(sum(b["n"] for b in buckets), len(preds))

    def test_sweep_monotonic_empty_at_high_floor(self):
        rows = [{"p_win": 0.5, "win": w} for w in (1, 0, 1)]
        sweep = cs.threshold_sweep(rows)
        ns = [s["n_bets"] for s in sweep]
        self.assertTrue(all(a >= b for a, b in zip(ns, ns[1:])))
        self.assertEqual(sweep[-1]["n_bets"], 0)

    def test_w_opt_in_range_or_null(self):
        res = cs.blend_sweep([0.6, 0.7, 0.4], [1, 1, 0])
        self.assertTrue(res["w_opt"] is None
                        or 0.0 <= res["w_opt"] <= 1.0)


class TestReplay(unittest.TestCase):
    def test_fold0_train_only(self):
        rows = [{"ts": i, "p_win": 0.6, "win": i % 2} for i in range(20)]
        out = rp.replay(rows, folds=5, buy_floors=[0.55])
        self.assertEqual(len(out), 4)
        self.assertTrue(all(o["fold"] >= 1 for o in out))

    def test_heldout_keys_consistent(self):
        rows = [{"ts": i, "p_win": 0.4 + 0.05 * (i % 5), "win": i % 2}
                for i in range(30)]
        for o in rp.replay(rows, folds=5, buy_floors=[0.55, 0.65]):
            self.assertEqual(set(o), {"fold", "floor", "n_bets", "wins",
                                      "win_rate", "brier_delta", "cw_return"})
            self.assertLessEqual(o["wins"], o["n_bets"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
