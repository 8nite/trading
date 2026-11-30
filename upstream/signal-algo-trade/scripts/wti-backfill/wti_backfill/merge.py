"""Upsert-only merge into the canonical WTI M1 CSV format.

Hard rules (mission invariant 3 / VAL-DATA-003):
  - Rows whose timestamp already exists in an existing canonical file are
    NEVER overwritten: existing rows win byte-for-byte.
  - New rows are emitted with their source values unchanged (no scaling, no
    basis adjustment, no re-rounding beyond what the source printed).
  - Output is written to a temp file and atomically renamed over the target;
    a .bak of the previous target is kept.
"""
from __future__ import annotations

import datetime as dt
import os
import tempfile

from .canonical import HEADER, UTC, parse_ts

MS = 60_000


class CsvRow:
    """One parsed canonical CSV line kept verbatim for byte-identical merges."""

    __slots__ = ("ts", "line")

    def __init__(self, ts: dt.datetime, line: str):
        self.ts = ts
        self.line = line


def read_canonical_csv(path: str) -> tuple[list[CsvRow], str | None]:
    """Read a canonical CSV. Returns (rows sorted by ts, header or None).

    Raises ValueError on duplicate timestamps or non-ascending order.
    """
    if not os.path.exists(path):
        return [], None
    rows: list[CsvRow] = []
    header = None
    prev_ts = None
    with open(path, "r", encoding="utf-8", newline="") as fh:
        for lineno, raw in enumerate(fh):
            line = raw.rstrip("\r\n")
            if not line.strip():
                continue
            parts = line.split(",")
            if len(parts) != 7:
                raise ValueError(f"{path}:{lineno + 1}: expected 7 fields, got {len(parts)}")
            if header is None:
                # First non-empty line is the header row.
                header = line
                continue
            try:
                ts = parse_ts(parts[0], parts[1])
            except ValueError as exc:
                raise ValueError(f"{path}:{lineno + 1}: bad timestamp ({exc})") from exc
            if prev_ts is not None:
                if ts == prev_ts:
                    raise ValueError(f"{path}:{lineno + 1}: duplicate timestamp {parts[0]} {parts[1]}")
                if ts < prev_ts:
                    raise ValueError(f"{path}:{lineno + 1}: timestamps not ascending")
            rows.append(CsvRow(ts, line))
            prev_ts = ts
    return rows, header


def ms_to_row(ts_ms: int, o, h, l, c, v) -> CsvRow:
    """Build a CsvRow from epoch-ms + OHLCV values using canonical formatting."""
    from .canonical import format_row

    ts = dt.datetime.fromtimestamp(ts_ms / 1000, tz=UTC)
    return CsvRow(ts, format_row(ts, o, h, l, c, v))


def merge_upsert(
    base_rows: list[CsvRow], new_rows: list[CsvRow]
) -> tuple[list[CsvRow], int]:
    """Merge new_rows into base_rows; existing timestamps are never replaced.

    Returns (merged_rows sorted ascending, n_added). Duplicate timestamps
    within new_rows itself keep the FIRST occurrence.
    """
    merged = list(base_rows)
    existing = {r.ts for r in base_rows}
    added = 0
    pending: dict[dt.datetime, CsvRow] = {}
    for r in new_rows:
        if r.ts in existing:
            continue  # upsert-only: existing row wins, byte-identical
        if r.ts in pending:
            continue  # first occurrence within this batch wins
        pending[r.ts] = r
    if pending:
        merged.extend(pending.values())
        added = len(pending)
        merged.sort(key=lambda x: x.ts)
    return merged, added


def write_canonical_csv(
    path: str,
    rows: list[CsvRow],
    header: str = HEADER,
) -> None:
    """Atomically write rows to path (tmp file + os.replace), keeping a .bak."""
    directory = os.path.dirname(os.path.abspath(path)) or "."
    fd, tmp_path = tempfile.mkstemp(prefix=".wti-merge-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(header + "\n")
            for r in rows:
                fh.write(r.line + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        if os.path.exists(path):
            bak = path + ".bak"
            # Keep exactly one backup generation (previous state before merge).
            tmp_bak = bak + ".tmp"
            with open(path, "rb") as src, open(tmp_bak, "wb") as dst:
                dst.write(src.read())
            os.replace(tmp_bak, bak)
        else:
            bak = path + ".bak"
            if os.path.exists(bak):
                os.remove(bak)
        os.replace(tmp_path, path)
    except BaseException:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise
