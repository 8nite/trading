# Strategy Porting Plan — awesome-systematic-trading → Pine

Source: `paperswithbacktest/awesome-systematic-trading` — curated list of ~40 academic
strategies with QuantConnect reference `.py` implementations.
Target surface: new Pine scripts in `~/signal-algo-trade` (instruments: XAUUSD, BTCUSD,
USDINDEX, WTI, SPX500). **Framework unchanged** — no edits to dashboard fetcher contracts,
MT4 EAs, or upstream analyst shape.

Full per-strategy detail: `memory/awesome-systematic-trading-study.md`.

## Scope filter
22 strategies reviewed. 7 grade-A (single-symbol, OHLC-only), 1 grade-B (cross-signal),
14 grade-C (data-blocked → skip unless data situation changes).

## Status: ALL WAVES DONE — 10/10 ported (2026-08-01). G1 backtests: ALL FAIL (see below)

## Backtest status (tradingchart, 2026-08-01) — FINAL: ALL 10 FAIL, nothing promoted

Per calibration ladder (`memory/mt4-backtest-guide-2026-08-01.md`): G1 2wk → FAIL → rollback/rework. **No candidate promoted.** Ledger rows run-109→run-118 in `~/signal-algo-trade/backtest-ledger.csv`.

| # | Strategy | Best result | Verdict |
|---|----------|-------------|---------|
| W1.1 | WTI SMA-210 trend | N=0 — close below SMA(50) entire 73-bar window | FAIL — WTI data only 4 mo |
| W1.2 | BTCUSD seasonality | 2wk N=15 PF=0.27; 1mo N=31 PF=0.18 | FAIL — no edge 2025–26 |
| W1.3 | SPX500 payday | N=14 PF=0.19 net −$200 (D1, empty session) | FAIL |
| W2.1 | XAUUSD TSMOM | N=0 (252-bar consumes window); 63-bar diag N=2 PF=19.8 | FAIL — needs >2yr history |
| W2.2 | SPX500 turn-of-month | 1yr gate PF=0.52 net −$188; Jun25+ window PF=1.38 | **FAIL — window-dependent, not robust** |
| W2.3 | SPX500 january barometer | N=1 PF=∞ (+$58 single trade) | INCONCLUSIVE — 1 decision/yr |
| W3.1 | Crude→equity | N=0 — request.security unsupported | FAIL — engine limitation |
| W3.2 | SPX500 opex-week | N=13 PF=0.47 net −$250 | FAIL |
| W3.3 | WTI skewness | N=0 — 252-bar lookback > 73 bars | FAIL — WTI data (port verified OK after engine fix 2026-08-01) |
| W3.4 | WTI return-asymmetry | N=0 — 260-bar lookback > 73 bars | FAIL — WTI data (same engine fix applies) |

Full-period check (not SOP, diagnostic only): BTCUSD seasonality 17mo ≈ PF 0.43; SPX500 payday 14 trades PF 0.19 — no edge at any window length. Paper Sharpes (0.2–0.9) measured on 1990s–2010s universes; single-symbol ports lose cross-sectional ranking edge; 2025–26 is a trending bull regime.

Data coverage (CSV, `~/signal-algo-trade/*_M1.csv`): XAUUSD/BTCUSD/USA500/USDINDEX = **2025-03 → 2026-07 (17 mo)**; WTI = 2026-04 → 2026-07 (4 mo only).

Engine bugs found & fixed during validation (detail: `memory/awesome-systematic-trading-port-g1-verdicts-2026-08-01.md`):
1. Block-style user functions (`f() =>\n if ...`) returned null — lexer treated `=>` as line-continuation. Fixed in `tradingchart/server/pine/{lexer,parser}.js`. Was silently rejecting entries (qty=NaN).
2. Session filter blocks D1 bars (00:00 UTC timestamps) — pass `--input "Trading Session (ET)="` for daily-cadence backtests.
3. **`ta.stdev`/`ta.variance`/`ta.bb`/`ta.cci` returned null** (inner `ta.sma` delegation lost `_sourceKey`, read shared `_arg0` slot). Fixed 2026-08-01 in `tradingchart/server/pine/builtins.js` — compute mean/sumsq directly from keyed series; `ta.macd`/`ta.atr`/`ta.stoch` got explicit per-call source keys. WTI skewness IE=0 was this bug, not the port. Verified vs raw-CSV ground truth + BTCUSD S&R H1 pre/post identical (no prod regression).

## Tracker

| # | Strategy | Instrument | Sharpe | Grade | Status | Notes |
|---|----------|-----------|--------|-------|--------|-------|
| W1.1 | SMA-210 trend gate | WTI | 0.502 | A | ☑ done → research | `releases/pine/WTI/v2026-08-01-trend/tradingview-script.pine`. MOVED OUT of `signal-api/strategy/` 2026-08-01 (was shadowing prod). |
| W1.2 | Intraday seasonality | BTCUSD | 0.892 | A | ☑ done → research | `releases/pine/BTCUSD/v2026-08-01-seasonality/tradingview-script.pine`. MOVED OUT of `signal-api/strategy/` 2026-08-01 (was shadowing prod). ⚠ Needs M1 BTCUSD feed. |
| W1.3 | Payday anomaly | SPX500 | 0.269 | A | ☑ done → research | `releases/pine/SPX500/v2026-08-01-payday/tradingview-script.pine`. MOVED OUT of `signal-api/strategy/` 2026-08-01 (was shadowing prod minsl-fix). |
| W2.1 | Time-series momentum | XAUUSD | 0.576 | A | ☑ done → research | `releases/pine/XAUUSD/v2026-08-01-tsmom/tradingview-script.pine`. MOVED OUT of `signal-api/strategy/` 2026-08-01 (was shadowing prod recalibrated). Inverse-vol sizing (10% target, 4× cap, 60d window). |
| W2.2 | Turn-of-the-month | SPX500 | 0.305 | A | ☑ done | `releases/pine/SPX500/v2026-08-01-turn-of-month/tradingview-script.pine` — 120 LOC. RESEARCH (SPX500 taken by W1.3). Copy→strategy/ to activate. |
| W2.3 | January barometer | SPX500 | 0.365 | A | ☑ done | `releases/pine/SPX500/v2026-08-01-january-barometer/tradingview-script.pine` — 173 LOC. RESEARCH (SPX500 taken). One-decision-per-year machine. |
| W3.1 | Crude oil → equity | SPX500+WTI | 0.599 | B | ☑ done | `releases/pine/SPX500/v2026-08-01-crude-equity/tradingview-script.pine` — 158 LOC. RESEARCH. Manual OLS regression, WTI via request.security. |
| W3.2 | Option-expiration week | SPX500 | 0.452 | B | ☑ done | `releases/pine/SPX500/v2026-08-01-opex-week/tradingview-script.pine` — 130 LOC. RESEARCH. 3rd-Friday calendar calc. |
| W3.3 | Skewness filter | WTI | 0.482 | A | ☑ done | `releases/pine/WTI/v2026-08-01-skewness/tradingview-script.pine` — 135 LOC. RESEARCH. Tail-day IE count, single-symbol (loses ranking edge). |
| W3.4 | Return-asymmetry filter | WTI | 0.239 | A | ☑ done | `releases/pine/WTI/v2026-08-01-return-asymmetry/tradingview-script.pine` — 138 LOC. RESEARCH. Same pattern, 260-bar window.|

## Deferred (grade C — revisit only if data situation changes)
- FX carry (0.254) — needs 8 currency rate feeds (OECD closeable)
- Dollar carry (0.113) — needs 3M T-bill + 8 rates (closeable)
- Term-structure effect (0.128) — needs futures chain (NOT closeable on MT4)
- Vol-risk-premium (0.637) — needs options chain (NOT closeable)
- Overnight sentiment (0.369) — needs proprietary BMS index (NOT closeable)
- Rebalancing premium (0.698) — needs 27 crypto shorts (NOT closeable)
- Commodity baskets: momentum/skew/asymmetry full versions — 20–31 symbols
- Pairs w/ stocks (500 stocks + fundamentals), pairs w/ country ETFs (23 ETFs)
- Currency momentum (−0.01) — weak Sharpe
- WTI-Brent spread (−0.199) — Brent often missing on MT4; negative Sharpe

## Per-strategy exact rules (quick reference — full detail in study file)

### W1.1 — SMA-210 trend gate
- Entry: long when `close > ta.sma(close, 210)` at monthly close
- Exit: liquidate when `close < SMA(210)` at next monthly close
- Size: equal weight among qualifiers (single-symbol = 100%)
- Cadence: monthly
- Data: OHLC only
- Gotcha: reference .py has intraday-guard bug (`and` vs `or`); negligible for daily signal

### W1.2 — BTCUSD intraday seasonality
- Entry: `hour==22 and minute==0` UTC → 100% long
- Exit: `hour==0 and minute==0` UTC → liquidate (2h hold)
- Size: 100%
- Cadence: daily, fixed window
- Gotcha: blind fixed window, no stat filter — verify OOS; chart TZ must be UTC

### W1.3 — SPX500 payday anomaly
- Entry: on payday (15th; if Sat → −1d, if Sun → −2d) → 100% long
- Exit: next bar → liquidate (1-day hold)
- Size: 100%
- Cadence: monthly
- Gotcha: weekend-shift logic

### W2.1 — Time-series momentum (1-symbol)
- Entry: long if `close/close[252] − 1 > 0`, short if < 0
- Size: inverse-vol scalar; 60-day hist vol, 10% annual target, leverage cap 4
- Cadence: monthly
- Gotcha: single-symbol port drops covariance-matrix diversification

### W2.2 — Turn-of-the-month
- Entry: month-end → 100% long
- Exit: 3 trading bars after month flip → liquidate
- Cadence: daily monitoring, ~4-day hold per month

### W2.3 — January barometer
- Entry: in Jan, record `start_price`
- Decision: in Feb, if `(price−start_price)/start_price > 0` → long SPX rest of year; else cash
- Cadence: one decision per year — low sample, high variance

### W3.1 — Crude oil → equity
- Entry: OLS of `market_ret[1:] ~ oil_ret[:-1]` over ≥13 months; compute
  `expected = α + β·oil_ret[-1]`; long ES if `expected > rf_rate`, else SHY/cash
- Size: 100%
- Cadence: monthly
- Data: SPX500 + WTI via `request.security`; `rf` as `input.float` (proxy for 3M T-bill)
- Gotcha: lag alignment (oil ret predicts *next* month); futures→spot CFD proxy

### W3.2 — Option-expiration week
- Entry: Monday of the week containing the 3rd Friday → 100% long
- Exit: on the 3rd Friday → liquidate
- Cadence: monthly, ~5-day hold
- Data: OEF/SPX500 OHLC only (3rd Friday is calendar-computable)

### W3.3 — Skewness filter (single-symbol)
- Compute 252-bar skew: `(Σ(x−μ)³) / ((n−1)·σ³)` over daily returns
- Use as a regime/eligibility filter overlaid on W1.1, not standalone
- Gotcha: loses cross-sectional ranking edge — becomes "trade when own skew low"

### W3.4 — Return-asymmetry filter (single-symbol)
- Over 260 daily returns: `IE = count(r > μ+2σ) − count(r < μ−2σ)`
- Use as filter; same caveat as W3.3

## Definition of done per strategy
- [ ] Pine script written, follows `signal-algo-trade` conventions (study/strategy template, alert() calls)
- [ ] Compiles clean in TradingView / Pine evaluator
- [ ] Backtested on tradingchart (calibration ladder 2wk→1mo→3mo→1yr→PROD, per `memory/mt4-backtest-guide-2026-08-01.md`)
- [ ] PF ≥ 1.0 and net > 0 at the 3-month gate
- [ ] Added to `INSTRUMENTS` config in `signal-algo-trade` if it goes live
- [ ] Dashboard surfaces it via existing `lib/mt4.ts` pattern (no new fetcher contract)
- [ ] Tracker entry flipped to ☑ done with commit ref

## Backstop
- Skip any strategy that fails the 3-month backtest gate — do not promote to PROD.
- Do not change dashboard framework, fetcher contracts, or MT4 EA structure.
- Persist full per-strategy study to `memory/awesome-systematic-trading-study.md` before Wave 1 coding (done).

## PROD-protection rule (2026-08-01, after shadowing incident)
- `signal-api/strategy/` holds **exactly one .pine per symbol** (the validated S&R file). Research ports live ONLY in `releases/pine/<SYM>/vYYYY-MM-DD-*/`. Never copy a research port into `signal-api/strategy/` until the full calibration ladder passes (alphabetically-last file silently wins on next deploy — see `signal-api/strategy/README.md` 2026-06-14 incident).
- 2026-08-01: the 4 failed ports (WTI trend, BTCUSD seasonality, SPX500 payday, XAUUSD tsmom) were found in `signal-api/strategy/` and moved out to `releases/pine/` research dirs. Live k8s ConfigMap (`algotrade/signal-api-strategy`) was still the 5-file S&R set — prod never switched, but the next deploy would have silently replaced it.
