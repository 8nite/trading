# v2026-08-02-funding — BTCUSD research (REJECTED — no funding edge, but pipeline retained)

**Status: REJECTED for BTCUSD.** Funding-rate filter fails in BOTH directions (4th confirmation
of the BTC momentum lesson). **However: the integration pipeline is fully built, verified, and
reusable** for any future book/signal that needs Binance funding data.

## The reusable pipeline (the real deliverable of this candidate)

- **Interpreter extension**: `/home/herbert/tradingchart/server/pine/interpreter.js:309` adds
  `this.env.setVar('funding', bar.funding || 0)`. One line, additive, backward-compatible
  (defaults 0 when no funding loaded → existing strategies unaffected). Verified via `plot(funding)` probe.
- **Funding-aware runner**: `scripts/run-funding-backtest.mjs` — fork of run-generic-backtest that
  loads a funding CSV, forward-fills 8h cadence onto H1 bars as `bar.funding`. Usage:
  `node scripts/run-funding-backtest.mjs START END --csv p --script p --funding p --input "..."`
- **Dataset**: `BTCUSDT_funding_2025-03_2026-03.csv` — 1147 Binance perp funding records,
  full coverage 2025-03-03 → 2026-03-20 (matches BTC H1 window). 99.9% bar coverage after forward-fill.
- **Pine access**: read `funding` as a normal series (like `close`, `volume`).

To reuse for a different book/signal: drop in a new funding CSV, point `--funding` at it, reference
`funding` in Pine. No further interpreter changes needed.

## Results (1yr 2025-03-03 → 2026-03-20, BTCUSD H1)

| Config | Trades | WR | Net | PF |
|---|---|---|---|---|
| baseline (funding OFF) | 257 | 39.3% | +19624 | 1.130 |
| Block shorts funding<−0.00003 (p5) | 251 | 39.0% | +12743 | 1.090 |
| Block shorts funding<−0.00005 (p3) | 253 | 39.5% | +17550 | 1.120 |
| Block longs funding≥+0.01% clamp | 245 | 38.0% | +9381 | 1.060 |

## Why it failed (the durable signal)

**BTC has no readable funding-rate contrarian edge in either direction.**
- Capitulation shorts (funding very negative): these are trend-following shorts riding the down-move —
  blocking them removes profitable trades.
- Complacent-bull longs (funding at +0.01% clamp): these longs were net-profitable too —
  blocking them also hurt.

The funding signal does not discriminate good vs bad BTC breakouts — it removes trades roughly
proportional to their overall profitability. BTC's edge comes from spot price-action breakouts;
perp-funding sentiment (a derivatives proxy) carries no independent information about breakout quality.

**4th confirmation of the BTC momentum lesson** (after vol-target, vol-regime, and now funding):
any contrarian/regime/sentiment filter applied to BTCUSD H1 breakout removes profitable momentum
trades. Do NOT apply positioning/sentiment/regime filters to this book.

## Funding data distribution (for future reference)

- Median +0.00398%/8h, p95 = max = +0.01% (Binance clamp — positive side has NO tail information).
- Negative side unclamped: 18% of bars negative, 3.1% very negative (<−0.005%).
- **The clamp destroys the euphoria signal.** Only the capitulation (negative) tail has variance,
  and on BTC that tail is a trend-continuation signal, not a reversal signal.

## Do NOT pursue

- Funding filter on BTC (any direction). Confirmed dead.
- Re-running with different thresholds = curve-fitting a negative result.

## Could still help (untested)

A DIFFERENT book where the edge is mean-reverting (not momentum) might benefit from funding as a
regime tag. None of the current 4 books qualify (BTC/XAU are momentum-breakout; DX/WTI shorts are
breakdown-mean-reversion but already covered by the vol-regime win). Retain pipeline, defer usage.
