---
title: "OPXS — Stop-Loss Protection"
tags:
  - trade
  - sell
  - stop-loss
  - risk-management
  - opxs
date: 2026-05-19
symbol: OPXS
action: sell
qty: 500
stop_price: 10.12
limit_price: 10.10
value: 5060.00
reason: stop-loss-at-minus-5-pct
status: pending
---

# OPXS — Stop-Loss Protection

## Rationale
- OPXS is at -4.1% unrealized and approaching the -5% stop-loss threshold
- Setting a protective stop-limit ensures the position is automatically exited if it breaches the stop
- Entry was at ~$10.65; stop at $10.12 represents ~-5%
- This is a risk management action per the trading discipline — stops protect against deeper losses

## Execution Details
- **Side:** Sell
- **Quantity:** 500 shares (full position)
- **Type:** Stop-Limit @ $10.12 stop / $10.10 limit
- **Value:** ~$5,060
- **Time in Force:** Day
- **Status:** ⏳ Pending trigger (will activate if price drops to $10.12)

## Thesis Evaluation
**Re-evaluate if triggered:** OPXS (Optex Systems, industrial optics) scored 35.5 in the stockAnalyst — healthcare-adjacent. If the stop triggers, the thesis needs re-evaluation post-exit. The stop limits the loss to ~5%, which is acceptable risk management.

*Note: Following BMRN and TDY stops triggered at -6% earlier this month, tightening to -5% exit threshold.*
