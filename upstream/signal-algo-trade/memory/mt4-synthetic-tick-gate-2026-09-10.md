---
title: MT4 synthetic-tick gate — 2026-09-10
date_modified: 2026-09-10
tags: [mt4, signal-api, synthetic-bars, risk-gate, trading-state, incident, approval]
status: active
related: [deployment-2026-08-21-riskgate, daily-monitor-2026-09-10, ea-v312-bar-upload-deadlock-fix-2026-09-02, LATEST-SUMMARY]
---

# MT4 synthetic-tick gate — 2026-09-10

## Incident (from today's MT4 daily brief, `status: broken`)

The multi-week publication stall broke at 13:30–13:47Z on 2026-09-10: the
engine published 3 signals (XAUUSD LONG, WTI SHORT, SPX500 LONG) computed on
**synth-filled bars** ("no MT4 ticks" for all 8 symbols since 2026-08-21), and
the executor placed 3 real MT4 orders. SPX500 stopped out in 8 minutes for
**−$81.68**, breaching the $40 per-trade cap. Approved item
`mt4.appr-realticks-gate-2026-09-10` sanctioned `TRADING_STATE=REDUCING` as
the interim gate.

## What was applied

- `kubectl -n algotrade set env deployment/signal-api TRADING_STATE=REDUCING`
  (env override; one rollout). Verified live:
  `healthz → risk_gate={"enabled":true,"trading_state":"REDUCING"}`.
- Effect: all NEW entries denied at publish; CLOSE/exposure-reduce still
  allowed (open XAUUSD/WTI positions remain managed).
- Restore once real ticks return: `kubectl -n algotrade set env
  deployment/signal-api TRADING_STATE-` (see
  [[deployment-2026-08-21-riskgate]] for the corrected procedure — the old
  `kubectl exec ... sh` file-write recipe is dead on the distroless image).

## SPX500 override review (approved `mt4.appr-spx500-rollback-2026-09-10`)

Reviewed, **not removed**: the documented 20-trade rollback gate is not
crossed (last-20 45% WR / PF 0.87 / net −$20.71 vs gate net<−$30 or PF<0.5).
The single-trade cap breach is neutralised by REDUCING (blocks SPX500 new
entries with all others). No pine/ConfigMap change. Re-review when ticks
return.

## Follow-ups (not yet built)

1. **Terminal-side fix is the root cause** — real MT4 ticks must be restored
   (MANUAL, user action; see daily-monitor-2026-09-10).
2. **Durable auto-gate**: EA/collector should flag synthetic bars on ingest so
   the server can deny entries while `(no MT4 ticks)` holds, instead of an
   operator-managed state. Needs an EA bar field (e.g. `synthetic: true`) +
   server gate; not implemented.
3. Confirm whether the 2 still-open synthetic-price positions (XAUUSD
   249544582, WTI 249544768) should be closed manually.
