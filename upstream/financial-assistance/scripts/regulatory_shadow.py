#!/usr/bin/env python3
"""Collect point-in-time CFTC COT and SEC Schedule 13D shadow data.

This script is deliberately outside ``algo-trading/signals``.  It reads public
source data and sends it only to the dashboard's isolated
``/api/ingest/regulatory-shadow`` endpoint.  It never imports the Fund Manager
engine, modifies trading collections, scores candidates, runs debate, or places
orders.

The CFTC dataset is published weekly.  Its ``available_at`` is the time this
collector first observed the record.  ``release_at_estimate`` is retained only
as an explicitly estimated Friday 15:30 America/New_York timestamp, because
holiday releases vary and must not be treated as exact backtest availability.

Schedule 13D rows retain the SEC's authoritative ``acceptanceDateTime`` as
``available_at``.  The first phase intentionally records only filing metadata,
not fragile ownership-text extraction from heterogeneous filing documents.

Usage:
  python3 scripts/regulatory_shadow.py --tickers AAPL,MSFT --dry-run
  python3 scripts/regulatory_shadow.py --candidate-limit 50

Environment:
  DASHBOARD_URL          dashboard base URL (default production dashboard)
  INGEST_API_KEY         host-to-dashboard ingest key, optional
  SEC_USER_AGENT         identifying SEC User-Agent
  REGULATORY_SHADOW_DIR  local immutable JSONL audit directory
"""
from __future__ import annotations

import argparse
import fcntl
import gzip
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time as clock_time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

SCHEMA_VERSION = "regulatory-shadow/v1"
CFTC_API = "https://publicreporting.cftc.gov/resource/72hh-3qpy.json"
SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SEC_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
SEC_ARCHIVES_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}"

COT_MARKETS = {
    "gold": {"contract_code": "088691", "market_label": "COMEX Gold"},
    "wti": {"contract_code": "067651", "market_label": "NYMEX WTI Physical"},
}
SCHEDULE_13D_FORMS = frozenset({"SCHEDULE 13D", "SCHEDULE 13D/A", "SC 13D", "SC 13D/A"})
SEC_RATE_LIMIT_SECONDS = 0.12
REQUEST_TIMEOUT_SECONDS = 20
DEFAULT_CANDIDATE_LIMIT = 50
DEFAULT_LOOKBACK_DAYS = 14
DEFAULT_DASHBOARD_URL = "https://trading-dashboard.nexvision.cc"
DEFAULT_STATE_DIR = Path.home() / ".financial-assistance" / "regulatory-shadow"
MAX_SOURCE_ERRORS = 50
MAX_SCHEDULE_13D_FILINGS = 500
MAX_TICKERS = 200
TICKER_RE = re.compile(r"^[A-Z][A-Z0-9.\-]{0,14}$")

JsonFetcher = Callable[[str, dict[str, str] | None], Any]


@dataclass(frozen=True)
class SourceReport:
    status: str
    requested: int
    received: int
    errors: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "requested": self.requested,
            "received": self.received,
            "errors": self.errors,
        }


def log(message: str) -> None:
    print(message, flush=True)


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def clean_text(value: Any, max_length: int) -> str:
    return str(value or "").strip()[:max_length]


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def source_status(requested: int, received: int, errors: list[str]) -> SourceReport:
    if requested == 0 and not errors:
        return SourceReport("skipped", requested, received, errors)
    if errors:
        return SourceReport("partial" if received else "error", requested, received, errors)
    return SourceReport("ok", requested, received, errors)


def append_error(errors: list[str], message: str) -> None:
    """Bound source errors to the dashboard contract without hiding success rows."""
    if len(errors) < MAX_SOURCE_ERRORS:
        errors.append(message)


def as_number(value: Any) -> int | float | None:
    if value is None or value == "":
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not parsed == parsed or parsed in (float("inf"), float("-inf")):
        return None
    return int(parsed) if parsed.is_integer() else parsed


def http_json(url: str, headers: dict[str, str] | None = None) -> Any:
    """Fetch and decode public JSON, including SEC's gzip responses."""
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
            **(headers or {}),
        },
    )
    with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
        raw = response.read()
        if response.headers.get("Content-Encoding", "").lower() == "gzip":
            raw = gzip.decompress(raw)
    return json.loads(raw.decode("utf-8"))


def cot_release_estimate(report_date: str) -> str:
    """Estimate the normally scheduled COT Friday 15:30 ET release.

    This is a calendar estimate, not evidence of the actual release.  Every
    caller must persist the companion ``*_is_estimated: true`` marker.
    """
    observed = date.fromisoformat(report_date)
    friday_offset = (4 - observed.weekday()) % 7
    if friday_offset == 0:
        friday_offset = 7
    expected = observed + timedelta(days=friday_offset)
    eastern = datetime.combine(
        expected,
        clock_time(hour=15, minute=30),
        tzinfo=ZoneInfo("America/New_York"),
    )
    return iso_utc(eastern)


def cftc_url(contract_code: str) -> str:
    query = urllib.parse.urlencode({
        "$where": f"cftc_contract_market_code='{contract_code}'",
        "$order": "report_date_as_yyyy_mm_dd DESC",
        "$limit": "1",
    })
    return f"{CFTC_API}?{query}"


def collect_cot(
    collected_at: datetime,
    fetch_json: JsonFetcher = http_json,
) -> tuple[list[dict[str, Any]], SourceReport]:
    """Fetch the latest CFTC Disaggregated Futures Only rows for gold and WTI."""
    observations: list[dict[str, Any]] = []
    errors: list[str] = []
    seen_at = iso_utc(collected_at)
    for market, spec in COT_MARKETS.items():
        url = cftc_url(spec["contract_code"])
        try:
            rows = fetch_json(url, {"User-Agent": "FinancialAssistance regulatory-shadow/1.0"})
            if not isinstance(rows, list) or not rows:
                raise ValueError("no CFTC rows returned")
            raw = rows[0]
            if not isinstance(raw, dict):
                raise ValueError("CFTC row is not an object")
            report_date = clean_text(raw.get("report_date_as_yyyy_mm_dd"), 32).split("T", 1)[0]
            date.fromisoformat(report_date)
            open_interest = as_number(raw.get("open_interest_all"))
            long = as_number(raw.get("m_money_positions_long_all"))
            short = as_number(raw.get("m_money_positions_short_all"))
            net = long - short if long is not None and short is not None else None
            net_pct_oi = round(net / open_interest, 8) if net is not None and open_interest else None
            observations.append({
                "schema_version": SCHEMA_VERSION,
                "kind": "cot",
                "market": market,
                "market_label": spec["market_label"],
                "contract_code": spec["contract_code"],
                "report_date": report_date,
                "available_at": seen_at,
                "availability_basis": "collector_first_seen",
                "release_at_estimate": cot_release_estimate(report_date),
                "release_at_estimate_is_estimated": True,
                "first_seen_at": seen_at,
                "source_url": url,
                "raw_sha256": sha256_json(raw),
                "open_interest": open_interest,
                "managed_money_long": long,
                "managed_money_short": short,
                "managed_money_spread": as_number(raw.get("m_money_positions_spread")),
                "managed_money_net": net,
                "managed_money_net_pct_oi": net_pct_oi,
                "change_managed_money_long": as_number(raw.get("change_in_m_money_long_all")),
                "change_managed_money_short": as_number(raw.get("change_in_m_money_short_all")),
            })
        except Exception as error:  # one market failing must not hide the other
            append_error(errors, f"{market}: {type(error).__name__}: {str(error)[:180]}")
    return observations, source_status(len(COT_MARKETS), len(observations), errors)


def parse_tickers(value: str) -> list[str]:
    tickers: list[str] = []
    for candidate in value.split(","):
        ticker = candidate.strip().upper()
        if not ticker:
            continue
        if not TICKER_RE.fullmatch(ticker):
            raise ValueError(f"invalid ticker {candidate!r}")
        if ticker not in tickers:
            tickers.append(ticker)
            if len(tickers) > MAX_TICKERS:
                raise ValueError(f"at most {MAX_TICKERS} tickers are supported")
    return tickers


def load_candidate_tickers(limit: int) -> list[str]:
    """Read the current FM candidate universe only when explicitly run."""
    project_root = Path(__file__).resolve().parent.parent
    algo_root = project_root / "algo-trading"
    if str(algo_root) not in sys.path:
        sys.path.insert(0, str(algo_root))
    from db.mongo import get_collection  # local import keeps module import side-effect-free

    cursor = (
        get_collection("candidates")
        .find({"sudden_death": {"$ne": True}}, {"ticker": 1})
        .sort("raw_score", -1)
        .limit(limit)
    )
    tickers: list[str] = []
    for row in cursor:
        ticker = clean_text(row.get("ticker"), 16).upper()
        if ticker and TICKER_RE.fullmatch(ticker) and ticker not in tickers:
            tickers.append(ticker)
    return tickers


def parse_sec_timestamp(value: Any) -> str:
    raw = clean_text(value, 64)
    if not raw:
        raise ValueError("missing acceptanceDateTime")
    parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("acceptanceDateTime lacks timezone")
    return iso_utc(parsed)


def sec_filing_url(cik: str, accession: str, primary_document: str | None) -> str:
    filing_path = primary_document or ""
    return SEC_ARCHIVES_URL.format(
        cik=str(int(cik)),
        accession=accession.replace("-", ""),
        document=urllib.parse.quote(filing_path, safe="/._-"),
    )


def collect_schedule_13d(
    tickers: list[str],
    collected_at: datetime,
    lookback_days: int,
    fetch_json: JsonFetcher = http_json,
    pacer: Callable[[float], None] = time.sleep,
) -> tuple[list[dict[str, Any]], SourceReport]:
    """Collect recent Schedule 13D/13D-A metadata from SEC issuer submissions."""
    if not tickers:
        return [], source_status(0, 0, [])

    errors: list[str] = []
    filings: list[dict[str, Any]] = []
    sec_headers = {"User-Agent": os.getenv(
        "SEC_USER_AGENT",
        "FinancialAssistance regulatory-shadow financial-assistance@local",
    )}
    try:
        ticker_rows = fetch_json(SEC_TICKERS_URL, sec_headers)
        entries = ticker_rows.values() if isinstance(ticker_rows, dict) else ticker_rows
        cik_by_ticker: dict[str, str] = {}
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            ticker = clean_text(entry.get("ticker"), 16).upper()
            try:
                cik = str(int(entry.get("cik_str"))).zfill(10)
            except (TypeError, ValueError):
                continue
            if ticker:
                cik_by_ticker[ticker] = cik
    except Exception as error:
        return [], source_status(
            len(tickers),
            0,
            [f"SEC ticker directory: {type(error).__name__}: {str(error)[:180]}"],
        )

    cutoff = collected_at.date() - timedelta(days=lookback_days)
    first_seen_at = iso_utc(collected_at)
    observed_accessions: set[str] = set()
    for index, ticker in enumerate(tickers):
        if len(filings) >= MAX_SCHEDULE_13D_FILINGS:
            append_error(errors, f"Schedule 13D results truncated at {MAX_SCHEDULE_13D_FILINGS} filings")
            break
        cik = cik_by_ticker.get(ticker)
        if not cik:
            append_error(errors, f"{ticker}: not found in SEC ticker directory")
            continue
        if index:
            pacer(SEC_RATE_LIMIT_SECONDS)
        source_url = SEC_SUBMISSIONS_URL.format(cik=cik)
        try:
            submission = fetch_json(source_url, sec_headers)
            recent = submission.get("filings", {}).get("recent", {}) if isinstance(submission, dict) else {}
            forms = recent.get("form", []) if isinstance(recent, dict) else []
            if not isinstance(forms, list):
                raise ValueError("filings.recent.form is not a list")
            fields = ("filingDate", "reportDate", "acceptanceDateTime", "accessionNumber", "primaryDocument")
            if any(not isinstance(recent.get(field), list) for field in fields):
                raise ValueError("filings.recent metadata arrays are missing")
            issuer_name = clean_text(submission.get("name"), 240) or ticker
            for row_index, form_value in enumerate(forms):
                form = clean_text(form_value, 20).upper()
                if form not in SCHEDULE_13D_FORMS:
                    continue
                try:
                    if len(filings) >= MAX_SCHEDULE_13D_FILINGS:
                        append_error(errors, f"Schedule 13D results truncated at {MAX_SCHEDULE_13D_FILINGS} filings")
                        break
                    filing_date = clean_text(recent["filingDate"][row_index], 10)
                    if date.fromisoformat(filing_date) < cutoff:
                        continue
                    accession = clean_text(recent["accessionNumber"][row_index], 20)
                    if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession):
                        raise ValueError(f"invalid accession {accession!r}")
                    if accession in observed_accessions:
                        continue
                    acceptance_at = parse_sec_timestamp(recent["acceptanceDateTime"][row_index])
                    primary_document = clean_text(recent["primaryDocument"][row_index], 300) or None
                    report_date = clean_text(recent["reportDate"][row_index], 10) or None
                    if report_date:
                        date.fromisoformat(report_date)
                    source_metadata = {
                        field: recent[field][row_index]
                        for field in fields
                    }
                    filings.append({
                        "schema_version": SCHEMA_VERSION,
                        "kind": "schedule13d",
                        "ticker": ticker,
                        "issuer_name": issuer_name,
                        "issuer_cik": cik,
                        "accession": accession,
                        "form": form,
                        "filing_date": filing_date,
                        "report_date": report_date,
                        "acceptance_at": acceptance_at,
                        "available_at": acceptance_at,
                        "availability_basis": "sec_acceptance_datetime",
                        "first_seen_at": first_seen_at,
                        "primary_document": primary_document,
                        "source_url": source_url,
                        "filing_url": sec_filing_url(cik, accession, primary_document),
                        "raw_sha256": sha256_json(source_metadata),
                        "extraction_status": "metadata_only",
                    })
                    observed_accessions.add(accession)
                except (IndexError, TypeError, ValueError) as error:
                    append_error(
                        errors,
                        f"{ticker}: Schedule 13D row {row_index}: {type(error).__name__}: {str(error)[:160]}",
                    )
        except Exception as error:
            append_error(errors, f"{ticker}: submissions: {type(error).__name__}: {str(error)[:180]}")
    filings.sort(key=lambda filing: filing["acceptance_at"], reverse=True)
    return filings, source_status(len(tickers), len(filings), errors)


def observation_natural_id(observation: dict[str, Any]) -> str | None:
    """Match the dashboard's canonical observation identity."""
    if observation.get("kind") == "cot":
        market = clean_text(observation.get("market"), 16)
        report_date = clean_text(observation.get("report_date"), 10)
        return f"cot:{market}:{report_date}" if market and report_date else None
    if observation.get("kind") == "schedule13d":
        accession = clean_text(observation.get("accession"), 20)
        return f"schedule13d:{accession}" if accession else None
    return None


def known_first_seen(path: Path) -> dict[str, str]:
    """Read initial observation times from the local immutable run audit."""
    known: dict[str, str] = {}
    try:
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                try:
                    prior = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(prior, dict):
                    continue
                observations = [
                    *(prior.get("cot_observations") or []),
                    *(prior.get("schedule_13d_filings") or []),
                ]
                for observation in observations:
                    if not isinstance(observation, dict):
                        continue
                    identity = observation_natural_id(observation)
                    first_seen_at = clean_text(observation.get("first_seen_at"), 64)
                    if identity and first_seen_at and (
                        identity not in known or first_seen_at < known[identity]
                    ):
                        known[identity] = first_seen_at
    except FileNotFoundError:
        pass
    return known


def preserve_first_seen(payload: dict[str, Any], known: dict[str, str]) -> None:
    """Reuse known initial observation times so canonical replay stays immutable."""
    for observation in [
        *(payload.get("cot_observations") or []),
        *(payload.get("schedule_13d_filings") or []),
    ]:
        if not isinstance(observation, dict):
            continue
        first_seen_at = known.get(observation_natural_id(observation) or "")
        if not first_seen_at:
            continue
        observation["first_seen_at"] = first_seen_at
        if observation.get("kind") == "cot":
            # COT availability is defined as the original collector observation,
            # not the time of a later retrieval.
            observation["available_at"] = first_seen_at


def collect_regulatory_shadow(
    tickers: list[str],
    lookback_days: int,
    collected_at: datetime | None = None,
    fetch_json: JsonFetcher = http_json,
    pacer: Callable[[float], None] = time.sleep,
    universe_error: str | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Return one self-contained, immutable dashboard ingest payload."""
    now = (collected_at or utc_now()).astimezone(timezone.utc).replace(microsecond=0)
    cot, cftc_report = collect_cot(now, fetch_json)
    if universe_error:
        schedule_13d: list[dict[str, Any]] = []
        sec_report = source_status(0, 0, [universe_error])
    else:
        schedule_13d, sec_report = collect_schedule_13d(
            tickers,
            now,
            lookback_days,
            fetch_json,
            pacer,
        )
    errors = [*cftc_report.errors, *sec_report.errors]
    return {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id or f"regulatory-shadow-{now.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:12]}",
        "collected_at": iso_utc(now),
        "lookback_days": lookback_days,
        "universe": tickers,
        "source_status": {
            "cftc": cftc_report.to_dict(),
            "sec": sec_report.to_dict(),
        },
        "cot_observations": cot,
        "schedule_13d_filings": schedule_13d,
        "errors": errors,
    }


def persist_local(path: Path, payload: dict[str, Any]) -> str:
    """Append an immutable run to local JSONL, accepting exact replays only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = canonical_json(payload)
    with path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            handle.seek(0)
            for line in handle:
                try:
                    existing = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if existing.get("run_id") != payload["run_id"]:
                    continue
                if canonical_json(existing) == serialized:
                    return "replayed"
                raise ValueError(f"conflicting local payload for run_id {payload['run_id']}")
            handle.seek(0, os.SEEK_END)
            handle.write(serialized + "\n")
            handle.flush()
            os.fsync(handle.fileno())
            return "inserted"
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def dashboard_url_is_safe(base_url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(base_url)
    except ValueError:
        return False
    if parsed.username or parsed.password or not parsed.hostname:
        return False
    if parsed.scheme == "https":
        return True
    return parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}


def push_dashboard(
    payload: dict[str, Any],
    dashboard_url: str,
    ingest_key: str,
    opener: Callable[..., Any] = urllib.request.urlopen,
) -> dict[str, Any]:
    """Push the immutable payload to the dashboard, or state why it was skipped."""
    if not ingest_key:
        return {"status": "skipped", "reason": "INGEST_API_KEY is unset"}
    if not dashboard_url_is_safe(dashboard_url):
        raise ValueError("DASHBOARD_URL must be https, or local http without credentials")
    request = urllib.request.Request(
        f"{dashboard_url.rstrip('/')}/api/ingest/regulatory-shadow",
        data=canonical_json(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-API-Key": ingest_key},
        method="POST",
    )
    try:
        with opener(request, timeout=30) as response:
            raw = response.read().decode("utf-8")
            return json.loads(raw) if raw else {"status": "ok"}
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"dashboard HTTP {error.code}: {detail}") from error
    except urllib.error.URLError as error:
        raise RuntimeError(f"dashboard transport error: {error.reason}") from error


def resolve_tickers(args: argparse.Namespace) -> tuple[list[str], str | None]:
    explicit = args.tickers or os.getenv("REGULATORY_SHADOW_TICKERS", "")
    if explicit:
        return parse_tickers(explicit), None
    try:
        return load_candidate_tickers(args.candidate_limit), None
    except Exception as error:
        return [], f"FM candidate universe: {type(error).__name__}: {str(error)[:180]}"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tickers", help="comma-separated ticker universe (avoids Mongo lookup)")
    parser.add_argument("--candidate-limit", type=int, default=DEFAULT_CANDIDATE_LIMIT)
    parser.add_argument("--lookback-days", type=int, default=DEFAULT_LOOKBACK_DAYS)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(os.getenv("REGULATORY_SHADOW_DIR", DEFAULT_STATE_DIR)) / "runs.jsonl",
        help="local immutable JSONL audit file",
    )
    parser.add_argument("--dry-run", action="store_true", help="collect and print summary without local or dashboard writes")
    parser.add_argument("--no-push", action="store_true", help="write local audit only")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not 1 <= args.candidate_limit <= 200:
        raise SystemExit("--candidate-limit must be between 1 and 200")
    if not 1 <= args.lookback_days <= 90:
        raise SystemExit("--lookback-days must be between 1 and 90")

    tickers, universe_error = resolve_tickers(args)
    payload = collect_regulatory_shadow(
        tickers=tickers,
        lookback_days=args.lookback_days,
        universe_error=universe_error,
    )
    preserve_first_seen(payload, known_first_seen(args.output))
    cftc = payload["source_status"]["cftc"]
    sec = payload["source_status"]["sec"]
    log(
        f"regulatory shadow {payload['run_id']}: "
        f"COT {cftc['status']} {cftc['received']}/{cftc['requested']}; "
        f"13D {sec['status']} {sec['received']} filings across {len(tickers)} tickers"
    )
    for error in payload["errors"]:
        log(f" ! {error}")

    if args.dry_run:
        log("dry-run: local audit and dashboard push skipped")
        return 0

    local_result = persist_local(args.output, payload)
    log(f"local audit {local_result}: {args.output}")
    if args.no_push:
        log("dashboard push skipped by --no-push")
        return 0

    try:
        result = push_dashboard(
            payload,
            os.getenv("DASHBOARD_URL", DEFAULT_DASHBOARD_URL),
            os.getenv("INGEST_API_KEY", ""),
        )
        if result.get("status") == "skipped":
            log(f"dashboard push skipped: {result['reason']}")
        else:
            log(f"dashboard push: {result}")
    except Exception as error:
        log(f" ! dashboard push failed; local audit remains available: {error}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
