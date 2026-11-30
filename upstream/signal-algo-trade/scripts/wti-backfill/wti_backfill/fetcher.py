"""Fetch layer for the WTI M1 backfill.

Two sources, in priority order:
  1. dukascopy-node bulk CSV (epoch-ms timestamps) via npx
  2. jetta raw per-day endpoint (delta-encoded JSON) — fallback used when a
     day bucket comes back empty/zero-byte or short from the bulk feed

All network calls are injectable so tests run fully offline.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import time
import urllib.error
import urllib.request

from .canonical import UTC, day_bounds
from .jetta import decode_jetta_payload, jetta_url

DUKASCOPY_CMD = [
    "npx", "--yes", "dukascopy-node@latest", "download",
    "-i", "lightcmdusd", "-t", "m1", "-p", "bid", "-v", "-vu", "units",
    "-f", "csv",
]

JETTA_TRIES = 3
JETTA_BACKOFF_S = 2.0


class FetchError(RuntimeError):
    pass


def fetch_bulk_csv(
    date_from: dt.datetime,
    date_to_exclusive: dt.datetime,
    out_dir: str,
    runner=None,
    env: dict | None = None,
) -> str:
    """Run one dukascopy-node download; returns path of produced CSV.

    `date_to_exclusive` is converted to the tool's inclusive date-to by
    subtracting one minute (dukascopy-node treats --date-to as inclusive).
    Raises FetchError on nonzero exit or missing/empty output.
    """
    to_inclusive = date_to_exclusive - dt.timedelta(minutes=1)
    cmd = DUKASCOPY_CMD + [
        "--date-from", date_from.strftime("%Y-%m-%d"),
        "--date-to", to_inclusive.strftime("%Y-%m-%d"),
        "-dir", out_dir,
    ]
    run = runner or _run_subprocess
    proc = run(cmd, env=env)
    expected = (
        f"lightcmdusd-m1-bid-{date_from.strftime('%Y-%m-%d')}-"
        f"{to_inclusive.strftime('%Y-%m-%d')}.csv"
    )
    path = os.path.join(out_dir, expected)
    if proc.returncode != 0:
        raise FetchError(f"dukascopy-node exit {proc.returncode}: {proc.stderr[-400:]}")
    if not os.path.exists(path):
        raise FetchError(f"dukascopy-node produced no output file {path}")
    return path


def _run_subprocess(cmd: list[str], env: dict | None = None):
    return subprocess.run(
        cmd, capture_output=True, text=True, timeout=600,
        env={**os.environ, **(env or {})},
    )


def read_bulk_rows(path: str) -> list[dict]:
    """Parse a dukascopy-node epoch-ms CSV into bar dicts (sorted by ts)."""
    rows = []
    with open(path, "r", encoding="utf-8") as fh:
        header_seen = False
        for raw in fh:
            line = raw.strip()
            if not line:
                continue
            if not header_seen:
                header_seen = True  # timestamp,open,high,low,close,volume
                continue
            parts = line.split(",")
            if len(parts) != 6:
                raise ValueError(f"{path}: bad row {line[:80]!r}")
            try:
                ts = int(parts[0])
                rows.append({
                    "timestamp": ts,
                    "open": float(parts[1]),
                    "high": float(parts[2]),
                    "low": float(parts[3]),
                    "close": float(parts[4]),
                    "volume": int(round(float(parts[5]))),
                })
            except ValueError as exc:
                raise ValueError(f"{path}: numeric parse failed on {line[:80]!r}") from exc
    rows.sort(key=lambda r: r["timestamp"])
    return rows


def fetch_jetta_day(day: dt.date, urlopen=None, tries: int = JETTA_TRIES) -> list[dict]:
    """Fetch + decode one UTC day from the jetta endpoint.

    Retries transient failures up to `tries` times with linear backoff.
    A clean HTTP 404 (or empty body) means no data that day -> [].
    """
    url = jetta_url(day)
    opener = urlopen or _urlopen_default
    last_err: Exception | None = None
    for attempt in range(1, tries + 1):
        try:
            body = opener(url, timeout=30)
            return decode_jetta_payload(body)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return []
            last_err = exc
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            last_err = exc
        if attempt < tries:
            time.sleep(JETTA_BACKOFF_S * attempt)
    raise FetchError(f"jetta fetch failed after {tries} tries for {day}: {last_err}")


def _urlopen_default(url: str, timeout: float) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "wti-backfill/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def bucket_by_day(rows: list[dict], day_list: list[dt.date]) -> dict[dt.date, int]:
    """Count rows per UTC calendar day."""
    counts = {d: 0 for d in day_list}
    for r in rows:
        day = dt.datetime.fromtimestamp(r["timestamp"] / 1000, tz=UTC).date()
        if day in counts:
            counts[day] += 1
    return counts


def fetch_day_with_fallback(
    day: dt.date, bulk_day_rows: list[dict], jetta_fetch=None
) -> list[dict]:
    """Return this day's bars: bulk rows if non-empty, else jetta fallback.

    `bulk_day_rows` are the bulk-feed rows already sliced to this UTC day.
    """
    if bulk_day_rows:
        return bulk_day_rows
    getter = jetta_fetch or fetch_jetta_day
    return getter(day)
