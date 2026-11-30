---
title: mt4 sync heartbeat fix for stale account alerts
date_modified: 2026-05-07
tags: [mt4, sync, heartbeat, alerts, mongodb]
---

## Summary
Fixed MT4 uploader behavior to keep account heartbeat updates even when there are zero open trades.

## Root Cause
`SignalUploader.mq4` and `TradeUploader.mq4` returned early when `openTradesCount == 0`, so no POST was sent and `accounts.lastUpdate` could become stale even when terminal was running.

## Fix
- `[[mt4/SignalUploader.mq4]]`: removed early return on zero open trades; now sends POST heartbeat with empty `trades` array.
- `[[mt4/TradeUploader.mq4]]`: removed early return on zero open trades; now sends POST heartbeat with empty `trades` array.

## Operational Notes
- This reduces false stale-update alerts when account has no open positions.
- This does not prevent gaps when MT4 terminal/EA/VPS/network stops sending entirely.
- Server-side retry handling for transient Mongo write conflicts is still recommended for additional resilience.
