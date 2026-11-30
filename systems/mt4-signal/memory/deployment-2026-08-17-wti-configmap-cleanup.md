---
title: Deployment 2026-08-17 — remove stale WTI strategy from configmap
date_modified: 2026-08-17
tags: [deployment, configmap, wti, housekeeping, health-check]
status: deployed-verified
related:
  - "[[LATEST-SUMMARY]]"
  - "[[deployment-2026-06-23]]"
---

# Deployment 2026-08-17 — remove stale WTI strategy from configmap

## What changed

Removed superseded `WTI_v2026-07-04-stops-fix.pine` (41,026 bytes) from cluster `configmap/signal-api-strategy`. The active `WTI_v2026-08-14-overlap-session.pine` remains; local repo `signal-api/strategy/` already had only the active file. Duplicate surfaced via `GET /healthz` strategies.warnings: "multiple strategy files matched symbol WTI".

## Key lesson: `kubectl apply` MERGES — it does NOT remove absent keys

`kubectl apply -f configmap.yaml` with the stale key removed said "configured" but left the key in place (apply only manages keys present in the manifest). Must use `kubectl replace -f configmap.yaml` to wholesale-replace a configmap and drop keys.

## Deploy steps executed

1. Pulled `.data` from cluster configmap (`kubectl get configmap signal-api-strategy -o jsonpath='{.data}'`)
2. Dropped stale key; verified all 5 remaining keys match repo byte-for-byte (`diff` against `signal-api/strategy/`)
3. `kubectl replace -f configmap.yaml` (NOT apply)
4. `kubectl rollout restart deployment/signal-api` + rollout status
5. Verified: warnings=null, 5/5 symbols live, bars_total flowing (11,542 → 11,564), signals_active=56 unchanged

## Notes

- signal-api pod is distroless (no sh/ls) — cannot exec in; verify via healthz/API endpoints only.
- Runtime strategy pick is alphabetical-last (`strategies[len(strategies)-1]`); keep exactly one `.pine` per symbol in the configmap (AGENTS.md rule).
- Full daily health check report: `logs/codex-system-debug/LATEST-SUMMARY.md` (2026-08-17).
