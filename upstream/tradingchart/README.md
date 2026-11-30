# tradingchart

Node.js backtest engine for MT4 strategies — TradingView-like charting application with an embedded Pine Script evaluation engine.

## Purpose

Strategy backtesting with realistic fill semantics. The server hosts a Pine Script engine (lexer → parser → interpreter → strategy engine) under `server/pine/`, exposes REST routes for OHLC data, scripts, Pine evaluation, and backtests, and persists to MongoDB.

## Recent addition (2026-08-21): bar-gap stop-fill realism

`server/pine/strategy.js` now fills stops that are gapped through at the bar's OPEN instead of the stale trigger price, matching how real stop orders execute when a bar opens beyond the stop level. Non-gap bars still fill at the trigger price (no regression).

Test script:

```bash
node scripts/tests/test-bar-gap-stop-fill.mjs
```

Exits 0 on success. It proves both gap-through-open fills and unchanged trigger fills.

Backtest evidence is recorded as ledger rows in `backtest-ledger.csv`, demonstrating gap-free equivalence between pre/post change runs. (Note: the ledger file is not present in this working copy.)

## Run

```bash
npm start          # NODE_ENV=production node server/index.js
npm run dev        # concurrently: node --watch server/index.js + vite client on :5173
npm run build      # vite build
```

The Express server listens on `PORT` (default 3000), connects to MongoDB on startup, serves `/api/ohlc`, `/api/scripts`, `/api/pine`, `/api/backtest`, and `/api/health`, and serves the built frontend from `dist/`.
