"""fm2-snapshot-writer-completeness — TDD for risk_snapshots writer quality.

Baseline findings (2026-08-28 baseline report):
- EOD/daily snapshots (write_snapshot, source='eod'/'scheduled') omit
  positions_value entirely (null on read).
- One post-2026-07-23 intraday snapshot had a raw negative positions_value.

Contract (architecture.md §4): every risk_snapshots writer emits
positions_value as a finite non-negative number when positions data is
available, else an explicit null plus positions_value_source /
positions_value_reason. Raw negative values are never written. BSON Date
timestamps and existing snapshot fields stay compatible.
"""

from datetime import datetime, timezone

import execution.risk as risk_mod
import risk.circuit_breakers as cb_mod
from execution.snapshot_quality import (
    capture_positions_value,
    sanitize_positions_value,
)


class _FakeCollection:
    """Minimal Mongo collection stub capturing inserted docs."""

    def __init__(self):
        self.inserted = []

    def insert_one(self, doc):
        self.inserted.append(doc)
        return type("InsertResult", (), {"inserted_id": "fake"})()

    def create_index(self, *args, **kwargs):
        pass


def _acct(long_mv, short_mv=0.0, equity=100_000.0, last_equity=98_000.0):
    return {
        "equity": equity,
        "last_equity": last_equity,
        "buying_power": 50_000.0,
        "portfolio_value": equity,
        "cash": equity - long_mv - short_mv,
        "long_market_value": long_mv,
        "short_market_value": short_mv,
    }


# ── Shared helper ──────────────────────────────────────────────────────


def test_sanitize_accepts_finite_nonnegative():
    value, source, reason = sanitize_positions_value(1234.567)
    assert value == 1234.57 and source == "ok" and reason


def test_sanitize_nulls_unavailable_and_implausible():
    for raw, expected_source in (
        (None, "unavailable"),
        ("abc", "unavailable"),
        (float("nan"), "implausible"),
        (float("inf"), "implausible"),
        (-1000.0, "implausible"),
    ):
        value, source, reason = sanitize_positions_value(raw)
        assert value is None
        assert source == expected_source
        assert reason  # explicit, non-empty


def test_capture_degrades_to_null_on_account_failure():
    def _boom():
        raise RuntimeError("broker down")

    value, source, reason = capture_positions_value(_boom)
    assert value is None and source == "unavailable" and "RuntimeError" in reason


def test_capture_reads_account_shape():
    value, source, _reason = capture_positions_value(lambda: _acct(60_000.0, 5_000.0))
    assert value == 65_000.0 and source == "ok"


# ── Writer 1: intraday + daily (execution/risk.log_portfolio_snapshot) ──


def test_intraday_writer_emits_finite_nonnegative_positions_value(monkeypatch):
    col = _FakeCollection()
    monkeypatch.setattr(risk_mod, "get_account", lambda: _acct(60_000.0, 5_000.0))
    monkeypatch.setattr(risk_mod, "get_collection", lambda name: col)

    risk_mod.log_portfolio_snapshot(source="intraday")

    doc = col.inserted[-1]
    assert doc["positions_value"] == 65_000.0  # finite, non-negative
    assert doc["positions_value_source"] == "ok"
    assert doc["positions_value_reason"]
    assert doc["source"] == "intraday"
    # existing snapshot fields preserved
    for field in ("timestamp", "equity", "buying_power", "day_pnl", "day_pnl_pct"):
        assert field in doc


def test_intraday_writer_never_writes_raw_negative(monkeypatch):
    col = _FakeCollection()
    # shared-account glitch class: long 5,000 + short -6,000 -> raw -1,000
    monkeypatch.setattr(risk_mod, "get_account", lambda: _acct(5_000.0, -6_000.0))
    monkeypatch.setattr(risk_mod, "get_collection", lambda name: col)

    risk_mod.log_portfolio_snapshot(source="intraday")

    doc = col.inserted[-1]
    assert doc["positions_value"] is None
    assert doc["positions_value_source"] == "implausible"
    assert "negative" in doc["positions_value_reason"]


def test_writer_preserves_bson_date_timestamp(monkeypatch):
    col = _FakeCollection()
    monkeypatch.setattr(risk_mod, "get_account", lambda: _acct(1_000.0))
    monkeypatch.setattr(risk_mod, "get_collection", lambda name: col)

    before = datetime.now(timezone.utc)
    risk_mod.log_portfolio_snapshot(source="daily")
    after = datetime.now(timezone.utc)

    doc = col.inserted[-1]
    ts = doc["timestamp"]
    assert isinstance(ts, datetime)  # BSON Date, not an iso string
    assert ts.tzinfo is not None
    assert before <= ts <= after


# ── Writer 2: EOD/daily (risk/circuit_breakers.write_snapshot) ─────────


def test_eod_writer_emits_positions_value(monkeypatch):
    col = _FakeCollection()
    monkeypatch.setattr(risk_mod, "get_account", lambda: _acct(55_000.0))
    monkeypatch.setattr(cb_mod, "_snapshot_collection", lambda: col)

    cb_mod.write_snapshot(equity=100_000.0, daily_pnl=500.0, source="eod")

    doc = col.inserted[-1]
    assert doc["positions_value"] == 55_000.0  # previously omitted entirely
    assert doc["positions_value_source"] == "ok"
    assert doc["source"] == "eod"
    for field in ("timestamp", "equity", "daily_pnl"):
        assert field in doc
    assert isinstance(doc["timestamp"], datetime)


def test_eod_writer_null_with_reason_when_account_unavailable(monkeypatch):
    col = _FakeCollection()

    def _boom():
        raise RuntimeError("broker down")

    monkeypatch.setattr(risk_mod, "get_account", _boom)
    monkeypatch.setattr(cb_mod, "_snapshot_collection", lambda: col)

    cb_mod.write_snapshot(equity=100_000.0, daily_pnl=0.0, source="scheduled")

    doc = col.inserted[-1]
    assert doc["positions_value"] is None  # explicit null, doc still written
    assert doc["positions_value_source"] == "unavailable"
    assert "RuntimeError" in doc["positions_value_reason"]
