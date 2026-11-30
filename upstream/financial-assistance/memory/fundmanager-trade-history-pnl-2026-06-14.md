---
date_modified: 2026-06-14
tags: [fundmanager, rebranding, trade-history, alpaca, telegram, realized-pnl, fifo]
---

# FundManager — Trade History → Realized P&L Upgrade

## What changed

`scripts/alpaca_trade_history.py` was rewritten to:

1. **Show realized P&L per trade** in the daily Telegram trade history report.
2. **Use the brand name `FundManager`** instead of generic "Trade History".
3. **Compute P&L locally via FIFO** when Alpaca's `pnl` activity field is null.

## Why FIFO fallback

Alpaca's `/v2/account/activities/FILL` endpoint returns a `pnl` field on each
fill activity, but in many accounts (notably the paper account) this field is
`null` on closing fills. The script therefore:

1. Tries Alpaca's native `pnl` first (summed across partial fills per order_id).
2. Falls back to **FIFO matching**: walks all FILL activities in a 90-day window
   (configurable via `FIFO_LOOKBACK_DAYS`), pairs `buy_to_open` lots with
   subsequent `sell_to_close` fills, and computes
   `pnl = qty × (close_price - basis_price)` per lot.

The FIFO walk aggregates across **partial fills of the same order_id** — a
single bracket sell may fill in 2-3 partial activities, each of which is
matched against the FIFO queue, and the resulting matched P&L is summed.

## Key implementation details

- **Pagination**: `page_token` (Alpaca's `id`-based cursor) handles up to
  10 × 100 = 1000 fills per fetch. Confirmed against live paper account: 232
  fills in 90 days, fits in 3 pages.
- **Intent map**: built from `orders` (report window) + `all_window_orders`
  (single bulk `/v2/orders?status=all&after=...&limit=500` call) so cost-basis
  lots that predate the report window are correctly classified as
  `buy_to_open` vs `sell_to_close`.
- **Unknown basis**: when a closing fill has no matching FIFO lot (e.g., a
  position opened before the lookback window), the per-trade P&L is rendered
  as `—` and excluded from the summary total.

## CLI flags

```bash
python3 scripts/alpaca_trade_history.py --days 30 --dry-run
```

- `--days N` — window in days (default 5)
- `--dry-run` — print to stdout, no Telegram send

## Verified outputs (live paper account, 2026-06-14)

| Window | Trades | Realized P&L |
|---|---|---|
| Last 5 days | 1 | +$511.68 (MPTI close, 24 shares @ $94.01 vs $72.69 basis) |
| Last 30 days | 25 | -$834.93 (8 buy / 17 sell, 17 closes) |
| Last 60 days | 72 | +$152.43 (22 buy / 50 sell, 48 closes) |

The 5-day MPTI close was hand-verified: 24 shares × (94.01 - 72.69) = $511.68
exactly. The May 6 MPTI buy (lot at $72.69, 68.785 shares) was FIFO-matched
against two later closes (May 26: 20 shares → +$219.80; Jun 10: 24 shares →
+$511.68). Correct.

## What was NOT changed (intentional)

- **HSI options sub-system** — `hsi/` folder untouched per user request.
- **adaptive-trading skill** — `SKILL.md` is a separate file with its own
  "Adaptive Trading Assistant" branding; the user scoped this rebrand to the
  trade-history message only.
- **Algo-trading engine, signals, risk, orders** — all code paths under
  `algo-trading/` are untouched. The `alpaca_trade_history.py` script is a
  standalone reporting tool.

## The full FundManager upgrade backlog

The audit identified 10 systemic upgrades to make this a true fund manager
system. The trade-history P&L fix is the only one shipped in this session.
The remaining 9 are tracked in the audit report (not yet written to memory;
ask before writing):

1. Wire `StrategyVersion` into the live code path (highest leverage)
2. Multi-sleeve architecture
3. Drawdown circuit breakers
4. Vol-target sizing + factor limits
5. P&L attribution (Brinson-Fachler + Fama-French)
6. Observability stack (Prometheus, tracing, alerting)
7. Governance / audit trail
8. Conversation & cost persistence for AI agent
9. Delete dead code (`cmd_listen`, listener file)
10. Consecutive-failure alerts in cron
