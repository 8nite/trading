---
title: Ingest fail-closed auth + rehearsal poll/seed hardening 2026-11-25
date_modified: 2026-11-25
tags: [ingest, fail-closed, auth, mirofish, rehearsal, hsi, per-contract]
status: active
related: [fail-closed-reads-astra-port-2026-10-03, mirofish-health-fix-2026-11-14, k8s-deploy-2026-07-22, hsi-pnl-windows-2026-10-29]
---

# Ingest fail-closed auth + rehearsal hardening (2026-11-25, uncommitted working tree)

Three small dashboard-side fixes in the working tree; two were undocumented.

## 1. Ingest auth is now fail-closed (FIXED, was auth bypass on missing env)

`app/api/ingest/[type]/route.ts`: `if (INGEST_KEY && headerKey !== INGEST_KEY)` →
`if (!INGEST_KEY || headerKey !== INGEST_KEY)`. Old logic: unset/empty
`INGEST_KEY` skipped the check and allowed unauthenticated writes. New logic
fails closed like the [[fail-closed-reads-astra-port-2026-10-03]] readers.
Rule: every trust-boundary key check defaults to deny when the env is absent.

## 2. `scripts/mirofish-rehearsal.py`: `poll()` takes `status_key`

`/api/simulation/<id>/run-status` carries terminal state in `runner_status`,
not `status` — polling it on `"status"` never matched and burned the whole
budget on a sim that finished in 18s (hit 2026-11-14). Same file: `build_seed`
falls back to the most recent `news_sentiment.jsonl` rows with a `STALE SEED`
flag + `stale_seed` digest bit instead of seeding empty (outage/weekend gaps
starved entity extraction → prepare failed with 0 nodes).

## 3. HSI per-contract sleeve P&L (already deployed, recorded in deploy history)

`lib/hsi.ts` `HSIStrategyPnL.contracts/perContract` (realized/contracts,
qty-aware) + one line per sleeve card on `/hsi-options` + generalized
expired-unclosed footnote. Live 2026-11-20: s1 10 contracts +20.5/ct, s5 35
+6.4/ct, TOTAL +428 windowed. Deployed as
`hsi-percontract-s1cap-20261120`; full row in [[k8s-deploy-2026-07-22]].
INDEX k8s-image pin updated to match.
