"""Deterministic, ownership-preserving FM position resync (VAL-SAFE-012).

Mongo ``positions`` is the durable FM ownership/history ledger, never a
replaceable broker mirror.  This module is the ONLY sanctioned resync path and
follows hard safety rules:

- Only already-tracked OPEN/ACTIVE FM symbols that the broker snapshot also
  shows (the intersection) receive in-place updates of mutable market fields,
  addressed by ``_id`` via ``$set``.
- A broker snapshot that is empty, partial, or failed mutates nothing; every
  tracked OPEN symbol absent from it is reported as ``missing_at_broker`` and
  stays OPEN and exit-eligible.
- Broker-only lots (shared-account sleeves) are reported as ``broker_only``
  and are never imported into the ledger.
- CLOSED history records are never touched.
- A record may be marked CLOSED only from positive reconciled FM sell-fill
  evidence AND broker confirmation that the position is gone.  Records are
  never deleted.

There is deliberately no delete/drop/replace path in this module or its CLI.
"""

from __future__ import annotations

from datetime import datetime, timezone

MUTABLE_FIELD_MAP = {
    # broker attribute -> ledger field (mutable market data only)
    "current_price": "current_price",
    "market_value": "market_value",
    "unrealized_pl": "unrealized_pl",
    "unrealized_plpc": "unrealized_plpc",
    "qty": "qty",
}

OPEN_STATUSES = {"OPEN", "ACTIVE"}


def _normalize_broker_position(raw) -> dict | None:
    """Accept alpaca-style objects or plain dicts; return a plain dict."""
    if raw is None:
        return None
    if isinstance(raw, dict):
        symbol = raw.get("symbol")
        data = raw
    else:
        symbol = getattr(raw, "symbol", None)
        data = raw
    if not symbol:
        return None
    out = {"symbol": str(symbol).strip().upper()}
    for attr in MUTABLE_FIELD_MAP:
        value = data.get(attr) if isinstance(data, dict) else getattr(data, attr, None)
        if value is not None:
            try:
                out[attr] = float(value)
            except (TypeError, ValueError):
                pass
    return out


def _broker_view(broker_positions) -> tuple[bool, str, dict[str, dict]]:
    """Return (snapshot_ok, status, symbol->data map). Empty/failed fail closed."""
    if broker_positions is None:
        return False, "failed", {}
    try:
        items = list(broker_positions)
    except Exception:
        return False, "failed", {}
    if not items:
        # An empty snapshot is treated like a failed one: a genuinely flat
        # shared account still must not erase FM ownership, and the closure
        # path requires positive reconciled evidence with broker confirmation.
        return False, "empty", {}
    view: dict[str, dict] = {}
    for raw in items:
        normalized = _normalize_broker_position(raw)
        if normalized:
            view[normalized["symbol"]] = normalized
    return True, "ok", view


def reconcile_positions(
    positions_collection,
    broker,
    *,
    sell_fill_symbols=frozenset(),
    now: datetime | None = None,
    apply: bool = False,
) -> dict:
    """Reconcile the FM ledger with one broker snapshot.

    ``broker`` is an object exposing a read-only ``get_all_positions()``.
    ``sell_fill_symbols`` carries positive FM sell-fill evidence (symbols with
    a filled FM sell order).

    Non-mutating by default (VAL-SAFE-012): omitting ``apply`` is a dry run —
    the plan is reported and no write is issued.  Every mutating caller must
    opt in explicitly with ``apply=True``.
    """
    raw_snapshot = None
    if broker is not None:
        try:
            raw_snapshot = broker.get_all_positions()
        except Exception:
            raw_snapshot = None  # broker failure fails closed, mutates nothing
    snapshot_ok, snapshot_status, broker_map = _broker_view(raw_snapshot)
    if now is None:
        now = datetime.now(tz=timezone.utc)

    report = {
        "snapshot_status": snapshot_status,
        "broker_snapshot_ok": snapshot_ok,
        "updated": [],
        "closed": [],
        "missing_at_broker": [],
        "broker_only": [],
        "dry_run": not apply,
    }

    docs = list(positions_collection.find({}))
    open_docs = []
    for doc in docs:
        status = str(doc.get("status") or "OPEN").upper()
        if status not in OPEN_STATUSES:
            continue  # CLOSED history is never touched
        symbol = str(doc.get("ticker") or doc.get("symbol") or "").strip().upper()
        if not symbol:
            continue
        open_docs.append((doc, symbol))

    if not snapshot_ok:
        # Fail closed: report discrepancies, mutate nothing.
        report["missing_at_broker"] = sorted({symbol for _, symbol in open_docs})
        report["broker_only"] = []
        return report

    broker_symbols = set(broker_map)
    tracked_symbols = {symbol for _, symbol in open_docs}

    report["missing_at_broker"] = sorted(tracked_symbols - broker_symbols)
    report["broker_only"] = sorted(broker_symbols - tracked_symbols)

    evidence = {str(s).strip().upper() for s in sell_fill_symbols or set()}

    for doc, symbol in open_docs:
        doc_id = doc["_id"]
        if symbol in broker_map:
            # Already-tracked OPEN intersection: update mutable market fields
            # in place, preserving ownership identity and history fields.
            fields = {
                ledger_field: broker_map[symbol][attr]
                for attr, ledger_field in MUTABLE_FIELD_MAP.items()
                if attr in broker_map[symbol]
            }
            fields["last_resync_at"] = now
            if apply:
                positions_collection.update_one({"_id": doc_id}, {"$set": fields})
            report["updated"].append({"_id": doc_id, "symbol": symbol, "fields": fields})
        elif symbol in evidence:
            # Positive reconciled FM sell-fill evidence AND the broker no
            # longer shows the lot: mark CLOSED.  Never delete.
            fields = {
                "status": "CLOSED",
                "closed_at": now,
                "close_reason": "reconciled_fm_sell_fill",
            }
            if apply:
                positions_collection.update_one({"_id": doc_id}, {"$set": fields})
            report["closed"].append({"_id": doc_id, "symbol": symbol, "fields": fields})
        # Else: missing at broker — keep OPEN, owned, exit-eligible; already
        # reported in missing_at_broker.

    return report
