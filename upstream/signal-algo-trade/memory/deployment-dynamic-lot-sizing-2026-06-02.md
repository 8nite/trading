---
date_modified: 2026-06-02
tags: [deployment, dynamic-lot-sizing, server-side, manual-ea-step-pending]
status: deployed
related: [dynamic-lot-sizing-2026-06-02, ea-risk-cap-wti-block-2026-06-02, h1-strategy-starvation-2026-06-02, MT4-Executor-EA]
---

# Dynamic-Lot-Sizing Server Deployment — 2026-06-02

## What shipped

**Server side** is fully live. The `signal-api` now:
- Accepts `POST /api/v1/symbol-spec` from EAs to register contract specs (tick_size/tick_value/min_lot/max_lot/lot_step)
- Computes `suggested_lots` automatically on every signal publish (8dp precision, floor to lot_step, clamped to min/max)
- Falls back to `g_cfgLots` (currently 0.07) when no spec registered
- Reads balance from the latest `SyncPositionsRequest` (any consumer)
- Logs warnings when balance is >5min stale

**Image:** `registry.nexvision.cc/8nite/signal-api:dynamic-lots-20260602` (digest `sha256:48c8f6cbfc4ff2070c638a4eafd02ce1f202c8c9279dc62d104e4ca3b193ddb9`)
**Pod:** `signal-api-759686c54f-8ntj6` (replaced `signal-api-7958644d5b-8f5nv`)
**Rollout:** `kubectl set image deployment/signal-api -n algotrade signal-api=...` → `successfully rolled out`

## End-to-end verification (2026-06-02 19:55Z)

| Test | Result |
|---|---|
| `POST /api/v1/symbol-spec` (consumer key) | HTTP 201 ✓ |
| `POST /api/v1/symbol-spec` (admin key) | HTTP 201 ✓ |
| `POST /api/v1/symbol-spec` (no key) | HTTP 401 ✓ |
| `POST /api/v1/positions/sync` with balance+equity | `{inserted:1, success:true}` ✓ |
| `/readyz` | `status:ready, success:true` ✓ |
| `/healthz` bars freshness | 5/5 fresh (USDINDEX recovered from 194s) ✓ |

## What still needs manual work

**The MT4 EA v2.08 is NOT yet pushed to the broker terminal.** This is a manual step that has to happen on the MT4 host (out-of-band from this machine).

The EA must be:
1. Recompiled with `releases/mt4/executor-ea/releases/SignalExecutor.mq4`
2. Loaded onto the broker's MT4 terminal
3. The OnInit will call `PostAllSymbolSpecs()` which sends tick_size/tick_value/min/max/step to the server for all 5 symbols
4. The OnPoll will check `signal.suggested_lots` and prefer it over `g_cfgLots`

**Until v2.08 is loaded on the terminal, the server computes `suggested_lots` correctly but the EA doesn't see it.** WTI trades will continue at the static 0.07 lots.

## Rollback

If the new server version breaks anything:
```bash
kubectl set image deployment/signal-api -n algotrade signal-api=registry.nexvision.cc/8nite/signal-api:20260528-all-5-instruments
kubectl rollout status deployment/signal-api -n algotrade
```

The previous image tag was `20260528-all-5-instruments` (May 28 deployment, no dynamic-lot-sizing).

## What to watch

1. **First WTI signal after EA v2.08 push:** Should see log line `ResolveOrderLots: lotsSource=suggested lots=0.XXX` in the EA log.
2. **Server logs:** `computeSuggestedLots: symbol=WTI entry=... SL=... risk=... lots=0.XXX` when signal is published.
3. **If balance sync breaks:** No `suggested_lots` on signals (falls back to 0.07 silently) — daily monitor should still see WTI trades.

## Open items (not blocking)

- `/api/v1/symbol-spec` has no GET endpoint (only POST). Useful for debugging but not required.
- Healthz executor block shows `"Poll heartbeat: no active signal for BTCUSD"` (just the polling log, expected).
- The `Position` struct uses `direction` not `side` (camelCase), and `ticket` is a string not a number. Document for future MT4 EA development.
