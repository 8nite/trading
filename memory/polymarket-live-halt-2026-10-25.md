---
title: Polymarket live halt — 2026-10-25
date_modified: 2026-10-25
tags: [polymarket, live-trading, halt, oversight]
status: active
related: [polymarket-live-results-2026-10-24, polymarket-dashboard-2026-09-19]
---

# Polymarket live auto-pilot halted (2026-10-25 ~00:58Z)

Operator halt after the first real session (2026-10-24) closed **−$12.71**
(10W/29L, pUSD 187.46/200.17, $0 open). Diagnosis: −EV entries (31.9¢ avg at
~26% hit), no exit leg, one-day concentration — full analysis + resume gates
live upstream in `~/prediction-market/memory/live-halt-and-resume-plan-2026-10-25.md`.

## Expected dashboard state (no code change needed)

- `/polymarket` live panel: `live_enabled=false, auto_pilot=false` badges,
  ledger frozen at 114 rows, P&L static at −$12.71 (chain balance stops moving
  except redemptions — all 10 wins already redeemed, verified 0.000000).
- `/api/health` polymarket source: live surface still reachable (engine up,
  paper running) — halt is a state flag, not an outage. `halt` field stays null
  (operator env-gate, not recon halt); do NOT add a halt azure alert for this —
  it is the intended state.
- Paper engine unaffected (equity ~$61.9k, restart-recovery intact).

## Resume watch

Resume needs R1–R5 upstream (loss-halt feed, mirror cap sweep, constrained
envelope). When auto-pilot flips back on, the live panel + Telegram digest
resume automatically from the ledger. Nothing to pre-deploy here.
