# Copy-Trading Strategy Exploration — Account 11632704

Building on `ANALYSIS.md`: which *subset* of the master's trades is worth copying, at what exits, and how to keep it low-risk without overfitting.

## 1. Copy-filter variants (mirror master exits, exact statement P&L)

| Variant | Trades | Net | PF | WR | Trade DD | Worst trade |
|---|---|---|---|---|---|---|
| Copy ALL 1:1 | 12,002 | +$25,810 | 1.80 | 81% | −$4,724 | −$1,351 |
| Copy ≥0.02 | 1,455 | +$26,887 | 2.25 | 70% | −$4,610 | −$1,351 |
| Copy 0.02–0.07 only | 1,358 | +$5,275 | 1.62 | 71% | −$1,281 | −$105 |
| Copy ≥0.05 | 383 | +$25,294 | 2.53 | 63% | −$4,402 | −$1,351 |
| **Copy ≥1.2** | **97** | **+$21,612** | **2.66** | **57%** | **−$4,151** | **−$1,351** |
| Copy ≥1.9 | 32 | +$16,666 | 4.09 | 66% | −$2,928 | −$1,351 |
| Copy ≥3.0 | 12 | +$11,820 | 7.55 | 75% | −$1,576 | −$1,241 |

Your intuition is right: **copying only the ≥1.2-lot rungs keeps 84% of the profit with 0.8% of the trades.** The deep rungs are self-contained dip entries — they profit individually (not just as basket members), because they open after the pair has already moved hundreds of pips against a stacked grid.

**But the crucial catch:** copying ≥1.2 does *not* reduce floating drawdown by itself. Mark-to-market (hourly data): mirror-≥1.2 floats to **−$13,038** — essentially the same −$13,472 as copying everything. The tail risk *is* the deep rungs. Filtering by lot size concentrates profit, but risk reduction must come from **your own exits and caps**, not the filter.

## 2. The risk actually comes from correlation

The −$13k floating DD happened on 2026-01-29 when **10 deep rungs were open simultaneously**, mostly AUD pairs (audcad reached 12.5 lots while audnzd/audusd/audjpy rungs stacked too). 617 hours had ≥3 concurrent deep rungs; 85 hours had ≥5. One trending currency = many correlated "dip" entries at once. This is what your own risk layer must control.

## 3. Exit overlay backtest (entries = master's ≥1.2 rungs, hourly data)

| Exit variant | Net (sim) | Floating DD | Return/DD |
|---|---|---|---|
| Mirror master exits | $34.7k | −$14.3k | 2.4 |
| TP 30p only | $30.9k | −$7.5k | 4.1 |
| TP 50p / SL 150p | $33.4k | −$7.4k | 4.5 |
| **Time-stop 24h only** | **$22.0k** | **−$4.8k** | **4.5** |

**Winning combo: TP50 / SL150 / time-24–72h / one-per-symbol:**

| Perturbation | n | Net | Float DD | R/DD |
|---|---|---|---|---|
| base (TP50 SL150 t72h) | 64 | $22.8k | −$3.0k | 7.5 |
| timezone ±2.5h | 64–65 | $20.6–22.7k | −$2.2–3.2k | 6.4–10.2 |
| time 24h | 76 | $23.0k | −$2.5k | **9.1** |
| TP30 / TP80 | 63–65 | $18.3–21.1k | −$2.5–7.7k | 2.8–7.2 |
| SL100 / SL200 | 64–65 | $21.9–22.8k | −$3.0k | 7.2–7.5 |
| **remove 1-per-symbol cap** | 97 | $25.7k | **−$7.5k** | 3.4 |

Two takeaways: (a) every parameter sits on a **plateau** (TP 30–80, SL 100–200, time 24–168h all work) — classic sign the edge is structural, not fitted; (b) the **one-per-symbol cap is the single biggest DD lever** (removing it 2.5×s the drawdown).

Note: simulated net runs ~1.4× above statement-exact net (Yahoo mid prices vs real fills) — trust the *ratios*, not absolute dollars.

## 4. Overfitting assessment — honest verdict

| Check | Result | Pass? |
|---|---|---|
| Split-half (2025 H2 / 2026 H1) | +$9.3k / +$12.3k | ✅ |
| 13/13 months profitable (≥1.2 mirror) | ✅ | ✅ |
| Leave-one-symbol-out | worst case still +$19.2k of +$21.6k | ✅ |
| Monte Carlo trade-order shuffle (20k) | median DD −$2.5k, p99 −$4.9k, worst −$7.3k | ✅ |
| Parameter plateau (TP/SL/time/tz) | all neighbors profitable | ✅ |
| Sample size | **only 97 deep-rung trades (32 at ≥1.9, 12 at ≥3.0)** | ⚠️ |
| Winner concentration | top-5 winners = 53% of net; ex-top-10 → +$4.2k | ⚠️ |
| Structural logic | entry at multi-hundred-pip stacked extreme = mean-reversion edge | ✅ |

**Conclusion:** the ≥1.2 filter is *not* overfit — it's robust across time, symbols, and parameters, and rests on a sound structural idea. The real fragility is **sample size and dependence on one master's future behavior**, not curve-fitting. Don't blacklist usdjpy (−$145 on 3 trades) — that's the overfitting trap; 3 trades prove nothing.

## 5. Risks specific to copy trading (and mitigations in the EA)

1. **Master risk** — the master could change params, increase aggression, or stop. → heartbeat monitor (alerts if sender goes silent), your own SL on every copy, equity stop.
2. **Correlation clusters** (the AUD event) → one-per-symbol cap (mandatory), MaxConcurrent.
3. **Execution lag/slippage** — deep rungs are market orders; 1–5s copier delay is fine for 50-pip targets (entries are at extremes, not momentum bursts), but expect a few pips worse on TP exits vs backtest.
4. **Tail event beyond 12.5** — master nearly blew up at 12.5 lots; if a deeper rung is needed, your SL150 caps your copy at a fixed loss while the master sweats. This asymmetry is *your* edge over the master.
5. **Broker differences** — swaps negligible at ≤72h holds; spread matters (TP50p): use a decent raw-spread broker.
6. **Survivorship in sizing** — risk-based sizing (1% of equity per copy at SL150) keeps a full losing streak (Monte Carlo worst: 15 consecutive losses) inside ~8–10% drawdown.

## 6. The algo: `DeepCopy_Sender.mq4` + `DeepCopy_Receiver.mq4`

File-based copier (both MT4 terminals on the same machine/VPS via `Common\Files`):

- **Sender** (master account, any chart): writes open trades + heartbeat every 1s.
- **Receiver** (your account, any chart): copies only trades with master lots ≥ 1.19, attaches **own TP50p / SL150p**, time-stops at 24h, enforces one-per-symbol + MaxConcurrent=8 + 5% equity stop, and sizes each copy at **1% equity risk** (`SizingMode=1`, configurable to fixed lots or master ratio).
- If you can't install anything on the master: use a commercial copier (FXBlue/Local Trade Copier) with its symbol/lot filters and apply the same exits via a management EA — but you need at least the investor password regardless.

**Recommended settings (validated):** `MinMasterLots=1.19, OnePerSymbol=true, MaxConcurrent=8, OwnTPpips=50, OwnSLpips=150, MaxHoldHours=24, SizingMode=1, RiskPercent=1.0, EquityStopPct=5`.

**Go-live protocol (anti-overfit discipline):**
1. Demo-copy 4–8 weeks; expect ~5–10 copies/month, 60%+ WR, per-trade risk 1%.
2. Compare copied entry prices vs master's open prices (slippage audit) — if consistently >3 pips adverse, your VPS/broker path is too slow.
3. Go live at half risk (0.5%) for the first 20 trades; scale to 1% after 20 live trades confirm demo stats.
4. Kill-switch criteria (pre-committed): 3× the Monte-Carlo p99 DD (−$15k at master scale / −15% at 1% risk sizing), master silent >7 days, or master's ladder visibly changes (e.g., rungs ≥2× previous max).
