---
title: Profitability research — trade P&L + platform monetization (online research 2026-08-13)
date_modified: 2026-08-13
tags: [research, profitability, execution, exits, position-sizing, regime, monetization, fund-manager, mt4, grid]
status: active
related: [[INDEX]], [[fund-manager-profitability-review-2026-08-13]], [[statement-analysis-2026-07-21]], [[social-trading-impact-2026-08-11]]
---

# Profitability research digest (2026-08-13)

Four parallel web-research tracks (execution, exits, sizing/risk, monetization) synced against
fund-manager review findings. Full sources in each track's URL list below.

## 1. Execution (fixes "4 fills/30d" fund-manager problem)

- **Limit orders only earn alpha when filled** (Handa & Schwartz 1996; Lo/MacKinlay/Zhang 2002: survival
  hours–days, low fill prob even at-the-quote). 4 fills/30d on GTC limits = structurally not participating.
- **Rule:** momentum/breakout entries → market or marketable limit (IOC). Keep passive limits only for fade/mean-reversion.
- **Cancel-replace loop:** reprice when quote drifts beyond ~0.5–1× spread; kill orders when signal half-life expires.
  Alpaca `PATCH /v2/orders/{id}` (not for notional orders; race risk — use `trade_updates` websocket).
- **TIF:** `day` for signal orders (never GTC for weekly cadence — GTC consumes BP, auto-cancels at 90d).
- **Measure:** log implementation shortfall (decision price vs fill + unfilled-alpha cost). For small accounts
  opportunity cost usually dwarfs slippage. Paper fills overstate limit fill rates (Alpaca fills only when marketable).
- **MT4:** `OrderSend()` true ≠ filled — check `result.retcode`; handle 10016 requotes by re-reading
  `SymbolInfoTick` and retrying; use `OnTradeTransaction`; respect stops_level/freeze distance.
- Sources: docs.alpaca.markets (orders, paper-trading, elite); mql5.com/en/docs/trading/ordersend;
  Perold 1988; Almgren/Chriss 2001.

## 2. Exits (fixes "no sell side" + 6×ATR TP / −12% exit)

- **Current setup is the worst quadrant:** 6×ATR TP with −12% hard exit ≈ 0.5:1 reward:risk. Alvarez evidence
  (52wk breakout): TP+stop only competitive ≥4:1; 2:1–3:1 underperformed. Either flip to ≥4:1 or drop TP for signal-flip exits.
- **Trailing stops:** Kaminski & Lo 2014 — stops only add value under momentum; Alvarez: trailing ATR was WORST
  at tight multiples; Wong (22.5M sim days): trailing adds no raw edge but gives positive skew (win/loss 1.73),
  better in trending regimes. → Use chandelier (3×ATR(22)) or signal-flip, not tight trailing; evaluate stops on close not intrabar.
- **Time stops:** confirmed CORRECT to omit for trend/grid (Clare et al: no benefit; grid recovery needs basket to TP).
  Kaminski "In Defense of Time Stops": time stops only as staleness guard.
- **Momentum crash management** = dynamic vol scaling, not static stops (Daniel & Moskowitz).
- Sources: Kaminski&Lo JFM 2014 (SSRN 2283382); Clare et al (SSRN 2126476); bettersystemtrader.com/037;
  papertoprofit (87-stop test); dwongresearch.com trailing stops; quantpedia TSMOM.

## 3. Sizing, risk, regime (fixes fixed-2.5%, unused VIX, 33% idle cash)

- **Vol targeting beats fixed %:** Moreira & Muir 2017 (NBER w22208) — inverse-vol scaling roughly doubles factor
  Sharpe; benefit is thinner left tail, not raw return; negligible effect in FX/commodities (Harvey et al caveat).
  → per-position: risk = 2.5% × (targetATR/currentATR) × portfolio VIX multiplier.
- **Regime filter:** use collected VIX as tiered multiplier (VIX<15 → 1.0×, 15–25 → 0.75×, >25 → 0.4×);
  Bekaert & Hoerova: VIX² splits into conditional variance (activity) vs variance premium (returns).
- **Kelly:** fractional (~half) at most; prefer vol-targeting (needs no return forecast).
- **Correlation-aware caps** (risk contribution, not position count); scale per-name by 1/√cluster size.
- **Cash drag:** ~33% idle ≈ ~2.2%/yr expected-return drag (Damodaran: S&P 10.0% vs T-bill 3.4%, 1928–2025).
  Deploy to 10–15% tactical buffer.
- **Grid/martingale:** depth cap 5–6 levels, multiplier ≤1.3–1.5 (never 2×), account equity stop 10–15% force-flattens,
  disable grid in trending regimes (grid = mean-reversion bet).
- Sources: nber.org/papers/w22208, w20439, w18995; Faber SSRN 962461; earnforex.com martingale/grid guides.

## 4. Monetization (realistic paths)

| Path | Model | Numbers |
|---|---|---|
| Broker IB rev-share | Refer EA/signal users; no license | 50–60% of spread/commission, or CPA $200–800 |
| MQL5 signals | Subscription | $30–150/mo, ~80% to provider |
| MQL5 EA sales | One-time + rent | $50–2,800/copy |
| Dashboard freemium | Free delayed + paid realtime/API | $30–100/mo pro, $100–500 API |
| eToro-style AUC share | Needs huge copier base | 1.5%/yr AUC (Champion ≥$50k) |
| Darwinex-style | Perf fee via licensed broker | 20% (15 trader / 5 platform) |
| Prop challenges | $50–1k entry, 70–90% split | monetizes failures; regulated |

- **Sequencing:** short-term = IB rev-share + MQL5 listings + dashboard freemium (no license);
  medium = broker-partnered managed/PAMM with perf fee after verifiable live track record
  (paper record alone fails DD — need Myfxbook/MQL5 monitoring).

## Verdicts mapped to systems

1. **Fund Manager:** order-sync/reprice job (already planned 2026-08-13) + marketable entries for top quartile +
   signal-flip/chandelier sells + vol-scaled sizing with VIX tiers + deploy cash to 10–15% buffer.
2. **MT4 signals (WTI 17% WR):** fix retcode/requote handling; exit by signal flip; regime filter to stand down.
3. **Grid EA:** keep no-time-stop (validated); add depth cap ≤6, multiplier ≤1.5, equity stop 10–15%, trend filter.
4. **Business:** IB rev-share first; MQL5 marketplace listings; freemium dashboard.
