---
title: DeepCopy relay cutover — thin EA, server-side copy engine
date_modified: 2026-10-24
tags: [mt4, deepcopy, relay, copy-engine, cutover]
---

## Summary
Retired the v1 polling EA (`DeepCopy_REST.mq4`, policy in MQL4) and replaced
it with a thin relay: `mt4/DeepCopy_Relay.mq4` (v2.00, state upload + command
execution only) + `src/lib/copyEngine.ts` (pure server-side policy, 9/9
harness tests green) + Mongo journal (`relay_copies`) + per-follower policy
(`relay_configs`, seeded `dryRun:true`) + `POST /api/relay/sync`, `POST
/api/relay/result`, open `GET /api/relay/status`, key-gated `PUT
/api/relay/config` + read-only Relay section on `/dashboard`.

## Why (proven on statements 11632704 vs 11646258, 186 EA copies)
1. `MinMasterLots` gate was `&& SizingMode==2` — dead under mode 4; 127/186
   (68%) copies were 0.01/0.02 starter legs. Engine applies the range always.
2. Mode 4 copied starters at full 0.04 (4x). Matched pairs: follower −213.44
   vs master legs +174.27.
3. `MaxSignalAgeSec=0` copied stale basket legs (delay median 3.4h, p90 ~139h,
   max 525h). Engine default 900s on server `firstSeenAt` (new `$setOnInsert`
   in signals POST; backfills naturally).
4. Same master re-copied up to 5x — journal was file + `OrdersHistoryTotal`,
   which the History-tab date filter truncates. Journal is now Mongo-only,
   closed stays closed, pending-open/result protocol is idempotent.

## Operational notes
- Cutover adopts live v1.09 `DC<master>` positions (same magic 120013):
  master-still-open → journal open; master gone → journal closed (never re-copied).
- EA closed-ticket tracking is memory-only; server reconciles
  journal-open-but-unreported as externally closed — correct after restarts.
- `relay_configs` seeds `enabled:true, dryRun:true` on first sync. Review
  shadow traffic on the dashboard, then `PUT {"dryRun":false}` to go live.
- EA cannot be compiled here — compile `DeepCopy_Relay.mq4` in MetaEditor on
  the terminal PC, attach with the API key, allowlist `https://mt4.nexvision.cc`.
- SECURITY: the deleted v1.07 EA carried a hardcoded prod API key, and the
  same key is base64 in `k8s/deployment.yaml` (+ probe headers). Rotate
  `API_SECRET` (k8s secret, SignalUploader/relay EA inputs) post-deploy.

## 2026-11-07: close/reopen same-ccy race fix (v2.02)
- Symptom: master basket-reset (close leg #A + reopen same ccy as #B between
  5s syncs) put CLOSE #A + OPEN #B in ONE sync response, but the route
  emitted OPENs first — EA opened #B before closing #A (brief 2x same-symbol
  exposure; OPEN consumed margin before CLOSE freed it).
- Fix: `sync/route.ts` emits CLOSEs before OPENs (CLOSE-before-OPEN
  invariant), incl. the missed-command resend partition; `copyEngine.ts`
  documents why the closing leg's symbol slot is freed same-response
  (5s deferral alternative rejected — pure lag, no safety gain once ordered).
- Second find: EA `FindLocalByMaster` used a raw prefix match, so a master
  ticket that is a string-prefix of another open leg's ticket
  (DC250093073 vs open DC2500930730) reads as "already copied" and silently
  SKIPS the reopen. Now exact-ticket with digit-boundary check.
- Rechecked, no change needed: never-re-copy is per-master-ticket (reopen =
  new ticket, always eligible); onePerSymbol correctly blocks only while the
  old leg is still live on the master; CLOSE retry already lands every sync
  via the pending-resend block (30min suppression only dedupes command docs).
- Regression: `test/relay-close-reopen.mjs` (7/7 green, `tsc --noEmit`
  clean). Deploy needs: `docker build+push mt4-safe-algo:latest`, recompile
  EA in MetaEditor (v2.02), reattach.
- Deployed 2026-11-08 ~01:41Z: image pushed (`:latest`), rollout restarted
  (2/2 new pods, 0 restarts), relay live verified (pending 0, EA heartbeat
  fresh, 29 open vs master 68). Also added `.dockerignore`
  (node_modules/.next/.git — context 593MB → MBs).
