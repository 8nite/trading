# Deep Analysis — DetailedStatement.htm (Account 11632704, ThinkMarkets, USD)

Period: 2025-05-27 → 2026-07-21 (~14 months) · 12,002 closed trades + 100 open · Net profit **+$25,810** on $1.147M balance · Profit factor 1.80 · Win rate 80.6%

---

## 1. What this strategy actually is

This is a **grid + martingale recovery system**, running on 28 forex pairs simultaneously, both directions independently:

- Small starter trades (**0.01 lot**); if price moves against the position, the EA stacks bigger "recovery" rungs at ~52-pip median spacing (dynamic, IQR 34–78 pips — consistent with an ATR-scaled step).
- Lot ladder observed: **0.01 → 0.02 → 0.03 → 0.05 → 0.07 → 1.20 → 1.90 → 3.00 → 8.00 → 12.50** (the 0.07→1.20 jump is 17× — extremely aggressive).
- When the whole basket of a symbol+direction swings back to profit, **all rungs close in the same minute** (717 basket-close events; 24% of all trades closed this way, netting +$16.4k of the +$25.8k).
- Reconstructed **9,042 cycles** (flat→flat per symbol+direction): **8,996 won (99.5%), only 46 lost**. Worst realized cycle: **−$453** (usdjpy sell, 9 rungs).
- Entries: Mon–Wed mostly (Thu rare, **zero Friday entries**), broker hours 02:00–22:00 with a big cluster at 02:00 (Asia open) and smaller clusters at London/NY opens.

## 2. Q1 — Which lot size profits the most?

| Size | Trades | Net P/L | PF | Verdict |
|------|--------|---------|-----|---------|
| 0.01 | 10,617 | **−$1,533** | 0.86 | Net **loser** — the "cost" of running the grid |
| 0.02 | 730 | +$469 | 1.15 | marginal |
| 0.03 | 364 | +$909 | 1.41 | ok |
| 0.05 | 204 | +$2,251 | 2.02 | good |
| 0.07 | 89 | +$1,304 | 1.93 | good |
| **1.20** | 66 | **+$4,704** | 1.60 | big profit driver |
| **1.90** | 20 | **+$4,846** | 2.35 | **highest total profit per lot class** |
| 3.00 | 8 | +$3,838 | 3.61 | |
| 8.00 | 3 | +$3,617 | 11.8 | |
| 12.50 | 1 | +$4,365 | ∞ | single trade — largest win |

**Answer: the 1.90-lot rung made the most money overall (+$4,846), followed by 1.20 (+$4,704) and the single 12.50 trade (+$4,365).**

**But read this correctly:** this is the martingale payoff structure, not a "sweet spot" you can isolate. The big rungs only win because the small rungs were already underwater — they are the recovery mechanism. Rungs ≥1.2 lots contributed **+$21.4k (86%)** of total net; the 0.01–0.07 rungs combined only +$3.4k. Trading only one lot size collapses the economics. The deep rungs are also where the tail risk lives (individual 1.2–3.0 rungs lost −$700…−$1,351 in the Jan-2026 audcad event).

## 3. Q2 — Should you add an expiry time? **No — the backtest says it destroys the edge.**

Every reconstructed cycle was re-simulated against 14 months of real hourly price data (all 28 pairs), force-closing any basket still open after T days:

| Expiry | Total net | Δ vs baseline | Cycles cut | Worst single cycle |
|--------|-----------|---------------|------------|--------------------|
| none (actual) | **+$25,810** | — | 0 | −$453 |
| 1 day | −$1,217 | **−$27,027** | 1,967 | −$25 |
| 3 days | −$938 | −$26,748 | 968 | −$92 |
| 7 days | −$1,196 | **−$27,006** | 508 | −$678 |
| 14 days | +$6,753 | −$19,057 | 194 | −$801 |
| 30 days | +$19,337 | −$6,473 | 29 | −$1,412 |
| 60 days | +$22,855 | −$2,955 | 4 | −$894 |

**Every expiry horizon loses money vs. no expiry.** A 7-day expiry turns a +$25.8k strategy into a **−$1.2k loser**. Why: the strategy's edge *is* long-horizon mean reversion. Cycles lasting 7–30 days were still 89–95% winners and contributed +$13.8k — cutting them converts recoveries into realized losses. Long-held trades do carry swap bleed (−$4,582 total), but that's the carrying cost of the recovery, not the problem itself.

**The risk concern is valid, but time is the wrong lever.** Correct levers, in order of impact:

1. **Depth cap** — the danger is the 17× lot jump and 10-rung depth (12.5 lots on one pair). Capping at depth 5 (max 0.07) sacrifices the big-rung profits; capping at 6–7 (1.2–1.9) keeps most profit while truncating the extreme tail.
2. **Per-cycle equity stop** (e.g., 2% of equity) — caps the worst case without touching the recovery horizon.
3. **Max concurrent-cycle / margin guard** — the Jan-2026 audcad event overlapped with other grids.

## 4. The real risk profile (broker statement hides this)

- Broker-reported "maximal drawdown 0.41%" is **closed-balance drawdown only**.
- Mark-to-market reconstruction (hourly prices): **true floating drawdown ≈ −$13,472 (−1.17% of balance)** on 2026-01-30, during the audcad 12.5-lot episode.
- **Peak concurrent exposure: 35.45 lots** (~$3.5M notional) at that same moment. At 1:100 leverage ≈ $35k margin; at 1:30 ≈ $118k. Survivable at high leverage, but another ~30-pip adverse move across correlated AUD pairs would have been very uncomfortable.
- Swap bleed: −$4,582 over 14 months (usdjpy −$683, audnzd −$754, gbpchf −$604).

## 5. Strategy mechanics (reconstructed, for copying)

| Component | Observed value |
|---|---|
| Symbols | 28 FX crosses (majors+crosses, no metals) |
| Directions | Buy and sell cycles run **independently**, can be open simultaneously on same pair |
| Starter lot | 0.01 |
| Ladder | 0.01,0.02,0.03,0.05,0.07,1.20,1.90,3.00,8.00,12.50 |
| Grid step | median 52 pips, IQR 34–78 (dynamic ≈ ATR-scaled, clamped) |
| Basket TP | money target ≈ **$100–113 per 1.00 lot** of total cycle volume; single-trade TP ≈ $72/lot (~7 pips) |
| Stop loss | **none** — recovery replaces SL |
| Time filter | Mon(–Thu) 02:00–22:00 broker time; **never Friday** |
| Cycle cooldown | ~1h typical gap between cycles on same pair |
| Account need | high leverage (peak 35+ lots), low swap preferable, $100k+ for this ladder |

## 6. How to follow / copy these trades

**Option A — Copy the live account (closest to the original):**
- If you have the investor (read-only) password of 11632704: run a **trade copier EA pair** (sender on master, receiver on yours — e.g., Local Trade Copier, FXBlue, Telegram copiers). Copy with **proportional risk** (e.g., 0.1× if your account is ~$115k vs master's $1.15M) — never 1:1 lot size.
- If you don't have access: check whether the account is published on **MQL5 Signals / Myfxbook AutoTrade / ZuluTrade / DupliTrade** (search broker TF Global Markets / ThinkMarkets + the equity-curve signature).

**Option B — Clone the logic (built here):** run `GridRecovery_EA.mq4` on your own account. No copier latency, full control, safer defaults available. **Caveat:** the statement reveals money management and timing precisely, but not the exact entry *signal* — the EA ships with an RSI-fade entry + session/time filter matching the observed entry distribution; validate entries on demo first.

## 7. The algo — `GridRecovery_EA.mq4`

- Attach to **one chart per symbol** (all 28 for full replication); manages buy & sell cycles independently via magic numbers.
- Implements: exact observed lot ladder, ATR-based grid step (clamped 30–110 pips), basket money TP ($/lot), Mon–Thu 02–22h entry window, 1h cooldown.
- **Risk controls instead of expiry** (per §3): `MaxDepth` (default 5 — the statement went 10), `EquityStopPct` (default 2%), `MaxCycleLots` cap.
- First move: run on **demo** 2–4 weeks; compare cycle stats (target ~99% cycle win rate, PF ~1.8) against this report before going live.

## 8. Honest warnings

- This is a martingale: 99.5% of cycles win small; the rare deep cycle is the existential event. The account survived a 12.5-lot rung in Jan-2026 — a smaller account, or one more correlated AUD pair moving together, could have wiped it.
- Profit ≈ 2.2%/month on balance with ~1.2% true floating DD — excellent Sharpe *until* the tail event. Size your clone so the worst case (depth cap hit at equity stop) is a loss you accept.
- Results were produced on ThinkMarkets AU (likely high leverage + specific swap terms). Different broker = different swap bleed and margin headroom.
