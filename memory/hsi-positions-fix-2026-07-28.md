---
title: HSI Open Positions — reconstruct from journal, not state files
date_modified: 2026-08-13
tags: [hsi, dashboard, bug-fix, positions, journal]
status: active
related: [INDEX, hsi-decisions-tab-2026-07-24]
---

# HSI Open Positions — reconstruct from journal

## Symptom (2026-07-28)
HSI Options page showed rows in the "Open Positions" table with only the `id`
column populated; `symbol`, `side`, `qty`, `entry`, `mark`, `pnl`, `expiry` all
rendered as `—`/null.

## Root cause
`getHSIPositions()` in `lib/hsi.ts` was reading `data/state/HK_HSI*.json`
(local dev) and Mongo `hsi_state` collection (k8s). Those sources only hold the
**trailing-stop sidecar** written by `_save_state()` in
`position_monitor.py:223` — i.e. `{ high_water, updated_at, trail_armed? }`.
They have NO position fields. `hasPositionFields` was almost always false so
most rows were dropped; the few that survived the `fresh` gate still had
nothing the page could render.

## Source of truth
The journal (`memory/trades/trades-*.jsonl` locally, Mongo `hsi_trades` on k8s)
is the canonical record. Two row shapes compose into an open position:

- **SUBMITTED row** (execution.py:194) — `direction`, `code`, `name`, `strike`,
  `expiry`, `qty`, `ask`, `mid`, `est_cost_hkd`, `order_id`, `status`
- **MONITOR row** (position_monitor.py:821) — `kind:"monitor"`, `action`
  (HOLD / CLOSE_STOP / CLOSE_TAKE / CLOSE_TRAIL / CLOSE_DTE_URGENCY /
   CLOSE_TIME_EXIT / NO_QUOTE / ORPHAN), `qty`, `entry_cost`, `current_bid`,
  `current_ask`, `pnl_pct`, `realized_pnl_hkd` (only on close confirmation)

A code is "open" iff it has a SUBMITTED row with positive entry cost AND no
later CLOSED / ERROR row supersedes it. This is exactly the semantics of
`_load_entry_costs` in `position_monitor.py:243`.

## Fix (lib/hsi.ts)
Added `positionsFromJournal(rows)` helper and rewrote both code paths
(`mongoHSIState` + file fallback in `getHSIPositions`) to call it.

Field mapping (the page reads `data.<field>`):
- `symbol` ← `code`
- `side` ← `"LONG"` (execution.py only ever BUYs to open)
- `direction` ← from SUBMITTED row (CALL / PUT)
- `qty` ← from monitor row, fallback to submit
- `entry_price` ← `monitor.entry_cost` (authoritative) → submit `ask` / `mid` / `est_cost_hkd`
- `mark` ← `(current_bid + current_ask) / 2`, or whichever side is non-zero
- `pnl` (absolute HKD) ← `pnl_pct × entry_cost × qty` (pnl_pct from monitor)
- `expiry` ← from SUBMITTED row
- `status` ← derived: monitor + CLOSE_* → `CLOSING`; monitor + anything else →
  `MONITOR`; submit-only → `submit.status` (e.g. `SUBMITTED`). Monitor rows
  historically omit `status`, so derive from `action` / `kind`.
- `action` ← latest monitor `action` (HOLD, etc.)

Drops: `kind:"skip"` / `kind:"decision"` (attribution only); `status:"DRY_RUN"`
(never placed); `status:"CLOSED"` / `status:"ERROR"` / `status.startsWith("ERROR")`
(supersedes open). The ERROR-prefix check is stricter than Python's exact
`"ERROR"` match — failed orders should never show as open positions.

## Follow-up (2026-08-13): expired positions showed as open forever

Symptom: positions table (3 rows) didn't match trades table (1 trade). Two
June-29-expiry positions (`HK.HSI260629C24800000`, `HK.HSI260629C25200000`)
still showed as open with month-old marks.

Root cause: `position_monitor.py` iterates **broker** positions; when an option
expires the broker silently drops it and the monitor only prunes its orphan
counter (`position_monitor.py:777-785`) — it never journals a CLOSED row for a
journal-tracked code that left the broker. So the journal permanently lacks a
close for expired-worthless / auto-settled / manually-closed positions, and the
dashboard's journal reconstruction kept them open forever.

Fix (`lib/hsi.ts`): added `hktToday()` + `optionExpiry(code, submit)` helpers;
`positionsFromJournal` now drops any position whose expiry is strictly before
today-HKT. Expiry comes from the SUBMITTED row's `expiry` field, with fallback
parsing from the Futu code (`HK.HSI260629C25200000` → `2026-06-29`). On expiry
day itself (HKT) the position still shows — correct, it's still live.

K8s note: the Mongo path self-heals for the same data because
`mongoHSITrades` filters `pushedAt >= now-31d` and old docs stop being
re-pushed, but the expiry filter protects both paths uniformly (and the local
file fallback, which reads all 45 journal files).

Follow-up idea (not done): make `position_monitor.py` journal a
`status=CLOSED, action=CLOSE_EXPIRED` row when a tracked entry's code vanishes
from the broker after expiry, so the journal itself self-heals.

## Why the sidecar exists
`data/state/HK_HSI<code>.json` is a per-position trailing-stop marker, written
from `_save_state()` whenever the high-water mark or `trail_armed` flag
changes. The file `updated_at` field reflects when the trail last moved, not
when the position opened/closed. Do NOT use these as a positions source.

## Verification
Local smoke test (27 journal files, 549 rows) found 2 open CALLs:
- `HK.HSI260629C24800000` ×5, entry 238, mark 185.5, pnl −285 HKD, MONITOR/HOLD
- `HK.HSI260629C25200000` ×5, entry 222, status SUBMITTED (never monitored/closed)

`npm run typecheck` and `npm run lint` both clean.
