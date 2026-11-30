"""Phase-2 profitability flags — unit tests (2026-08-16).

Covers the six flag-gated improvements' pure logic:
  TECH_MOMENTUM_V2 components + score routing
  REGIME_TREND_GATE (spy_trend_gate with patched bars)
  RANK_CONCENTRATION / EARNINGS_BLACKOUT helpers
  EXIT_CHANDELIER (_chandelier_levels, TP stretch, gap-through fix)
  EXIT_TIGHTEN (vol multiplier, thesis hard floor decision table)

All Mongo/broker/network paths are patched — no live calls.

NOTE on reload semantics: importlib.reload mutates the module object in
place, so two _reload() calls return THE SAME object — never hold a
reference across a second reload and assert on it afterwards.
"""
import importlib
import os
import sys
import time as _time
import unittest
from datetime import datetime

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _reload(**env):
    """Reload modules with env vars set, restoring os.environ after.

    Prod modules call load_dotenv(override=True) (app .env authoritative
    over ambient env, 2026-10-13 fix), so a plain os.environ update would
    be clobbered by the live .env on reload. During the reload window we
    force override=False: the live .env still supplies non-pinned vars
    (e.g. RISK_PER_TRADE=0.05) but the test's pinned flags win.
    """
    import dotenv as _dotenv
    _orig_load = _dotenv.load_dotenv
    saved = {k: os.environ.get(k) for k in env}
    os.environ.update({k: str(v) for k, v in env.items()})
    try:
        _dotenv.load_dotenv = lambda *a, **k: _orig_load(
            *a, **{**k, "override": False})
        import signals.technical as tech
        importlib.reload(tech)
        import signals.engine as eng
        importlib.reload(eng)
        import execution.orders as orders
        importlib.reload(orders)
        return tech, eng, orders
    finally:
        _dotenv.load_dotenv = _orig_load
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _weekly_df(closes):
    idx = pd.date_range(end=datetime(2026, 8, 14), periods=len(closes), freq="W-FRI")
    return pd.DataFrame({
        "open": closes, "high": [c * 1.01 for c in closes],
        "low": [c * 0.99 for c in closes], "close": closes,
        "volume": [500_000] * len(closes),
    }, index=idx)


def _daily_df(n=40, start=100.0, step=1.5):
    idx = pd.date_range(end=datetime(2026, 8, 14), periods=n, freq="B")
    closes = [start + step * i for i in range(n)]
    return pd.DataFrame({
        "open": closes, "high": [c + 1 for c in closes],
        "low": [c - 1 for c in closes], "close": closes,
        "volume": [1_000_000] * n,
    }, index=idx)


class TestMomentumV2Components(unittest.TestCase):
    def setUp(self):
        self.tech, self.eng, self.orders = _reload(TECH_MOMENTUM_V2="0")

    def test_momentum_signal_uptrend(self):
        # +60% over the 11 months ending 1 month ago → clamped +1
        closes = [100] * 3 + [100 + 2 * i for i in range(35)]
        s = self.tech.calc_momentum_signal(_weekly_df(closes))
        self.assertEqual(s, 1.0)

    def test_momentum_signal_downtrend_negative(self):
        closes = [100] * 3 + [100 - 2 * i for i in range(35)]
        s = self.tech.calc_momentum_signal(_weekly_df(closes))
        self.assertEqual(s, -1.0)

    def test_momentum_skips_reversal_month(self):
        # +60% run, then a −20% last month: 12-1 must stay strongly positive
        closes = [100] * 3 + [100 + 2 * i for i in range(35)]
        closes[-4:] = [c * 0.8 for c in closes[-4:]]
        s = self.tech.calc_momentum_signal(_weekly_df(closes))
        self.assertGreater(s, 0.5)

    def test_52wh_at_high(self):
        closes = [100 + i for i in range(40)]
        self.assertEqual(self.tech.calc_52wh_signal(_weekly_df(closes)), 1.0)

    def test_52wh_far_below_high(self):
        closes = [100 + i for i in range(30)] + [95]
        self.assertEqual(self.tech.calc_52wh_signal(_weekly_df(closes)), 0.0)

    def test_rsi_trend_inverts_v1(self):
        closes = [100 * (1.012 ** i) for i in range(40)]
        df = _weekly_df(closes)
        v1 = self.tech.calc_rsi_signal(df)
        v2 = self.tech.calc_rsi_trend_signal(df)
        self.assertLessEqual(v1, 0)
        self.assertGreater(v2, 0.5)

    def test_v2_flag_changes_score_and_version(self):
        closes = [100 * (1.012 ** i) for i in range(40)]
        df = _weekly_df(closes)

        # Evaluate v1
        tech, _, _ = _reload(TECH_MOMENTUM_V2="0")
        tech.fetch_bars = lambda ticker, days=365: df
        s1 = tech.calc_technical_score("TEST")
        self.assertEqual(s1["score_version"], "mean_rev_v1")
        self.assertIn("rsi", s1["components"])

        # Evaluate v2 (same module object — read values before next reload)
        tech, _, _ = _reload(TECH_MOMENTUM_V2="1")
        tech.fetch_bars = lambda ticker, days=365: df
        tech._spy_cache = {"date": None, "close": None}
        tech._spy_11m_return = lambda: 0.10
        s2 = tech.calc_technical_score("TEST")
        self.assertEqual(s2["score_version"], "momentum_v2")
        self.assertIn("momentum", s2["components"])
        # Strong steady uptrend must score HIGHER under v2 (v1 punished the RSI)
        self.assertGreater(s2["score"], s1["score"] + 0.3)


class TestEngineFlags(unittest.TestCase):
    def setUp(self):
        self.tech, self.eng, self.orders = _reload(
            TECH_MOMENTUM_V2="0", REGIME_TREND_GATE="0",
            RANK_CONCENTRATION="0", EARNINGS_BLACKOUT="0")

    def test_decision_thresholds_unchanged(self):
        g = self.eng.get_decision
        self.assertEqual(g(0.75), "STRONG_BUY")
        self.assertEqual(g(0.70), "STRONG_BUY")
        self.assertEqual(g(0.69), "BUY")
        self.assertEqual(g(0.35), "BUY")
        self.assertEqual(g(0.34), "HOLD")
        self.assertEqual(g(0.25, risk_on=True), "BUY")
        self.assertEqual(g(0.24, risk_on=True), "HOLD")
        self.assertEqual(g(-0.35), "SELL")
        self.assertEqual(g(-0.71), "STRONG_SELL")

    def test_buy_threshold_mirrors_decision(self):
        self.assertEqual(self.eng.buy_threshold(False), 0.35)
        self.assertEqual(self.eng.buy_threshold(True), 0.25)
        self.assertEqual(self.eng.signal_side(0.4), "buy")
        self.assertEqual(self.eng.signal_side(-0.4), "sell")

    def test_rank_margin_constants(self):
        self.assertEqual(self.eng.RANK_MIN_MARGIN, 0.10)
        # engine skip condition: (final − buy_bar) < margin
        # final = bar+0.09 → 0.09 < 0.10 → skipped; bar+0.11 → passes
        self.assertLess(0.09, self.eng.RANK_MIN_MARGIN)
        self.assertGreaterEqual(0.11, self.eng.RANK_MIN_MARGIN)

    def test_trend_gate_blocks_below_sma(self):
        import signals.technical as tech_mod
        _, eng, _ = _reload(REGIME_TREND_GATE="1")
        closes = [440] * 49 + [400]   # 50 bars; last close below 40w average
        orig = tech_mod.fetch_bars
        tech_mod.fetch_bars = lambda t, days=365: _weekly_df(closes)
        try:
            eng.spy_trend_gate._cache = {"ts": 0, "data": None}
            allowed, detail = eng.spy_trend_gate()
            self.assertFalse(allowed)
            self.assertIn("below", detail)
        finally:
            tech_mod.fetch_bars = orig

    def test_trend_gate_open_above_sma(self):
        import signals.technical as tech_mod
        _, eng, _ = _reload(REGIME_TREND_GATE="1")
        closes = [400] * 49 + [440]
        orig = tech_mod.fetch_bars
        tech_mod.fetch_bars = lambda t, days=365: _weekly_df(closes)
        try:
            eng.spy_trend_gate._cache = {"ts": 0, "data": None}
            allowed, detail = eng.spy_trend_gate()
            self.assertTrue(allowed)
        finally:
            tech_mod.fetch_bars = orig

    def test_trend_gate_off_when_flag_disabled(self):
        import signals.technical as tech_mod
        _, eng, _ = _reload(REGIME_TREND_GATE="0")
        closes = [440] * 39 + [400]
        orig = tech_mod.fetch_bars
        tech_mod.fetch_bars = lambda t, days=365: _weekly_df(closes)
        try:
            eng.spy_trend_gate._cache = {"ts": 0, "data": None}
            allowed, detail = eng.spy_trend_gate()
            self.assertTrue(allowed)
            self.assertEqual(detail, "gate_off")
        finally:
            tech_mod.fetch_bars = orig

    def test_flags_default_off(self):
        # Code defaults are OFF; the LIVE .env now flips some on (deployed
        # winner config 2026-08-17). Pin env to off explicitly to verify the
        # code default, independent of .env.
        import importlib
        import os as _os
        import dotenv as _dotenv
        _orig_load = _dotenv.load_dotenv
        flag_keys = ("TECH_MOMENTUM_V2", "REGIME_TREND_GATE", "RANK_CONCENTRATION",
                     "EARNINGS_BLACKOUT", "EXIT_CHANDELIER", "EXIT_TIGHTEN")
        saved = {k: _os.environ.get(k) for k in flag_keys}
        for k in flag_keys:
            # set "0" (not pop) + force override=False for the reload window:
            # the modules' load_dotenv(override=True) would otherwise re-read
            # the live .env and override the pinned var. Other .env vars
            # (e.g. RISK_PER_TRADE) still load normally.
            _os.environ[k] = "0"
        try:
            _dotenv.load_dotenv = lambda *a, **k: _orig_load(
                *a, **{**k, "override": False})
            import signals.engine as _e2
            importlib.reload(_e2)
            import execution.orders as _o2
            importlib.reload(_o2)
        finally:
            _dotenv.load_dotenv = _orig_load
            for k, v in saved.items():
                if v is None:
                    _os.environ.pop(k, None)
                else:
                    _os.environ[k] = v
            self.assertFalse(_e2.REGIME_TREND_GATE)
            self.assertFalse(_e2.RANK_CONCENTRATION)
            self.assertFalse(_e2.EARNINGS_BLACKOUT)
            self.assertFalse(_o2.EXIT_CHANDELIER)
            self.assertFalse(_o2.EXIT_TIGHTEN)


class TestChandelierAndTighten(unittest.TestCase):
    def setUp(self):
        self.tech, self.eng, self.orders = _reload(EXIT_CHANDELIER="0", EXIT_TIGHTEN="0")

    def _patch_daily(self, df):
        import signals.technical as tech_mod
        orig = tech_mod.fetch_bars_daily
        tech_mod.fetch_bars_daily = lambda t, days=60: df
        return orig

    def test_chandelier_levels(self):
        o = self.orders
        orig = self._patch_daily(_daily_df())
        try:
            trail, peak = o._chandelier_levels("TEST", entry_price=110.0)
            hi = _daily_df()["high"].tail(22).max()
            self.assertGreater(peak, 0.40)
            self.assertGreater(trail, 100)
            self.assertLess(trail, hi)
        finally:
            import signals.technical as tech_mod
            tech_mod.fetch_bars_daily = orig

    def test_chandelier_activation_uses_peak_not_current(self):
        # entry 110 in a series ending ~158: peak +45% ≥ 5% activation,
        # regardless of what CURRENT plpc is (the v1 trail's blind spot)
        o = self.orders
        orig = self._patch_daily(_daily_df())
        try:
            trail, peak = o._chandelier_levels("TEST", entry_price=110.0)
            self.assertGreaterEqual(peak, o.CHAN_MIN_GAIN)
        finally:
            import signals.technical as tech_mod
            tech_mod.fetch_bars_daily = orig

    def test_chandelier_no_bars_is_permissive_keep(self):
        o = self.orders
        orig = self._patch_daily(pd.DataFrame())
        try:
            trail, peak = o._chandelier_levels("TEST", entry_price=110.0)
            self.assertIsNone(trail)
            self.assertIsNone(peak)
        finally:
            import signals.technical as tech_mod
            tech_mod.fetch_bars_daily = orig

    def test_tp_stretched_when_chandelier_on(self):
        # sequential asserts (reload mutates the same module object)
        _, _, o1 = _reload(EXIT_CHANDELIER="0")
        self.assertFalse(o1.EXIT_CHANDELIER)
        self.assertEqual(o1.ATR_TARGET_MULTIPLIER, 6.0)
        _, _, o2 = _reload(EXIT_CHANDELIER="1")
        self.assertTrue(o2.EXIT_CHANDELIER)
        self.assertEqual(o2.ATR_TARGET_MULTIPLIER, o2.CHAN_TP_MULT)
        self.assertEqual(o2.ATR_TARGET_MULTIPLIER, 12.0)

    def test_vol_multiplier_halves_in_high_vol(self):
        import numpy as np
        idx = pd.date_range(end=datetime(2026, 8, 14), periods=80, freq="B")
        rng = np.random.default_rng(7)
        closes = 200 * np.cumprod(1 + rng.normal(0, 0.03, 80))  # ~48% ann
        df = pd.DataFrame({"close": closes}, index=idx)
        _, _, o = _reload(EXIT_TIGHTEN="1")
        orig = self._patch_daily(df)
        try:
            o._market_vol_multiplier._cache = {"ts": 0, "data": None}
            self.assertEqual(o._market_vol_multiplier(), 0.5)
        finally:
            import signals.technical as tech_mod
            tech_mod.fetch_bars_daily = orig

    def test_vol_multiplier_1x_in_calm(self):
        import numpy as np
        idx = pd.date_range(end=datetime(2026, 8, 14), periods=80, freq="B")
        rng = np.random.default_rng(7)
        closes = 200 * np.cumprod(1 + rng.normal(0, 0.005, 80))  # ~8% ann
        df = pd.DataFrame({"close": closes}, index=idx)
        _, _, o = _reload(EXIT_TIGHTEN="1")
        orig = self._patch_daily(df)
        try:
            o._market_vol_multiplier._cache = {"ts": 0, "data": None}
            self.assertEqual(o._market_vol_multiplier(), 1.0)
        finally:
            import signals.technical as tech_mod
            tech_mod.fetch_bars_daily = orig

    def test_position_size_scales_with_vol(self):
        from unittest.mock import patch as _patch
        _, _, o = _reload(EXIT_TIGHTEN="1")
        # fresh cache entry (ts=now → valid for an hour)
        o._market_vol_multiplier._cache = {"ts": _time.time(), "data": 0.5}
        with _patch("signals.macro.get_macro_risk_adjustment", return_value=1.0):
            s = o.calc_position_size(entry_price=100.0, atr=2.0, account_equity=100_000.0)
        # base: 100k×0.05/(3×2)=833 shares; vol×0.5 → 416
        self.assertEqual(s["shares"], 416)
        self.assertEqual(s.get("vol_multiplier"), 0.5)

    def test_position_size_unscaled_when_flag_off(self):
        from unittest.mock import patch as _patch
        _, _, o = _reload(EXIT_TIGHTEN="0")
        o._market_vol_multiplier._cache = {"ts": _time.time(), "data": 0.5}
        with _patch("signals.macro.get_macro_risk_adjustment", return_value=1.0):
            s = o.calc_position_size(entry_price=100.0, atr=2.0, account_equity=100_000.0)
        self.assertEqual(s["shares"], 833)  # flag off → multiplier ignored

    def test_thesis_floor_decision_table(self):
        # flag on: −12%..−18% thesis-intact → skip; ≤ −18% → forced exit
        _, _, o = _reload(EXIT_TIGHTEN="1")
        for pnl_pct, should_force in ((-13.0, False), (-17.9, False), (-18.0, True), (-25.0, True)):
            forced = o.EXIT_TIGHTEN and pnl_pct / 100.0 <= o.EXIT_HARD_FLOOR
            self.assertEqual(forced, should_force, f"pnl={pnl_pct}%")
        # flag off: never forced
        _, _, o0 = _reload(EXIT_TIGHTEN="0")
        self.assertFalse(o0.EXIT_TIGHTEN and -25.0 / 100.0 <= o0.EXIT_HARD_FLOOR)


if __name__ == "__main__":
    unittest.main(verbosity=2)
