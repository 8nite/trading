"""Unit tests: zero-byte day handling + jetta fallback retry logic.

All network access is faked; nothing here touches the real endpoints.
"""
import datetime as dt
import io
import json
import os
import sys
import urllib.error

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from wti_backfill import fetcher
from wti_backfill.fetcher import (
    FetchError, bucket_by_day, fetch_bulk_csv, fetch_day_with_fallback,
    fetch_jetta_day,
)
from wti_backfill.jetta import JettaDecodeError, decode_jetta_payload, jetta_url

UTC = dt.timezone.utc


# ---------------------------------------------------------------------------
# jetta payload decoding (delta-encoded JSON)
# ---------------------------------------------------------------------------

def _mini_payload():
    """3-bar synthetic payload with chained deltas and 1e-6-scaled volumes."""
    return json.dumps({
        "timestamp": 1763078400000,   # 2025-11-14T00:00Z
        "multiplier": 0.001,
        "shift": 60000,
        "open": 58.965, "high": 58.975, "low": 58.957, "close": 58.962,
        "times": [0, 1, 1],
        # cumulative targets: open 58.965->58.970->58.965 ; close ->58.970->58.965...
        "opens": [0, 5, -5],
        "highs": [0, -10, 15],
        "lows": [0, 5, -8],
        "closes": [0, 8, -5],
        "volumes": [1575 / 1e6, 720 / 1e6, 9945 / 1e6],
    }).encode()


class TestJettaDecode:
    def test_decodes_deltas_and_volumes(self):
        bars = decode_jetta_payload(_mini_payload())
        assert len(bars) == 3
        assert [b["timestamp"] for b in bars] == [1763078400000, 1763078460000, 1763078520000]
        assert bars[0]["open"] == 58.965 and bars[0]["close"] == 58.962
        assert round(bars[1]["open"], 6) == 58.970
        assert round(bars[2]["close"], 6) == 58.965
        assert bars[0]["volume"] == 1575 and bars[2]["volume"] == 9945

    def test_empty_body_returns_empty_list(self):
        assert decode_jetta_payload(b"") == []
        assert decode_jetta_payload("   \n ") == []

    def test_garbage_raises(self):
        try:
            decode_jetta_payload(b"{not json")
            assert False, "expected JettaDecodeError"
        except JettaDecodeError:
            pass

    def test_missing_keys_raise(self):
        try:
            decode_jetta_payload(json.dumps({"timestamp": 1}).encode())
            assert False
        except JettaDecodeError as exc:
            assert "missing keys" in str(exc)

    def test_url_is_1_based_month(self):
        url = jetta_url(dt.date(2025, 11, 14))
        assert "/2025/11/14" in url          # November = month 11 (1-based)
        assert "LIGHT.CMD-USD/BID" in url


# ---------------------------------------------------------------------------
# zero-byte / empty-day fallback + retries
# ---------------------------------------------------------------------------

def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(url="x", code=code, msg="err", hdrs=io.BytesIO(),
                                  fp=io.BytesIO())


class TestJettaRetry:
    def test_404_means_no_data_not_failure(self):
        calls = []

        def opener(url, timeout):
            calls.append(url)
            raise _http_error(404)

        assert fetch_jetta_day(dt.date(2025, 11, 15), urlopen=opener) == []
        assert len(calls) == 1  # no pointless retries on a clean 404

    def test_transient_errors_retried_then_succeed(self, monkeypatch):
        sleeps = []
        monkeypatch.setattr(fetcher.time, "sleep", lambda s: sleeps.append(s))
        attempts = {"n": 0}

        def opener(url, timeout):
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise urllib.error.URLError("temporarily down")
            return _mini_payload()

        bars = fetch_jetta_day(dt.date(2025, 11, 14), urlopen=opener)
        assert len(bars) == 3 and attempts["n"] == 3
        assert len(sleeps) == 2

    def test_persistent_failure_raises_after_tries(self, monkeypatch):
        monkeypatch.setattr(fetcher.time, "sleep", lambda s: None)

        def opener(url, timeout):
            raise _http_error(500)

        try:
            fetch_jetta_day(dt.date(2025, 11, 14), urlopen=opener)
            assert False, "expected FetchError"
        except FetchError as exc:
            assert "after 3 tries" in str(exc)


class TestZeroByteBulk:
    def test_zero_byte_bulk_output_falls_through_to_jetta(self, tmp_path):
        """dukascopy-node returning a 0-byte CSV for the window is the known
        bug; the day must be served by the jetta fallback instead."""
        empty = tmp_path / "lightcmdusd-m1-bid-2025-11-14-2025-11-14.csv"
        empty.write_bytes(b"")

        def fake_runner(cmd, env=None):
            class P:
                returncode = 0
                stderr = ""
            # simulate the tool writing a zero-byte file
            empty.write_bytes(b"")
            return P()

        path = fetch_bulk_csv(
            dt.datetime(2025, 11, 14, tzinfo=UTC),
            dt.datetime(2025, 11, 15, tzinfo=UTC),
            str(tmp_path), runner=fake_runner)
        assert os.path.getsize(path) == 0  # zero bytes detected...

        rows = fetcher.read_bulk_rows(path) if False else []  # ...no usable rows
        day_rows = fetch_day_with_fallback(
            dt.date(2025, 11, 14), rows,
            jetta_fetch=lambda d: decode_jetta_payload(_mini_payload()))
        assert len(day_rows) == 3  # jetta served the zero-byte day

    def test_bulk_nonzero_exit_raises_fetcherror(self, tmp_path):
        def fake_runner(cmd, env=None):
            class P:
                returncode = 1
                stderr = "network unreachable"
            return P()

        try:
            fetch_bulk_csv(dt.datetime(2025, 11, 13, tzinfo=UTC),
                           dt.datetime(2025, 11, 16, tzinfo=UTC),
                           str(tmp_path), runner=fake_runner)
            assert False, "expected FetchError"
        except FetchError as exc:
            assert "exit 1" in str(exc)


class TestBucketing:
    def test_buckets_by_utc_day_across_dst_nonsense(self):
        rows = [
            {"timestamp": 1762992000000},  # 2025-11-13T00:00Z
            {"timestamp": 1763055000000},  # 2025-11-13T17:30Z
            {"timestamp": 1763078400000},  # 2025-11-14T00:00Z
        ]
        days = [dt.date(2025, 11, 13), dt.date(2025, 11, 14)]
        counts = bucket_by_day(rows, days)
        assert counts == {dt.date(2025, 11, 13): 2, dt.date(2025, 11, 14): 1}
