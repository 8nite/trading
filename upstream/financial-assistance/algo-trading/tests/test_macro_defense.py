"""Regime cash buffer + auto SPY hedge.

Cash buffer: buys blocked when FM deployed capital breaches the regime
minimum-cash reserve. Hedge: SPY short sized to book beta on bad regimes.
"""
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _ledger_row(ticker, qty, price, sleeve="satellite"):
    return {"ticker": ticker, "qty": qty, "avg_entry_price": price,
            "sleeve": sleeve, "status": "OPEN"}


class TestCashBuffer(unittest.TestCase):
    def _check(self, regime, rows, equity=100000.0):
        import execution.risk as r
        with patch("signals.macro.get_macro_signal",
                   return_value=SimpleNamespace(regime=regime)), \
             patch.object(r, "get_collection") as gc:
            gc.return_value.find.return_value = rows
            return r.check_cash_buffer({"equity": equity})

    def test_recession_blocks_at_60_deployed(self):
        # min_cash 50% -> max deployed 50%; 60k/100k breaches
        ok, msg = self._check("RECESSION", [_ledger_row("AAA", 600, 100.0)])
        self.assertFalse(ok)
        self.assertIn("cash_buffer", msg)

    def test_expansion_passes_at_70_deployed(self):
        # min_cash 20% -> max deployed 80%
        ok, _ = self._check("EXPANSION", [_ledger_row("AAA", 700, 100.0)])
        self.assertTrue(ok)

    def test_current_book_passes_transition(self):
        # live book ~$51k of ~$99k = ~52% < 70% max in TRANSITION
        ok, _ = self._check("TRANSITION", [_ledger_row("BOOK", 510, 100.0)],
                            equity=99000.0)
        self.assertTrue(ok)

    def test_core_sleeve_excluded(self):
        rows = [_ledger_row("SPY", 400, 100.0, sleeve="core"),
                _ledger_row("AAA", 100, 100.0)]
        ok, _ = self._check("RECESSION", rows)  # 10% satellite only
        self.assertTrue(ok)

    def test_ledger_outage_is_permissive_like_sibling_checks(self):
        import execution.risk as r
        with patch("signals.macro.get_macro_signal",
                   return_value=SimpleNamespace(regime="EXPANSION")), \
             patch.object(r, "get_collection", side_effect=Exception("db down")):
            ok, msg = r.check_cash_buffer({"equity": 100000.0})
            self.assertTrue(ok)
            self.assertIn("ledger_unavailable_assumed_empty", msg)


class TestMaintainHedge(unittest.TestCase):
    def _run(self, regime, spy_qty=0.0, rec_shares=0):
        import execution.orders as o
        client = MagicMock()
        client.get_all_positions.return_value = [
            SimpleNamespace(symbol="AAA", qty=10.0, market_value=5000.0,
                            current_price=100.0)]
        if spy_qty == 0.0:
            client.get_open_position.side_effect = Exception("no position")
        else:
            client.get_open_position.return_value = SimpleNamespace(qty=spy_qty)
        rec = SimpleNamespace(legs=[SimpleNamespace(shares=rec_shares)])
        with patch.object(o, "get_trading_client", return_value=client), \
             patch.object(o, "_fm_tracked_symbols", return_value={"AAA"}), \
             patch("signals.macro.get_macro_signal",
                   return_value=SimpleNamespace(regime=regime)), \
             patch("risk.hedge.compute_betas"), \
             patch("risk.hedge.compute_spy_short_hedge", return_value=rec), \
             patch("db.mongo.get_collection") as gc:
            gc.return_value.insert_one.return_value = None
            out = o.maintain_hedge()
        return out, client

    def test_good_regime_no_position_noop(self):
        out, client = self._run("TRANSITION")
        self.assertEqual(out["status"], "noop")
        client.submit_order.assert_not_called()

    def test_good_regime_covers_existing_short(self):
        out, client = self._run("EXPANSION", spy_qty=-10.0)
        self.assertEqual(out["status"], "submitted")
        self.assertEqual(out["action"], "HEDGE_COVER")
        req = client.submit_order.call_args[0][0]
        self.assertEqual(int(req.qty), 10)

    def test_recession_opens_short(self):
        out, client = self._run("RECESSION", spy_qty=0.0, rec_shares=31)
        self.assertEqual(out["status"], "submitted")
        self.assertEqual(out["action"], "HEDGE_SHORT")
        req = client.submit_order.call_args[0][0]
        self.assertEqual(int(req.qty), 31)

    def test_net_long_spy_skipped(self):
        out, client = self._run("RECESSION", spy_qty=50.0, rec_shares=31)
        self.assertEqual(out["status"], "skipped")
        client.submit_order.assert_not_called()


class TestFuturesMigration(unittest.TestCase):
    def _signal(self, notional, es_price=7749.75):
        import execution.orders as o
        import pandas as pd
        hist = pd.DataFrame({"Close": [es_price]})
        with patch("yfinance.Ticker") as t:
            t.return_value.history.return_value = hist
            return o._futures_migration_signal(notional)

    def test_small_book_no_signal(self):
        self.assertIsNone(self._signal(23968.0))  # today's full hedge

    def test_big_book_signals(self):
        msg = self._signal(45000.0)
        self.assertIsNotNone(msg)
        self.assertIn("MES", msg)


if __name__ == "__main__":
    unittest.main()
