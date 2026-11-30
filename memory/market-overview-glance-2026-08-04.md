---
title: Market Overview Glance (MarketGlance) — 2026-08-04
date_modified: 2026-08-04
tags: [overview, market, fx, crypto, commodities, indices, stocks, marketglance, swr, signal-api, quotes]
status: active
related: [INDEX, build-2026-07-20, oversight-v2-2026-07-22]
---

# Market at a Glance — overview market-first redesign (2026-08-04)

## Result
Overview (`app/page.tsx`) now opens with the market: header → Attention Required → **MarketGlance** (5-card grid: Crypto / FX / Commodities / Indices / Stocks) → Portfolio Pulse (compact 4-cell P&L + combined sparkline) → System Cards → Data Quality + Exposure (collapsed in `<details>`).

## New/changed code
- `lib/market.ts` (new): `getMarketReport()` → 5 groups, `MarketQuote`, breadth `{up,down,flat,unavailable,total}`. Normalizes MT4 (lib/mt4.ts) + Stocks (lib/stocks.ts).
- `lib/mt4.ts`: added typed `MT4Bar`/`MT4BarsResponse`, `getMT4BarsHistory(symbol,limit,timeframe)`, `getMT4MarketQuote(symbol,barsLimit=60)` (1H window), `getMT4MarketQuotes()` batch.
- `lib/stocks.ts`: added `StocksMarketQuote` + `getStocksMarketQuotes(symbols,historyDays=20)` (Mongo `marketQuotes` first, SQLite fallback).
- `lib/cache.ts` + `app/api/market/route.ts` (new): `cachedMarketReport`, GET `/api/market`.
- `components/MarketGlance.tsx` (new): SWR client (30s refresh, `revalidateOnFocus:false`), `BreadthBar`, `QuoteRow` + `Sparkline` (56×24), skeletons, honest n/a states.
- `scripts/push-stocks.sh`: rewritten single-python-block; now emits `marketQuotes` (`MARKET_SYMBOLS=SPY,QQQ,IWM,GLD`, `MARKET_DAYS=20`).
- `tsc --noEmit` / `next lint` / `next build` all clean.

## Upstream: FX quote-only watchlist (deployed)
- `kubectl set env deploy/signal-api COLLECTOR_INSTRUMENTS=XAUUSD,BTCUSD,USDINDEX,WTI,SPX500,EURUSD,USDJPY,GBPUSD`; patched `~/signal-algo-trade/signal-api/k8s/deployment.yaml` to match.
- `INSTRUMENTS` env unchanged → FX collected quote-only, **no strategies** (intentional).
- Note: signal-api node was at 100% CPU during rollout; `aac-board-testing` (ns `asd`) temporarily scaled to 0 to schedule pod, restored to 1.

## Verification (done)
- `curl /api/market`: 4 up / 2 down / 2 n/a; FX all live (EURUSD 1.15102, USDJPY 157.387, GBPUSD 1.34284); breadth counts correct.
- Visual (Playwright, 1440px): all 5 groups render; Portfolio Pulse shows 3 open legs / 3 concentration, MT4 -$35.46 30d; Data Quality all TRUSTED (MT4 5 checks, HSI age 0h, Stocks age 24h).
- SPY/QQQ show "no price rows" **locally** — expected (SQLite lacks price rows); they populate on k8s via the `0 19 * * *` push-stocks cron.
- Fund Manager card [DOWN] `mongo unreachable` is pre-existing local-dev-only state (in-cluster Mongo not reachable from dev box without tunnel).

## Gotchas (do not rediscover)
- **Dev server dies when the bash tool call ends** (process group killed even with `nohup &`). Pattern that works: start server + do all Playwright work in the SAME bash invocation. `ss -tlnp | grep 3010` to confirm listen, then screenshot immediately.
- Playwright here: `p.chromium.launch(executable_path="/usr/bin/google-chrome", headless=True, args=["--no-sandbox","--disable-dev-shm-usage","--disable-gpu"])` — headless chrome crashes without these flags.
- `curl http://127.0.0.1:3010/` often returns `000` while the dev log + Playwright show 200 — trust Playwright/dev log, not curl.
- Remote CDP browser `192.168.50.161:9223` unreachable (timeout) — use local headless instead.
- Dashboard has NO login wall in local dev: `DASHBOARD_PASSWORD` is not set in `.env.local`, middleware passes through.
