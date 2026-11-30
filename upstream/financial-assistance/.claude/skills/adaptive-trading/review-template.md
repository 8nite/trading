# Algo-Trading System Review Template

Use this exact format when generating the periodic algo-trading system review.

---

## Required Header

```
🤖 Algo-Trading System Review — {YYYY-MM-DD}

📅 Period Reviewed: {date range} ({N} runs: {schedule})
```

## Section 1 — Signal & Order Summary

```
📊 Signal & Order Summary
• Signals (last 7 days): {N} (last real signal: {date} {ticker}, {status})
• Orders placed this period: {N} (last order: {date}, {ticker})
• All {N} runs: candidates={N}, signals={N}
```

## Section 2 — Open Positions

```
💼 Open Positions: {N}
• Total value: ${N} (~{N}% of equity deployed)
• 🟢 Winners: {ticker} +{N}%, {ticker} +{N}%, ...
• 🔴 Losers: {ticker} -{N}%, {ticker} -{N}%, ...
```

> **DO NOT** put P&L numbers in this section. Winners/Losers should show % change only.

## Section 3 — API / Infrastructure Status

```
📡 AV Proxy Quota: {N}/{N} remaining ({status})
```

## Section 4 — Issues

```
🔴 Top 3 Issues
1. {title} — {description}
2. {title} — {description}
3. {title} — {description}
```

## Section 5 — Tuning Suggestions

```
✅ Top 3 Tuning Suggestions
1. {title} — {description}
2. {title} — {description}
3. {title} — {description}

🟡 Bonus Suggestions
4. {title} — {description}
5. {title} — {description}
```

## Section 6 — P&L & Equity Summary (MUST be last, MUST be prominent)

This section must appear **at the very end** of the review and must use the exact formatting below so it stands out.

```
═══════════════════════════════════════════════════════════════
💰  P&L  &  EQUITY  SUMMARY
═══════════════════════════════════════════════════════════════

  Total Equity Value        $  {total_equity}

  ─────────────────────────────────────────────────────────────
  Realized P&L   (closed)   $  {realized_pnl}   ({realized_pct}%)
  Unrealized P&L (open)     $  {unrealized_pnl}   ({unrealized_pct}%)
  ─────────────────────────────────────────────────────────────
  NET P&L                   $  {net_pnl}
  ═════════════════════════════════════════════════════════════

  📈 PORTFOLIO PERFORMANCE
  ─────────────────────────────────────────────────────────────
  Yesterday (1d):           {yesterday_pct}%
  Last Week (7d):           {last_week_pct}%
  Last Month (~30d):        {last_month_pct}%
  Last Year (~365d):        {last_year_pct}%
  ═════════════════════════════════════════════════════════════
```

### How to calculate Portfolio Performance

Use the Alpaca portfolio history endpoint to fetch equity snapshots:
- `GET /v2/account/portfolio/history?period=1D&timeframe=1Min` → yesterday's closing equity
- `GET /v2/account/portfolio/history?period=1W&timeframe=1D` → equity 7 days ago
- `GET /v2/account/portfolio/history?period=1M&timeframe=1D` → equity ~30 days ago
- `GET /v2/account/portfolio/history?period=1A&timeframe=1D` → equity ~365 days ago

For each period:
- `equity_start` = first data point's `equity` value in the response
- `equity_now` = current `equity` from `GET /v2/account`
- `pct = ((equity_now - equity_start) / equity_start) * 100`

If history doesn't extend that far back (account is newer), show `N/A` for that period.

### Formatting Rules for Section 6

1. **Position:** This section MUST be the **last section** of the review.
2. **Visibility:** Use box-drawing characters (`═`, `─`, `│`) or heavy separators to make it visually distinct.
3. **Currency:** Always prefix with `$` and use comma separators for thousands.
4. **Percentages:** Always include `%` next to values; show sign (`+2.34%` / `-1.20%`).
5. **Color indicators (if rendering to HTML/Markdown):**
   - Positive values: wrap in `<span style="color:green">+${value}</span>` or use `🟢`
   - Negative values: wrap in `<span style="color:red">-${value}</span>` or use `🔴`
6. **Total Equity Value** must be on its own line, bold/large, above the P&L breakdown.
7. **NET P&L** must precede the Portfolio Performance block.
8. **Never use fixed-width or right-aligned fields** that could clip leading digits.

### Example

```
═══════════════════════════════════════════════════════════════
💰  P&L  &  EQUITY  SUMMARY
═══════════════════════════════════════════════════════════════

  Total Equity Value        $  104,892.45

  ─────────────────────────────────────────────────────────────
  Realized P&L   (closed)   $  +1,234.56   (+1.19%)
  Unrealized P&L (open)     $  +4,567.89   (+4.55%)
  ─────────────────────────────────────────────────────────────
  NET P&L                   $  +5,802.45
  ═════════════════════════════════════════════════════════════

  📈 PORTFOLIO PERFORMANCE
  ─────────────────────────────────────────────────────────────
  Yesterday (1d):           +0.43%
  Last Week (7d):           +2.17%
  Last Month (~30d):        +5.84%
  Last Year (~365d):        N/A
  ═════════════════════════════════════════════════════════════
```

---

## Complete Example Review

```
🤖 Algo-Trading System Review — 2026-04-24

📅 Period Reviewed: Apr 18–24 (5 runs: Apr 20–24 @ 18:45 daily)

📊 Signal & Order Summary
• Signals (last 7 days): 0 (last real signal: Apr 15 INGR, blocked)
• Orders placed this period: 0 (last order: Apr 10, DECK)
• All 5 runs: candidates=20, signals=0

💼 Open Positions: 13
• Total value: $4,279 (~90% of equity deployed)
• 🟢 Winners: IDR +19.5%, BLBD +19.0%, ALSN +13.7%, LRN +11.3%, USLM +11.1%
• 🔴 Losers: NBIX -3.5%, BMRN -2.3%, TDY -1.2%

📡 AV Proxy Quota: 50/50 remaining (fresh reset)

🔴 Top 3 Issues
1. Zero signals 9 days straight (Apr 16–24) — nothing passing BUY threshold 0.30. Post-tariff volatility pushed composite scores below threshold. Engine runs but is idle.
2. Sub-penny limit price bug — Mar 23 LRN order rejected: invalid limit_price 87.095. Prices not rounded to 2 decimals. Will recur.
3. MongoDB 118 reconnects — Change stream hits ReplicaSetNoPrimary ~every 4hrs. Listener recovers but log is full of stack traces.

✅ Top 3 Tuning Suggestions
1. Lower BUY threshold 0.30 → 0.25 — prior signals scored 0.30–0.39; market conditions now push scores below 0.30. Drop to 0.25 to resume signal flow.
2. Fix sub-penny rounding in execution/orders.py — wrap limit_price with round(price, 2) before Alpaca submit to prevent rejected orders.
3. Pre-filter held tickers from candidates — ALSN fired 6+ blocked signals while held. Skip positions already in portfolio at screening stage to save AV quota.

🟡 Bonus Suggestions
4. Add free-capital guard — 90% deployed; skip runs or alert when free cash < k.
5. Replace bracket take-profit with trailing stop — DECK and IDR bracket sell orders expired unfilled; trailing stop captures gains without fixed target.

═══════════════════════════════════════════════════════════════
💰  P&L  &  EQUITY  SUMMARY
═══════════════════════════════════════════════════════════════

  Total Equity Value        $  104,892.45

  ─────────────────────────────────────────────────────────────
  Realized P&L   (closed)   $  +1,234.56   (+1.19%)
  Unrealized P&L (open)     $  +4,567.89   (+4.55%)
  ─────────────────────────────────────────────────────────────
  NET P&L                   $  +5,802.45
  ═════════════════════════════════════════════════════════════

  📈 PORTFOLIO PERFORMANCE
  ─────────────────────────────────────────────────────────────
  Yesterday (1d):           +0.43%
  Last Week (7d):           +2.17%
  Last Month (~30d):        +5.84%
  Last Year (~365d):        N/A
  ═════════════════════════════════════════════════════════════
```

---

## Notes

- The P&L & Equity Summary section is deliberately placed **last** so it serves as the "bottom line" of the review.
- Do not omit this section even if all values are zero — show `$ 0.00` explicitly.
- Ensure Realized P&L reflects **only closed positions** since the last review.
- Ensure Unrealized P&L reflects **only currently open positions**.
