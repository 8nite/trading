---
title: MT4 exec GET_BARS + EA auto-deploy pipeline — 2026-09-16
date_modified: 2026-09-16
tags: [mt4, signal-api, exec-queue, ea-deploy, tick-debug]
status: active
related: [mt4-synthetic-tick-gate-2026-09-10, deployment-2026-08-21-riskgate]
---

# GET_BARS + EA auto-deploy — 2026-09-16

## Why
"no MT4 ticks" since 08-21 with a healthy terminal; synth-fill logs can't tell
frozen history from dead feed, and the v3.14 exec queue had no bar-fetch.
Also: every EA change needed manual MetaEditor compile+attach by the user.

## What changed
- `signal-api/internal/model/types.go`: `ExecGetBars = "GET_BARS"`.
- `signal-api/internal/api/server.go`: enqueue accepts it (symbol required,
  read-only — bypasses the REDUCING entry gate like SPEC/ACCOUNT).
- EA v3.15 (`trading-dashboard/ea/SignalTrader.mq4`, served by dashboard
  `GET /api/ea`): `GET_BARS` handler + `BuildBarsDataJson` (last 5 closed M1
  bars + terminal_time + bars_available). Fixed count of 5 — no protocol change.
- `trading-dashboard/ea/Watch-SignalTrader.ps1`: terminal-PC watcher (poll
  version → backup → metaeditor `/compile` → restart target instance only by
  exe path → rollback on failure). Needs 3 config values on the PC.
- Deployed `signal-api:exec-getbars-20260916` (tests PASS, health ok REDUCING).

## Verify next
1. User runs watcher → EA 3.15 attached (healthz `ea_version=3.15`).
2. `POST /exec/commands {"type":"GET_BARS","symbol":"XAUUSD"}` → bar times
   tell frozen vs live. If live → lift REDUCING.

## Outcome (same evening)
Watcher deployed v3.15 end-to-end (compile 0 errors/18 warnings, target-only
restart). GET_BARS proved **real ticks flowing**: XAUUSD/BTCUSD/WTI/SPX500 M1
bars seconds old with real volumes. USDINDEX last real bar 76 min old (thin,
watch it). `TRADING_STATE` env override removed → gate back to ACTIVE;
denials stopped. Root trigger for recovery was the terminal restart+reattach
(ticks had been dead since 08-21).
