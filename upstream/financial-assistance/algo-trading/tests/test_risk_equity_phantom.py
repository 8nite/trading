"""Regression tests for the FM equity-phantom guard and debate drawdown units.

Context: the documented 2026-07-07 EOD risk_snapshot (equity 47036.78 on a
~$100k account) corrupted the debate prompt as "drawdown 5346%" and inflated
max_dd_pct. Dashboard already guards it (lib/fm-guards.ts); these cover the
Python side.

Run: .venv/bin/python -m pytest tests/test_risk_equity_phantom.py
"""

import os
import sys
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


class TestIsolatedEquityPhantom(unittest.TestCase):
    def test_isolated_dip_dropped_and_sustained_crash_kept(self):
        from execution.risk import _drop_isolated_equity_phantoms

        series = [100000.0, 101000.0, 47036.78, 100500.0, 100700.0]
        self.assertEqual(
            _drop_isolated_equity_phantoms(series),
            [100000.0, 101000.0, 100500.0, 100700.0],
        )
        crash = [100000.0, 48000.0, 47500.0, 47000.0, 47100.0]
        self.assertEqual(_drop_isolated_equity_phantoms(crash), crash)


class TestDebateDrawdownUnits(unittest.TestCase):
    def test_percent_value_normalised_to_fraction(self):
        import execution.equity_report as er
        import execution.risk as risk
        import risk.circuit_breakers as cb
        from signals.agents import debate

        fake_report = {"max_drawdown": {"max_dd_pct": 3.54}}
        with patch.object(er, "build_equity_report", return_value=fake_report), \
                patch.object(risk, "load_historical_equities", return_value=[]), \
                patch.object(cb, "get_state", side_effect=RuntimeError("offline")), \
                patch.object(cb, "check_entry_allowed", side_effect=RuntimeError("offline")):
            sh = debate._get_strategy_health()

        self.assertAlmostEqual(sh["max_dd_pct"], 0.0354)
        formatted = debate._format_strategy_health_for_prompt(sh)
        self.assertIn("drawdown=3.5%", formatted)


if __name__ == "__main__":
    unittest.main()
