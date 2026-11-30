"""Offline contract tests for scripts/regulatory_shadow.py."""
from __future__ import annotations

import importlib.util
import json
import socket
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

SCRIPT = Path(__file__).with_name("regulatory_shadow.py")


def load_module():
    spec = importlib.util.spec_from_file_location("regulatory_shadow", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def regulatory_shadow():
    return load_module()


def cftc_row(code: str, report_date: str = "2026-09-01T00:00:00.000") -> dict:
    return {
        "cftc_contract_market_code": code,
        "report_date_as_yyyy_mm_dd": report_date,
        "open_interest_all": "1000",
        "m_money_positions_long_all": "650",
        "m_money_positions_short_all": "200",
        "m_money_positions_spread": "30",
        "change_in_m_money_long_all": "12",
        "change_in_m_money_short_all": "-4",
    }


def submission(form: str = "SCHEDULE 13D", acceptance: str = "2026-09-05T19:01:09.000Z") -> dict:
    return {
        "name": "Example Issuer, Inc.",
        "filings": {
            "recent": {
                "form": [form],
                "filingDate": ["2026-09-05"],
                "reportDate": [""],
                "acceptanceDateTime": [acceptance],
                "accessionNumber": ["0000123456-26-000001"],
                "primaryDocument": ["xslSCHEDULE_13D_X01/primary_doc.xml"],
            },
        },
    }


def test_import_has_no_network_or_file_side_effects(monkeypatch):
    attempts = []
    original_socket = socket.socket

    class BlockingSocket(socket.socket):
        def __init__(self, *args, **kwargs):
            attempts.append(args)
            raise OSError("network attempted during import")

    monkeypatch.setattr(socket, "socket", BlockingSocket)
    try:
        module = load_module()
    finally:
        monkeypatch.setattr(socket, "socket", original_socket)
    assert module.SCHEMA_VERSION == "regulatory-shadow/v1"
    assert attempts == []


def test_ticker_parser_deduplicates_and_enforces_dashboard_bound(regulatory_shadow):
    assert regulatory_shadow.parse_tickers("exm,EXM,abc") == ["EXM", "ABC"]
    with pytest.raises(ValueError, match="at most 200"):
        regulatory_shadow.parse_tickers(",".join(f"X{i:03d}" for i in range(201)))


def test_collect_cot_preserves_actual_first_seen_and_marks_release_estimate(regulatory_shadow):
    now = datetime(2026, 9, 5, 20, 0, tzinfo=timezone.utc)

    def fetch(url, _headers=None):
        return [cftc_row("088691" if "088691" in url else "067651")]

    rows, report = regulatory_shadow.collect_cot(now, fetch)
    assert report.status == "ok"
    assert [row["market"] for row in rows] == ["gold", "wti"]
    gold = rows[0]
    assert gold["available_at"] == "2026-09-05T20:00:00Z"
    assert gold["available_at"] == gold["first_seen_at"]
    assert gold["release_at_estimate"] == "2026-09-04T19:30:00Z"
    assert gold["release_at_estimate_is_estimated"] is True
    assert gold["managed_money_net"] == 450
    assert gold["managed_money_net_pct_oi"] == 0.45
    assert len(gold["raw_sha256"]) == 64


def test_collect_cot_reports_partial_without_losing_other_market(regulatory_shadow):
    now = datetime(2026, 9, 5, 20, 0, tzinfo=timezone.utc)

    def fetch(url, _headers=None):
        if "088691" in url:
            raise RuntimeError("temporary CFTC issue")
        return [cftc_row("067651")]

    rows, report = regulatory_shadow.collect_cot(now, fetch)
    assert [row["market"] for row in rows] == ["wti"]
    assert report.status == "partial"
    assert "gold: RuntimeError" in report.errors[0]


def test_schedule_13d_uses_sec_acceptance_time_and_does_not_fetch_filing_document(regulatory_shadow):
    calls = []
    now = datetime(2026, 9, 6, 12, 0, tzinfo=timezone.utc)

    def fetch(url, _headers=None):
        calls.append(url)
        if url == regulatory_shadow.SEC_TICKERS_URL:
            return {"0": {"ticker": "EXM", "cik_str": 123456}}
        assert "data.sec.gov/submissions/CIK0000123456.json" in url
        return submission()

    filings, report = regulatory_shadow.collect_schedule_13d(
        ["EXM"], now, 14, fetch, pacer=lambda _seconds: None
    )
    assert report.status == "ok"
    assert report.received == 1
    assert len(calls) == 2
    filing = filings[0]
    assert filing["available_at"] == "2026-09-05T19:01:09Z"
    assert filing["acceptance_at"] == filing["available_at"]
    assert filing["first_seen_at"] == "2026-09-06T12:00:00Z"
    assert filing["extraction_status"] == "metadata_only"
    assert filing["filing_url"].endswith("/xslSCHEDULE_13D_X01/primary_doc.xml")


def test_schedule_13d_allows_valid_no_filing_state(regulatory_shadow):
    def fetch(url, _headers=None):
        if url == regulatory_shadow.SEC_TICKERS_URL:
            return {"0": {"ticker": "EXM", "cik_str": 123456}}
        return {
            "name": "Example Issuer",
            "filings": {
                "recent": {
                    "form": ["10-K"],
                    "filingDate": ["2026-09-05"],
                    "reportDate": [""],
                    "acceptanceDateTime": ["2026-09-05T19:01:09.000Z"],
                    "accessionNumber": ["0000123456-26-000001"],
                    "primaryDocument": ["annual.htm"],
                },
            },
        }

    filings, report = regulatory_shadow.collect_schedule_13d(
        ["EXM"], datetime(2026, 9, 6, tzinfo=timezone.utc), 14, fetch, pacer=lambda _seconds: None
    )
    assert filings == []
    assert report.status == "ok"
    assert report.received == 0


def test_schedule_13d_marks_missing_acceptance_time_partial(regulatory_shadow):
    def fetch(url, _headers=None):
        if url == regulatory_shadow.SEC_TICKERS_URL:
            return {"0": {"ticker": "EXM", "cik_str": 123456}}
        return submission(acceptance="")

    filings, report = regulatory_shadow.collect_schedule_13d(
        ["EXM"], datetime(2026, 9, 6, tzinfo=timezone.utc), 14, fetch, pacer=lambda _seconds: None
    )
    assert filings == []
    assert report.status == "error"
    assert "missing acceptanceDateTime" in report.errors[0]


def test_schedule_13d_bounds_source_errors_to_dashboard_contract(regulatory_shadow):
    tickers = [f"X{i:02d}" for i in range(60)]

    def fetch(url, _headers=None):
        if url == regulatory_shadow.SEC_TICKERS_URL:
            return {}
        raise AssertionError("submissions must not be requested for unknown tickers")

    filings, report = regulatory_shadow.collect_schedule_13d(
        tickers, datetime(2026, 9, 6, tzinfo=timezone.utc), 14, fetch, pacer=lambda _seconds: None
    )
    assert filings == []
    assert report.status == "error"
    assert len(report.errors) == 50


def test_schedule_13d_caps_retained_records_to_dashboard_limit(regulatory_shadow):
    many = {
        "name": "Example Issuer",
        "filings": {
            "recent": {
                "form": ["SCHEDULE 13D"] * 501,
                "filingDate": ["2026-09-05"] * 501,
                "reportDate": [""] * 501,
                "acceptanceDateTime": ["2026-09-05T19:01:09.000Z"] * 501,
                "accessionNumber": [f"0000123456-26-{index:06d}" for index in range(501)],
                "primaryDocument": ["primary.xml"] * 501,
            },
        },
    }

    def fetch(url, _headers=None):
        if url == regulatory_shadow.SEC_TICKERS_URL:
            return {"0": {"ticker": "EXM", "cik_str": 123456}}
        return many

    filings, report = regulatory_shadow.collect_schedule_13d(
        ["EXM"], datetime(2026, 9, 6, tzinfo=timezone.utc), 14, fetch, pacer=lambda _seconds: None
    )
    assert len(filings) == 500
    assert report.status == "partial"
    assert "truncated at 500" in report.errors[0]


def test_preserve_first_seen_reuses_initial_cot_and_sec_timestamps(regulatory_shadow, tmp_path):
    audit = tmp_path / "runs.jsonl"
    prior = {
        "run_id": "first",
        "cot_observations": [{
            "kind": "cot",
            "market": "gold",
            "report_date": "2026-09-01",
            "first_seen_at": "2026-09-05T20:00:00Z",
        }],
        "schedule_13d_filings": [{
            "kind": "schedule13d",
            "accession": "0000123456-26-000001",
            "first_seen_at": "2026-09-06T12:00:00Z",
        }],
    }
    audit.write_text(json.dumps(prior) + "\n")
    payload = {
        "cot_observations": [{
            "kind": "cot",
            "market": "gold",
            "report_date": "2026-09-01",
            "first_seen_at": "2026-09-08T12:00:00Z",
            "available_at": "2026-09-08T12:00:00Z",
        }],
        "schedule_13d_filings": [{
            "kind": "schedule13d",
            "accession": "0000123456-26-000001",
            "first_seen_at": "2026-09-08T12:00:00Z",
            "acceptance_at": "2026-09-05T19:01:09Z",
            "available_at": "2026-09-05T19:01:09Z",
        }],
    }

    regulatory_shadow.preserve_first_seen(payload, regulatory_shadow.known_first_seen(audit))

    assert payload["cot_observations"][0]["first_seen_at"] == "2026-09-05T20:00:00Z"
    assert payload["cot_observations"][0]["available_at"] == "2026-09-05T20:00:00Z"
    assert payload["schedule_13d_filings"][0]["first_seen_at"] == "2026-09-06T12:00:00Z"
    assert payload["schedule_13d_filings"][0]["available_at"] == "2026-09-05T19:01:09Z"


def test_complete_payload_is_dashboard_contract_and_no_write(regulatory_shadow):
    now = datetime(2026, 9, 6, 12, 0, tzinfo=timezone.utc)

    def fetch(url, _headers=None):
        if "publicreporting.cftc.gov" in url:
            return [cftc_row("088691" if "088691" in url else "067651")]
        if url == regulatory_shadow.SEC_TICKERS_URL:
            return {"0": {"ticker": "EXM", "cik_str": 123456}}
        return submission()

    payload = regulatory_shadow.collect_regulatory_shadow(
        ["EXM"], 14, now, fetch, pacer=lambda _seconds: None, run_id="regulatory-shadow-test"
    )
    assert payload["schema_version"] == regulatory_shadow.SCHEMA_VERSION
    assert payload["run_id"] == "regulatory-shadow-test"
    assert payload["source_status"]["cftc"]["received"] == 2
    assert payload["source_status"]["sec"]["received"] == 1
    assert payload["schedule_13d_filings"][0]["available_at"] == "2026-09-05T19:01:09Z"


def test_local_audit_accepts_exact_replay_and_rejects_conflict(regulatory_shadow, tmp_path):
    path = tmp_path / "runs.jsonl"
    payload = {"run_id": "same-run", "value": 1}
    assert regulatory_shadow.persist_local(path, payload) == "inserted"
    assert regulatory_shadow.persist_local(path, payload) == "replayed"
    with pytest.raises(ValueError, match="conflicting local payload"):
        regulatory_shadow.persist_local(path, {"run_id": "same-run", "value": 2})
    assert [json.loads(line) for line in path.read_text().splitlines()] == [payload]


def test_push_dashboard_uses_authenticated_ingest_contract(regulatory_shadow):
    seen = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return b'{"ok":true}'

    def opener(request, timeout):
        seen["url"] = request.full_url
        seen["headers"] = dict(request.headers)
        seen["body"] = request.data
        seen["timeout"] = timeout
        return Response()

    result = regulatory_shadow.push_dashboard(
        {"run_id": "test"},
        "https://dashboard.example.test",
        "secret-not-printed",
        opener,
    )
    assert result == {"ok": True}
    assert seen["url"].endswith("/api/ingest/regulatory-shadow")
    assert seen["headers"]["X-api-key"] == "secret-not-printed"
    assert json.loads(seen["body"]) == {"run_id": "test"}


def test_push_dashboard_skips_without_key(regulatory_shadow):
    assert regulatory_shadow.push_dashboard({"run_id": "test"}, "https://dashboard.example.test", "")["status"] == "skipped"
