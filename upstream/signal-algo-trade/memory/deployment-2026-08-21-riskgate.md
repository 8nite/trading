---
title: signal-api Risk Gate Deploy — 2026-08-21
date_modified: 2026-08-21
tags: [deploy, risk-gate, signal-api, mt4, mission, rollback, close-exempt-fix]
status: active
related: [risk-gate-2026-08-21, LATEST-SUMMARY, engine-bargap-fix-2026-08-21, long-history-verdict-2026-08-21]
---

# signal-api Risk Gate Deploy — 2026-08-21

## What was deployed

Image `registry.nexvision.cc/8nite/signal-api:mt4-riskgate-20260821` to k8s ns
`algotrade`, replacing `mt4-fix-20260821c`. This image includes:

1. **Risk gate package** (`internal/riskgate`) — built by mt4-risk-gate feature,
   wired into publish + ingest paths behind `RISK_GATE_ENABLED` flag (default OFF).
2. **MaxPositionsPerSymbol CLOSE exemption fix** — pre-existing bug in
   `internal/risk/engine.go` where the `MaxPositionsPerSymbol` check did not
   exempt CLOSE signals, so a CLOSE at max positions was rejected
   (`max_positions_per_symbol`). Fixed by adding
   `req.Action != model.SignalActionClose` to the check condition (mirrors
   the existing `MinSignalInterval` CLOSE exemption). Regression test added:
   `TestCheckMaxPositionsCloseExempt`.
3. **Healthz always surfaces trading_state** — previously `trading_state` was
   only shown in healthz when `RISK_GATE_ENABLED=on`. Now always present
   (defaults to `ACTIVE`) so operators can see the kill-switch state even
   with the gate off (required by VAL-MT4-016: both fields present post-deploy
   with gate initially off).

## Deploy details

- **Image tag:** `mt4-riskgate-20260821`
- **Previous image tag:** `mt4-fix-20260821c`
- **Registry:** `registry.nexvision.cc/8nite/signal-api`
- **k8s namespace:** `algotrade`
- **Strategy:** Recreate (single replica)
- **RISK_GATE_ENABLED:** `false` (explicitly set in deployment.yaml; config default is also false)
- **TRADING_STATE_FILE:** `/data/trading-state.txt` (on existing PVC, hot-reloadable)
- **Pod:** `signal-api-c9bbc8fdb-wlvsf` 1/1 Running, 0 restarts

## Post-deploy healthz verification

```
$ curl -sf https://signal-api.nexvision.cc/healthz | jq .risk_gate
{
  "enabled": false,
  "trading_state": "ACTIVE"
}
```

Both `risk_gate.enabled` and `risk_gate.trading_state` fields present. Gate
is OFF (zero behavior change). TradingState is ACTIVE (default).

## Validation evidence (predates build/push)

- `go test ./...` green: 2026-08-21T22:59:19Z (all packages ok, including
  `internal/risk` with new `TestCheckMaxPositionsCloseExempt` and
  `internal/riskgate` with 29 tests)
- `go test -race ./internal/risk/... ./internal/riskgate/...` green
- `go vet ./...` clean
- Docker build: 2026-08-21T23:00Z (after test evidence)
- Docker push: 2026-08-21T23:01Z
- kubectl apply + rollout: 2026-08-21T23:02Z

## Rollback one-liner

```bash
# Rollback to previous image (env vars RISK_GATE_ENABLED=false + TRADING_STATE_FILE
# are harmless with the old image — no config revert needed):
kubectl -n algotrade set image deployment/signal-api signal-api=registry.nexvision.cc/8nite/signal-api:mt4-fix-20260821c && kubectl -n algotrade rollout status deployment/signal-api
```

If a full deployment.yaml revert is also needed (to remove the new env vars):
```bash
# Edit k8s/deployment.yaml: revert image tag to mt4-fix-20260821c, remove
# RISK_GATE_ENABLED + TRADING_STATE_FILE env vars, then:
kubectl apply -f k8s/deployment.yaml && kubectl -n algotrade rollout status deployment/signal-api
```

## How to enable the risk gate (future)

1. `kubectl -n algotrade set env deployment/signal-api RISK_GATE_ENABLED=true`
2. Configure threshold env vars as needed (see risk-gate-2026-08-21.md for full list)
3. `kubectl -n algotrade rollout status deployment/signal-api`
4. Verify: `curl -sf https://signal-api.nexvision.cc/healthz | jq .risk_gate`
   → `{"enabled": true, "trading_state": "ACTIVE"}`

## How to flip TradingState (updated 2026-09-10 — image is distroless)

The original `kubectl exec ... sh -c 'echo HALTED > /data/trading-state.txt'`
recipe NO LONGER WORKS: the current signal-api image has no shell (exec dies
with `exec: "sh": executable file not found in $PATH`). Use the env override
instead (highest priority; triggers a one-pod rollout, ~seconds):

```bash
# HALT/REDUCE new entries (closes still allowed):
kubectl -n algotrade set env deployment/signal-api TRADING_STATE=REDUCING
kubectl -n algotrade rollout status deployment/signal-api --timeout=120s
# Verify:
curl -sf https://signal-api.nexvision.cc/healthz | jq .risk_gate.trading_state  # → "REDUCING"

# Resume (removes the env override; falls back to file/default ACTIVE):
kubectl -n algotrade set env deployment/signal-api TRADING_STATE-
```

State semantics: REDUCING/HALTED deny new entries; CLOSE always allowed.
**CURRENT STATE (2026-09-10): REDUCING** — real MT4 ticks absent since
2026-08-21, three live orders executed on synthetic bars (SPX500 −$81.68 cap
breach). See [[mt4-synthetic-tick-gate-2026-09-10]].

## Files changed

- `signal-api/internal/risk/engine.go` — CLOSE exemption added to MaxPositionsPerSymbol check
- `signal-api/internal/risk/engine_test.go` — `TestCheckMaxPositionsCloseExempt` regression test
- `signal-api/internal/api/server.go` — healthz always surfaces `trading_state`
- `signal-api/k8s/deployment.yaml` — image tag + RISK_GATE_ENABLED + TRADING_STATE_FILE env vars
