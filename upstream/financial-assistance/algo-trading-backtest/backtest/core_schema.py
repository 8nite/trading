"""Validation helpers for the scratch core_state evidence contract.

The live core writer owns the document shape.  This module is deliberately
read-only and small so capability artifacts can validate a scratch collection
without mutating either the source database or the protected sentinel DB.
PyMongo's default BSON decoder returns UTC dates as naive ``datetime`` values,
so both naive BSON UTC values and explicitly UTC-aware values are accepted.
"""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone

CORE_STATE_STATUSES = frozenset({
    "monitor", "hold", "pending", "partial", "filled",
    "deferred_t1", "degraded",
})
CORE_STATE_REGIMES = frozenset({
    "leveraged", "capped_at_1x", "unavailable",
})
CORE_STATE_REQUIRED_FIELDS = frozenset({
    "date", "as_of", "price_as_of", "enabled", "status",
    "degraded_reason", "regime", "lev_target", "target_pct",
    "current_gross_weight", "target_gross_weight", "projected_gross_weight",
    "core_heat_before", "projected_core_heat_after", "confirmed_core_heat",
    "core_max_heat", "current_shares", "target_shares", "projected_shares",
    "cumulative_filled_qty", "applied_filled_qty", "heat_semantics",
    "client_order_id", "broker_order_id", "last_rebalance",
})
CORE_STATE_FLOAT_FIELDS = (
    "lev_target", "target_pct", "current_gross_weight",
    "target_gross_weight", "projected_gross_weight", "core_heat_before",
    "projected_core_heat_after", "confirmed_core_heat", "core_max_heat",
)
CORE_STATE_INT_FIELDS = (
    "current_shares", "target_shares", "projected_shares",
    "cumulative_filled_qty", "applied_filled_qty",
)
_ET_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def is_utc_bson_datetime(value) -> bool:
    """Return whether ``value`` is a BSON-compatible UTC datetime."""
    if not isinstance(value, datetime):
        return False
    if value.tzinfo is None:
        # Default PyMongo decoding strips tzinfo while retaining UTC.
        return True
    return value.utcoffset() == timezone.utc.utcoffset(value)


def validate_core_state(doc: dict) -> list[str]:
    """Return bounded, human-readable schema errors for one state document."""
    if not isinstance(doc, dict):
        return ["document_not_mapping"]
    errors: list[str] = []
    missing = sorted(CORE_STATE_REQUIRED_FIELDS - set(doc))
    errors.extend(f"missing:{field}" for field in missing)
    if not isinstance(doc.get("date"), str) or not _ET_DATE.fullmatch(
            doc.get("date", "")):
        errors.append("date_not_et_session_string")
    for field in ("as_of", "last_rebalance"):
        value = doc.get(field)
        if value is not None and not is_utc_bson_datetime(value):
            errors.append(f"{field}_not_utc_bson_datetime")
    # A degraded no-order evaluation can lack a decision quote; valid states
    # retain the schema field as null.  Any present value must still be UTC.
    if doc.get("price_as_of") is not None and not is_utc_bson_datetime(
            doc.get("price_as_of")):
        errors.append("price_as_of_not_utc_bson_datetime")
    if type(doc.get("enabled")) is not bool:
        errors.append("enabled_not_bool")
    if doc.get("status") not in CORE_STATE_STATUSES:
        errors.append("status_not_enum")
    if doc.get("regime") not in CORE_STATE_REGIMES:
        errors.append("regime_not_enum")
    reason = doc.get("degraded_reason")
    if reason is not None and (
            not isinstance(reason, str) or not reason or len(reason) > 96):
        errors.append("degraded_reason_not_bounded_string")
    if doc.get("heat_semantics") != "incremental_margin_v1":
        errors.append("heat_semantics_mismatch")
    for field in CORE_STATE_FLOAT_FIELDS:
        value = doc.get(field)
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(float(value)) or float(value) < 0):
            errors.append(f"{field}_not_finite_nonnegative")
    for field in CORE_STATE_INT_FIELDS:
        value = doc.get(field)
        if type(value) is not int or value < 0:
            errors.append(f"{field}_not_nonnegative_integer")
    for field in ("client_order_id", "broker_order_id"):
        value = doc.get(field)
        if value is not None and (not isinstance(value, str) or not value):
            errors.append(f"{field}_not_string_or_null")
    return errors


def validate_core_state_collection(rows) -> dict:
    """Aggregate validation results without changing the supplied rows."""
    checked = 0
    invalid: list[dict] = []
    for row in rows:
        checked += 1
        errors = validate_core_state(row)
        if errors:
            invalid.append({
                "id": str(row.get("_id")) if isinstance(row, dict) else None,
                "errors": errors,
            })
    return {"checked": checked, "invalid": invalid, "invalid_count": len(invalid)}
