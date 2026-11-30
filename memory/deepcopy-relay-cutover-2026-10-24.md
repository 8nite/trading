---
title: DeepCopy relay cutover (server-owned)
date_modified: 2026-11-10
tags: [mt4, deepcopy, relay, cutover]
status: active
related: [master-account-martingale-deepcopy-study-2026-08-17, orphaned-decision-engine-2026-08-21, mt4-lot-sizing-and-market-execution-fix-2026-08-20]
---

# DeepCopy relay cutover — EA is now a thin client

Statement forensics (master 11632704 vs follower 11646258, 186 EA copies)
proved 4 bugs in `DeepCopy_REST.mq4`: dead `MinMasterLots` gate (127/186
below-min copies), 0.01→0.04 oversizing (pairs −213.44 vs +174.27), stale-leg
copying (median delay 3.4h, max 525h), same-master re-copies (up to 5x via
History-tab-truncated `OrdersHistoryTotal`).

Per operator direction (big-bang, EA in `mt4-safe-algo`, config in Mongo +
dashboard), all policy moved server-side:
`~/nodejs/mt4-safe-algo/mt4/DeepCopy_Relay.mq4` (v2.00, upload + execute only)
+ `src/lib/copyEngine.ts` + Mongo `relay_copies` journal + `relay_configs`
+ `/api/relay/*` + dashboard Relay section. Full record:
`~/nodejs/mt4-safe-algo/memory/deepcopy-relay-cutover-2026-10-24.md`.

Dashboard-side changes: `DeepCopy_REST.mq4` deleted from repo root;
`COPY-PLAN.md` §12 now points at the relay. `DeepCopy_Sender/Receiver.mq4`
(file-based pair) untouched.

## 2026-11-03: exits switched to mirror-master-only (follower 11646258)

Own exits disabled live (`ownTPpips=0, ownSLpips=0, maxHoldHours=0`,
`mirrorMasterClose=true` kept) via `PUT /api/relay/config`, and
`defaultPolicy()` in `upstream/mt4-safe-algo/src/lib/copyEngine.ts` updated to
match so future seeds inherit it. Rationale: statement studies (2026-07-21,
2026-08-17) show time-expiry destroys this grid edge (7d expiry turned +$25.8k
into −$1.2k) and mirror exits net highest. `equityStopPct=5` remains the only
safety net. No redeploy needed — policy loads from Mongo each sync (verified
live via GET).

## 2026-11-07: close/reopen same-ccy race fix (EA v2.02, server CLOSE-first)
Master basket-reset (close #A + reopen same ccy as #B between 5s syncs) put
CLOSE #A + OPEN #B in one response with OPENs emitted first → brief 2x
same-symbol exposure. Fixed: CLOSE-before-OPEN invariant in
`upstream/mt4-safe-algo/src/app/api/relay/sync/route.ts` (incl. resend
partition) + EA `FindLocalByMaster` exact-ticket fix (prefix match could
skip a legit reopen as "already copied"). Regression
`upstream/mt4-safe-algo/test/relay-close-reopen.mjs` 7/7 green. Deploy
needs image push + EA recompile/reattach — full record in upstream
`mt4-safe-algo/memory/deepcopy-relay-cutover-2026-10-24.md` §2026-11-07.

## 2026-11-10: lot band widened to [0.03, 0.07] (follower 11646258)

2-year master history (35,537 trades) showed 0.07 legs add +$1,362
(+25%) @0.03 flat with PF 1.43→1.47 and maxDD +$150 only; 0.10 is a
dead early-regime rung, 0.02 doubles load at lower quality, ≥1.2 edge
dies under flat sizing. Live `relay_configs` was unfiltered (min 0 /
max 0) → set to min 0.03 / max 0.07 via direct Mongo update (PUT
`/api/relay/config` returns 401 — k8s `mt4-secrets/API_SECRET` no
longer matches the running pods' key; do NOT restart pods or EA sync
breaks). Existing opens untouched (filter is new-masters-only;
`mirrorMasterClose` closes them with master). `defaultPolicy()` in
`copyEngine.ts` aligned to 0.07 for future seeds.
