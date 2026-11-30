---
title: "CALM Close — Stop-Loss Execution"
tags:
  - trade
  - close
  - stop-loss
  - cut-losers-faster
  - agriculture
  - consumer-defensive
date: 2026-05-26
symbol: CALM
status: closed
entry_price: 79.29
exit_price: 75.18
pnl: -258.93
pnl_pct: -5.2
setup: Stop-loss triggered at -5.16%
lesson_ref: cut-losers-faster
---

# CALM — Close (Stop-Loss Execution)

## Trade Summary

| Field | Value |
|-------|-------|
| Symbol | CALM (Cal-Maine Foods) |
| Action | Close (Stop-Loss) |
| Entry Date | ~2026-05-13 (algo bracket buy) |
| Exit Date | 2026-05-26 |
| Entry Price | $79.29 |
| Exit Price | $75.18 |
| Shares | 63 |
| Total Loss | **-$258.93 (-5.2%)** |
| Days Held | ~13 |

## Timeline

1. **May 13** — Algo submitted 515-share bracket buy at $79.29 (40.5% equity — extreme concentration)
2. **May 15** — System review flagged CALM at 8.0% equity, -3.04% unrealized. Trim to 5% recommended.
3. **May 19** — CALM trim submitted (40 @ $78.73), reducing from 8.2% to 4.9%. Pending fill.
4. **May 20** — Trim re-submitted (expired). CALM at -4.3% approaching stop.
5. **May 22** — Remaining 63 shares at -4.3%, approaching stop threshold.
6. **May 26** — **CALM breached -5% threshold at -5.16%. Stop executed at $75.18.**

## Lesson Applied

> [!danger] Cut Losers Faster — Proper Execution After Delay
> This position was flagged on **May 12** system review as needing attention. It took **14 days** from first flag to actual exit. The lesson "Cut Losers Faster" (21 edges — most connected concept in knowledge graph) was violated repeatedly by waiting.
>
> **What went wrong:**
> - CALM entered at 40.5% equity by algo — extreme sizing error
> - The trim order (May 19) filled at $78.73, reducing position to ~5%
> - The remaining 63 shares drifted from -3% to -5.2% over 13 days
> - The position consumed mental bandwidth for weeks while slowly bleeding
>
> **Key improvement:** When a position hits -4% and stop-loss is approaching, DO NOT wait for the exact threshold — pre-emptively exit to avoid the death spiral of monitoring.

## Linked Notes

- Daily: [[../daily/2026-05-26]]
- Lesson: [[../lessons/2026-03-30-cut-losers-faster]]
- System review: [[../system-reviews/2026-05-15]]
