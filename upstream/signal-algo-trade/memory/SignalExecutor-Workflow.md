---
title: Signal Executor Workflow
date_modified: 2026-04-10
tags:
  - mt4
  - signal-api
  - live-ops
  - troubleshooting
aliases:
  - SignalExecutor Workflow
---

# Signal Executor Workflow

This note extends [[Algo-Trading-Architecture]] and [[Troubleshooting-and-Known-Issues]] for live MT4 execution checks.

The MT4 SignalExecutor EA does not calculate the strategy locally. It polls `signal-api` at `GET /api/v1/signals/poll`, places the broker order in MT4 when an active signal is returned, acknowledges execution with `POST /api/v1/signals/ack`, and keeps broker state current through `POST /api/v1/positions/sync`.

To confirm whether MT4 executed an order, check the `SignalExecutor` logs for `Order placed` and match the ticket to `/api/v1/positions`. A signal ID alone is not enough; the durable proof is an MT4 ticket and a synced position record.

> [!warning]
> On 2026-04-10, the live deployment had placeholder-backed symbols enabled (`WTI`, `BTCUSD`, `USDINDEX`). The WTI placeholder generated real signals and MT4 placed ticket `246816450` for a WTI long at broker minimum lot `0.10`, even though the configured lot size was `0.01`. Production `INSTRUMENTS` and the mounted runtime strategy directory must include only promoted symbols.

The 2026-04-10 live fix constrained `signal-api` to XAUUSD by setting `INSTRUMENTS=XAUUSD` and mounting a `signal-api-strategy` ConfigMap over `/strategy` containing only `XAUUSD_v2026-03-25-best.pine`. Subsequent WTI/BTCUSD/USDINDEX bar uploads return `400 no strategy configured`, preventing new placeholder signals even if old MT4 chart collectors continue uploading bars.

Do not close existing broker positions automatically while debugging unless the operator explicitly asks for order management. Record the open position state and leave execution control to the operator.

Related source of truth: [[Knowledge-Source-of-Truth]].
