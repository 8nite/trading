#!/usr/bin/env python3
"""Deterministic FM ownership resync CLI (VAL-SAFE-012).

The sanctioned replacement for ad-hoc `fm.resync-positions` Mongo mutations.
Reads a broker position snapshot (read-only), compares it with the Mongo
`positions` ownership ledger, and — only with ``--apply`` — updates mutable
market fields in place for already-tracked OPEN FM symbols.

Safety (see execution/ownership_reconciler.py):
- default mode is a dry-run report; nothing is written without ``--apply``
- empty/partial/failed broker snapshots mutate nothing and are reported
- broker-only lots are never imported; CLOSED history is never touched
- closure requires positive reconciled FM sell-fill evidence; never deletes
- a sell-fill/order evidence read failure suppresses the closure pass, emits
  a redaction-safe structured degradation, and exits nonzero
- there is no delete/drop/replace path here

Usage:
  .venv/bin/python scripts/resync_positions.py            # dry-run report
  .venv/bin/python scripts/resync_positions.py --apply    # sanctioned update
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.mongo import get_collection
from execution import risk
from execution.ownership_reconciler import reconcile_positions


def collect_fm_sell_fill_symbols(tracked_symbols: set[str]) -> set[str]:
    """Positive reconciled FM sell-fill evidence: filled FM sell orders.

    Reads the FM ``orders`` collection (which records only FM's own orders)
    for filled sells; only symbols already tracked OPEN in the FM ledger can
    be affected downstream.

    Raises on evidence-read failure: the caller must suppress the closure
    pass and report the degradation rather than silently proceed with empty
    evidence (empty evidence must be indistinguishable from "no fills", not
    from "could not read the evidence").
    """
    evidence: set[str] = set()
    cursor = get_collection("orders").find(
        {"side": "sell", "status": "filled", "ticker": {"$in": sorted(tracked_symbols)}}
    )
    for doc in cursor:
        ticker = doc.get("ticker")
        if ticker:
            evidence.add(str(ticker).strip().upper())
    return evidence


def _read_only_discrepancy_report(now) -> dict | None:
    """One hard read-only pass for the discrepancy report (never mutates)."""
    try:
        return reconcile_positions(
            get_collection("positions"),
            risk.get_trading_client(),
            sell_fill_symbols=set(),
            now=now,
            apply=False,  # forced read-only regardless of --apply
        )
    except Exception:
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description="FM ownership-ledger resync (deterministic, non-destructive)")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="write permitted in-place updates (default: dry-run report only)",
    )
    args = parser.parse_args()

    now = datetime.now(tz=timezone.utc)

    # Evidence stage precedes any reconciliation pass: a sell-fill/order
    # evidence read failure must suppress the closure-capable pass entirely —
    # no position may be closed or otherwise mutated from closure inference.
    try:
        tracked = {
            str(d.get("ticker") or d.get("symbol") or "").strip().upper()
            for d in get_collection("positions").find({})
            if str(d.get("status") or "OPEN").upper() in {"OPEN", "ACTIVE"}
            and (d.get("ticker") or d.get("symbol"))
        }
        evidence = collect_fm_sell_fill_symbols(tracked)
    except Exception as exc:
        # Redaction-safe structured degradation: only the exception type is
        # reported (raw messages may embed credentials).  Exactly one forced
        # read-only pass produces the discrepancy report; exit nonzero even
        # when --apply was requested.
        degraded = _read_only_discrepancy_report(now) or {}
        print(json.dumps({
            "snapshot_status": degraded.get("snapshot_status", "unknown"),
            "broker_snapshot_ok": bool(degraded.get("broker_snapshot_ok", False)),
            "updated": [],
            "closed": [],
            "missing_at_broker": sorted(degraded.get("missing_at_broker", [])),
            "broker_only": sorted(degraded.get("broker_only", [])),
            "dry_run": True,
            "degraded": True,
            "evidence_error": {
                "stage": "sell_fill_evidence",
                "degraded": True,
                "error_type": type(exc).__name__,
                "message": "sell-fill/order evidence retrieval failed; closure pass suppressed",
            },
            "generated_at_utc": now.isoformat(),
            "mode": "apply" if args.apply else "dry-run",
        }, indent=2, default=str))
        return 1

    try:
        report = reconcile_positions(
            get_collection("positions"),
            risk.get_trading_client(),
            sell_fill_symbols=evidence,
            now=now,
            apply=args.apply,
        )
    except Exception as exc:
        print(json.dumps({
            "snapshot_status": "failed",
            "broker_snapshot_ok": False,
            "error": f"resync aborted, no mutation: {type(exc).__name__}",
            "dry_run": not args.apply,
        }, default=str))
        return 1

    report["generated_at_utc"] = now.isoformat()
    report["mode"] = "apply" if args.apply else "dry-run"
    print(json.dumps(report, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
