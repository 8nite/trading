"""Read-only live-shape smoke for the SPY decision-quote adapter.

Runs ONLY with FM_LIVE_QUOTE_SMOKE=1 (environment-gated so the strict unit
suite stays hermetic): ONE real alpaca-py 0.43.2 IEX latest-quote read for
SPY through the cached StockHistoricalDataClient factory. Proves the installed
SDK response shape — dict['SPY'] with finite positive bid/ask and an aware
datetime — and, when the market is closed/stale, that the adapter rejects the
stale quote (never a trade/close/cost-basis fallback). Read-only: no orders,
no Mongo writes, no credentials printed.
"""

import math
import os
import sys
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from execution import core_sleeve

pytestmark = pytest.mark.skipif(
    os.getenv("FM_LIVE_QUOTE_SMOKE") != "1",
    reason="live SDK smoke is env-gated (FM_LIVE_QUOTE_SMOKE=1)")


def test_live_spy_quote_shape_and_freshness():
    from alpaca.data.enums import DataFeed
    from alpaca.data.models.quotes import Quote
    from alpaca.data.requests import StockLatestQuoteRequest

    from execution.orders import _get_data_client

    resp = _get_data_client().get_stock_latest_quote(
        StockLatestQuoteRequest(symbol_or_symbols="SPY", feed=DataFeed.IEX))
    assert isinstance(resp, dict), type(resp)
    assert "SPY" in resp, sorted(resp)
    q = resp["SPY"]
    assert isinstance(q, Quote)
    bid, ask = float(q.bid_price), float(q.ask_price)
    assert math.isfinite(bid) and bid > 0, q
    assert math.isfinite(ask) and ask > 0, q
    assert isinstance(q.timestamp, datetime), q
    assert q.timestamp.tzinfo is not None and q.timestamp.tzinfo.utcoffset(q.timestamp) is not None

    # End-to-end adapter decision on live data (one extra read-only quote call).
    age = (datetime.now(timezone.utc) - q.timestamp).total_seconds()
    with patch.object(core_sleeve, "_get_broker",
                      side_effect=AssertionError("TradingClient consulted")):
        capture = core_sleeve.capture_decision_quote()
    if age <= 60:  # market open / fresh IEX quote: adapter accepts it
        assert capture["ok"] is True, capture
        assert capture["bid"] > 0 and capture["ask"] >= capture["bid"], capture
        assert isinstance(capture["as_of"], datetime) and capture["as_of"].tzinfo is not None
    else:  # market closed: freshness rejection, no synthetic fallback price
        assert capture["ok"] is False, capture
        assert capture["reason"] == "quote_stale", capture
        assert "mid" not in capture and "bid" not in capture, capture
    core_sleeve.reset_decision_quote()
