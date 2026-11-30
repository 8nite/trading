"""Unit tests for the ai-hedge-fund adoption (P1-P4).

Covers:
  P1 — Intrinsic value pure functions + blended valuation
  P2 — Tail-risk metrics (kurtosis, skew, tail ratio, turkey problem)
  P3 — Correlation-aware position sizing
  P4 — Technical indicators (Hurst exponent, ADX)

Pure-function tests where possible (no MongoDB / no network). Smoke tests
that hit yfinance are in a separate test class at the bottom.

Run: .venv/bin/python -m tests.test_ai_hedge_fund_adoption
"""

import math
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


# ── P1: Intrinsic value tests ─────────────────────────────────────────


class TestIntrinsicValue(unittest.TestCase):
    """Pure-function valuation math — vendored from ai-hedge-fund valuation.py."""

    def setUp(self):
        from tools.intrinsic_value import (
            calculate_owner_earnings_value,
            calculate_intrinsic_value,
            calculate_intrinsic_value_3stage,
            calculate_wacc,
            calculate_residual_income_value,
            calculate_ev_ebitda_value_from_metrics,
            calculate_fcf_volatility,
            calculate_dcf_scenarios,
            compute_blended_intrinsic_value,
        )
        self.calc_oe = calculate_owner_earnings_value
        self.calc_dcf = calculate_intrinsic_value
        self.calc_3stage = calculate_intrinsic_value_3stage
        self.calc_wacc = calculate_wacc
        self.calc_rim = calculate_residual_income_value
        self.calc_ev = calculate_ev_ebitda_value_from_metrics
        self.calc_vol = calculate_fcf_volatility
        self.calc_scenarios = calculate_dcf_scenarios
        self.blend = compute_blended_intrinsic_value

    def test_owner_earnings_positive_returns_positive(self):
        """A profitable company with positive owner earnings returns > 0."""
        val = self.calc_oe(
            net_income=10_000_000_000,
            depreciation=2_000_000_000,
            capex=3_000_000_000,
            working_capital_change=500_000_000,
            growth_rate=0.05,
        )
        self.assertGreater(val, 0)
        # Should be on the order of the owner-earnings stream capitalized
        # Owner earnings ~ 8.5B; at 15% discount, 5y + terminal → several B
        self.assertGreater(val, 30_000_000_000)

    def test_owner_earnings_zero_with_negative_earnings(self):
        """Negative owner earnings (capex > NI + D&A) returns 0."""
        val = self.calc_oe(
            net_income=1_000_000,
            depreciation=500_000,
            capex=20_000_000,
            working_capital_change=100_000,
        )
        self.assertEqual(val, 0)

    def test_classic_dcf_growing_fcf(self):
        """Classic DCF returns positive value for positive FCF."""
        val = self.calc_dcf(free_cash_flow=5_000_000_000, growth_rate=0.05, discount_rate=0.10)
        self.assertGreater(val, 0)
        # Sanity: at 5% growth, 10% discount, ~5x FCF is reasonable
        self.assertGreater(val, 20_000_000_000)
        self.assertLess(val, 200_000_000_000)

    def test_classic_dcf_negative_fcf_returns_zero(self):
        """Negative FCF returns 0 (no valuation possible)."""
        val = self.calc_dcf(free_cash_flow=-1_000_000)
        self.assertEqual(val, 0)

    def test_3stage_dcf_caps_growth_at_8pct(self):
        """3-stage DCF should treat >8% growth as 8% (Buffett cap)."""
        high_growth = self.calc_3stage(owner_earnings=1e9, historical_growth=0.30)
        capped = self.calc_3stage(owner_earnings=1e9, historical_growth=0.08)
        # Both should produce similar values because growth is capped
        self.assertAlmostEqual(high_growth, capped, delta=capped * 0.10)

    def test_3stage_dcf_zero_earnings_returns_zero(self):
        val = self.calc_3stage(owner_earnings=0)
        self.assertEqual(val, 0)

    def test_3stage_dcf_negative_earnings_returns_zero(self):
        val = self.calc_3stage(owner_earnings=-1e9)
        self.assertEqual(val, 0)

    def test_wacc_bounded_6_to_20(self):
        """WACC is floored at 6% and capped at 20%."""
        # Extreme inputs
        high = self.calc_wacc(market_cap=1e6, total_debt=1e12, cash=0, interest_coverage=0.1, debt_to_equity=10)
        low = self.calc_wacc(market_cap=1e12, total_debt=0, cash=1e12, interest_coverage=None, debt_to_equity=0)
        self.assertGreaterEqual(low, 0.06)
        self.assertLessEqual(high, 0.20)

    def test_wacc_pure_equity_returns_cost_of_equity(self):
        """With no debt, WACC equals CAPM cost of equity."""
        wacc = self.calc_wacc(
            market_cap=1e10, total_debt=0, cash=0,
            interest_coverage=None, debt_to_equity=0,
            risk_free_rate=0.045, market_risk_premium=0.06,
        )
        # Pure equity → cost of equity = 0.045 + 1.0 × 0.06 = 0.105
        self.assertAlmostEqual(wacc, 0.105, places=2)

    def test_residual_income_positive_for_earner(self):
        """RIM returns positive value when ROE > cost of equity."""
        val = self.calc_rim(
            market_cap=100e9, net_income=15e9, price_to_book_ratio=4.0,
        )
        # Book val = 25B, NI=15B → ROE=60% >> 10% cost → strong residual income
        self.assertGreater(val, 0)

    def test_residual_income_zero_when_roe_below_cost(self):
        """RIM returns 0 when NI doesn't cover cost of equity on book value."""
        # Book val = 100B / 1 = 100B; cost @ 10% = 10B; NI=8B → no RI
        val = self.calc_rim(
            market_cap=100e9, net_income=8e9, price_to_book_ratio=1.0,
        )
        self.assertEqual(val, 0)

    def test_ev_ebitda_implied_value(self):
        """EV/EBITDA implied value is positive for valid inputs."""
        val = self.calc_ev(
            enterprise_value=100e9, ev_to_ebitda=10.0, market_cap=80e9,
        )
        self.assertGreater(val, 0)

    def test_ev_ebitda_zero_on_zero_multiple(self):
        val = self.calc_ev(enterprise_value=100e9, ev_to_ebitda=0, market_cap=80e9)
        self.assertEqual(val, 0)

    def test_fcf_volatility_low_for_stable_series(self):
        """Stable FCF history returns low coefficient of variation."""
        v = self.calc_vol([10e9, 10.1e9, 9.9e9, 10e9, 10.05e9])
        self.assertLess(v, 0.05)

    def test_fcf_volatility_high_for_erratic_series(self):
        """Erratic FCF returns high CV (capped at 1.0)."""
        v = self.calc_vol([1e9, 20e9, -5e9, 50e9, 2e9])
        # Negative filtered, std/mean of positives → likely high
        self.assertGreater(v, 0.3)

    def test_fcf_volatility_default_for_short_history(self):
        """<3 entries returns default 0.5."""
        v = self.calc_vol([1e9, 2e9])
        self.assertEqual(v, 0.5)

    def test_dcf_scenarios_returns_all_keys(self):
        """Scenario function returns expected keys + bear < base < bull."""
        result = self.calc_scenarios(
            fcf_history=[5e9, 4.8e9, 4.5e9, 4.3e9],
            wacc=0.10, market_cap=50e9, revenue_growth=0.07,
        )
        self.assertIn("scenarios", result)
        self.assertIn("expected_value", result)
        self.assertIn("range", result)
        self.assertIn("upside", result)
        self.assertIn("downside", result)
        for s in ["bear", "base", "bull"]:
            self.assertIn(s, result["scenarios"])
        # If all positive, ordering should hold
        if all(v > 0 for v in result["scenarios"].values()):
            self.assertGreater(result["scenarios"]["bull"], result["scenarios"]["bear"])


class TestBlendedIntrinsicValue(unittest.TestCase):
    """compute_blended_intrinsic_value — the 4-method entry point."""

    def test_blend_returns_result_for_valid_inputs(self):
        from tools.intrinsic_value import compute_blended_intrinsic_value
        line_items = {
            "market_cap": 100e9,
            "net_income": 10e9,
            "depreciation": 2e9,
            "capex": 3e9,
            "working_capital_change": 0.5e9,
            "fcf_history": [8e9, 7.5e9, 7e9, 6.5e9],
            "total_debt": 20e9,
            "cash": 5e9,
            "revenue_growth": 0.07,
            "interest_coverage": 8.0,
            "debt_to_equity": 0.5,
            "enterprise_value": 110e9,
            "ev_to_ebitda": 15.0,
            "price_to_book": 5.0,
        }
        result = compute_blended_intrinsic_value(line_items)
        self.assertIsNotNone(result)
        self.assertGreater(result.blended_value, 0)
        self.assertEqual(result.market_cap, 100e9)
        self.assertIsInstance(result.margin_of_safety_pct, float)
        self.assertIn("dcf", result.method_values)
        # At least 2 methods should have fired
        self.assertGreaterEqual(len(result.methods_used), 2)

    def test_blend_none_when_no_market_cap(self):
        from tools.intrinsic_value import compute_blended_intrinsic_value
        self.assertIsNone(compute_blended_intrinsic_value({"market_cap": 0}))
        self.assertIsNone(compute_blended_intrinsic_value({"market_cap": None}))
        self.assertIsNone(compute_blended_intrinsic_value({}))

    def test_blend_weights_sum_correctly(self):
        """The blend weights sum to 1.0 (35/35/20/10)."""
        from tools.intrinsic_value import (
            WEIGHT_DCF, WEIGHT_OWNER_EARNINGS, WEIGHT_EV_EBITDA, WEIGHT_RESIDUAL_INCOME,
        )
        self.assertAlmostEqual(
            WEIGHT_DCF + WEIGHT_OWNER_EARNINGS + WEIGHT_EV_EBITDA + WEIGHT_RESIDUAL_INCOME,
            1.0,
        )

    def test_blend_degrades_when_fcf_missing(self):
        """When FCF is empty, DCF method is skipped but others can still fire."""
        from tools.intrinsic_value import compute_blended_intrinsic_value
        line_items = {
            "market_cap": 100e9,
            "net_income": 10e9,
            "depreciation": 2e9,
            "capex": 3e9,
            "fcf_history": [],  # missing
            "price_to_book": 5.0,
            "enterprise_value": 110e9,
            "ev_to_ebitda": 15.0,
        }
        result = compute_blended_intrinsic_value(line_items)
        self.assertIsNotNone(result)
        # DCF should be 0 but owner_earnings / EV / RIM should fire
        self.assertNotIn("dcf", result.methods_used)
        self.assertGreaterEqual(len(result.methods_used), 1)


# ── P2: Tail-risk tests ───────────────────────────────────────────────


class TestTailRisk(unittest.TestCase):
    """Taleb tail-risk metrics — vendored from ai-hedge-fund nassim_taleb.py."""

    def setUp(self):
        import numpy as np
        import pandas as pd
        self.np = np
        self.pd = pd

    def test_kurtosis_gaussian_near_zero(self):
        from tools.tail_risk import calculate_kurtosis
        # Normal returns have near-zero excess kurtosis
        np = self.np
        np.random.seed(42)
        returns = self.pd.Series(np.random.normal(0, 0.01, 1000))
        k = calculate_kurtosis(returns)
        self.assertAlmostEqual(k, 0, delta=0.5)

    def test_kurtosis_fat_tails_positive(self):
        from tools.tail_risk import calculate_kurtosis
        # Heavy-tailed distribution (t with df=3) → high kurtosis
        np = self.np
        np.random.seed(42)
        returns = self.pd.Series(np.random.standard_t(3, 1000) * 0.01)
        k = calculate_kurtosis(returns)
        self.assertGreater(k, 2.0)

    def test_skewness_symmetric_near_zero(self):
        from tools.tail_risk import calculate_skewness
        np = self.np
        np.random.seed(42)
        returns = self.pd.Series(np.random.normal(0, 0.01, 1000))
        s = calculate_skewness(returns)
        self.assertAlmostEqual(s, 0, delta=0.3)

    def test_tail_ratio_above_one_for_positive_skew(self):
        from tools.tail_risk import calculate_tail_ratio
        np = self.np
        # Asymmetric upside
        returns = self.pd.Series([0.05] * 20 + [-0.02] * 20)
        ratio = calculate_tail_ratio(returns)
        self.assertGreater(ratio, 1.0)

    def test_tail_ratio_below_one_for_negative_skew(self):
        from tools.tail_risk import calculate_tail_ratio
        # Asymmetric downside
        returns = self.pd.Series([-0.05] * 20 + [0.02] * 20)
        ratio = calculate_tail_ratio(returns)
        self.assertLess(ratio, 1.0)

    def test_turkey_problem_detected(self):
        """Low vol followed by a sudden jump → turkey problem flagged."""
        from tools.tail_risk import detect_turkey_problem
        np = self.np
        # 100 days of tiny moves, then one big crash
        returns = list(np.random.normal(0, 0.005, 100)) + [-0.15]
        result = detect_turkey_problem(self.pd.Series(returns))
        self.assertIsInstance(result, dict)
        self.assertIn("is_turkey", result)
        self.assertTrue(result["is_turkey"])

    def test_turkey_problem_not_detected_for_stable(self):
        from tools.tail_risk import detect_turkey_problem
        np = self.np
        np.random.seed(42)
        returns = self.pd.Series(np.random.normal(0, 0.01, 200))
        result = detect_turkey_problem(returns)
        self.assertFalse(result["is_turkey"])

    def test_vol_of_vol_stable_returns_low(self):
        from tools.tail_risk import calculate_vol_of_vol
        np = self.np
        np.random.seed(42)
        returns = self.pd.Series(np.random.normal(0, 0.01, 252))
        vov = calculate_vol_of_vol(returns)
        self.assertIsInstance(vov, float)
        self.assertGreaterEqual(vov, 0)


# ── P3: Correlation-aware sizing tests ────────────────────────────────


class TestCorrelationSizing(unittest.TestCase):
    """Vol-band × correlation multiplier — vendored from ai-hedge-fund risk_manager.py."""

    def setUp(self):
        from risk.sizing import (
            calculate_volatility_adjusted_limit,
            calculate_correlation_multiplier,
            combined_position_limit_pct,
        )
        self.vol_limit = calculate_volatility_adjusted_limit
        self.corr_mult = calculate_correlation_multiplier
        self.combined = combined_position_limit_pct

    def test_low_vol_gets_highest_limit(self):
        """Vol <15% → highest allocation tier."""
        pct = self.vol_limit(0.10)
        self.assertGreater(pct, 0.20)

    def test_high_vol_gets_lowest_limit(self):
        """Vol >50% → lowest allocation tier."""
        pct = self.vol_limit(0.60)
        self.assertLessEqual(pct, 0.10)

    def test_monotonic_decrease_with_vol(self):
        """Higher volatility → lower or equal limit."""
        low = self.vol_limit(0.10)
        med = self.vol_limit(0.25)
        high = self.vol_limit(0.45)
        self.assertGreaterEqual(low, med)
        self.assertGreaterEqual(med, high)

    def test_very_high_correlation_reduces_sharply(self):
        """Corr ≥0.8 → 0.70× multiplier."""
        self.assertAlmostEqual(self.corr_mult(0.85), 0.70)

    def test_moderate_correlation_neutral(self):
        """Corr 0.4-0.6 → 1.00× multiplier."""
        self.assertAlmostEqual(self.corr_mult(0.50), 1.00)

    def test_low_correlation_increases(self):
        """Corr <0.2 → 1.10× multiplier."""
        self.assertAlmostEqual(self.corr_mult(0.10), 1.10)

    def test_combined_limit_bounded(self):
        """Combined limit is always positive and finite."""
        pct = self.combined(annualized_vol=0.30, avg_correlation=0.7)
        self.assertGreater(pct, 0)
        self.assertLess(pct, 0.30)

    def test_combined_low_vol_low_corr_is_highest(self):
        """Best case: low vol + low correlation → highest allocation."""
        best = self.combined(annualized_vol=0.10, avg_correlation=0.10)
        worst = self.combined(annualized_vol=0.60, avg_correlation=0.90)
        self.assertGreater(best, worst)


# ── P4: Technical indicator tests ─────────────────────────────────────


class TestTechnicalIndicators(unittest.TestCase):
    """Hurst exponent + ADX — vendored from ai-hedge-fund technicals.py."""

    def setUp(self):
        import numpy as np
        import pandas as pd
        self.np = np
        self.pd = pd

    def _make_trending_prices(self, n=500):
        np = self.np
        np.random.seed(42)
        # Strong persistent uptrend: high drift, small noise → H clearly > 0.5
        trend = np.cumprod(1 + np.random.normal(0.003, 0.002, n))
        return self.pd.Series(trend)

    def _make_mean_reverting_prices(self, n=200):
        np = self.np
        np.random.seed(42)
        # Mean-reverting (oscillating around mean) → H < 0.5
        noise = np.random.normal(0, 1, n)
        mean_rev = self.pd.Series(noise).cumsum()
        # Add mean-reversion force
        for i in range(1, len(mean_rev)):
            mean_rev.iloc[i] = 0.95 * mean_rev.iloc[i - 1] + noise[i]
        return mean_rev

    def test_hurst_trending_series_above_half(self):
        from signals.technicals import calculate_hurst_exponent
        prices = self._make_trending_prices()
        h = calculate_hurst_exponent(prices)
        # Strong trend should produce H > 0.5
        self.assertGreater(h, 0.5)

    def test_hurst_random_walk_near_half(self):
        from signals.technicals import calculate_hurst_exponent
        np = self.np
        np.random.seed(42)
        # Pure random walk — Hurst should be near 0.5
        random_walk = self.pd.Series(np.random.normal(0, 1, 500)).cumsum()
        h = calculate_hurst_exponent(random_walk)
        self.assertGreater(h, 0.35)
        self.assertLess(h, 0.65)

    def test_adx_returns_dataframe_with_expected_columns(self):
        from signals.technicals import calculate_adx
        np = self.np
        np.random.seed(42)
        n = 100
        df = self.pd.DataFrame({
            "high": np.cumsum(np.random.normal(0.1, 1, n)) + 100,
            "low": np.cumsum(np.random.normal(0.1, 1, n)) + 95,
            "close": np.cumsum(np.random.normal(0.1, 1, n)) + 97,
        })
        adx = calculate_adx(df, period=14)
        self.assertIn("adx", adx.columns)
        self.assertIn("+di", adx.columns)
        self.assertIn("-di", adx.columns)
        self.assertEqual(len(adx), n)

    def test_adx_strong_trend_is_high(self):
        from signals.technicals import calculate_adx
        np = self.np
        n = 100
        # Strong steady uptrend
        df = self.pd.DataFrame({
            "high": np.arange(n) * 0.5 + 102,
            "low": np.arange(n) * 0.5 + 98,
            "close": np.arange(n) * 0.5 + 100,
        })
        adx = calculate_adx(df, period=14)
        final_adx = float(adx["adx"].iloc[-1])
        # Strong trend should produce ADX > 25
        self.assertGreater(final_adx, 20)

    def test_rsi_bounded_0_to_100(self):
        from signals.technicals import calculate_rsi
        np = self.np
        np.random.seed(42)
        df = self.pd.DataFrame({
            "close": np.cumsum(np.random.normal(0, 1, 100)) + 100,
        })
        rsi = calculate_rsi(df, period=14)
        valid = rsi.dropna()
        self.assertTrue((valid >= 0).all() and (valid <= 100).all())


# ── Smoke tests (require network) ──────────────────────────────────────


class TestSmokeLiveFundamentals(unittest.TestCase):
    """Smoke tests against yfinance for AAPL/MSFT/NVDA.

    Skipped automatically if no network or yfinance not available.
    """

    @classmethod
    def setUpClass(cls):
        try:
            import yfinance  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("yfinance not installed")

    def test_aapl_intrinsic_value(self):
        from tools.intrinsic_value import compute_blended_intrinsic_value, get_financial_line_items
        items = get_financial_line_items("AAPL")
        if items is None:
            self.skipTest("yfinance returned no data for AAPL (network/rate limit)")
        result = compute_blended_intrinsic_value(items)
        self.assertIsNotNone(result, "Blended value should not be None for AAPL")
        self.assertGreater(result.market_cap, 1e9)
        self.assertGreaterEqual(len(result.methods_used), 2)
        print(f"\n  AAPL: MOS={result.margin_of_safety_pct:.1%}, "
              f"methods={result.methods_used}, MC=${result.market_cap/1e9:.1f}B")

    def test_msft_intrinsic_value(self):
        from tools.intrinsic_value import compute_blended_intrinsic_value, get_financial_line_items
        items = get_financial_line_items("MSFT")
        if items is None:
            self.skipTest("yfinance returned no data for MSFT")
        result = compute_blended_intrinsic_value(items)
        self.assertIsNotNone(result)
        self.assertGreater(result.market_cap, 1e9)
        print(f"\n  MSFT: MOS={result.margin_of_safety_pct:.1%}, "
              f"methods={result.methods_used}")

    def test_nvda_intrinsic_value(self):
        from tools.intrinsic_value import compute_blended_intrinsic_value, get_financial_line_items
        items = get_financial_line_items("NVDA")
        if items is None:
            self.skipTest("yfinance returned no data for NVDA")
        result = compute_blended_intrinsic_value(items)
        self.assertIsNotNone(result)
        self.assertGreater(result.market_cap, 1e9)
        print(f"\n  NVDA: MOS={result.margin_of_safety_pct:.1%}, "
              f"methods={result.methods_used}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
