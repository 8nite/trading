---
title: Relay journal lots self-heal fix (localLots:0 + blank-symbol rows)
date_modified: 2026-10-28
tags: [mt4, deepcopy, relay, journal, bugfix]
---

## Bug (found on health check 2026-10-28)

Relay status showed 7/8 closed copies + the open AUDUSD copy with
`localLots: 0`, and test follower `999998` with a corrupt open row
(`symbol: ""`, `type: ""`, `masterLots: 0`). Root causes, both server-side
(EA correctly sends `OrderLots()`):

1. `decide()` in `src/lib/copyEngine.ts` reconciled journal-open rows with
   `{ ...j, localTicket: live.ticket, status: "open" }` — stale
   symbol/type/lots from the cutover adoption persisted forever. The sync
   route only persisted rows listed in `adopted`, which was emitted solely on
   ticket mismatch / pending-open, so steady-state opens never refreshed.
2. The sync-route adopted upsert wrote `(rep?.symbol || "")` /
   `(rep?.lots ?? 0)` — blanking fields when the live scan momentarily
   missed the position.

## Fix (deployed as `mt4-safe-algo:latest`, sha256:9ed90a30…, 2026-10-28 ~13:0xZ)

- `copyEngine.ts`: open-copy reconciliation now refreshes
  symbol/type/masterLots/localLots from live truth every sync, and emits
  `adopted` when any material field differs (steady-state correct rows emit
  nothing — no write churn; verified with a 3-case harness script).
- `sync/route.ts`: adopted upsert falls back to the stored journal row
  (`rep ?? prev ?? blank/0`) — never blanks material fields.
- Verified live: open AUDUSD `localLots` 0 → 0.03 on the first EA sync after
  rollout; `pendingCommands` 0; `tsc --noEmit` clean.
- Disabled stale test follower: `PUT relay/config {999998: enabled:false}`.
  Its corrupt open row is frozen (EA dead 3d) but now excluded from the
  engine; delete `relay_copies`/`relay_configs` rows for 999998 to remove it
  from status entirely.

## Known gaps (not fixed)

- The 7 already-closed rows keep `localLots: 0` — adopted cutover rows never
  had OPEN commands, so no fill lots exist anywhere to backfill. Forward
  rows are correct.
- Journal still carries no profit/pips — order history is lots+reason only.
  `fillPrice` lives in `relay_commands.result`, not `relay_copies`.
- Relay files (`src/lib/copyEngine.ts`, `src/app/api/relay/`,
  `mt4/DeepCopy_Relay.mq4`) are still UNCOMMITTED in the working tree
  (pre-existing — the cutover was deployed from an uncommitted tree).
  Commit them separately from the unrelated `signals/route.ts`,
  `dashboard/page.tsx`, `yarn.lock` modifications.
- Master 11632704 margin level ~100.05% (103 open grid legs) — not a relay
  bug, but follower divergence (1 leg) will widen on margin stress.
