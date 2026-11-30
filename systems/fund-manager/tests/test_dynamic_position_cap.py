"""Dynamic (macro-aware) single-name position cap — signals/macro.py.

Covers: regime scaling, pre-event tighten, floor, permissive-on-failure.
"""
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _event(name, impact, hours_until):
    return SimpleNamespace(name=name, impact=impact, hours_until=hours_until)


class TestDynamicPositionCap(unittest.TestCase):
    def setUp(self):
        os.environ["MAX_POSITION_PCT"] = "8.0"
        from signals.macro import dynamic_position_cap
        self.cap = dynamic_position_cap

    def test_regime_scales_cap(self):
        import signals.macro as m
        with patch.object(m, "get_macro_risk_adjustment", return_value=0.5), \
             patch("macro.events.get_upcoming_events", return_value=[]):
            cap, _ = m.dynamic_position_cap()
            self.assertEqual(cap, 4.0)  # 8% x 0.5

    def test_pre_event_tightens(self):
        import signals.macro as m
        with patch.object(m, "get_macro_risk_adjustment", return_value=1.0), \
             patch("macro.events.get_upcoming_events",
                   return_value=[_event("NFP", "high", 19.5)]):
            cap, detail = m.dynamic_position_cap()
            self.assertEqual(cap, 6.4)  # 8% x 0.8
            self.assertIn("NFP", detail)

    def test_low_impact_event_ignored(self):
        import signals.macro as m
        with patch.object(m, "get_macro_risk_adjustment", return_value=1.0), \
             patch("macro.events.get_upcoming_events",
                   return_value=[_event("API", "low", 5.0)]):
            cap, _ = m.dynamic_position_cap()
            self.assertEqual(cap, 8.0)

    def test_floor_holds(self):
        import signals.macro as m
        with patch.object(m, "get_macro_risk_adjustment", return_value=0.5), \
             patch("macro.events.get_upcoming_events",
                   return_value=[_event("FOMC", "high", 2.0)]):
            with patch.dict(os.environ, {"MAX_POSITION_PCT": "2.0"}):
                cap, _ = m.dynamic_position_cap()
                self.assertGreaterEqual(cap, 2.0)  # 2x0.5x0.8=0.8 -> floor 2.0

    def test_failure_is_permissive(self):
        import signals.macro as m
        # regime fn never raises by design (internal catch -> 1.0); fail the event leg
        with patch.object(m, "get_macro_risk_adjustment", return_value=1.0), \
             patch("macro.events.get_upcoming_events", side_effect=Exception("nope")):
            cap, _ = m.dynamic_position_cap()
            self.assertEqual(cap, 8.0)


if __name__ == "__main__":
    unittest.main()
