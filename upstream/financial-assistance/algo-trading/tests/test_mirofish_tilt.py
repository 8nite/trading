"""Tests for the reduce-only MiroFish score tilt. No live network."""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from signals import mirofish_tilt as mt


def _rec(session="2026-11-06", prob=0.40, exp=-15):
    digest = "a" * 64
    return {
        "status": "ok", "run_id": "r1", "dashboard_delivered": True,
        "validation_errors": [],
        "forecast": {
            "schema_version": "fm-mirofish-forecast/v1", "target": "SPY",
            "forecast_id": "f1", "run_id": "r1", "session_date": session,
            "input_snapshot_sha256": digest,
            "horizons": {"t1": {"prob_up": prob, "expected_return_bps": exp},
                           "t5": {}, "t20": {}},
        },
        "snapshot": {"sha256": digest, "session_date": session},
    }


def _write(recs):
    fd, path = tempfile.mkstemp(suffix=".jsonl")
    with os.fdopen(fd, "w") as f:
        for r in recs:
            f.write(json.dumps(r) + "\n")
    return path


def _eval(path, open_dates, now):
    with patch.dict(os.environ, {"FM_MIROFISH_TILT_ENABLED": "1",
                                 "FM_MIROFISH_FORECAST_PATH": path,
                                 "ALPACA_BASE_URL": "https://paper-api.alpaca.markets"}), \
         patch.object(mt, "exchange_open_dates", return_value=open_dates), \
         patch.object(mt, "ny_now", return_value=now):
        return mt.evaluate_mirofish_tilt()


class TestTiltPure(unittest.TestCase):
    def test_bearish_gives_negative_tilt(self):
        tilt, reason = mt.tilt_from_t1(0.40, -15)
        self.assertEqual(tilt, -0.004)
        self.assertEqual(reason, "bearish_tilt")

    def test_bearish_floor_at_max(self):
        tilt, _ = mt.tilt_from_t1(0.0, -500)
        self.assertEqual(tilt, -0.02)

    def test_direct_cap_is_hard_limited_to_two_percent(self):
        tilt, _ = mt.tilt_from_t1(0.0, -500, max_tilt=0.50, slope=1.0)
        self.assertEqual(tilt, -0.02)

    def test_bullish_is_neutral(self):
        for p, e in ((0.60, 20), (0.40, 10), (0.60, -5), (0.50, -1)):
            tilt, reason = mt.tilt_from_t1(p, e)
            self.assertEqual(tilt, 0.0, (p, e))
            self.assertIn(reason, ("not_bearish",))

    def test_garbage_is_neutral(self):
        for p, e in (("x", 1), (0.4, "y"), (float("nan"), -5),
                     (float("inf"), -5), (9.0, -5)):
            self.assertEqual(mt.tilt_from_t1(p, e)[0], 0.0)

    def test_invalid_cap_is_zero(self):
        for cap in ("bad", float("nan"), float("inf"), 0.0, -1.0):
            self.assertEqual(mt.tilt_from_t1(0.4, -10, max_tilt=cap)[0], 0.0)


class TestConfig(unittest.TestCase):
    def test_env_cap_and_invalid_values(self):
        cases = (("0.50", 0.02, True), ("-0.01", 0.01, True),
                 ("nan", 0.0, False), ("inf", 0.0, False),
                 ("bad", 0.0, False), ("0", 0.0, False))
        for raw, expected, valid in cases:
            with self.subTest(raw=raw), patch.dict(os.environ, {"FM_MIROFISH_TILT_MAX": raw}):
                cfg = mt._tilt_cfg()
            self.assertEqual(cfg["max_tilt"], expected)
            self.assertEqual(cfg["cap_valid"], valid)


class TestEvaluate(unittest.TestCase):
    def test_disabled_by_default(self):
        with patch.dict(os.environ, {"FM_MIROFISH_TILT_ENABLED": "0"}):
            tilt, attr = mt.evaluate_mirofish_tilt()
        self.assertEqual(tilt, 0.0)
        self.assertEqual(attr["reason"], "mirofish_tilt_disabled")

    def test_live_mode_stays_off(self):
        with patch.dict(os.environ, {"FM_MIROFISH_TILT_ENABLED": "1",
                                     "ALPACA_BASE_URL": "https://api.alpaca.markets"}):
            tilt, attr = mt.evaluate_mirofish_tilt()
        self.assertEqual(tilt, 0.0)
        self.assertEqual(attr["reason"], "paper_only")

    def test_missing_file_is_closed(self):
        with patch.dict(os.environ, {"FM_MIROFISH_TILT_ENABLED": "1",
                                     "FM_MIROFISH_FORECAST_PATH": "/nonexistent/x.jsonl",
                                     "ALPACA_BASE_URL": "https://paper-api.alpaca.markets"}):
            tilt, attr = mt.evaluate_mirofish_tilt()
        self.assertEqual((tilt, attr["status"]), (0.0, "closed"))

    def test_fresh_bearish_applies_on_exact_next_open_session(self):
        path = _write([_rec(session="2026-11-06")])
        try:
            tilt, attr = _eval(
                path, {"2026-11-06", "2026-11-09"},
                datetime(2026, 11, 9, 10, 0, tzinfo=ZoneInfo("America/New_York")))
        finally:
            os.unlink(path)
        self.assertEqual(tilt, -0.004)
        self.assertEqual(attr["status"], "applied")

    def test_thursday_holiday_is_not_the_next_weekday(self):
        path = _write([_rec(session="2026-11-25")])
        try:
            tilt, attr = _eval(
                path, {"2026-11-25", "2026-11-27"},
                datetime(2026, 11, 26, 10, 0, tzinfo=ZoneInfo("America/New_York")))
        finally:
            os.unlink(path)
        self.assertEqual((tilt, attr["reason"]), (0.0, "stale_forecast"))
        self.assertEqual(attr["expected_session"], "2026-11-27")

    def test_forecast_session_must_be_open(self):
        path = _write([_rec(session="2026-11-26")])
        try:
            tilt, attr = _eval(
                path, {"2026-11-25", "2026-11-27"},
                datetime(2026, 11, 27, 10, 0, tzinfo=ZoneInfo("America/New_York")))
        finally:
            os.unlink(path)
        self.assertEqual((tilt, attr["reason"]), (0.0, "stale_forecast"))
        self.assertFalse(attr["forecast_session_open"])

    def test_calendar_unavailable_fails_neutral_without_weekday_guess(self):
        path = _write([_rec(session="2026-11-06")])
        try:
            tilt, attr = _eval(
                path, None,
                datetime(2026, 11, 9, 10, 0, tzinfo=ZoneInfo("America/New_York")))
        finally:
            os.unlink(path)
        self.assertEqual((tilt, attr["reason"]), (0.0, "calendar_unavailable"))

    def test_stale_forecast_is_closed(self):
        path = _write([_rec(session="2020-01-02")])
        try:
            tilt, attr = _eval(
                path, {"2026-11-06", "2026-11-09"},
                datetime(2026, 11, 9, 10, 0, tzinfo=ZoneInfo("America/New_York")))
        finally:
            os.unlink(path)
        self.assertEqual((tilt, attr["reason"]), (0.0, "stale_forecast"))

    def test_undelivered_record_ignored(self):
        rec = _rec()
        rec["dashboard_delivered"] = False
        path = _write([rec])
        try:
            with patch.dict(os.environ, {"FM_MIROFISH_TILT_ENABLED": "1",
                                         "FM_MIROFISH_FORECAST_PATH": path,
                                         "ALPACA_BASE_URL": "https://paper-api.alpaca.markets"}):
                tilt, attr = mt.evaluate_mirofish_tilt()
        finally:
            os.unlink(path)
        self.assertEqual((tilt, attr["reason"]), (0.0, "no_valid_forecast"))

    def test_invalid_env_cap_is_neutral_even_with_valid_forecast(self):
        path = _write([_rec()])
        try:
            with patch.dict(os.environ, {"FM_MIROFISH_TILT_ENABLED": "1",
                                         "FM_MIROFISH_TILT_MAX": "nan",
                                         "FM_MIROFISH_FORECAST_PATH": path,
                                         "ALPACA_BASE_URL": "https://paper-api.alpaca.markets"}):
                tilt, attr = mt.evaluate_mirofish_tilt()
        finally:
            os.unlink(path)
        self.assertEqual((tilt, attr["reason"]), (0.0, "invalid_tilt_cap"))

    def test_next_session_never_falls_back(self):
        self.assertIsNone(mt.next_open_session("2026-11-06", None))
        self.assertEqual(mt.next_open_session("2026-11-06", {"2026-11-09"}), "2026-11-09")


if __name__ == "__main__":
    unittest.main()
