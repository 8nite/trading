#!/usr/bin/env python3
"""HSI journal reconciliation — clean duplicates, corrupt order_ids, orphaned positions.

Finds and fixes:
  1. Duplicate SUBMITTED rows for the same code (keeps latest valid order_id)
  2. Corrupt order_ids (DataFrame/Series repr strings leaked from futu API)
  3. Orphaned positions (SUBMITTED with no CLOSED row → flag for manual review)

Safe to run multiple times (idempotent). Backs up originals before modifying.

Usage:
  uv run python scripts/reconcile_journal.py              # dry-run (report only)
  uv run python scripts/reconcile_journal.py --apply      # write cleaned files
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from collections import defaultdict
from pathlib import Path

JOURNAL_DIR = Path(__file__).resolve().parents[1] / "memory" / "trades"

# Patterns that indicate a corrupt order_id leaked from futu's DataFrame repr
_CORRUPT_OID_PATTERNS = [
    r"\[1 rows x \d+ columns\]",   # DataFrame repr
    r"^\s*code\s+stock_name",       # DataFrame header
    r"stock_name\s+\.\.\.",         # truncated DataFrame
    r"DataFrame\[",                 # explicit DataFrame
    r"Series\[",                    # explicit Series
]

# Valid order_ids are purely numeric strings (futu uses 7+ digit ints)
_VALID_OID_RE = re.compile(r"^\d{5,}$")


def _is_corrupt_oid(order_id: str | None) -> bool:
    if order_id is None:
        return False
    oid = str(order_id).strip()
    if not oid:
        return False
    if _VALID_OID_RE.match(oid):
        return False
    # Check against corrupt patterns
    for pat in _CORRUPT_OID_PATTERNS:
        if re.search(pat, oid):
            return True
    # If it's not numeric and not empty, it's suspect
    if not oid.replace(".", "").replace("-", "").isdigit():
        return True
    return False


def _read_journal(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def _write_journal(path: Path, rows: list[dict]) -> None:
    with path.open("w") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")


def reconcile(journal_dir: Path, dry_run: bool = True) -> dict:
    """Scan and clean journal files. Returns a report dict."""
    report = {
        "files_scanned": 0,
        "rows_read": 0,
        "corrupt_oids_cleaned": 0,
        "duplicates_removed": 0,
        "orphans_flagged": 0,
        "orphans": [],
        "changes": [],
    }

    files = sorted(journal_dir.glob("trades-*.jsonl"))
    if not files:
        return report

    # Phase 1: Collect all positions across all files
    # For each code, track chronological rows: SUBMITTED, CLOSED, MONITOR
    positions: dict[str, list[dict]] = defaultdict(list)  # code → [row, ...]
    file_map: dict[str, list[tuple[Path, int]]] = defaultdict(list)  # code → [(file, idx)]

    for path in files:
        report["files_scanned"] += 1
        rows = _read_journal(path)
        report["rows_read"] += len(rows)
        for i, row in enumerate(rows):
            code = row.get("code", "")
            if code:
                positions[code].append(row)
                file_map[code].append((path, i))

    # Phase 2: For each code, find duplicate SUBMITTED rows
    for code, rows in positions.items():
        submitted = [r for r in rows if r.get("status") == "SUBMITTED"]
        if len(submitted) <= 1:
            continue

        # Multiple SUBMITTED rows for the same code — consolidate to the latest
        # valid one. Clean any corrupt order_ids along the way.
        # Sort by timestamp so "latest" is deterministic
        submitted.sort(key=lambda r: r.get("ts", ""))
        valid_submitted = [
            r for r in submitted
            if not _is_corrupt_oid(r.get("order_id"))
        ]

        # All invalid order_ids → clean the latest one (keep it as SUBMITTED
        # but with order_id=None so _load_entry_costs picks it up)
        if not valid_submitted:
            latest = submitted[-1]
            if _is_corrupt_oid(latest.get("order_id")):
                latest["order_id"] = None
                report["corrupt_oids_cleaned"] += 1
                report["changes"].append(
                    f"cleaned corrupt order_id for {code} in {latest.get('date', '?')}"
                )
            # All others are duplicates to remove
            to_remove = [r for r in submitted if r != latest]
        else:
            # Keep only the LATEST valid SUBMITTED. Remove all others.
            # Clean any corrupt order_ids on the kept one (shouldn't be needed
            # since we filtered, but defensive).
            latest_valid = valid_submitted[-1]
            if _is_corrupt_oid(latest_valid.get("order_id")):
                latest_valid["order_id"] = None
                report["corrupt_oids_cleaned"] += 1

            # Also clean corrupt order_ids on rows we're removing (for the log)
            for r in submitted:
                if r is not latest_valid and _is_corrupt_oid(r.get("order_id")):
                    report["corrupt_oids_cleaned"] += 1
                    report["changes"].append(
                        f"cleaned corrupt order_id for {code} in {r.get('date', '?')}"
                    )
            to_remove = [r for r in submitted if r != latest_valid]

        report["duplicates_removed"] += len(to_remove)

    # Phase 3: Detect orphaned positions (SUBMITTED, no CLOSED)
    for code, rows in positions.items():
        submitted = [r for r in rows if r.get("status") == "SUBMITTED"]
        closed = [r for r in rows if r.get("status") == "CLOSED"]
        if submitted and not closed:
            # Check if this is an ERROR that wasn't submitted
            errors = [r for r in submitted if r.get("order_id") is None and "ERROR" in r.get("status", "")]
            real_submitted = [r for r in submitted if r not in errors]
            if real_submitted:
                latest = real_submitted[-1]
                report["orphans_flagged"] += 1
                report["orphans"].append({
                    "code": code,
                    "submitted": latest.get("date"),
                    "order_id": latest.get("order_id"),
                    "status": "NEEDS_MANUAL_RECONCILIATION",
                    "hint": (
                        f"Position {code} was submitted on {latest.get('date')} "
                        f"but has no CLOSED row. Check Futu positions; if closed, "
                        f"add a CLOSED row with the actual sell price."
                    ),
                })

    # Phase 4: Clean the files (if not dry_run)
    if not dry_run and (report["duplicates_removed"] > 0 or report["corrupt_oids_cleaned"] > 0):
        # Backup all files first
        for path in files:
            backup = path.with_suffix(".jsonl.bak")
            shutil.copy2(path, backup)

        # Pre-compute which rows to remove: for each code, identify the
        # duplicate SUBMITTED rows that should be dropped (keep only the
        # latest valid SUBMITTED per code across ALL files).
        rows_to_remove: set[str] = set()  # set of unique identifiers
        for code, rows in positions.items():
            submitted = [r for r in rows if r.get("status") == "SUBMITTED"]
            if len(submitted) <= 1:
                continue
            submitted.sort(key=lambda r: r.get("ts", ""))
            valid = [r for r in submitted if not _is_corrupt_oid(r.get("order_id"))]
            if valid:
                keep = valid[-1]  # latest valid
            else:
                keep = submitted[-1]  # latest (will clean order_id)
            for r in submitted:
                if r is not keep:
                    # Use a unique key: (code, ts, status) should be unique enough
                    rows_to_remove.add((code, r.get("ts", ""), r.get("status", "")))

        # Rewrite each file, removing flagged duplicates and cleaning corrupt order_ids
        for path in files:
            rows = _read_journal(path)
            if not rows:
                continue

            cleaned = []
            for row in rows:
                code = row.get("code", "")
                ts = row.get("ts", "")
                status = row.get("status", "")

                # Skip flagged duplicate SUBMITTED rows
                if (code, ts, status) in rows_to_remove:
                    continue

                # Clean corrupt order_ids in any remaining row
                if _is_corrupt_oid(row.get("order_id")):
                    row["order_id"] = None
                    row["note"] = row.get("note", "") + " [reconciled: corrupt order_id]"

                cleaned.append(row)

            _write_journal(path, cleaned)

    return report


def main() -> int:
    ap = argparse.ArgumentParser(description="HSI journal reconciliation")
    ap.add_argument("--apply", action="store_true",
                    help="write cleaned files (default: dry-run report only)")
    ap.add_argument("--dir", type=str, default=None,
                    help="journal directory (default: memory/trades)")
    args = ap.parse_args()

    journal_dir = Path(args.dir) if args.dir else JOURNAL_DIR
    dry_run = not args.apply

    print(f"HSI Journal Reconciliation {'(dry-run)' if dry_run else '(APPLY)'}")
    print(f"Journal dir: {journal_dir}")
    print()

    report = reconcile(journal_dir, dry_run=dry_run)

    print(f"Files scanned: {report['files_scanned']}")
    print(f"Rows read: {report['rows_read']}")
    print(f"Corrupt order_ids cleaned: {report['corrupt_oids_cleaned']}")
    print(f"Duplicates removed: {report['duplicates_removed']}")
    print(f"Orphaned positions flagged: {report['orphans_flagged']}")
    print()

    if report["changes"]:
        print("Changes:")
        for c in report["changes"]:
            print(f"  - {c}")
        print()

    if report["orphans"]:
        print("⚠ Orphaned positions (need manual reconciliation):")
        for o in report["orphans"]:
            print(f"  {o['code']}: submitted {o['submitted']}, order_id={o['order_id']}")
            print(f"    {o['hint']}")
        print()

    if dry_run and (report["duplicates_removed"] > 0 or report["corrupt_oids_cleaned"] > 0):
        print("Run with --apply to write cleaned files (backups created automatically).")

    return 0


if __name__ == "__main__":
    sys.exit(main())
