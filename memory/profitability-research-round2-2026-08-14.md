---
title: Profitability research round 2 — frequency economics, options edge, signal calibration, social edge (2026-08-14)
date_modified: 2026-08-14
tags: [research, profitability, trade-frequency, costs, hsi-options, iv-rank, calibration, social-sentiment, fund-manager, mt4]
status: active
related: "[[INDEX]], [[profitability-research-2026-08-13]], [[fund-manager-profitability-review-2026-08-13]], [[social-v2-hsi-traces-fm-mt4-2026-08-14]], [[hsi-no-trade-limbo-v07u-2026-08-06]]"
---

# Profitability research round 2 (2026-08-14)

Four web-research tracks covering the gaps left by [[profitability-research-2026-08-13]]
(which did execution, exits, sizing, monetization). This round: trade-frequency economics,
HSI options edge, signal calibration, social-sentiment edge.

## 1. Trade frequency & per-trade cost math

- **Overtrading evidence**: Barber & Odean 2000 — top-turnover quintile netted 11.4% vs
  17.9% market (~650 bps/yr drag); <1% of Taiwan day traders predictably profitable after
  costs (Barber/Lee/Liu/Odean 2014). McLean & Pontiff: anomaly returns −26% out-of-sample,
  −58% post-publication → haircut every backtest edge 26–58%. Fidelity "dead accounts win"
  claim: apocryphal, no primary source.
- **Breakeven**: W* = (1+c_R)/(1+R). Cost c in risk-units shifts breakeven up; halving stop
  distance doubles cost fraction. Tighter stops amplify cost burden.
- **Alpaca**: $0 equity commission, pennies regulatory fees; crypto 0.15%/0.25% maker/taker
  (use limit orders). True equity RT cost ~5–15 bps (spread+slip) → frequency nearly free
  ≤50 fills/mo on $67k (≤0.4%/yr drag). 
- **MT4/CFD RT costs** (IC Markets avg): XAUUSD ~0.3–0.5 bps, SPX500 ~0.8 bps, BTCUSD
  ~1.2 bps, WTI ~4 bps. WTI scalping <1h horizon net-negative. 79.6% retail CFD accounts lose.
- **Sample size**: win-rate SE=√(p(1−p)/n): n=30 → ±18pp CI (luck undetectable), n=100 →
  ±10pp, n=400 needed to distinguish 55% edge from coin flip at 95%.

**Rules**: min gross expectancy ≥3× RT cost; equities ≤50 fills/mo; CFDs ≤3 trades/day/symbol
  with ≥5 bps edge; no scaling past paper until ≥100 live trades; stops never <25 bps from
  entry on CFDs; prefer XAUUSD/SPX500 over WTI for short horizons.

## 2. HSI options edge (fixes the 0-trade limbo)

- **IVR/IV percentile gate**: sell premium when IV percentile >50 (IVR >30 post-spike);
  stand down <25. IVR biased low after a vol spike — use IV percentile.
- **Managing winners**: close shorts at 50% of max profit → win rate exceeds entry POP,
  ~halves time-in-trade; losers stopped/rolled at 2–3× credit; manage at 21 DTE regardless.
- **Construction**: 20–30Δ short strikes (~70–84% POP), 30–45 DTE, defined-risk spreads
  (or MHI HK$10/pt for small size), never naked.
- **Costs**: IBKR HK index options HK$30/contract/side → 1-lot HSI put spread RT ≈ HK$120
  ≈ 6% of a 40-pt credit → weekly/hourly churn cost-prohibitive; 30–45 DTE cadence only.
- **VRP evidence**: Carr & Wu 2009 (variance risk premium persistently positive); CBOE PUT
  10.32% ann vs 8.77% S&P at 2/3 the vol; fails in crash months without wings + 2–3× credit stop.
- **Intraday alternative**: Gao/Han/Li/Zhou JFE 2018 market intraday momentum — first
  half-hour predicts last half-hour; HK open (09:30–10:00 HKT) is the information-rich
  session (lunch break, overnight US/China news). Mechanical filter beats 9-signal prob blend.

**Rules**: replace/augment prob blend with IV-percentile + first-30-min-trend mechanical
  filter; 30–45 DTE 20–30Δ spreads; exit 50% profit or 21 DTE; credit ≥20× costs; block
  entries when day-over-night gap >1.5× ATR; backtest 5+ yrs before any signal fusion.

## 3. Signal-quality calibration (FM 0.5/0.2/0.30 blend)

- **Composite scoring**: rank-transform factors before weighting (raw z-mixing = outlier
  risk); equal weights often beat optimized weights OOS. Sentiment lift on fundamentals is
  low-single-digit hit-rate improvement, strongest in small caps + negative news (Tetlock
  2007; RavenPack 41/49 countries but IR>1 only ⅓; Lopez-Lira & Tang). Loughran-McDonald:
  finance-specific dictionaries required.
- **Calibration**: Platt scaling (small samples) / isotonic (only >1,000 labeled signals),
  fit on held-out CV — makes 0.35/0.60 thresholds mean actual P(win). Thresholds picked on
  backtests = multiple testing → Deflated Sharpe (Bailey & López de Prado: SR 2.5 → 0.90).
- **LLM evidence**: Lopez-Lira & Tang — GPT-4 news scores L/S Sharpe 2.97 but 90% hit rate
  is the non-tradable initial reaction; edge concentrated small caps + negative news; decays
  with adoption. Persona-ensembles: no direct alpha evidence — treat as diversity input.
- **Recalibration**: rolling 252d window, objective = Spearman rank-IC vs 5–10d forward
  returns, update quarterly not daily, constrain weights [0.1, 0.7]; or inverse-variance
  weighting of factor ICs (no optimizer to overfit).
- **Win-rate reality**: 55–60% WR long-only multi-factor is above the ~50–53% base rate —
  good; but at 0–2 signals/day the CI is ±6–13pp. Payoff drives expectancy more than WR
  at the margin (CTAs: 30–40% WR, >2 payoff, 130+ yrs).

**Rules**: rank-transform the 3 factors; calibrate composite→P(win) (Platt now, isotonic at
  >1k signals); recalibrate weights quarterly on 252d rank-IC; persona output = one input,
  log disagreement as confidence feature; sentiment sleeve → small/mid caps + negative news;
  enforce asymmetric exits (−1R stop, +2R trail) over chasing WR; ≥100 trades per rule change.

## 4. Social-sentiment edge (MT4 social engine + FM overlay + guba HSI)

- **Unconditional polarity has ~zero next-day edge** (Antweiler & Frank 2004: messages
  predict volatility not returns; Digital Finance 2023 StockTwits study: polarity predicts
  returns ONLY at message-volume-spike events). Baseline bullish:bearish ≈ 5:1.
- **Edge exists at events**: volume z >3σ + abnormal polarity → 1–2% CAR over days (Ranco
  2015); intraday: first-half-hour sentiment forecasts last half hour (Renault 2017).
- **Crowding**: pre-event euphoria from short-horizon crowds → reversals (0.43%/mo fadeable
  L/S); retail flow is momentum at 1wk–1mo (Kaniel-Saar-Titman), not tick-level.
- **Chinese forums (guba)**: negative sentiment negatively correlated with returns; positive
  sentiment has NO significant effect → weight bearish extremes ≥2× bullish; demean polarity
  vs rolling baseline.
- **Expert filtering**: only ~4% of stock-days carry signal after filtering to consistent
  (in)expert posters (arXiv 2504.10078) — sparse by design. Disagreement = vol signal, not
  direction (Cookson-Niessner).

**Rules**: entry only when volume z>3σ AND polarity z>2; require price confirmation ≥0.5×ATR
  within 30–60min; half-life 4–8h intraday, hard exit ≤3 days; block fades when realized vol
  >90th pct; bearish spikes ≥2× weight vs bullish; blackout ±24h earnings/FOMC/CPI; cap
  concurrent crowded-spike positions ≤3.

## Verdicts mapped to systems

1. **HSI (biggest lever — 0 trades for months)**: adopt IV-percentile gate + 30–45 DTE
   20–30Δ spreads + 50%-profit/21-DTE management; consider first-30-min intraday momentum
   as the mechanical entry instead of tuning the 9-signal band further. Credit ≥20× costs.
2. **MT4**: frequency caps by symbol cost (WTI min horizon 1h+; prefer XAUUSD/SPX500);
   WTI 17% WR needs payoff>2 exits (signal-flip) not more trades; SPX500 PF 0.50 backtest —
   keep the 20-trade rollback gate.
3. **Fund Manager**: rank-transform + calibrate scores (Platt) so thresholds are P(win);
   quarterly rank-IC weight recalibration; 50 fills/mo budget is safe — funnel widening
   (already done 8/13) is not the risk; keep ≥100-trade evaluation cycles.
4. **Social engine (just armed LIVE)**: confirm current gates match "volume z>3σ + polarity
   z>2 + price confirmation" — SVC_ENTRY 0.25 + spike ≥3× already close; add price
   confirmation + 3-day hard exit + earnings blackout + bearish-tilt for guba overlay.
   Expect sparse coverage (~4% of symbol-days) — a quiet engine is correct, not broken.

## Sources (key)

- barber/odean papers (faculty.haas.berkeley.edu/odean), McLean-Pontiff (JF 2016),
  icmarkets.com spreads, docs.alpaca.markets fees
- tastytrade managing-winners + IVR episodes, projectoption IVR-vs-IV-percentile,
  Carr & Wu RFS 2009, CBOE PUT study, Gao et al JFE 2018, hkex.com.hk, ibkr HK fees
- Tetlock 2007, Lopez-Lira & Tang (arXiv 2304.07619), sklearn calibration docs,
  Bailey & López de Prado deflated Sharpe (SSRN 2460551), quantpedia weighting schemes
- Antweiler & Frank 2004, Digital Finance 2023 StockTwits study, Ranco et al 2015
  (arXiv 1506.02431), arXiv 2504.10078, arXiv 2512.00280, EMF 2020 guba study,
  Kaniel-Saar-Titman 2008, Cookson-Niessner JF 2020
