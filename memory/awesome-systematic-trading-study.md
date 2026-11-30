---
title: "Awesome Systematic Trading — Pine Porting Study"
source: https://github.com/paperswithbacktest/awesome-systematic-trading
date_modified: 2026-08-01
tags: [strategies, pine, signal-algo-trade, porting, backtest]
related: [[STRATEGY-PORT-PLAN]], [[mt4-backtest-guide-2026-08-01]]
---

# Awesome Systematic Trading — Pine Porting Study

Read-only analysis of 22 QuantConnect reference implementations from
`paperswithbacktest/awesome-systematic-trading` to evaluate porting their LOGIC into
Pine scripts in `~/signal-algo-trade`. Target instruments: **XAUUSD, BTCUSD, USDINDEX,
WTI, SPX500**. Framework untouched — no imports, no Python runtime; logic is ported by
hand into the existing Pine/script conventions.

Portability key: **A** = single-symbol, OHLC-only, trivial. **B** = needs work
(multi-symbol, regression, external data that's closeable). **C** = data-blocked, skip.

---

## CRYPTO (BTCUSD)

### 1. Intraday Seasonality in Bitcoin — Sharpe 0.892, intraday — GRADE A ⭐
- **Thesis**: BTC has reliable positive drift in the 22:00–00:00 UTC window; capture long-only.
- **Universe**: BTCUSD (Bitfinex minute feed).
- **Entry**: `hour==22 and minute==0` UTC → `SetHoldings(BTCUSD, 1)`. Param `open_trade_hour=22`.
- **Exit**: `hour==0 and minute==0` UTC → `Liquidate` (2-hour hold). Param `close_trade_hour=0`.
- **Sizing**: 100% of equity. `SetLeverage(10)` available but not used to scale.
- **Cadence**: Daily, fixed 2-hour window.
- **Data**: BTCUSD minute OHLC only.
- **Pine portability**: **A** — single symbol, pure time-of-day gate. Crypto 24/7 ⇒ clean session logic.
- **Best fit**: **BTCUSD**.
- **Gotchas**: No statistical filter — blind fixed window. 22:00–24:00 UTC = 5–7pm EST (US after-hours overlap). Fragile to regime change; Sharpe may not survive OOS. Pine `time` is exchange-time — need explicit UTC handling.

### 2. Rebalancing Premium in Cryptocurrencies — Sharpe 0.698, daily — GRADE C
- **Thesis**: Daily equal-weight rebalancing captures a premium over a drifting buy-and-hold basket.
- **Universe**: 27 cryptos on Bitfinex (BTC, ETH, LTC, XRP, XMR, ZEC, EOS, NEO, XLM, BAT, DAI, DGB, FUN, OMG, SNT, TRX, XVG, ZRX, LRC, REQ, SAN, WAX, ZIL, IOTA, MANA, DATA; BTG excluded).
- **Entry**: Long leg = equal-weight basket rebalanced daily to `equity/N`. Short leg = initial equal-weight, left to drift, sized at 70% of equity. `short_side_percentage=0.7`. Fires at `hour==9 and minute==30`.
- **Exit**: Long leg trimmed/added to target daily; short leg opened once, drifts.
- **Sizing**: Long `1/N` each; short `0.7/N` each; `SetLeverage(10)` per symbol.
- **Cadence**: Daily at 09:30.
- **Data**: 27 crypto pairs daily OHLC.
- **Pine portability**: **C** — needs 27 symbols; impractical on one chart. Shorting 27 alts often impossible on retail.
- **Best fit**: BTCUSD (concept only).
- **Gotchas**: Cash-notional division brittle on minimum-order sizes. Heavy leverage. "Short leg never rebalances" mechanic is unusual.

---

## MULTI-ASSET TREND / MOMENTUM

### 3. Time-Series Momentum Effect — Sharpe 0.576, monthly — GRADE A (single-symbol)
- **Thesis**: Sign of trailing 12-month return predicts next-month direction; size inversely to vol.
- **Universe**: 58 continuous futures — 24 commodities, 9 FX, 9 equity indices, 13+ bonds.
- **Entry**: Long if `price[0]/price[251] − 1 > 0`, short if < 0. `period = 12×21 = 252`.
- **Exit**: Flipped when sign changes at monthly rebalance.
- **Sizing**: Inverse-vol within each leg; portfolio vol-targeted to `targeted_volatility=0.10`, `leverage_cap=4`. Vol from `vol_target_period=60`-day (paper used GARCH). Covariance matrix for portfolio vol.
- **Cadence**: Monthly (`recent_month` guard).
- **Data**: Continuous back-adjusted futures daily + covariance matrix.
- **Pine portability**: **A** single-symbol (sign of 252-day return + inv-vol scalar); **C** full portfolio.
- **Best fit**: Any of 5 as single-symbol TSMOM.
- **Gotchas**: Stale-data tolerance <5 days. Covariance-matrix leverage step is the hard part; single-symbol port drops it (loses diversification).

### 4. Asset-Class Trend Following — Sharpe 0.502, monthly — GRADE A ⭐
- **Thesis**: Hold an asset class only while it trades above its 10-month SMA; cash otherwise.
- **Universe**: 5 ETFs — SPY, EFA, IEF, VNQ, GSG.
- **Entry**: Long each ETF where `price > SMA(210, daily)` (10 months × 21 days). Equal weight among qualifiers.
- **Exit**: Liquidate when price < 210-SMA at next monthly rebalance.
- **Sizing**: Equal weight `1/len(long)`.
- **Cadence**: Monthly.
- **Data**: 5 ETF daily OHLC.
- **Pine portability**: **A** single-symbol (`ta.sma(close,210)` + comparison); **B** full 5-ETF rotation (needs `request.security ×5`).
- **Best fit**: SPX500, WTI, XAUUSD (single-symbol trend gate each).
- **Gotchas**: Code has intraday-guard bug — `if self.Time.hour != 9 and self.Time.minute != 31` (should be `or`); near-equivalent for the daily signal. 210 = canonical Faber 10-month.

### 5. Asset-Class Momentum Rotational System — Sharpe −0.05, monthly — GRADE B
- **Thesis**: Rotate into the 3 strongest 12-month momentum ETFs.
- **Universe**: SPY, EFA, IEF, VNQ, GSG.
- **Entry**: Long top 3 by `ROC(252)`.
- **Exit**: Drop out of top 3 at next monthly rebalance.
- **Sizing**: Equal weight `1/3`.
- **Cadence**: Monthly (`recent_month` guard; code is monthly despite "weekly" README label).
- **Data**: 5 ETF daily OHLC.
- **Pine portability**: **B** — 5-symbol ranking via `request.security`.
- **Best fit**: SPX500 (within a multi-asset basket).
- **Gotchas**: Negative reported Sharpe — not worth porting as-is.

---

## FX (DXY-adjacent)

### 6. FX Carry Trade — Sharpe 0.254, monthly — GRADE C
- **Thesis**: High-yield currencies appreciate vs low-yield; long top, short bottom by rate.
- **Universe**: 8 currency futures — AUD, GBP, CAD, EUR, JPY, MXN, NZD, CHF (`CME_AD1/BP1/CD1/EC1/JY1/MP1/NE1/SF1`).
- **Entry**: Rank by 3-month interbank rate; `traded_count=3` → long top 3, short bottom 3. Rate symbols: OECD `IR3TIB01_*` per country + `SNB/ZIMOMA` for CHF. Fresh within 31 days.
- **Exit**: Re-ranked monthly.
- **Sizing**: Equal weight `1/3` per leg; `SetLeverage(5)`.
- **Cadence**: Monthly.
- **Data**: 8 FX futures + 8 central-bank/interbank rate series.
- **Pine portability**: **C** — needs per-currency rate series, not on MT4/Pine feed.
- **Best fit**: USDINDEX (conceptually).
- **Gotchas**: Pure data blocker. Free sources (FRED, OECD) exist but external to broker feed.

### 7. Dollar Carry Trade — Sharpe 0.113, monthly — GRADE C
- **Thesis**: If US 3M T-bill > avg foreign rate, long USD/short basket; else reverse.
- **Universe**: 8 currency futures (same as #6).
- **Entry**: `afd = mean(8 currency rates)`; if `treasuries_3m_rate > afd` → short each at `−1/8` (long USD); else long each at `+1/8` (short USD).
- **Exit**: Signal flips monthly.
- **Sizing**: `±1/count`, `SetLeverage(5)`.
- **Cadence**: Monthly.
- **Data**: 8 currency rates + `FRED/DGS3MO` (3M T-bill).
- **Pine portability**: **C** — same data gap as #6.
- **Best fit**: USDINDEX.
- **Gotchas**: Low Sharpe. Code comment typo; logic correct.

### 8. Currency Momentum Factor — Sharpe −0.01, monthly — GRADE C (skip)
- **Thesis**: Cross-sectional 12-month momentum in currencies.
- **Universe**: 8 FX futures (same as #6).
- **Entry**: `period=252`; long top 3 by `ROC(252)`, short bottom 3 (`len(perf) ≥ 6`).
- **Exit**: Re-ranked monthly.
- **Sizing**: `1/3` per side, `SetLeverage(5)`.
- **Cadence**: Monthly.
- **Data**: 8 FX futures daily OHLC (no rates).
- **Pine portability**: **B** logic / **C** practically (needs 8 FX feeds).
- **Best fit**: USDINDEX (concept).
- **Gotchas**: Negative Sharpe. Skip.

---

## COMMODITIES (WTI / XAUUSD)

### 9. Momentum Effect in Commodities — Sharpe 0.14, monthly — GRADE C
- **Thesis**: Cross-sectional 12-month commodity momentum, quintile L/S.
- **Universe**: ~31 commodity futures (grains, meats, metals, energies, softs).
- **Entry**: `period=252`; rank by `ROC(252)`; `quintile=int(len/5)`; long top quintile, short bottom (`len(perf) ≥ 5`).
- **Exit**: Re-ranked monthly.
- **Sizing**: Equal weight within each quintile, `SetLeverage(5)`.
- **Cadence**: Monthly.
- **Data**: 31 commodity futures daily OHLC.
- **Pine portability**: **C** — 31-symbol basket.
- **Best fit**: WTI, XAUUSD (basket members only).
- **Gotchas**: Low Sharpe, large basket.

### 10. Term-Structure Effect in Commodities — Sharpe 0.128, monthly — GRADE C
- **Thesis**: Backwardation (near > distant) predicts positive roll yield; long top quintile by roll return.
- **Universe**: 21 commodity futures.
- **Entry**: `roll_return = near_price/distant_price − 1`; `quantile=5` → long top 20%, short bottom 20% (`len ≥ 5`). `min_expiration_days=2`, `max_expiration_days=360`.
- **Exit**: Monthly re-rank; contracts refreshed when near expires.
- **Sizing**: Equal weight, `SetLeverage(5)`.
- **Cadence**: Monthly.
- **Data**: **Two consecutive futures contracts per commodity** (near + distant), futures chain.
- **Pine portability**: **C** — spot CFD feed has no term structure. Needs CFD-on-futures or futures broker.
- **Best fit**: WTI, XAUUSD (conceptually).
- **Gotchas**: KEY data gap — retail MT4/Pine spot feed cannot reproduce.

### 11. Skewness Effect in Commodities — Sharpe 0.482, monthly — GRADE A (single-symbol)
- **Thesis**: Low-skew commodities outperform high-skew (lottery-preference reversal).
- **Universe**: ~29 commodity futures (NG excluded).
- **Entry**: `period=252`; skewness via `scipy.stats.skew`; `quantile=5` → long bottom quintile (lowest skew), short top (`len ≥ 5`).
- **Exit**: Monthly re-rank (scheduled `MonthStart`).
- **Sizing**: Equal weight, `SetLeverage(5)`.
- **Cadence**: Monthly.
- **Data**: Commodity daily OHLC (29 symbols).
- **Pine portability**: **A** for single-symbol (manual 3rd-moment `(Σ(x−μ)³)/((n−1)·σ³)`, ~25 LOC); **C** full basket.
- **Best fit**: WTI, XAUUSD single-symbol skew filter.
- **Gotchas**: Cross-sectional edge lost in single-symbol port — becomes "trade when own skew low" filter, different semantics.

### 12. Return Asymmetry Effect in Commodity Futures — Sharpe 0.239, monthly — GRADE A (single-symbol)
- **Thesis**: Commodities with more upside-tail days (positive asymmetry) underperform.
- **Universe**: 22+ commodity futures.
- **Entry**: Over last 260 daily returns (`period=261` prices): `IE = count(r > μ+2σ) − count(r < μ−2σ)`; `buy_count=7`, `sell_count=7` → long bottom 7 by IE, short top 7 (`len(IE) ≥ 14`).
- **Exit**: Monthly re-rank (scheduled `MonthStart`).
- **Sizing**: `1/7` each side, `SetLeverage(5)`.
- **Cadence**: Monthly.
- **Data**: 22 commodity futures daily.
- **Pine portability**: **A** for single-symbol IE counter (pure counting); **C** full basket.
- **Best fit**: WTI, XAUUSD single-symbol.
- **Gotchas**: Same caveat as #11.

### 13. Trading WTI–Brent Spread — Sharpe −0.199, daily — GRADE B (skip)
- **Thesis**: Mean-revert the WTI−Brent spread to its 20-day SMA.
- **Universe**: `ICE_WT1` + `ICE_B1`.
- **Entry**: `spread = WTI − Brent`; 20-bar RollingWindow; if `spread > SMA(spread,20)` → short WTI/long Brent; if `< SMA` → reverse. Stale tolerance <5 days.
- **Exit**: Inverted at next signal (always-in-market).
- **Sizing**: `SetHoldings(±1)` each leg, `SetLeverage(5)`.
- **Cadence**: Daily.
- **Data**: 2 futures daily.
- **Pine portability**: **A** spread/SMA math; **B** practically (needs WTI + Brent; many retail feeds lack Brent).
- **Best fit**: WTI (paired with Brent UKOIL).
- **Gotchas**: Negative Sharpe. Always-in-market. Brent often unavailable on MT4.

---

## SPX500 SEASONALITY / ANOMALIES

### 14. Turn-of-the-Month in Equity Indexes — Sharpe 0.305, daily — GRADE A ⭐
- **Thesis**: Equities drift up in the ~4-day window straddling month-end.
- **Universe**: SPY.
- **Entry**: `Schedule.On(MonthEnd, AfterMarketOpen)` → `SetHoldings(SPY, 1)`.
- **Exit**: `Schedule.On(MonthStart, AfterMarketOpen)` sets `sell_flag=True`; `OnData` counter increments, on `days == 3` → `Liquidate`.
- **Sizing**: 100%.
- **Cadence**: Daily monitoring; entry at month-end, exit on 3rd trading day.
- **Data**: SPY daily OHLC.
- **Pine portability**: **A** — single symbol + calendar logic.
- **Best fit**: **SPX500**.
- **Gotchas**: Day-counter — count 3 trading bars after month flip.

### 15. Option-Expiration-Week Effect — Sharpe 0.452, weekly — GRADE B
- **Thesis**: Equities drift up during monthly option-expiration week.
- **Universe**: OEF (S&P 100 ETF).
- **Entry**: `Schedule.On(Every Monday, AfterMarketOpen+1min)`; query `TradingCalendar.GetDaysByType(OptionExpiration)`; if `(near_expiry − today).days ≤ 5` → `SetHoldings(OEF, 1)`.
- **Exit**: On `OnData`, if `date == near_expiry.date()` → `Liquidate`.
- **Sizing**: 100%.
- **Cadence**: Weekly Monday check.
- **Data**: OEF daily + option-expiration calendar.
- **Pine portability**: **B** — standard monthly op-ex = 3rd Friday, computable in Pine from `dayofweek`/`dayofmonth`; no real options data needed.
- **Best fit**: **SPX500**.
- **Gotchas**: Compute 3rd Friday of each month, enter Monday of that week.

### 16. January Barometer — Sharpe 0.365, monthly — GRADE A ⭐
- **Thesis**: "As January goes, so goes the year."
- **Universe**: SPY + BIL (T-bills ETF).
- **Entry**: In `month==1` → long SPY, record `start_price = SPY.Price`.
- **Exit/switch**: In `month==2` and `start_price` set: if `(SPY.Price − start_price)/start_price > 0` → stay long SPY; else liquidate SPY + `SetHoldings(BIL, 1)` for rest of year. `start_price` cleared on switch.
- **Sizing**: 100%; `SetLeverage(10)` on both.
- **Cadence**: Monthly check (once-a-year decision).
- **Data**: SPY + BIL daily.
- **Pine portability**: **A** — single decision per year (SPX500); BIL ≈ cash/SHY.
- **Best fit**: **SPX500**.
- **Gotchas**: One trade decision per year — low sample, high variance.

### 17. Market Sentiment and an Overnight Anomaly — Sharpe 0.369, daily — GRADE C
- **Thesis**: Overnight SPY drift is positive when sentiment is constructive.
- **Universe**: SPY + VIX + BMS (Brain Market Sentiment).
- **Entry**: At `hour==15 and minute==44` (16 min before close), 20-bar SMA of each: SPY>SMA (+1/3), VIX<SMA (+1/3), BMS>SMA (+1/3). Buy SPY via `MarketOnCloseOrder` with summed weight.
- **Exit**: `MarketOnOpenOrder(−q)` next bar (sell at open).
- **Sizing**: 0, 1/3, 2/3, or 3/3 by count of confirmations.
- **Cadence**: Daily, intraday signal.
- **Data**: SPY minute + VIX + **BMS (proprietary)**; stale tolerance ≤3 days.
- **Pine portability**: **C** — BMS proprietary, not on any retail feed. VIX available but BMS is a hard blocker.
- **Best fit**: SPX500.
- **Gotchas**: Overnight hold needs MOC + MOO orders.

### 18. Payday Anomaly — Sharpe 0.269, daily — GRADE A ⭐
- **Thesis**: SPY rises on/around the 15th of each month (payday inflows).
- **Universe**: SPY.
- **Entry**: `Schedule.On(EveryDay, BeforeMarketClose(1))`; payday = `date(year, month, 1) + relativedelta(day=15)`; if Saturday (weekday==5) → −1 day; if Sunday (weekday==6) → −2 days. On payday → `SetHoldings(SPY, 1)`.
- **Exit**: Next scheduled bar → `Liquidate` (1-day hold).
- **Sizing**: 100%.
- **Cadence**: Daily monitoring; one 1-day hold per month.
- **Data**: SPY minute.
- **Pine portability**: **A** — single symbol + calendar logic.
- **Best fit**: **SPX500**.
- **Gotchas**: Weekend-shift logic.

### 19. Volatility Risk Premium Effect — Sharpe 0.637, monthly — GRADE C
- **Thesis**: Implied vol > realized vol → sell ATM straddle, hedge tail with OTM put.
- **Universe**: SPY + SPY options chain.
- **Entry**: Split chain into calls/puts; expiry = min |days−30|; ATM strike = min |strike − underlying|; OTM strike = min |strike − 0.85×underlying|; sell ATM call + ATM put (straddle), buy 15% OTM put, `SetHoldings(SPY, 1)`. Filter `SetFilter(−20,20,25,35)`. Margin 5×.
- **Exit**: Monthly roll; liquidate SPY when only 1 position left.
- **Sizing**: `options_q = int(margin_remaining / (underlying × 100))`.
- **Cadence**: Monthly (daily `last_day` guard prevents intra-day re-entry).
- **Data**: Full options chain (strikes, expiries, premiums).
- **Pine portability**: **C** — needs options chain; not feasible in pure Pine/MT4.
- **Best fit**: SPX500 (concept).
- **Gotchas**: Highest Sharpe but least portable. Options-enabled broker required.

---

## PAIRS / CROSS-SIGNAL

### 20. Pairs Trading with Stocks — n/a, daily — GRADE C
- **Thesis**: Cointegrated stock pairs revert; distance-method pair selection.
- **Universe**: Top 500 most liquid US stocks (`coarse_count=500`, `Price>5`, `Market=='usa'`, `HasFundamentalData`).
- **Entry**: `period=252` formation; normalize prices to $1 start; pair = min SSD; top 20 pairs by distance; trade next 6-month cycle. Open when `|actual_spread − mean| > 2·std`. `max_traded_pairs=5`.
- **Exit**: Close on reversion (spread back within `mean ± 2·std`).
- **Sizing**: `equity/max_traded_pairs` per pair, `SetLeverage(5)`.
- **Cadence**: Daily monitoring; monthly selection.
- **Data**: 500 stocks daily + fundamentals + dollar-volume ranking.
- **Pine portability**: **C** — 500-stock universe + fundamentals, dynamic selection.
- **Best fit**: none from our 5 directly.
- **Gotchas**: Universe selection + fundamental filter not Pine-feasible.

### 21. Pairs Trading with Country ETFs — Sharpe 0.257, daily — GRADE C
- **Thesis**: Distance-method pair trading on country ETFs.
- **Universe**: 22 country ETFs (EWA, EWO, EWK, EWZ, EWC, FXI, EWQ, EWG, EWH, EWI, EWJ, EWM, EWW, EWN, EWS, EZA, EWY, EWP, EWD, EWL, EWT, THD, EWU) + SPY.
- **Entry**: `period=120` formation; top 5 pairs by SSD; trade next 20-day cycle; open at `|spread − mean| > 0.5·std`. `max_traded_pairs=5`.
- **Exit**: On convergence OR after 20 days (time stop).
- **Sizing**: `equity/5` per pair, `SetLeverage(5)`.
- **Cadence**: Daily monitoring; 20-day rotation.
- **Data**: 23 ETFs daily OHLC.
- **Pine portability**: **C** — 23-symbol selection matrix.
- **Best fit**: SPX500 paired with one other (lossy).
- **Gotchas**: 0.5σ trigger is tight → frequent entries. 20-day time stop.

### 22. Crude Oil Predicts Equity Returns — Sharpe 0.599, monthly — GRADE B ⭐
- **Thesis**: Lagged oil return linearly predicts next-month equity return; go long if predicted > risk-free.
- **Universe**: `CME_ES1` (S&P 500) + `CME_CL1` (crude) + SHY (cash ETF) + `FRED/DGS3MO` (3M T-bill).
- **Entry**: Monthly prices, ≥13-month history. `stats.linregress(oil_returns[:-1], market_returns[1:])` → slope/intercept; `expected = intercept + slope × oil_returns[-1]`; if `expected > rf_rate` → `SetHoldings(ES, 1)`, else `SetHoldings(SHY, 1)`.
- **Exit**: Flips monthly when signal inverts.
- **Sizing**: 100%, `SetLeverage(5)`.
- **Cadence**: Monthly (`recent_month` guard).
- **Data**: ES + CL daily + 3M T-bill rate (fresh <5 days).
- **Pine portability**: **B** — needs SPX500 + WTI (via `request.security`) + manual regression (~30 LOC). T-bill can be hardcoded `input.float` or proxied.
- **Best fit**: **SPX500** (using **WTI** as predictor).
- **Gotchas**: Regression uses lagged oil to predict forward market — careful alignment. T-bill is the only external feed; can be `input.float`. Daily ES/CL are futures (continuous); on MT4 use SPX500/WTI spot CFD as proxy.

---

## Synthesis A — Ranked Shortlist for Pine Porting

| # | Strategy | Instrument | Sharpe | Grade | One-line rule | Est. Pine LOC |
|---|----------|-----------|--------|-------|---------------|---------------|
| 1 | Intraday seasonality | BTCUSD | 0.892 | **A** | Long 22:00→00:00 UTC daily | ~15 |
| 2 | Vol-risk-premium | SPX500 | 0.637 | C | *(skip — options chain)* | — |
| 3 | Crude oil → equity | SPX500+WTI | 0.599 | **B** | Long ES if `α+β·WTI_ret > rf` | ~35 |
| 4 | Time-series momentum (1-symbol) | any of 5 | 0.576 | **A** | Long if `close/close[252] > 1`, inv-vol size | ~25 |
| 5 | Asset-class trend (1-symbol) | any of 5 | 0.502 | **A** | Long if `close > SMA(210)` | ~10 |
| 6 | Skewness (1-symbol) | WTI/XAU | 0.482 | **A** | Manual 252-bar skew filter | ~25 |
| 7 | Option-expiration week | SPX500 | 0.452 | **B** | Long during 3rd-Friday week | ~30 |
| 8 | Overnight sentiment | SPX500 | 0.369 | C | *(skip — BMS proprietary)* | — |
| 9 | January barometer | SPX500 | 0.365 | **A** | Long year if Jan return > 0 | ~25 |
| 10 | Turn-of-the-month | SPX500 | 0.305 | **A** | Long last→3rd day of month | ~30 |
| 11 | Payday anomaly | SPX500 | 0.269 | **A** | Long 15th (or prior Fri) 1 day | ~25 |
| 12 | Return asymmetry (1-symbol) | WTI/XAU | 0.239 | **A** | IE tail-count filter | ~30 |
| 13 | WTI-Brent spread | WTI+UKOIL | −0.199 | B | Mean-revert spread to SMA(20) | ~25 |
| 14 | Asset-class rotational | 5 ETFs | −0.05 | B | Top-3 by 252-ROC | ~40 |
| 15 | Currency momentum | 8 FX | −0.01 | C | *(skip)* | — |
| 16 | Term structure | 21 futures | 0.128 | C | *(skip — no futures chain)* | — |
| 17 | FX carry | 8 FX + rates | 0.254 | C | *(skip — rates)* | — |
| 18 | Dollar carry | 8 FX + T-bill | 0.113 | C | *(skip — rates)* | — |
| 19 | Commodity momentum basket | 31 futures | 0.14 | C | *(skip — basket)* | — |
| 20 | Rebalancing premium | 27 cryptos | 0.698 | C | *(skip — 27 symbols)* | — |
| 21 | Pairs w/ country ETFs | 23 ETFs | 0.257 | C | *(skip — basket)* | — |
| 22 | Pairs w/ stocks | 500 stocks | n/a | C | *(skip — fundamentals)* | — |

**Top 7 to port first**: Intraday seasonality (BTCUSD), Asset-class trend, Time-series momentum, Payday anomaly, Turn-of-the-month, January barometer, Skewness/Return-asymmetry filter.

## Synthesis B — Data Gaps

| Strategy | Blocker data | Closeable? |
|----------|--------------|-----------|
| FX carry (#6) | 8 currency 3M interbank rates (OECD `IR3TIB01`) | **Yes** — FRED/OECD free, external to broker feed |
| Dollar carry (#7) | 8 currency rates + US 3M T-bill (`DGS3MO`) | **Partial** — T-bill easy via FRED; FX rates external |
| Term structure (#10) | Near + distant futures contract per commodity | **No** — spot CFD feed has no term structure; need futures broker |
| Commodity momentum basket (#9) | 31 commodity futures | **No** — single-symbol port is the workaround |
| Skewness full basket (#11) | 20–29 commodity futures | **No** — single-symbol port is the workaround |
| Return asymmetry full basket (#12) | 22 commodity futures | **No** — single-symbol port is the workaround |
| Market sentiment overnight (#17) | VIX + Brain Market Sentiment (BMS) | **VIX yes; BMS no** — BMS proprietary, hard blocker |
| Vol risk premium (#19) | Full options chain | **No** — options broker required |
| Rebalancing premium (#2) | 27 crypto pairs + shorting | **Partial** — most retail can't short 27 alts |
| Pairs w/ stocks (#20) | 500 stocks + fundamentals | **No** |
| Pairs w/ country ETFs (#21) | 23 country ETFs | **Partial** — equity broker yes; MT4 no |
| Crude oil → equity (#22) | WTI + ES + 3M T-bill rate | **Yes** — T-bill via FRED proxy or `input.float` |
| WTI-Brent spread (#13) | WTI + Brent | **Partial** — Brent often missing on MT4 (UKOIL proxy) |

**Closeable cheaply**: T-bill rate (FRED `DGS3MO`), FX carry rates (OECD), VIX.
**Not closeable on retail MT4/Pine**: commodity term structure, options chains, BMS sentiment, large commodity baskets, stock fundamentals.

## Synthesis C — Recommended Porting Order

### Wave 1 — POC (grade A, single-symbol, OHLC-only, <30 LOC each)
1. **Asset-class trend (SMA-210)** — SPX500 or WTI. Components: `ta.sma(close, 210)`, `close > sma`, monthly-bar gate via `ta.change(time("M"))`.
2. **Intraday seasonality** — BTCUSD. Components: `time("60")`, `hour(time,"UTC")`/`minute(time,"UTC")`, fixed 22:00 entry / 00:00 exit, `strategy.entry`/`strategy.close`. Chart TZ must be UTC.
3. **Payday anomaly** — SPX500. Components: `dayofmonth(time)`, `dayofweek(time)`, weekend-shift to prior Friday, `var bool` state, 1-bar hold.

### Wave 2 — Statistical / State (still grade A, single symbol)
4. **Time-series momentum** — BTCUSD or WTI. Components: `close/close[252]−1` sign, `ta.stdev(close,60)*sqrt(252)` vol scalar, monthly rebalance via `var int last_month`.
5. **Turn-of-the-month** — SPX500. Components: month-boundary detection, `var int day_counter` for 3-day exit.
6. **January barometer** — SPX500. Components: `month(time)==1` long + record, `month==2` decision, `var float jan_start`, `var int year_state`.

### Wave 3 — Multi-symbol / Regression (grade B)
7. **Crude oil predicts equity** — SPX500 with WTI input. Components: `request.security("WTI ticker","1M",close)`, manual OLS via `var` accumulators (Σx, Σy, Σxy, Σx²), `input.float(0.04,"Risk-free rate")`. 13-bar monthly history min.
8. **Option-expiration week** — SPX500. Components: 3rd-Friday computation from `year/month/dayofweek` (first Friday then +14 days); enter Monday of that week, exit on the Friday.
9. **Skewness / Return-asymmetry (single-symbol filter)** — WTI or XAUUSD. Components: manual 3rd-moment over 252 bars via `var` accumulators, OR tail-day counter; use as trade-eligibility filter overlaid on Wave-1 trend.

**Not recommended for Pine** (grade C — skip or use external tool): FX carry, dollar carry, term structure, vol risk premium, BMS sentiment, stock pairs, country-ETF pairs, full commodity baskets, 27-crypto rebalancing.

---

## Source URLs (reference .py files)
Base: `https://raw.githubusercontent.com/paperswithbacktest/awesome-systematic-trading/main/static/strategies/`

- intraday-seasonality-in-bitcoin.py
- rebalancing-premium-in-cryptocurrencies.py
- time-series-momentum-effect.py
- asset-class-trend-following.py
- asset-class-momentum-rotational-system.py
- fx-carry-trade.py
- dollar-carry-trade.py
- currency-momentum-factor.py
- momentum-effect-in-commodities.py
- term-structure-effect-in-commodities.py
- skewness-effect-in-commodities.py
- return-asymmetry-effect-in-commodity-futures.py
- trading-wti-brent-spread.py
- turn-of-the-month-in-equity-indexes.py
- option-expiration-week-effect.py
- january-barometer.py
- market-sentiment-and-an-overnight-anomaly.py
- payday-anomaly.py
- volatility-risk-premium-effect.py
- pairs-trading-with-stocks
- pairs-trading-with-country-etfs.py
- crude-oil-predicts-equity-returns.py
