---
title: DECK Close — 2026-04-29
date: 2026-04-29
tags:
  - trade
  - close
  - consumer-discretionary
  - cut-losers
  - stop-loss
  - concentration-risk
symbol: DECK
status: filled
side: sell
qty: 366
avg_entry_price: 107.37
exit_price: 101.26
pnl: -2236.26
pnl_pct: -5.70%
order_id: 9f42c46d-0e6f-4f25-adad-dc314827ab9c
setup: stop-loss-concentration-exit
---

# DECK Close — Deckers Outdoor Corp

## Execution Summary

| Field | Value |
|-------|-------|
| Symbol | DECK |
| Action | Sell 366 shares @ market |
| Avg Entry | $107.37 |
| Exit Price | $101.26 (filled) |
| Realized P&L | **-$2,236.26 (-5.70%)** |
| Order ID | 9f42c46d-0e6f-4f25-adad-dc314827ab9c |
| Fill Status | Filled Apr 29, 17:07 UTC |

## Reasoning

> [!danger]
> **Three-way failure: concentration + stop breach + structural headwind**

1. **Concentration risk exceeded**: 366 shares × $101.26 = $37,060 = **37% of equity** — 3.7× the maximum 10% sizing rule. This alone justified an exit.
2. **Stop-loss breached**: Entry $107.37, stop at ~$102 (5% below entry). Current price $101.26 is **below stop**.
3. **Structural headwind**: Consumer Discretionary faces multi-year pressure — oil at $110-116/bbl (gas $4.05/gal), zero rate cuts through 2026 confirmed by FOMC today, higher credit costs suppressing premium consumer spending.

## Order History Context

April 27 orders revealed an unexpected re-buy:
- `SELL 96 DECK @ MKT → filled` (intended partial close)
- `BUY 366 DECK @ 107.37 → filled` (fresh 366-share position opened)
- `SELL 366 DECK @ 118.04 → expired` (profit target never hit)
- `SELL 366 DECK @ MKT → canceled` (exit attempt failed)

Result: system held 366 shares at $107.37 that proceeded to drop to $101.26 (-5.7%).

## Lesson Applied

- [[lessons/2026-03-30-cut-losers-faster]]: Applied. Took the loss rather than hoping for recovery.
- Concentration discipline: Would have been better to close immediately when the limit order expired April 27 rather than holding through further decline.

## Capital Released

Proceeds: 366 × $101.26 = **$37,061.16**

- Cash: -$29,867 → +$7,194 (eliminated margin borrowing)
- Buying Power: $69,793 → $106,872
- Portfolio now has zero margin debt
