---
title: Equity audit 2026-09-22 — is the equity real?
date_modified: 2026-09-22
tags: [equity, audit, paper-trading, realism, risk, drawdown]
status: active
related: [INDEX, fixes-2026-09-19]
---

# Equity audit — 2026-09-22 (prompted: "equity too good to be true")

## Verdict

The equity number is **real as a correctly-computed paper P&L**, but the
2.1×-in-7-days result does **not** transfer to real money. It is a thin,
fragile edge amplified by paper-fill assumptions and a favorable variance
realization.

## What was verified (all clean)

- **Ledger identity exact to the cent:** `cash == deposited + realized −
  Σ(shares×avg/100)` → 17898.84 = 8600 + 9332.64 − 33.8. `ledger_invariant_error()` 0.
- **Persistence consistent:** pod `/app/data/polymarket.db` `engine_cash`
  (cash 17898.84 / realized 9332.64) matches the live `/api/engine/summary`
  and `/api/engine/equity` to within seconds of drift. 71k+ equity rows, fills
  up to the present.
  - ⚠️ The checked-out copy `~/prediction-market/polymarket.db` is a **stale
    3-day-old snapshot** from a previous era (equity ends at $351 after
    peaking $15,042). Not the live DB — don't trust it for state.
- **Fill prices real:** all legs use the Gamma/CLOB top-of-book best bid/ask
  (`clobclient.parse_book`, top-2 depth tracked). Takers pay the ask, TRIMs
  sell into the bid, makers rest a limit the real market must cross. No
  fabricated prices, no fills better than the displayed book.
- **Settlement correct:** winners $1.00/share gross, losers $0, exactly-once
  claim, ledger algebra preserves the identity (execution.py:844
  `settle_window`).
- **No model lookahead:** constant-weight logistic over past-only features
  (velocity/volatility from tick history ≤ now, book imbalance from current
  book, spot_distance vs strike/open-ref). No learning, no future data.

## Where the profit comes from (reconstructed from DB)

- Trading legs alone are **negative**: buys $51,982 notional vs sells
  $38,085 → −$13,897.
- All profit = **holding winners to settlement**: 1,548 winning settlements
  credited **$26,520** gross vs 4,046 losing settlements → **27.7% win rate**.
- MINT arb negligible (118 fills). Maker leg had **zero** fills in production.
- Avg taker entry **24¢** → realized edge ≈ 27.7% − 24% ≈ **+3.7¢/share**,
  well below the strategy's claimed 10¢+ gate. Positive but razor-thin; fees
  (~3.6% of turnover) eat ~1¢.

## Why it does NOT transfer to real money (the "too good" part)

1. **Guaranteed fills on top-of-book quotes, no depth/slippage model.**
   850 taker fills at **1¢** — real 5m up/down contracts don't rest
   executable depth at 1¢; HFTs would sweep it. Paper execution ≈ free
   fills.
2. **Thin edge, fat tails.** 28%-win-rate lottery tickets at ~24¢. The 7-day
   +2.1× is favorable variance on a ~12% ROI-per-trade grind, not a stable
   machine.
3. **Demonstrated blowup history.** Stale-era DB shows equity $15,042 → $351
   (−97.7%). Current pod run already drew down to $6,734 (−22% vs the $8,600
   deposit) before recovering.
4. **No competing latency/depth costs** — engine gets the quote it wants,
   instantly, every time.

## Follow-up if realism ever matters

- Add a depth-aware fill simulator (fill against top-of-book depth, not just
  best price) before trusting P&L magnitude.
- Treat win-rate − market-implied ≈ +3.7¢ as the honest edge estimate; the
  paper P&L overstates it.