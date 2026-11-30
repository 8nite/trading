---
title: Polymarket paper earn visibility fix + live entries-only honesty
date_modified: 2026-10-31
tags: [dashboard, polymarket, paper-trading, live-pilot, unrealized]
status: active
related: [polymarket-paper-trades-2026-10-29, polymarket-dashboard-2026-09-19, polymarket-mirror-settle-2026-10-28]
---

# Polymarket paper earn visibility fix — 2026-10-31

User report: paper trades show no earn; "each trade should be exiting, if not treat as still holding". Plus: pilot live couldn't exit and lost money.

## Diagnosis (verified live)

- Engine `/api/engine/summary` live: `realized_pnl $63,086`, `equity $71,731`, `unrealized $45`. Aggregate earn exists.
- `tape?limit=500` carries only 4 `SETTLE`s (max 500); `fills?limit=1000` covers newest legs of 253k. Most closed windows read `UNKNOWN` and were hidden (history table filtered to WON/LOST/CLOSED only). `OPEN` rows weren't shown as trades at all.
- `positions` is authoritative; 2 stale windows (e.g. `btc-updown-5m-1789778400`, 50 DOWN @41.6c) sit open 42d past expiry with null mark — settlement overdue, not live holdings.
- Live: `live_exec.py:_auto_pilot` allows only `TAKER` (entries-only, holds to $1/$0). Paper recycles 76% via 12,825 TRIM exits. Halt memo confirms this is the 10-24 loss mechanism (-$12.71, 10W/25.6%). TRIM-as-is port REJECTED (mirror-with-exits -$153 vs +$26); live stays halted.

## Fix

Dashboard (`lib/polymarket.ts`, `app/polymarket/page.tsx`):
- `parseWindowEnd` / `isStaleOpen` (24h past expiry) + `summarizePaperTrades(trades, positions)` — open count/cost from positions (authoritative; legs may age out), realized from history, unknown cost separated.
- History header now shows shown-realized vs broker-realized (ledger truth, shown ⊂ ledger).
- Open holdings table: cost + unrealized totals, `stale` badge, broker realized for reconciliation, "still holding, not yet exited".
- New Unknown table: entry legs aged out of fills-1000/tape-500, cost shown, no earn booked.
- Fees column now Fees+gas (profit already summed gas; wire now carries it).
- Live ledger footnote: entries-only by design (no TRIM/HEDGE exits).

Engine (`upstream/prediction-market/api.py`):
- `/api/engine/fills` now selects + returns `gas_usd` (DB already stored it; wire omitted it, so dashboard understated cost by gas dust).

Tests: 3 new dashboard cases (gas profit, stale parse, summarize incl. position-without-trade-row); `test_api.py::test_fills_well_formed` now pins `gas_usd`. Full suite 234+1 pass, `tsc` clean, Next build clean.

Cache/budget follow-up (same session): paper-trades race budget 2.5s → 8s
(`POLYMARKET_PAPER_TRADES_BUDGET_MS`, same shape as live-P&L tag d — cold
fills-1000 + tape-500 + positions parallel runs ~4-6s p95, so the old budget
timed out every cold load and the card rendered blank). `PaperTables` now
renders an honest fallback note instead of null on timeout, so the broker
aggregates above stay visible as ledger truth.

Deploy: dashboard `polymarket-paper-earn-20261031`, engine `v4.52-fills-gas` (both images + yaml pins + `kubectl apply` + `/api/health` + live verify).
Rollback: dashboard re-pin prior tag, engine re-pin `v4.51-pos-mark`.
