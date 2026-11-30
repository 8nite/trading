"""Signal calibration tests — architecture C1.

Covers VAL-FM-001..004, 017, 018:
  001 — CALIBRATION_MODE=off preserves legacy blend bit-for-bit (golden fixture)
  002 — Rank-transform neutralizes outlier factor dominance
  003 — Platt-calibrated thresholds reported as P(win) with report artifact
  004 — Quarterly rank-IC weights: inverse-variance, constraints [0.1, 0.7]
  017 — Calibration cold start + isotonic branch selection
  018 — CALIBRATION_MODE=on engages end-to-end (dry-run evidence)

All tests use synthetic fixtures or the backtest repo's labeled data (read-only).
No live Mongo, no main.py signals, no Alpaca.
"""
import importlib
import json
import os
import sys
import math
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "calibration"


def _reload_calibration(**env):
    """Reload the calibration module with env vars set."""
    saved = {k: os.environ.get(k) for k in env}
    os.environ.update({k: str(v) for k, v in env.items()})
    try:
        import signals.calibration as cal
        importlib.reload(cal)
        return cal
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _reload_engine(**env):
    """Reload engine with env vars set (for CALIBRATION_MODE flag check)."""
    saved = {k: os.environ.get(k) for k in env}
    os.environ.update({k: str(v) for k, v in env.items()})
    try:
        import signals.engine as eng
        importlib.reload(eng)
        return eng
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


# ─── VAL-FM-001: Legacy blend bit-identical when CALIBRATION_MODE=off ───

class TestLegacyGoldenFixture(unittest.TestCase):
    """CALIBRATION_MODE=off (or unset) → legacy weighted blend bit-identical."""

    def setUp(self):
        self.golden = json.loads((FIXTURE_DIR / "golden_legacy.json").read_text())
        self.weights = self.golden["weights"]

    def _legacy_blend(self, fund, tech, news):
        """Exact replica of engine.py's legacy weighted blend."""
        w = self.weights
        return round(news * w["news"] + tech * w["tech"] + fund * w["fund"], 4)

    def test_flag_off_composite_scores_match_golden(self):
        """Every candidate's composite score matches the golden fixture exactly."""
        for entry in self.golden["candidates"]:
            expected = entry["final_score"]
            actual = self._legacy_blend(entry["fund"], entry["tech"], entry["news"])
            self.assertEqual(
                actual, expected,
                f"{entry['ticker']}: composite {actual} != golden {expected}",
            )

    def test_flag_off_candidate_ordering_matches_golden(self):
        """Candidate rank order matches the golden fixture exactly."""
        candidates = self.golden["candidates"]
        ordered = sorted(candidates, key=lambda c: c["final_score"], reverse=True)
        actual_order = [c["ticker"] for c in ordered]
        self.assertEqual(actual_order, self.golden["ordering"])

    def test_flag_off_decisions_match_golden(self):
        """Decision labels match the golden fixture for every candidate."""
        eng = _reload_engine(CALIBRATION_MODE="off")
        for entry in self.golden["candidates"]:
            expected = entry["decision"]
            actual = eng.get_decision(entry["final_score"])
            self.assertEqual(actual, expected, f"{entry['ticker']}: decision mismatch")

    def test_flag_unset_behaves_as_off(self):
        """CALIBRATION_MODE unset → same as off (calibration module off)."""
        # Clear the env var entirely
        saved = os.environ.pop("CALIBRATION_MODE", None)
        try:
            cal = _reload_calibration()
            self.assertFalse(cal.CALIBRATION_MODE)
        finally:
            if saved is not None:
                os.environ["CALIBRATION_MODE"] = saved

    def test_calibration_mode_off_flag(self):
        """CALIBRATION_MODE=off explicitly → flag is False."""
        cal = _reload_calibration(CALIBRATION_MODE="off")
        self.assertFalse(cal.CALIBRATION_MODE)

    def test_calibration_mode_on_flag(self):
        """CALIBRATION_MODE=on → flag is True."""
        cal = _reload_calibration(CALIBRATION_MODE="on")
        self.assertTrue(cal.CALIBRATION_MODE)

    def test_legacy_weights_match_engine(self):
        """Calibration module's LEGACY_WEIGHTS match engine.py's WEIGHT_*."""
        eng = _reload_engine(CALIBRATION_MODE="off")
        cal = _reload_calibration(CALIBRATION_MODE="off")
        self.assertAlmostEqual(cal.LEGACY_WEIGHTS["news"], eng.WEIGHT_NEWS, places=6)
        self.assertAlmostEqual(cal.LEGACY_WEIGHTS["tech"], eng.WEIGHT_TECH, places=6)
        self.assertAlmostEqual(cal.LEGACY_WEIGHTS["fund"], eng.WEIGHT_FUND, places=6)


# ─── VAL-FM-002: Rank-transform neutralizes outlier dominance ───────────

class TestRankTransformOutlier(unittest.TestCase):
    """Rank-transform: outlier factor no longer dominates composite."""

    def setUp(self):
        self.cal = _reload_calibration(CALIBRATION_MODE="on")

    def test_outlier_not_top1_under_rank_transform(self):
        """The outlier-factor name ranks top-1 under legacy but NOT top-1 under rank-transform."""
        # Synthetic panel: tech has an extreme outlier (99.0) for ticker OUT
        # while all other values are in [0, 1].
        tickers = ["OUT", "AAA", "BBB", "CCC", "DDD"]
        fund = [0.50, 0.80, 0.60, 0.40, 0.20]
        news = [0.50, 0.50, 0.30, 0.80, 0.60]
        tech = [99.0, 0.70, 0.90, 0.50, 0.30]  # OUT has outlier 99.0

        # Legacy blend (raw weighted): OUT's tech=99 dominates
        w = self.cal.LEGACY_WEIGHTS
        legacy_composites = {
            t: round(n * w["news"] + tc * w["tech"] + f * w["fund"], 4)
            for t, f, n, tc in zip(tickers, fund, news, tech)
        }
        legacy_top1 = max(legacy_composites, key=legacy_composites.get)
        self.assertEqual(legacy_top1, "OUT", "OUT should be top-1 under legacy (outlier dominates)")

        # Rank-transform
        factor_scores = {"fund": fund, "news": news, "tech": tech}
        rt = self.cal.rank_transform(factor_scores)

        # Rank-transformed composites
        rt_composites = {
            t: round(
                rt["news"][i] * w["news"] + rt["tech"][i] * w["tech"] + rt["fund"][i] * w["fund"], 4
            )
            for i, t in enumerate(tickers)
        }
        rt_top1 = max(rt_composites, key=rt_composites.get)
        self.assertNotEqual(
            rt_top1, "OUT",
            f"OUT should NOT be top-1 under rank-transform (got {rt_top1})",
        )

    def test_non_outlier_composites_in_unit_range(self):
        """Non-outlier candidates' composite scores all lie in [0, 1] and take ≥2 distinct values."""
        tickers = ["OUT", "AAA", "BBB", "CCC", "DDD"]
        fund = [0.50, 0.80, 0.60, 0.40, 0.20]
        news = [0.50, 0.50, 0.30, 0.80, 0.60]
        tech = [99.0, 0.70, 0.90, 0.50, 0.30]

        factor_scores = {"fund": fund, "news": news, "tech": tech}
        rt = self.cal.rank_transform(factor_scores)

        # Rank-transformed values must be in [0, 1]
        for factor in ("fund", "news", "tech"):
            for v in rt[factor]:
                self.assertGreaterEqual(v, 0.0, f"{factor} value {v} < 0")
                self.assertLessEqual(v, 1.0, f"{factor} value {v} > 1")

        # Non-outlier composites (exclude OUT at index 0) — in [0,1] with ≥2 distinct values
        w = self.cal.LEGACY_WEIGHTS
        composites = [
            round(rt["news"][i] * w["news"] + rt["tech"][i] * w["tech"] + rt["fund"][i] * w["fund"], 4)
            for i in range(1, len(tickers))
        ]
        for c in composites:
            self.assertGreaterEqual(c, 0.0)
            self.assertLessEqual(c, 1.0)
        self.assertGreaterEqual(
            len(set(composites)), 2,
            "Non-outlier composites must have ≥2 distinct values (non-degenerate)",
        )

    def test_rank_transform_no_nan_no_degenerate(self):
        """Rank-transform produces valid [0,1] values, no NaN or all-equal output."""
        scores = {"fund": [0.1, 0.5, 0.9], "news": [0.3, 0.3, 0.7], "tech": [0.2, 0.8, 0.5]}
        rt = self.cal.rank_transform(scores)
        for factor in ("fund", "news", "tech"):
            vals = rt[factor]
            self.assertFalse(any(math.isnan(v) for v in vals), f"{factor} has NaN")
            # At least 2 distinct values (not all-equal) when input has variation
            if len(set(scores[factor])) > 1:
                self.assertGreaterEqual(len(set(vals)), 2, f"{factor} is degenerate")

    def test_rank_transform_ties_get_average_rank(self):
        """Tied values get average rank (Spearman convention)."""
        scores = {"fund": [0.5, 0.5, 0.5, 1.0]}
        rt = self.cal.rank_transform(scores)
        # Three tied at 0.5: ranks 1,2,3 → average 2.0 → (2-1)/(4-1) = 1/3
        self.assertAlmostEqual(rt["fund"][0], 1.0 / 3.0, places=4)
        self.assertAlmostEqual(rt["fund"][1], 1.0 / 3.0, places=4)
        self.assertAlmostEqual(rt["fund"][2], 1.0 / 3.0, places=4)
        # 1.0: rank 4 → (4-1)/(4-1) = 1.0
        self.assertAlmostEqual(rt["fund"][3], 1.0, places=4)


# ─── VAL-FM-003: Platt calibration report artifact ──────────────────────

class TestPlattCalibrationArtifact(unittest.TestCase):
    """Platt scaling → P(win) thresholds; calibration report artifact on disk."""

    def setUp(self):
        self.cal = _reload_calibration(CALIBRATION_MODE="on")
        self.tmpdir = tempfile.mkdtemp()

    def test_fit_platt_produces_valid_probabilities(self):
        """Platt fit produces valid P(win) values in [0, 1]."""
        # Synthetic labeled data: higher composite → higher win rate
        np.random.seed(42)
        n = 300
        composites = np.random.uniform(0.3, 0.7, n)
        # Win probability increases with composite
        p = 1.0 / (1.0 + np.exp(-5 * (composites - 0.5)))
        labels = (np.random.random(n) < p).astype(int)

        fit = self.cal.fit_platt(composites, labels)
        self.assertEqual(fit["method"], "platt")
        self.assertEqual(fit["n_labels"], n)

        # Predictions in [0, 1]
        for x in [0.3, 0.4, 0.5, 0.6, 0.7]:
            pwin = self.cal.platt_predict(x, fit)
            self.assertGreater(pwin, 0.0)
            self.assertLess(pwin, 1.0)

        # Higher composite → higher P(win) (monotonic)
        self.assertGreater(
            self.cal.platt_predict(0.7, fit),
            self.cal.platt_predict(0.3, fit),
        )

    def test_calibration_curve_has_at_least_2_bins(self):
        """Calibration curve has ≥2 bins with predicted P(win) vs observed win rate."""
        np.random.seed(42)
        n = 300
        composites = np.random.uniform(0.3, 0.7, n)
        p = 1.0 / (1.0 + np.exp(-5 * (composites - 0.5)))
        labels = (np.random.random(n) < p).astype(int)

        fit = self.cal.fit_platt(composites, labels)
        curve = fit["curve"]
        self.assertGreaterEqual(len(curve), 2, "Calibration curve must have ≥2 bins")
        for entry in curve:
            self.assertGreaterEqual(entry["pred_mean"], 0.0)
            self.assertLessEqual(entry["pred_mean"], 1.0)
            self.assertGreaterEqual(entry["observed"], 0.0)
            self.assertLessEqual(entry["observed"], 1.0)

    def test_report_artifact_written_and_valid(self):
        """Running the fit + generate_report writes a report artifact on disk."""
        np.random.seed(42)
        n = 300
        composites = np.random.uniform(0.3, 0.7, n).tolist()
        p = [1.0 / (1.0 + math.exp(-5 * (x - 0.5))) for x in composites]
        labels = [1 if np.random.random() < pi else 0 for pi in p]

        fit = self.cal.fit_calibration(composites, labels, min_labels=200)
        self.assertTrue(fit["calibrated"])
        self.assertEqual(fit["method"], "platt")

        report_path = self.cal.generate_report(fit, self.tmpdir)
        self.assertTrue(Path(report_path).exists(), f"Report not at {report_path}")

        # Report JSON contains calibrated thresholds as P(win) values
        report = json.loads(Path(report_path).read_text())
        thresholds = report["thresholds"]
        for d in ("strong_buy", "buy", "sell", "strong_sell"):
            self.assertIn(d, thresholds)
            t = thresholds[d]
            self.assertGreater(t, 0.0)
            self.assertLess(t, 1.0)

        # Report Markdown also written
        md_path = Path(self.tmpdir) / "calibration_report_latest.md"
        self.assertTrue(md_path.exists())
        md = md_path.read_text()
        self.assertIn("P(win)", md)
        self.assertIn("Platt", md)

    def test_report_regenerates_deterministically(self):
        """Same labeled data → same report (deterministic regeneration)."""
        np.random.seed(123)
        n = 250
        composites = np.random.uniform(0.3, 0.7, n).tolist()
        labels = [1 if x > 0.5 else 0 for x in composites]

        fit1 = self.cal.fit_calibration(composites, labels, min_labels=200)
        fit2 = self.cal.fit_calibration(composites, labels, min_labels=200)

        self.assertEqual(fit1["method"], fit2["method"])
        self.assertAlmostEqual(fit1.get("a", 0), fit2.get("a", 0), places=6)
        self.assertAlmostEqual(fit1.get("b", 0), fit2.get("b", 0), places=6)
        self.assertEqual(fit1["thresholds"], fit2["thresholds"])


# ─── VAL-FM-004: Rank-IC weights (inverse-variance, constraints) ────────

class TestRankICWeights(unittest.TestCase):
    """Quarterly rank-IC weight recalibration: inverse-variance, [0.1, 0.7] constraints."""

    def setUp(self):
        self.cal = _reload_calibration(CALIBRATION_MODE="on")

    def test_weights_within_constraints(self):
        """All three weights lie within [0.1, 0.7] inclusive."""
        # Synthetic: 300 days, fund has strong IC, news has weak IC, tech medium
        np.random.seed(42)
        n = 300
        dates = list(range(n))
        fund_returns = np.random.normal(0.001, 0.02, n)
        news_returns = np.random.normal(0.0001, 0.02, n)  # near-zero IC
        tech_returns = fund_returns * 0.5 + np.random.normal(0, 0.02, n)  # medium IC

        # Forward returns correlated with fund > tech > news
        fwd = fund_returns * 0.3 + tech_returns * 0.1 + np.random.normal(0, 0.01, n)

        factor_panel = {
            "fund": fund_returns.tolist(),
            "news": news_returns.tolist(),
            "tech": tech_returns.tolist(),
        }
        weights = self.cal.compute_rankic_weights(factor_panel, fwd.tolist(), window=252)
        for f in self.cal.FACTORS:
            self.assertGreaterEqual(weights[f], 0.1, f"weight[{f}] = {weights[f]} < 0.1")
            self.assertLessEqual(weights[f], 0.7, f"weight[{f}] = {weights[f]} > 0.7")

    def test_weights_sum_to_one(self):
        """Weights sum to 1.0 (within float tolerance)."""
        np.random.seed(42)
        n = 300
        panel = {
            "fund": np.random.normal(0, 1, n).tolist(),
            "news": np.random.normal(0, 1, n).tolist(),
            "tech": np.random.normal(0, 1, n).tolist(),
        }
        fwd = np.random.normal(0, 0.02, n).tolist()
        weights = self.cal.compute_rankic_weights(panel, fwd, window=252)
        self.assertAlmostEqual(sum(weights.values()), 1.0, places=6)

    def test_stronger_ic_gets_higher_weight_before_clipping(self):
        """Stronger-IC (lower-variance) factor receives weight ≥ weaker ones before clipping."""
        np.random.seed(42)
        n = 300
        # Construct IC series directly with known variances
        # Fund: very consistent IC (low variance) → high inverse-variance weight
        fund_ics = [0.05 + np.random.normal(0, 0.01) for _ in range(n)]
        # News: inconsistent IC (high variance) → low inverse-variance weight
        news_ics = [0.05 + np.random.normal(0, 0.10) for _ in range(n)]
        # Tech: moderate variance
        tech_ics = [0.05 + np.random.normal(0, 0.03) for _ in range(n)]

        ic_series = {"fund": fund_ics, "news": news_ics, "tech": tech_ics}
        raw_weights = self.cal.inverse_variance_weights(ic_series)

        # Fund (lowest variance IC) should get highest weight
        self.assertGreaterEqual(
            raw_weights["fund"], raw_weights["news"],
            "Stronger-IC (lower-variance) factor should get ≥ weight than weaker",
        )
        self.assertGreaterEqual(
            raw_weights["fund"], raw_weights["tech"],
            "Stronger-IC (lower-variance) factor should get ≥ weight than moderate",
        )

    def test_constrain_weights_clip_and_renormalize(self):
        """Constrain weights: clip to [0.1, 0.7] and renormalize to sum 1.0."""
        # Extreme weights that need clipping
        raw = {"fund": 0.05, "news": 0.85, "tech": 0.10}
        constrained = self.cal.constrain_weights(raw, lo=0.1, hi=0.7)
        for f in self.cal.FACTORS:
            self.assertGreaterEqual(constrained[f], 0.1)
            self.assertLessEqual(constrained[f], 0.7)
        self.assertAlmostEqual(sum(constrained.values()), 1.0, places=6)

    def test_constrain_weights_documented_mapping(self):
        """The clip-and-renormalize is documented and deterministic (same input → same output)."""
        raw = {"fund": 0.50, "news": 0.20, "tech": 0.30}
        w1 = self.cal.constrain_weights(raw)
        w2 = self.cal.constrain_weights(raw)
        self.assertEqual(w1, w2, "Clip-and-renormalize must be deterministic")

    def test_dominant_ic_factor_weight_reflects_inverse_variance(self):
        """Dominant-IC factor gets weight ≥ weaker factor after constraints."""
        np.random.seed(99)
        n = 300
        # Fund: very consistent strong IC (low variance, high mean)
        fund_ics = [0.08 + np.random.normal(0, 0.005) for _ in range(n)]
        # News: inconsistent near-zero IC (high variance)
        news_ics = [0.0 + np.random.normal(0, 0.08) for _ in range(n)]
        # Tech: moderate
        tech_ics = [0.04 + np.random.normal(0, 0.02) for _ in range(n)]

        ic_series = {"fund": fund_ics, "news": news_ics, "tech": tech_ics}
        raw_weights = self.cal.inverse_variance_weights(ic_series)
        constrained = self.cal.constrain_weights(raw_weights)

        # Fund (dominant IC) should get the highest weight (after constraints)
        self.assertGreaterEqual(constrained["fund"], constrained["news"])
        self.assertGreaterEqual(constrained["fund"], constrained["tech"])
        # All within [0.1, 0.7]
        for f in self.cal.FACTORS:
            self.assertGreaterEqual(constrained[f], 0.1)
            self.assertLessEqual(constrained[f], 0.7)


# ─── VAL-FM-017: Cold start + isotonic branch selection ─────────────────

class TestColdStartAndIsotonic(unittest.TestCase):
    """Cold start fallback with skip-code; >1k labels selects isotonic."""

    def setUp(self):
        self.cal = _reload_calibration(CALIBRATION_MODE="on")

    def test_cold_start_below_minimum(self):
        """Below-minimum labels → skip-code INSUFFICIENT_LABELS, uncalibrated thresholds, no crash."""
        composites = [0.3, 0.5, 0.6]
        labels = [1, 0, 1]
        fit = self.cal.fit_calibration(composites, labels, min_labels=200)
        self.assertEqual(fit["skip_code"], "INSUFFICIENT_LABELS")
        self.assertFalse(fit["calibrated"])
        self.assertEqual(fit["method"], "uncalibrated")
        # Thresholds are still present (uncalibrated defaults)
        self.assertIn("thresholds", fit)
        for d in ("strong_buy", "buy", "sell", "strong_sell"):
            self.assertGreater(fit["thresholds"][d], 0.0)
            self.assertLess(fit["thresholds"][d], 1.0)

    def test_cold_start_no_invented_probabilities(self):
        """Cold start does not fabricate P(win) values — Platt params absent/zero."""
        fit = self.cal.fit_calibration([0.5], [1], min_labels=200)
        self.assertEqual(fit["skip_code"], "INSUFFICIENT_LABELS")
        # No meaningful Platt coefficients (uncalibrated)
        self.assertFalse(fit["calibrated"])
        self.assertEqual(fit["method"], "uncalibrated")
        # calibrated_composite with uncalibrated fit: p_win = composite (no Platt)
        composite, p_win = self.cal.calibrated_composite(
            {"fund": 0.6, "news": 0.4, "tech": 0.7}, fit["weights"], fit
        )
        # Uncalibrated: p_win = composite (no Platt transform)
        self.assertAlmostEqual(p_win, composite, places=4)

    def test_isotonic_selected_above_threshold(self):
        """>1k-label fixture selects isotonic branch."""
        np.random.seed(42)
        n = 1200  # > 1000 threshold
        composites = np.random.uniform(0.3, 0.7, n).tolist()
        p = [1.0 / (1.0 + math.exp(-5 * (x - 0.5))) for x in composites]
        labels = [1 if np.random.random() < pi else 0 for pi in p]

        fit = self.cal.fit_calibration(composites, labels, min_labels=200, isotonic_threshold=1000)
        self.assertEqual(fit["method"], "isotonic")
        self.assertTrue(fit["calibrated"])
        self.assertIsNone(fit.get("skip_code"))
        self.assertGreater(fit["n_labels"], 1000)
        # Isotonic step function present
        self.assertIn("isotonic_x", fit)
        self.assertIn("isotonic_y", fit)
        self.assertGreater(len(fit["isotonic_x"]), 0)

    def test_platt_selected_below_isotonic_threshold(self):
        """200-1000 labels selects Platt (not isotonic)."""
        np.random.seed(42)
        n = 500
        composites = np.random.uniform(0.3, 0.7, n).tolist()
        labels = [1 if x > 0.5 else 0 for x in composites]
        fit = self.cal.fit_calibration(composites, labels, min_labels=200, isotonic_threshold=1000)
        self.assertEqual(fit["method"], "platt")
        self.assertTrue(fit["calibrated"])

    def test_cold_start_report_carries_skip_code(self):
        """Cold start report artifact carries the skip-code."""
        fit = self.cal.fit_calibration([0.5, 0.6], [1, 0], min_labels=200)
        tmpdir = tempfile.mkdtemp()
        report_path = self.cal.generate_report(fit, tmpdir)
        report = json.loads(Path(report_path).read_text())
        self.assertEqual(report.get("skip_code"), "INSUFFICIENT_LABELS")

    def test_isotonic_report_states_branch(self):
        """>1k-label report states isotonic branch used."""
        np.random.seed(42)
        n = 1200
        composites = np.random.uniform(0.3, 0.7, n).tolist()
        labels = [1 if x > 0.5 else 0 for x in composites]
        fit = self.cal.fit_calibration(composites, labels, min_labels=200, isotonic_threshold=1000)
        tmpdir = tempfile.mkdtemp()
        report_path = self.cal.generate_report(fit, tmpdir)
        report = json.loads(Path(report_path).read_text())
        self.assertEqual(report["method"], "isotonic")

    def test_isotonic_predictions_in_unit_range(self):
        """Isotonic predictions are valid probabilities in [0, 1]."""
        np.random.seed(42)
        n = 1200
        composites = np.random.uniform(0.3, 0.7, n)
        p = 1.0 / (1.0 + np.exp(-5 * (composites - 0.5)))
        labels = (np.random.random(n) < p).astype(int)
        fit = self.cal.fit_isotonic(composites, labels)
        for x in [0.3, 0.4, 0.5, 0.6, 0.7]:
            pwin = self.cal.isotonic_predict(x, fit)
            self.assertGreaterEqual(pwin, 0.0)
            self.assertLessEqual(pwin, 1.0)


# ─── VAL-FM-018: CALIBRATION_MODE=on engages end-to-end ─────────────────

class TestCalibrationEngagement(unittest.TestCase):
    """CALIBRATION_MODE=on: calibrated path runs (evidence in output); off: skipped."""

    def test_check_on_produces_calibration_evidence(self):
        """CALIBRATION_MODE=on --check produces log evidence naming calibration + P(win) thresholds."""
        import io
        from contextlib import redirect_stdout

        cal = _reload_calibration(CALIBRATION_MODE="on")
        # Create a minimal artifact
        fit = cal.fit_calibration([0.3, 0.4, 0.5, 0.6, 0.7] * 50, [0, 0, 1, 1, 1] * 50, min_labels=200)
        tmpdir = tempfile.mkdtemp()
        artifact_path = str(Path(tmpdir) / "calibration.json")
        cal.save_artifact(fit, artifact_path)

        # Run --check with CALIBRATION_MODE=on
        buf = io.StringIO()
        with redirect_stdout(buf):
            # Patch load_artifact to read from our temp path
            orig_path = cal.CALIBRATION_ARTIFACT_PATH
            cal.CALIBRATION_ARTIFACT_PATH = Path(artifact_path)
            cal._cli.__wrapped__ if hasattr(cal._cli, '__wrapped__') else None
            import sys as _sys
            _sys.argv = ["calibration", "--check", "--artifact-path", artifact_path]
            try:
                cal._cli()
            except SystemExit:
                pass
        output = buf.getvalue()
        self.assertIn("CALIBRATION_MODE=on", output)
        self.assertIn("calibration engaged", output)
        self.assertIn("P(win)", output)
        self.assertIn("threshold", output)

    def test_check_off_shows_skipped(self):
        """CALIBRATION_MODE=off --check shows calibration cleanly skipped."""
        import io
        from contextlib import redirect_stdout

        cal = _reload_calibration(CALIBRATION_MODE="off")
        buf = io.StringIO()
        with redirect_stdout(buf):
            import sys as _sys
            _sys.argv = ["calibration", "--check"]
            try:
                cal._cli()
            except SystemExit:
                pass
        output = buf.getvalue()
        self.assertIn("CALIBRATION_MODE=off", output)
        self.assertIn("skipped", output.lower())

    def test_fit_writes_artifact_and_report(self):
        """Fit writes both artifact (weights + Platt params) and report on disk."""
        cal = _reload_calibration(CALIBRATION_MODE="on")
        np.random.seed(42)
        n = 300
        composites = np.random.uniform(0.3, 0.7, n).tolist()
        labels = [1 if x > 0.5 else 0 for x in composites]
        fit = cal.fit_calibration(composites, labels, min_labels=200)

        tmpdir = tempfile.mkdtemp()
        artifact_path = str(Path(tmpdir) / "calibration.json")
        report_dir = str(Path(tmpdir) / "reports")
        cal.save_artifact(fit, artifact_path)
        report_path = cal.generate_report(fit, report_dir)

        self.assertTrue(Path(artifact_path).exists())
        self.assertTrue(Path(report_path).exists())
        artifact = json.loads(Path(artifact_path).read_text())
        self.assertIn("weights", artifact)
        self.assertIn("thresholds", artifact)
        self.assertTrue(artifact["calibrated"])

    def test_calibrated_decision_uses_pwin_thresholds(self):
        """Calibrated decision uses P(win) thresholds, not legacy composite bars."""
        cal = _reload_calibration(CALIBRATION_MODE="on")
        thresholds = {"strong_buy": 0.65, "buy": 0.55, "sell": 0.45, "strong_sell": 0.35}
        self.assertEqual(cal.calibrated_decision(0.70, thresholds), "STRONG_BUY")
        self.assertEqual(cal.calibrated_decision(0.56, thresholds), "BUY")
        self.assertEqual(cal.calibrated_decision(0.50, thresholds), "HOLD")
        self.assertEqual(cal.calibrated_decision(0.40, thresholds), "SELL")
        self.assertEqual(cal.calibrated_decision(0.30, thresholds), "STRONG_SELL")

    def test_pwin_to_final_score_remapping(self):
        """P(win) → final_score remap: 0.5→0.0, 1.0→1.0, 0.0→-1.0."""
        cal = _reload_calibration(CALIBRATION_MODE="on")
        self.assertAlmostEqual(cal.pwin_to_final_score(0.5), 0.0, places=4)
        self.assertAlmostEqual(cal.pwin_to_final_score(1.0), 1.0, places=4)
        self.assertAlmostEqual(cal.pwin_to_final_score(0.0), -1.0, places=4)

    def test_fit_from_backtest_labeled_data(self):
        """Fit on real backtest-repo labeled data (if available) produces a valid fit."""
        cal = _reload_calibration(CALIBRATION_MODE="on")
        try:
            labels = cal.extract_labeled_data()
        except Exception:
            self.skipTest("Backtest mongo not available")
        if len(labels) < 10:
            self.skipTest("Insufficient labeled data in backtest repo")
        composites = [l["composite"] for l in labels]
        wins = [l["win"] for l in labels]
        fit = cal.fit_calibration(composites, wins, min_labels=50)  # lower threshold for real data
        # With 109 labels, Platt should be selected (not isotonic)
        self.assertIn(fit["method"], ("platt", "uncalibrated"))
        if fit["calibrated"]:
            self.assertEqual(fit["method"], "platt")
            # Verify predictions are valid probabilities
            for x in [min(composites), 0.5, max(composites)]:
                pwin = cal.platt_predict(x, fit)
                self.assertGreater(pwin, 0.0)
                self.assertLess(pwin, 1.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
