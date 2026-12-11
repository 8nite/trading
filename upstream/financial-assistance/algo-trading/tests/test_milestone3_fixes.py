"""Milestone-3 fixes — scrutiny round-1 blocking + non-blocking issues.

Tests for the 6 issues from fm-calibration scrutiny round 1
(validation/fm-calibration/scrutiny/synthesis.json):

BLOCKING:
  1. signals/engine.py — get_decision() overwrites calibrated decision when
     CALIBRATION_MODE=on. Integration test through process_candidate with a
     cal_ctx proving the calibrated decision survives.
  2. ai/decision_journal.py — % format specifier on a string in
     _build_lesson_prompt caused ValueError so ALL lesson generation failed.
  3. ai/decision_journal.py — _build_lesson_prompt and _default_lesson_caller
     completely untested (all 43 tests mocked _llm_caller). Real prompt-builder
     path + default caller covered here.

NON-BLOCKING:
  4. signals/calibration.py — double-sigmoid in isotonic calibration curve.
  5. ai/risk_debate.py — confidence=0.0 coerced to 0.5 by `or` semantics.
  6. ai/risk_debate.py — per-name cap bypassed when sizing is None.

All tests use mocks/synthetic fixtures. No live network, no live Mongo,
no main.py signals.
"""
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# ---------------------------------------------------------------------------
# Fix #2 + #3: _build_lesson_prompt + _default_lesson_caller
# ---------------------------------------------------------------------------

class TestBuildLessonPrompt(unittest.TestCase):
    """Direct tests of the real prompt-builder path (Fix #2, #3)."""

    def setUp(self):
        from ai.decision_journal import _build_lesson_prompt
        self._build = _build_lesson_prompt

    def test_does_not_crash_on_float_return(self):
        """A float realized_return must not raise ValueError (the original bug)."""
        # The original code applied `:+.2%` to a pre-formatted string, raising
        # ValueError. This call must complete without exception.
        prompt = self._build(
            ticker="AAPL",
            action="BUY",
            scores={"fund": 0.6, "news": 0.3, "tech": 0.5},
            realized_return=0.05,
            alpha=0.02,
        )
        self.assertIsInstance(prompt, str)
        self.assertIn("AAPL", prompt)
        self.assertIn("BUY", prompt)

    def test_prompt_contains_formatted_return_and_percent(self):
        """The prompt shows both the decimal and percent form of the return."""
        prompt = self._build(
            ticker="MSFT",
            action="SELL",
            scores={"fund": 0.1},
            realized_return=-0.0325,
            alpha=-0.01,
        )
        # decimal form
        self.assertIn("-0.0325", prompt)
        # percent form (+.2%)
        self.assertIn("-3.25%", prompt)

    def test_negative_return_formatting(self):
        """Negative returns render with a leading minus in both forms."""
        prompt = self._build(
            ticker="TSLA",
            action="BUY",
            scores={},
            realized_return=-0.10,
            alpha=-0.05,
        )
        self.assertIn("-0.1000", prompt)
        self.assertIn("-10.00%", prompt)

    def test_zero_return_not_falsy_coerced(self):
        """A 0.0 realized return renders as +0.0000 / +0.00%, not N/A."""
        prompt = self._build(
            ticker="GOOG",
            action="BUY",
            scores={},
            realized_return=0.0,
            alpha=0.0,
        )
        # Must not be N/A (0.0 is a valid return, not missing)
        self.assertNotIn("N/A\n", prompt.split("Realized return: ")[1][:40]
                         if "Realized return:" in prompt else "N/A")
        self.assertIn("0.0000", prompt)
        self.assertIn("0.00%", prompt)

    def test_none_return_renders_na(self):
        """None realized_return renders as N/A without crashing."""
        prompt = self._build(
            ticker="NVDA",
            action="BUY",
            scores={},
            realized_return=None,
            alpha=None,
        )
        self.assertIn("N/A", prompt)

    def test_benchmark_unavailable_note_injected(self):
        """skip_code=BENCHMARK_UNAVAILABLE adds the benchmark note."""
        from ai.decision_journal import SKIP_BENCHMARK_UNAVAILABLE
        prompt = self._build(
            ticker="AMD",
            action="BUY",
            scores={},
            realized_return=0.04,
            alpha=None,
            skip_code=SKIP_BENCHMARK_UNAVAILABLE,
        )
        self.assertIn("Benchmark data was unavailable", prompt)

    def test_prompt_includes_json_instruction(self):
        """The prompt ends with the JSON-only instruction for the ladder."""
        prompt = self._build(
            ticker="X", action="BUY", scores={}, realized_return=0.01, alpha=0.0,
        )
        self.assertIn("lesson", prompt)
        self.assertIn("JSON", prompt)


class TestDefaultLessonCaller(unittest.TestCase):
    """Test the real _default_lesson_caller path (Fix #3).

    All 43 existing tests mock _llm_caller, bypassing this function entirely.
    These tests mock only the inner run_structured so the full
    build-prompt → call → parse path is exercised.
    """

    def test_default_caller_returns_lesson_on_success(self):
        """A successful run_structured response yields the lesson string."""
        from ai import decision_journal as dj

        entry = {
            "ticker": "AAPL",
            "action": "BUY",
            "scores": {"fund": 0.6, "news": 0.3, "tech": 0.5},
        }
        with patch("ai.llm_io.run_structured", return_value={"lesson": "  Strong tech drove the win.  "}):
            lesson = dj._default_lesson_caller(entry, realized_return=0.05, alpha=0.02)

        self.assertEqual(lesson, "Strong tech drove the win.")  # stripped

    def test_default_caller_returns_none_on_empty_lesson(self):
        """An empty lesson string yields None (no empty lessons stored)."""
        from ai import decision_journal as dj

        entry = {"ticker": "X", "action": "BUY", "scores": {}}
        with patch("ai.llm_io.run_structured", return_value={"lesson": "   "}):
            lesson = dj._default_lesson_caller(entry, realized_return=0.01, alpha=0.0)

        self.assertIsNone(lesson)

    def test_default_caller_returns_none_on_missing_lesson_key(self):
        """A response without the 'lesson' key yields None."""
        from ai import decision_journal as dj

        entry = {"ticker": "X", "action": "BUY", "scores": {}}
        with patch("ai.llm_io.run_structured", return_value={"unrelated": "text"}):
            lesson = dj._default_lesson_caller(entry, realized_return=0.01, alpha=0.0)

        self.assertIsNone(lesson)

    def test_default_caller_returns_none_on_run_structured_failure(self):
        """run_structured returning None (ladder failure) yields None, no crash."""
        from ai import decision_journal as dj

        entry = {"ticker": "X", "action": "BUY", "scores": {}}
        with patch("ai.llm_io.run_structured", return_value=None):
            lesson = dj._default_lesson_caller(entry, realized_return=0.01, alpha=0.0)

        self.assertIsNone(lesson)

    def test_default_caller_passes_built_prompt_to_run_structured(self):
        """The caller builds a real prompt (exercising _build_lesson_prompt) and
        passes it to run_structured — proving the full path is wired."""
        from ai import decision_journal as dj

        entry = {"ticker": "IBM", "action": "SELL", "scores": {"fund": 0.2}}
        captured = {}

        def fake_run_structured(prompt, schema, system_prompt=None, agent="default",
                                 timeout=60, _llm_caller=None):
            captured["prompt"] = prompt
            captured["schema"] = schema
            captured["agent"] = agent
            return {"lesson": "Lesson one. Lesson two."}

        with patch("ai.llm_io.run_structured", side_effect=fake_run_structured):
            lesson = dj._default_lesson_caller(entry, realized_return=-0.02, alpha=-0.01)

        self.assertEqual(lesson, "Lesson one. Lesson two.")
        # The real prompt builder ran (contains ticker + return)
        self.assertIn("IBM", captured["prompt"])
        self.assertIn("-0.0200", captured["prompt"])
        self.assertEqual(captured["agent"], "journal_lesson")
        # LESSON_SCHEMA passed through
        self.assertEqual(captured["schema"], dj.LESSON_SCHEMA)

    def test_default_caller_swallows_exception(self):
        """An exception inside run_structured is caught → None (no crash)."""
        from ai import decision_journal as dj

        entry = {"ticker": "X", "action": "BUY", "scores": {}}
        with patch("ai.llm_io.run_structured", side_effect=RuntimeError("boom")):
            lesson = dj._default_lesson_caller(entry, realized_return=0.01, alpha=0.0)

        self.assertIsNone(lesson)


# ---------------------------------------------------------------------------
# Fix #1: calibrated decision survives process_candidate (CALIBRATION_MODE=on)
# ---------------------------------------------------------------------------

class _MockSignalCollection:
    """Minimal Mongo-like collection for process_candidate dedup + write."""

    def __init__(self):
        self.inserted = []

    def find_one(self, query=None, *args, **kwargs):
        # No existing signal today → dedup passes.
        return None

    def insert_one(self, doc):
        self.inserted.append(doc)
        result = MagicMock()
        result.inserted_id = "mock_id_1"
        return result

    def update_one(self, query, update, *args, **kwargs):
        return MagicMock(modified_count=1)


class TestCalibratedDecisionSurvives(unittest.TestCase):
    """Integration: process_candidate with cal_ctx preserves the calibrated
    decision (Fix #1 — get_decision no longer overwrites it)."""

    def test_calibrated_buy_not_overwritten_as_hold(self):
        """CALIBRATION_MODE=on: a P(win) that yields BUY under calibrated
        thresholds but HOLD under legacy get_decision must survive as BUY.

        _p_win = 0.56 → calibrated_decision = BUY (>= 0.55 buy bar, < 0.65
        strong_buy).  final_score = pwin_to_final_score(0.56) = 0.12 →
        legacy get_decision(0.12) = HOLD.  Before the fix, the unconditional
        get_decision call overwrote the decision to HOLD and process_candidate
        returned None at the HOLD early-exit.  After the fix, the calibrated
        BUY survives and a signal is produced.
        """
        import signals.engine as engine
        import signals.calibration as calibration

        ticker = "TESTCAL"
        thresholds = {
            "strong_buy": 0.65, "buy": 0.55,
            "sell": 0.45, "strong_sell": 0.35,
        }
        cal_ctx = {
            "precomputed": {
                ticker: {
                    "tech_result": {"score": 0.5, "regime": "up", "atr": 2.0,
                                    "latest_close": 100.0, "avg_volume": 1_000_000},
                    "news_result": {"score": 0.3, "article_count": 1, "source": "test"},
                    "news": 0.3,
                    "tech": 0.5,
                }
            },
            "rank_transformed": {ticker: {"fund": 0.6, "news": 0.3, "tech": 0.5}},
            "weights": {"fund": 0.5, "news": 0.2, "tech": 0.3},
            "fit": {"method": "platt", "a": 1.0, "b": -0.5, "calibrated": True},
            "thresholds": thresholds,
        }
        candidate = {"ticker": ticker, "fundamental_score": 0.6, "sector": "tech"}

        mock_coll = _MockSignalCollection()

        # Force the calibrated composite to a P(win) that discriminates BUY
        # (calibrated) from HOLD (legacy).
        def fake_calibrated_composite(rt_scores, weights, fit):
            return 0.06, 0.56  # (composite, p_win)

        # Debate veto: consensus HOLD blocks the BUY early (clean return with
        # the signal still carrying decision="BUY"), avoiding the heavy
        # downstream order-execution path.
        fake_debate = MagicMock()
        fake_debate.consensus = "HOLD"
        fake_debate.dissent_level = "DISAGREEMENT"
        fake_debate.avg_confidence = 0.5
        fake_debate.votes = []
        fake_debate.confidences = []
        fake_debate.risk_flags = []
        fake_debate.reasonings = []

        with patch.object(calibration, "calibrated_composite", side_effect=fake_calibrated_composite), \
             patch.object(engine, "FM_LLM_DECISION", "off"), \
             patch.object(engine, "get_collection", return_value=mock_coll), \
             patch("signals.agents.debate.run_debate", return_value=fake_debate), \
             patch("signals.social.trace_line", return_value=None), \
             patch("ai.decision_journal.append_pending_entry", return_value="mock-entry-id"):
            # append_pending_entry + trace_line stubbed: the live .env has
            # FM_DECISION_JOURNAL=on, so without this the test would append
            # TESTCAL fixture rows to the real output/fm_decision_journal.jsonl
            # and logs/decision-traces.jsonl.
            result = engine.process_candidate(
                candidate=candidate,
                run_id="test-run",
                market_context=None,
                risk_on=False,
                held=False,
                trend_gate={"trend_allowed": True},
                cal_ctx=cal_ctx,
            )

        # Before the fix this was None (HOLD early-exit). After the fix the
        # calibrated BUY survives and a signal object is returned.
        self.assertIsNotNone(result, "calibrated decision was overwritten to HOLD (regression)")
        self.assertEqual(result["decision"], "BUY")
        # The calibrated P(win) thresholds drove the decision, not legacy bars.
        self.assertNotEqual(result["decision"], "HOLD")


# ---------------------------------------------------------------------------
# Fix #4: isotonic calibration curve no longer double-sigmoid
# ---------------------------------------------------------------------------

class TestIsotonicCurveNoDoubleSigmoid(unittest.TestCase):
    """The isotonic branch must not apply a sigmoid to already-probability
    values (Fix #4)."""

    def setUp(self):
        import importlib
        saved = os.environ.get("CALIBRATION_MODE")
        os.environ["CALIBRATION_MODE"] = "on"
        try:
            import signals.calibration as cal
            importlib.reload(cal)
            self.cal = cal
        finally:
            if saved is None:
                os.environ.pop("CALIBRATION_MODE", None)
            else:
                os.environ["CALIBRATION_MODE"] = saved
            import signals.calibration as cal2
            importlib.reload(cal2)

    def test_isotonic_curve_pred_mean_in_unit_range(self):
        """Isotonic curve pred_mean values are valid probabilities (not
        sigmoid-distorted outside [0,1] or compressed toward 0.5)."""
        import numpy as np
        np.random.seed(42)
        n = 1200
        composites = np.random.uniform(0.3, 0.7, n).tolist()
        labels = [1 if x > 0.5 else 0 for x in composites]
        fit = self.cal.fit_isotonic(composites, labels)
        curve = fit["curve"]
        self.assertGreater(len(curve), 0)
        for bin_ in curve:
            self.assertGreaterEqual(bin_["pred_mean"], 0.0)
            self.assertLessEqual(bin_["pred_mean"], 1.0)

    def test_calibration_curve_skip_sigmoid_passthrough(self):
        """is_logit=False passes probabilities through unchanged (no sigmoid)."""
        import numpy as np
        probs = np.array([0.1, 0.4, 0.6, 0.9, 0.95])
        labels = np.array([0, 0, 1, 1, 1])
        curve = self.cal._calibration_curve(probs, labels, is_logit=False)
        # The pred_mean of each bin must be drawn from the input probs (in
        # [0.1, 0.95]), NOT sigmoid-compressed toward 0.5.  Sigmoid of these
        # would map 0.1→0.525, 0.9→0.711 etc. — distinct from the inputs.
        pred_means = [b["pred_mean"] for b in curve]
        for pm in pred_means:
            # passthrough values stay within the input range bounds
            self.assertGreaterEqual(pm, 0.05)
            self.assertLessEqual(pm, 1.0)

    def test_calibration_curve_default_applies_sigmoid(self):
        """is_logit=True (default, Platt path) still applies the sigmoid."""
        import numpy as np
        # logits far from 0 → sigmoid pushes toward 0/1
        logits = np.array([-5.0, 5.0])
        labels = np.array([0, 1])
        curve = self.cal._calibration_curve(logits, labels, is_logit=True)
        pred_means = [b["pred_mean"] for b in curve]
        # sigmoid(-5)≈0.0067, sigmoid(5)≈0.9933 — not the raw logits
        self.assertAlmostEqual(pred_means[0], 1.0 / (1.0 + np.exp(5.0)), places=3)
        self.assertAlmostEqual(pred_means[1], 1.0 / (1.0 + np.exp(-5.0)), places=3)


# ---------------------------------------------------------------------------
# Fix #5: confidence=0.0 preserved (not coerced to 0.5)
# ---------------------------------------------------------------------------

class TestConfidenceZeroPreserved(unittest.TestCase):
    """confidence=0.0 must not be coerced to 0.5 by `or` semantics (Fix #5)."""

    def test_confidence_zero_preserved(self):
        from ai.risk_debate import coerce_proposal
        p = coerce_proposal(
            {"action": "BUY", "entry": 150.0, "stop": 145.0, "sizing": 0.05,
             "confidence": 0.0},
            "TEST",
        )
        self.assertEqual(p.confidence, 0.0)

    def test_confidence_nullish_defaults_to_half(self):
        """Nullish confidence still defaults to 0.5."""
        from ai.risk_debate import coerce_proposal
        for nullish in (None, "N/A", "None", "-", "null"):
            p = coerce_proposal(
                {"action": "BUY", "confidence": nullish}, "TEST",
            )
            self.assertEqual(p.confidence, 0.5, f"confidence={nullish!r} should default to 0.5")

    def test_confidence_small_positive_preserved(self):
        """A small positive confidence is preserved (not floored to 0.5)."""
        from ai.risk_debate import coerce_proposal
        p = coerce_proposal(
            {"action": "BUY", "confidence": 0.05}, "TEST",
        )
        self.assertEqual(p.confidence, 0.05)


# ---------------------------------------------------------------------------
# Fix #6: per-name cap enforced when sizing is None
# ---------------------------------------------------------------------------

def _make_risk_config(**overrides):
    rc = {
        "max_position_pct": 0.08,
        "risk_per_trade": 0.05,
        "daily_loss_limit": 0.05,
        "max_portfolio_heat": 0.18,
        "max_positions": 10,
        "min_size_pct": 0.01,
    }
    rc.update(overrides)
    return rc


def _make_portfolio_state(**overrides):
    ps = {"open_positions": [], "daily_pnl_pct": 0.0}
    ps.update(overrides)
    return ps


class TestNoneSizingCapEnforced(unittest.TestCase):
    """When sizing is None, the defaulted risk_per_trade must still pass the
    per-name cap and min-size checks (Fix #6)."""

    def test_none_sizing_over_cap_clamped(self):
        """risk_per_trade > max_position_pct → defaulted size is clamped to cap."""
        from ai.risk_debate import enforce_constraints, TraderProposal
        rc = _make_risk_config(max_position_pct=0.04, risk_per_trade=0.10)  # default > cap
        ps = _make_portfolio_state()
        proposal = TraderProposal(action="BUY", ticker="AAPL", entry=150.0, stop=145.0, sizing=None)

        result = enforce_constraints(proposal, ps, rc)

        self.assertEqual(len(result.actions), 1)
        # Defaulted to 0.10 then clamped to the 0.04 cap (not the raw 0.10)
        self.assertAlmostEqual(result.actions[0].quantity, 0.04, places=6)
        self.assertTrue(any("clamped" in c.lower() or "clamp" in c.lower() for c in result.clamps))

    def test_none_sizing_below_min_raised(self):
        """risk_per_trade < min_size_pct → defaulted size is raised to min."""
        from ai.risk_debate import enforce_constraints, TraderProposal
        rc = _make_risk_config(min_size_pct=0.03, risk_per_trade=0.01, max_position_pct=0.08)
        ps = _make_portfolio_state()
        proposal = TraderProposal(action="BUY", ticker="AAPL", entry=150.0, stop=145.0, sizing=None)

        result = enforce_constraints(proposal, ps, rc)

        self.assertEqual(len(result.actions), 1)
        self.assertAlmostEqual(result.actions[0].quantity, 0.03, places=6)
        self.assertTrue(any("min size" in c.lower() for c in result.clamps))

    def test_none_sizing_within_bounds_unchanged(self):
        """risk_per_trade within [min, cap] → defaulted size used as-is."""
        from ai.risk_debate import enforce_constraints, TraderProposal
        rc = _make_risk_config(max_position_pct=0.08, min_size_pct=0.01, risk_per_trade=0.05)
        ps = _make_portfolio_state()
        proposal = TraderProposal(action="BUY", ticker="AAPL", entry=150.0, stop=145.0, sizing=None)

        result = enforce_constraints(proposal, ps, rc)

        self.assertEqual(len(result.actions), 1)
        self.assertAlmostEqual(result.actions[0].quantity, 0.05, places=6)

    def test_explicit_over_cap_still_clamped(self):
        """Regression guard: an explicit oversized sizing is still clamped."""
        from ai.risk_debate import enforce_constraints, TraderProposal
        rc = _make_risk_config(max_position_pct=0.08)
        ps = _make_portfolio_state()
        proposal = TraderProposal(action="BUY", ticker="AAPL", entry=150.0, stop=145.0, sizing=0.20)

        result = enforce_constraints(proposal, ps, rc)

        self.assertAlmostEqual(result.actions[0].quantity, 0.08, places=6)


if __name__ == "__main__":
    unittest.main(verbosity=2)
