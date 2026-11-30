---
name: mongodb
description: PROD MongoDB admin access, rotation script, connection method
date_modified: 2026-10-20
tags: [mongodb, k8s, secrets, rotation]
links: [[k8s-cluster]], [[secrets-management]]
---

# MongoDB admin (2026-10-20)

- **Location**: ns `mongodb`, secret `mongodb-new-admin-credentials`,
  keys `MONGO_INITDB_ROOT_USERNAME` / `MONGO_INITDB_ROOT_PASSWORD`.
  Only `StatefulSet/mongodb/mongodb` refs it as env.
  `svc/mongodb-service:27017`, `statefulset/mongodb 1/1`, image `mongo:8.0` (server 8.0.19).
- **Local access**: `ClusterIP 10.43.75.45` not routable from dev host.
  Long-running `kubectl port-forward svc/mongodb-service 27017:27017 -n mongodb`
  already exists → use `127.0.0.1:27017`, `directConnection=True`, `authSource=admin`.
  `pymongo 4.17.0` + `mongosh 2.6.0` available locally.
- **Rotation script**: `scripts/rotate_mongo_admin.py` (secure, no values in logs).
  Nested wrapper invocation only:
  `vault_exec.py --k8s-secret .../USERNAME --env-var MONGO_USER -- vault_exec.py --k8s-secret .../PASSWORD --env-var MONGO_OLD_PW -- python3 scripts/rotate_mongo_admin.py [--verify-only]`
- **Why this shape (earned)**:
  `changeUserPassword` is a `mongosh` helper, NOT a server command (code 59).
  Use `updateUser`. Validated with throwaway users.
  `kubectl patch --patch-file` (merge data only), NOT `create+apply` — apply
  duplicates password base64 into `last-applied-configuration` annotation.
  Pre-persist `0600` recovery file BEFORE DB change (crash-safe); shred on success.
- **Leak 2026-10-20**: metadata inspection printed secret annotation containing
  old-password base64 to tool output (`opencode.db` + LLM). Old pw treated as
  exposed. **Rotated 2026-10-20** (`rotation_ok=True k8s_updated=True`, new len 32).
  Rule: NEVER print secret annotations (`kubectl get secret -o json/yaml/jsonpath`
  on data OR annotations). Use `vault_exec.py --list-k8s/--check-k8s` (names only).
- **Post-rotation probe**: nested wrapper + `pymongo`, `auth_ok=True`,
  38 DBs, e.g. `Deribit/BTCUSDC count~6677 keys=[_id,price,timestamp]`.
  One DB name redacted in output (contains `admin` substring = username).
- Running pod keeps stale `MONGO_INITDB_*` env until restart — harmless (init-only).
  Never run 2 rotations concurrently (last-writer-wins → mismatch).
