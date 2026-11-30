---
date_modified: 2026-07-21
tags: [trading, mt4, grid, martingale, analysis, ea]
links: [[build-2026-07-20]]
---

# DetailedStatement.htm analysis (acct 11632704, ThinkMarkets)

Analyzed 12,002 closed trades (2025-05-27 → 2026-07-21, +$25,810 net, PF 1.80).

## Durable findings
- Strategy = grid/martingale recovery on 28 FX pairs, independent buy+sell cycles.
- Lot ladder: 0.01→0.02→0.03→0.05→0.07→1.20→1.90→3.00→8.00→12.50 (17× jump at 0.07→1.20).
- 9,042 reconstructed cycles: 99.5% win; worst −$453. Basket TP ≈ $100–113/lot; single-trade TP ≈ $72/lot. Grid step median 52 pips (ATR-like, IQR 34–78).
- Entries Mon–Thu 02:00–22:00 broker time, zero Fridays; big cluster at 02:00 (Asia open).
- **Most profitable lot class: 1.90 (+$4,846), then 1.20 (+$4,704); 0.01-lot rung nets −$1,533 (grid cost). Rungs ≥1.2 = 86% of profit = the tail risk.**
- **Time-expiry backtest (real hourly data, cycle-level): every expiry horizon LOSES vs no expiry; 7d expiry → −$1.2k total. Do NOT add time stops to this strategy.** Use depth cap + per-cycle equity stop (~2%) instead.
- True floating DD ≈ −$13,472 (1.17%) on 2026-01-30 (audcad 12.5-lot event); broker-reported 0.41% is closed-balance only. Peak concurrent exposure 35.45 lots.

## Copy-strategy exploration (2026-07-21, second pass)
- **Copy ≥1.2 lots only: 97 trades, +$21,612 (84% of profit, 0.8% of trades), PF 2.66.** Deep rungs profit standalone = dip entries at stacked extremes.
- BUT lot-filter alone does NOT cut floating DD (−$13.0k ≈ full mirror's −$13.5k). Risk comes from correlated deep-rung clusters (Jan-2026: 10 concurrent, mostly AUD).
- **Validated low-risk design: copy ≥1.2 + own exits TP50p/SL150p/time-24h + one-per-symbol cap → float DD −$3.0k vs −$14.3k mirror (4.7× lower), R/DD 7.5–9.1.** One-per-symbol cap is the single biggest DD lever (removing it 2.5×s DD).
- Anti-overfit: split-half ✓, 13/13 months ✓, LOSO ✓, MC p99 DD −$4.9k ✓, param plateau ✓; weak points = 97-trade sample + top-5 winners = 53% of net. Do NOT blacklist usdjpy (3 trades = noise).
- Artifacts: `COPY-STRATEGIES.md`, `DeepCopy_Sender.mq4` + `DeepCopy_Receiver.mq4` (file-based copier, 1% risk sizing, 5% equity stop, heartbeat monitor).
- `COPY-PLAN.md` — implementation plan for an API-fed copier (assumes real-time master trade-list API): 6-module pipeline (normalize→filter→risk gate→size→execute→manage), API data contract, kill-switch rules, validated defaults. User will write MT4 code from it.

## Artifacts (in repo root)
- `ANALYSIS.md` — full report (tables, verdicts, copy options)
- `COPY-STRATEGIES.md` — copy-filter variants, exit overlays, overfitting assessment, go-live protocol
- `GridRecovery_EA.mq4` — clone EA: ladder, ATR step, basket money TP, Mon–Thu window, MaxDepth=5, EquityStopPct=2. Entry signal is approximated (RSI fade) — statement can't reveal true signal.
- `DeepCopy_Sender.mq4` / `DeepCopy_Receiver.mq4` — low-risk deep-rung copier (recommended)

## Method notes (reusable)
- MT4 DetailedStatement.htm parses cleanly with BeautifulSoup (14-td rows, datetime in col 1). Open positions = rows with unparseable close time.
- Broker server time ≈ UTC+2.5 (validated by minimizing price-P/L error vs statement profit on 3k sample).
- Cycle reconstruction: group by (symbol,direction), cut when new open ≥ max(close_time) of current group.
