---
title: Practitioner systematic trading techniques — research for Pine modules
date_modified: 2026-08-02
tags: [pine, systematic-trading, btcusd, wti, dx, xauusd, mean-reversion, breakout, cot, funding-rate, research]
status: active
related: [awesome-systematic-trading-study, awesome-systematic-trading-port-g1-verdicts-2026-08-01, mt4-backtest-guide-2026-08-01]
---

# Practitioner systematic trading techniques (Pine-module candidates)

Complement to [[awesome-systematic-trading-study]] (the *academic* list — Moskowitz TSMOM, Carver, skewness/seasonality/carry/term-structure). This file is the **real-trader / practitioner** set the academic list misses. Distilled from live fetches 2026-08-02.

## Context — the 4 live books being augmented
- **BTCUSD** — H1 S&R consolidation-zone breakout, both directions. **Turbulence-LOVING** (vol-target/regime filters HURT it). Edge concentrates in high-vol breakouts.
- **USDINDEX (DXY)** — H1 shorts-only, dormant 97–103. Mean-reverting chop-bleed.
- **WTI** — M1 shorts-only, recent stop-loss tick fix. Mean-reverting chop-bleed.
- **XAUUSD** — M1 S&R zone breakout, both directions, recent min-SL geometry fix.

## A. Pure-OHLCV techniques (implement now, no new data)

| Technique | Mechanic | Book | Type | Source |
|---|---|---|---|---|
| **NR7 (Crabel)** | bar with narrowest (H-L) of last 7 → break-entry next bar. Original SPY $100k→$1.01M, MDD −25%; QS "improved" MDD −13%. Optimal hold 3–7 bars. **67% of winning trades on up-closes** (leaked "improvement param" = up-close confirmation gate). | BTC H1, XAU M1 (breakout) | ENTRY | quantifiedstrategies.com/nr7-trading-strategy/ |
| **IBS (Internal Bar Strength)** | `(C-L)/(H-L)`. Long <0.2, exit >0.8. SPY 78% win / 0.8%; QQQ 75% / 1.33%. **Invert for shorts: IBS>0.8 → short.** Best in vol/bear regimes. **CAVEAT: weakens on commodities** (QS explicit) — better fit for DX than WTI/XAU. | DX H1 shorts (primary) | ENTRY | quantifiedstrategies.com/internal-bar-strength-ibs-indicator-strategy/ |
| **Connors RSI(2) + 200-MA** | `rsi(close,2) < 10` AND `close>sma(close,200)` → long. **Invert: RSI(2)>90 AND close<200-MA → short.** Hold 2–4 bars. | DX shorts, WTI shorts | ENTRY | quantifiedstrategies.com/rsi2-on-spy/ |
| **5-Day Low-of-Range** | close at low of 5-bar (H-L) range → MR entry. 73% win, 0.46%/trade, MDD 20%, peak 3–7-bar hold. Short-side mirror weaker but works. | DX shorts, WTI shorts | ENTRY | quantifiedstrategies.com/5-day-low-of-the-range-strategy/ |
| **Intraday Momentum (Wen et al. 2019)** | first 30 min of NYMEX pit session (09:30–10:00 EST) return predicts last 30 min (15:30–16:00). Negative first half → short into close. Ann +1.85% vs B&H −17.89% on USO 2006–18. **Strongest on high-vol / post-news days.** Peer-reviewed (J. Empirical Finance). | **WTI M1 shorts (direct fit)** | ENTRY | quantifiedstrategies.com/day-trading-crude-oil-strategy/ |
| **ATR-percentile SIZING** | `size = base × atr_pct_rank` (capped 2–3×). **NOT a filter** — scales UP in vol expansion. Directly aligned with BTC turbulence-loving finding (filters hurt; sizing embraces). | BTC H1 (primary) | SIZING | practitioner composite; BTC trend QS article (31% win, beat HODL) |
| **200-MA regime gate (PTJ/MLM)** | `close vs sma(close,200)`. MLM uses this across 25 commodities. | DX shorts (only short when DX<200-MA), XAU bias | FILTER | quantifiedstrategies.com/2-simple-trading-rules-that-can-improve-your-performance/ |
| **Volume-climax + IBS** | RVOL≥2× 20-bar avg AND IBS>0.8 → exhaust short. Tighter than IBS alone. | DX shorts, WTI shorts | ENTRY | practitioner composite |

## B. Cheap-data supplements (free, verified)

| Data | Use | Book | Endpoint (verified working 2026-08-02) |
|---|---|---|---|
| **CFTC COT (Disaggregated)** | Managed Money net-long extremes → contrarian short. Petroleum=WTI, Metals=XAU. Categories: Producer/Merchant, Swap Dealers, **Managed Money**, Other Reportables. | WTI, XAU | `cftc.gov/dea/newcot/f_disagg.txt` (comma) or API `publicreporting.cftc.gov` (no token). **Tue data, Fri 15:30 ET release, 3-day lag, weekly cadence.** |
| **CFTC TFF (Financial)** | Leveraged Funds net for DX. Categories: Dealer/Intermediary, Asset Manager/Institutional, **Leveraged Funds**, Other Reportables. | DX shorts | `cftc.gov/dea/newcot/FinFutWk.txt` |
| **Binance Funding Rate** | Sustained >+0.05% = crowded long → fade or tighten. Rising funding + rising price + rising OI = healthy trend confirm. | BTC | `fapi.binance.com/fapi/v1/fundingRate?symbol=BTCUSDT&limit=N` — **no key.** Verified: returns fundingRate, markPrice, fundingTime. |
| **Binance Open Interest** | ΔOI×Δprice matrix. Rising price + rising OI = genuine breakout; rising price + falling OI = short-covering (suspect). | BTC breakout | `fapi.binance.com/fapi/v1/openInterest?symbol=BTCUSDT` (current), `fapi.binance.com/futures/data/openInterestHist` (hist) — **no key.** Verified. |

> **Pine HTTP limitation:** can't natively pull JSON. Either (a) Lambda/Cloudflare Worker → TradingView webhook, or (b) compute externally → inject via `request.security()` on synthetic ticker. CFD BTCUSD vs perp: funding/OI lead the CFD.

## C. Top 3 quantifiedstrategies strategies portable to single-instrument CFD

1. **NR7 Breakout (Crabel)** — XAU M1 / BTC H1 breakout books. Add `close>close[1]` up-close gate (the leaked improvement).
2. **Crude Oil Intraday Momentum (Wen 2019)** — WTI M1 shorts. Pine session gate: `time(timeframe.period, "0930-1000:America/New_York")`. Negative first 30 min → short 15:30→16:00.
3. **5-Day Low-of-Range MR** — DX H1 shorts (mirror). High win-rate chop-bleed fit.

## Key non-obvious insights (do not re-derive)
- **IBS weakens on commodities** (QS explicit: gold/metals/AU stocks). Strong fit for indices/currencies — DX is currency index, probably OK; WTI/XAU weaker.
- **Mean reversion works best on stocks/indices, weaker on commodities** (QS). User's WTI mean-reverting chop is empirically validated — so the edge exists, but classic MR techniques need careful per-instrument backtest.
- **NR7 is NOT a weakness-buy** — it's a low-vol-during-bull signal (67% of winners on up-closes). Different family from IBS/RSI(2) MR.
- **BTC trend following works** (QS: 20-day EMA, 31% win rate but huge CAGR, MDD −83.87%). Confirms turbulence-embrace for BTC.
- **Rob Carver portfolio lessons** (qoppac.blogspot.com, 2026 series): pool by asset class > all-pooled > unpooled; use 30–40yr EWM for SR estimates (longer is better); shrinkage SR=0.5 / corr=0.75; ~6 hierarchical clusters; include the *opposite* of each trading rule in optimization to avoid implicit fitting. **These are portfolio-level (sizing across the 4 books), not single-instrument rules.**

## Source-access gotchas (do not re-discover)
- **quantifiedstrategies.com** — Cloudflare-protected; webfetch blocked. **Use camofox-browser skill** (port 9377). `/category/strategies/` is 404; use `/trading-strategies/` or `/trading-strategies-free/` (master 200-strategy list). Internal search: `/?s=<term>`.
- **Reddit algotrading** — **BLOCKED at network layer** even via camofox ("You've been blocked by network security" + reddit help URL). The `@reddit_search` camofox macro is **broken** (returns about:blank). Skip Reddit as a source entirely for this domain.
- **Alpha Architect** — URL structure changed; old `/2017/...` and `/2024/...` paths 404. Content largely overlaps the Carver/Moskowitz academic list already covered — no unique practitioner loss.
- **CoinGlass web UI** — JS-heavy, webfetch returns empty; API is **PAID**. Use free Binance/Bybit endpoints above instead.
- **Google search** — triggers CAPTCHA ("google.com/sorry/") under automation. Don't rely on Google-driven discovery; navigate known URLs directly.

## Implementation priority (next Pine modules)
1. **WTI M1 → Intraday Momentum (C2)** — highest confidence, purpose-built.
2. **BTC H1 → ATR-percentile sizing (#6)** — only technique that *uses* the turbulence-loving finding.
3. **DX H1 → IBS-inverse OR RSI(2)-inverse** (backtest both, don't stack — correlated oscillator family).
4. **XAU M1 → NR7 confirmation gate (#1)** layered on existing S&R zone logic.

## Honest accounting
- **Sources actually fetched:** quantifiedstrategies.com (8 articles), qoppac.blogspot.com (Rob Carver, 3 posts), cftc.gov COT (full), Binance fapi (verified), coinglass.com.
- **Sources blocked/failed:** r/algotrading (network block), alphaarchitect.com (404 on guessed URLs), Google search (CAPTCHA).
- **Compared to academic list:** minimal overlap. Academic = cross-sectional momentum/carry/skew/seasonality at monthly. Practitioner = intraday/session/MR/vol-contraction at M1–H1. Complementary, not redundant.
