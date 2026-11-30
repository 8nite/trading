---
title: FM Trail-Loop Shared-Account Scope Fix
date_modified: 2026-08-28
tags: [fund-manager, safety, account-scope, trail-loop, chandelier, alpaca, mongo]
status: active
related: [mission-trading-systems-2026-08-22, fm-m4-promotion-2026-08-27, fund-manager-day-trade-guard-2026-08-20]
---

# FM Trail-Loop Shared-Account Scope Fix

## Incident

The Alpaca paper account is shared with the AI-team sleeve. On 2026-08-26,
the FM chandelier trail loop enumerated the raw account and submitted sell
orders for non-FM lots RGLD, PLTR, and TDY. Those symbols were absent from
the FM `positions` tracking collection.

## Fix

`execution/risk.py::_fm_tracked_symbols()` is now the single ownership
boundary for FM exits. It reads the `positions` collection, accepts only
explicitly `OPEN`/`ACTIVE` records, normalizes ticker symbols, and fails
closed on an empty or unavailable ledger. Trail/chandelier exits, auto-exit
stop-loss scans, signal sells, and the manual close CLI intersect broker
positions with this set before submitting. Held-ticker enumeration in the
signal engine uses the same intersection. Existing one-sell-per-day and T+1
guards remain in place.

The `position_sleeve_tags` collection is not used as an ownership fallback:
it is an account-wide attribution snapshot and can contain stale or
`Untagged` rows.

## Verification

`tests/test_trail_scope.py` covers a mixed broker fixture with FMONE/FMTWO
and RGLD/PLTR/TDY incident lots. Scoped tests pass, import smoke passes, and
the read-only live `algo_trading` query since 2026-08-26 returned zero sell
documents outside the historical FM positions ledger. One GOOGL trail sell
was present and classified as a historical FM ticker after its position
closed.

No live or supervised order submission was run during the fix because this
feature does not authorize trading activity.
