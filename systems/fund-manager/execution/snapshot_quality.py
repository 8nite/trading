"""Shared positions_value plausibility guard for risk_snapshots writers.

Baseline findings (2026-08-28, artifacts/research/fm-improvement-2026-08-27):
- EOD/daily snapshots (risk.circuit_breakers.write_snapshot, source='eod'/
  'scheduled') omit positions_value entirely — always null on read.
- One post-2026-07-23 intraday snapshot carried a raw negative
  positions_value (legacy sign-bug class on the shared account).

Contract (architecture.md §4): every risk_snapshots writer emits
positions_value as a finite non-negative number when positions data is
available, otherwise an explicit null plus positions_value_source /
positions_value_reason. Raw negative values are never written. Both live
writers use this one rule.
"""

import math


def sanitize_positions_value(raw):
    """Classify a raw positions_value into (value_or_None, source, reason).

    - finite non-negative -> (round(value, 2), "ok", origin description)
    - None / non-numeric  -> (None, "unavailable", why)
    - non-finite          -> (None, "implausible", why)
    - negative            -> (None, "implausible", why) — never written raw
    """
    if raw is None:
        return None, "unavailable", "positions_value not provided"
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None, "unavailable", f"non-numeric positions_value: {raw!r}"
    if not math.isfinite(value):
        return None, "implausible", "non-finite positions_value"
    if value < 0:
        return (
            None,
            "implausible",
            "negative positions_value (legacy sign-bug class; not written raw)",
        )
    return round(value, 2), "ok", "broker long+short market value"


def capture_positions_value(get_account_fn):
    """Read the account via get_account_fn and sanitize positions_value.

    get_account_fn must return the execution.risk.get_account dict shape
    (long_market_value / short_market_value keys). Broker/account failures
    degrade to an explicit null with an "unavailable" reason — snapshots
    are still written.
    """
    try:
        acct = get_account_fn()
        raw = acct["long_market_value"] + acct["short_market_value"]
    except Exception as exc:  # account read failed: still emit a snapshot
        return None, "unavailable", f"account read failed: {type(exc).__name__}"
    return sanitize_positions_value(raw)
