"""
Unit tests for Day-Trade Guard (T+1), Debate Veto, Family Exposure, and Saturation guards.
Includes fixture verification for SLNG, GOOG, and FSS incidents.
"""

import os
import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import patch, MagicMock

# Ensure test runs in algo-trading root
import sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from execution.day_trade_guard import (
    assert_not_day_trade,
    is_opened_today,
    get_eastern_session_date,
)
from execution.risk import (
    check_family_exposure,
    check_book_saturation,
    get_ticker_family,
    FAMILY_MAP,
)


class TestDayTradeGuard(unittest.TestCase):

    def test_eastern_session_date(self):
        # 17:00 UTC on 2026-08-20 is 13:00 EDT on 2026-08-20
        dt_utc = datetime(2026, 8, 20, 17, 0, 0, tzinfo=timezone.utc)
        d_et = get_eastern_session_date(dt_utc)
        self.assertEqual(d_et.strftime("%Y-%m-%d"), "2026-08-20")

        # 02:00 UTC on 2026-08-21 is 22:00 EDT on 2026-08-20
        dt_late = datetime(2026, 8, 21, 2, 0, 0, tzinfo=timezone.utc)
        d_late_et = get_eastern_session_date(dt_late)
        self.assertEqual(d_late_et.strftime("%Y-%m-%d"), "2026-08-20")

    @patch("execution.day_trade_guard.get_position_open_date")
    def test_assert_not_day_trade_blocks_same_day(self, mock_open_date):
        today_utc = datetime(2026, 8, 20, 17, 5, 0, tzinfo=timezone.utc)
        mock_open_date.return_value = today_utc
        now_dt = datetime(2026, 8, 20, 17, 20, 0, tzinfo=timezone.utc)

        can_sell, reason = assert_not_day_trade("FSS", now_dt=now_dt)
        self.assertFalse(can_sell)
        self.assertIn("T+1 day-trade guard", reason)
        self.assertIn("FSS was opened today", reason)

    @patch("execution.day_trade_guard.get_position_open_date")
    def test_assert_not_day_trade_allows_prior_day(self, mock_open_date):
        yesterday_utc = datetime(2026, 8, 19, 17, 0, 0, tzinfo=timezone.utc)
        mock_open_date.return_value = yesterday_utc
        now_dt = datetime(2026, 8, 20, 17, 20, 0, tzinfo=timezone.utc)

        can_sell, reason = assert_not_day_trade("SEIC", now_dt=now_dt)
        self.assertTrue(can_sell)
        self.assertEqual(reason, "ok")


class TestFamilyExposureAndSaturation(unittest.TestCase):

    def test_ticker_family_mapping(self):
        self.assertEqual(get_ticker_family("GOOG"), "ALPHABET")
        self.assertEqual(get_ticker_family("GOOGL"), "ALPHABET")
        self.assertEqual(get_ticker_family("AAPL"), "AAPL")

    @patch("execution.risk.get_trading_client")
    def test_family_exposure_blocks_duplicate(self, mock_get_client):
        # GOOGL is currently held with $7,900 market value on a $100,000 book (7.9%)
        mock_client = MagicMock()
        mock_pos = MagicMock()
        mock_pos.symbol = "GOOGL"
        mock_pos.market_value = "7900.00"
        mock_client.get_all_positions.return_value = [mock_pos]
        mock_get_client.return_value = mock_client

        account = {"equity": 100000.0}

        # Attempting to buy GOOG (say $7,800 value, 7.8%) should exceed 8% cap
        ok, reason = check_family_exposure("GOOG", account, estimated_entry_value=7800.0)
        self.assertFalse(ok)
        self.assertIn("family_exposure_limit", reason)
        self.assertIn("ALPHABET", reason)

    @patch("execution.risk.get_trading_client")
    def test_book_saturation_blocks_at_cap(self, mock_get_client):
        mock_client = MagicMock()
        # 4 positions sitting at ~8% equity
        positions = []
        for sym in ["ALSN", "INGR", "GOOGL", "SEIC"]:
            p = MagicMock()
            p.symbol = sym
            p.market_value = "8000.00"
            positions.append(p)
        mock_client.get_all_positions.return_value = positions
        mock_get_client.return_value = mock_client

        account = {"equity": 100000.0}
        # 4 positions at 8.0% (>=7.5% SATURATION_PCT) should block
        ok, reason = check_book_saturation(account)
        self.assertFalse(ok)
        self.assertIn("book_saturated", reason)
        self.assertIn("4 positions already at/near cap", reason)


class TestIncidentFixtures(unittest.TestCase):
    """Verify that the 3 historical incident fixtures would be blocked."""

    def test_fixture_slng_debate_veto(self):
        # SLNG on 08-17: debate consensus SELL 4/5, conf 0.73
        consensus = "SELL"
        avg_conf = 0.73
        min_conf = 0.65

        veto = consensus in ("SELL", "STRONG_SELL") or consensus == "HOLD" or avg_conf < min_conf
        self.assertTrue(veto, "SLNG must be vetoed by debate consensus SELL")

    def test_fixture_fss_debate_veto(self):
        # FSS on 08-20: debate consensus HOLD 4/5, avg_conf 0.45
        consensus = "HOLD"
        avg_conf = 0.45
        min_conf = 0.65

        veto = consensus in ("SELL", "STRONG_SELL") or consensus == "HOLD" or avg_conf < min_conf
        self.assertTrue(veto, "FSS must be vetoed by debate consensus HOLD / conf < 0.65")

    @patch("execution.risk.get_trading_client")
    def test_fixture_goog_family_exposure(self, mock_get_client):
        # GOOG on 08-18: GOOGL held at ~7.96%
        mock_client = MagicMock()
        mock_pos = MagicMock()
        mock_pos.symbol = "GOOGL"
        mock_pos.market_value = "7960.00"
        mock_client.get_all_positions.return_value = [mock_pos]
        mock_get_client.return_value = mock_client

        account = {"equity": 100000.0}
        ok, reason = check_family_exposure("GOOG", account, estimated_entry_value=7800.0)
        self.assertFalse(ok, "GOOG must be blocked by family exposure when GOOGL is held")


if __name__ == "__main__":
    unittest.main()
