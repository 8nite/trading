"""Core decision-quote adapter tests (fm2-core-alpaca-quote-adapter).

Pins the VAL-CORE-003 market-data seam: the SPY decision quote comes from the
cached alpaca-py StockHistoricalDataClient factory (get_stock_latest_quote,
IEX) — never the TradingClient — and normalizes dict['SPY'] bid/ask/aware
timestamp with NO synthetic fallbacks. Malformed, naive-timestamped,
nonfinite, nonpositive, crossed, absent, or stale (>60s) quotes degrade to
no-order; a closed-market stale quote never falls back to trade/close/cost
basis. No network, no Mongo, no orders in unit tests.
"""

import math
import os
import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from execution import core_sleeve

NOW = datetime(2026, 8, 29, 14, 30, tzinfo=timezone.utc)  # Saturday UTC (market closed)
FRESH_TS = NOW - timedelta(seconds=10)


class _FakeQuote:
    """Shape-compatible stand-in for alpaca.data.models.quotes.Quote."""

    def __init__(self, bid_price=499.0, ask_price=501.0, timestamp=None):
        self.bid_price = bid_price
        self.ask_price = ask_price
        self.timestamp = timestamp or FRESH_TS
        self.symbol = "SPY"


class _RecordingDataClient:
    """Records the StockLatestQuoteRequest; returns a canned dict['SPY']."""

    def __init__(self, response):
        self.response = response
        self.requests = []

    def get_stock_latest_quote(self, request_params):
        from alpaca.data.requests import StockLatestQuoteRequest

        assert isinstance(request_params, StockLatestQuoteRequest)
        self.requests.append(request_params)
        return self.response


def _patched_data_client(response):
    return patch("execution.orders._get_data_client",
                 return_value=_RecordingDataClient(response))


# ── Request: market-data factory, SPY IEX, never TradingClient ─────────────

def test_fetch_uses_cached_data_client_with_spy_iex_request():
    response = {"SPY": _FakeQuote()}
    with _patched_data_client(response) as factory_mock, \
         patch.object(core_sleeve, "_get_broker",
                      side_effect=AssertionError("TradingClient consulted for quote")):
        bid, ask, ts = core_sleeve.fetch_spy_nbbo()
    recording = factory_mock.return_value  # the canned _RecordingDataClient
    assert len(recording.requests) == 1
    req = recording.requests[0]
    assert req.symbol_or_symbols == "SPY"
    assert str(req.feed).lower().endswith("iex")
    assert (bid, ask, ts) == (499.0, 501.0, FRESH_TS)


def test_fetch_normalizes_quote_model_fields_without_fallbacks():
    ts = NOW - timedelta(seconds=5)
    response = {"SPY": _FakeQuote(bid_price=600.25, ask_price=600.75, timestamp=ts)}
    with _patched_data_client(response):
        bid, ask, got_ts = core_sleeve.fetch_spy_nbbo()
    assert bid == 600.25 and ask == 600.75 and got_ts is ts  # exact passthrough


# ── Negative: malformed/absent/naive/nonfinite degrade to no-order ─────────

def test_missing_symbol_degrades_without_fallback():
    with _patched_data_client({}):  # response dict without 'SPY'
        with patch.object(core_sleeve, "_get_broker",
                          side_effect=AssertionError("TradingClient consulted")):
            q = core_sleeve.capture_decision_quote(now=NOW)
    assert q["ok"] is False
    assert q["reason"] == "quote_unavailable"
    assert "mid" not in q and "bid" not in q  # no fallback price materialized


def test_naive_timestamp_degrades_and_is_never_localized():
    naive = (NOW - timedelta(seconds=10)).replace(tzinfo=None)
    with patch.object(core_sleeve, "fetch_spy_nbbo", return_value=(499.0, 501.0, naive)):
        q = core_sleeve.capture_decision_quote(now=NOW)
    assert q["ok"] is False
    assert q["reason"] == "quote_timestamp_invalid"


def test_nonfinite_bid_or_ask_degrades():
    for bid, ask in ((float("nan"), 501.0), (499.0, float("inf"))):
        core_sleeve.reset_decision_quote()
        with patch.object(core_sleeve, "fetch_spy_nbbo", return_value=(bid, ask, FRESH_TS)):
            q = core_sleeve.capture_decision_quote(now=NOW)
        assert q["ok"] is False, (bid, ask)
        assert q["reason"] == "quote_nonfinite", (bid, ask)
    core_sleeve.reset_decision_quote()


def test_stale_quote_beyond_60s_degrades():
    stale_ts = NOW - timedelta(seconds=61)
    with patch.object(core_sleeve, "fetch_spy_nbbo", return_value=(499.0, 501.0, stale_ts)):
        q = core_sleeve.capture_decision_quote(now=NOW)
    assert q["ok"] is False and q["reason"] == "quote_stale"
    assert "mid" not in q  # closed-market stale quote: no trade/close/cost-basis fallback


def test_crossed_and_nonpositive_still_degrade():
    for bid, ask, reason in ((501.0, 499.0, "quote_crossed"), (0.0, 501.0, "quote_nonpositive")):
        core_sleeve.reset_decision_quote()
        with patch.object(core_sleeve, "fetch_spy_nbbo", return_value=(bid, ask, FRESH_TS)):
            q = core_sleeve.capture_decision_quote(now=NOW)
        assert q["ok"] is False and q["reason"] == reason, (bid, ask)
    core_sleeve.reset_decision_quote()
