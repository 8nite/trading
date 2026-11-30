---
date_created: 2026-08-02
date_modified: 2026-08-02
tags: [backtest, btcusd, atr-trail, verdict, awesome-systematic-trading, research]
source_strategy: paperswithbacktest/awesome-systematic-trading — trend-following-effect-in-stocks (ATR chandelier trailing)
---

# ATR Chandelier Trailing Exit — Verdict 2026-08-02 (BTCUSD H1, releases/pine/BTCUSD/v2026-08-02-atr-trail)

**Verdict: CLOSED — FAIL G3 + stress.** Pure ATR trailing-stop replacement is NOT portable onto the S&R breakout engine at BTCUSD H1. Logged runs 128–136.

## What was tested
Ported the repo's *Trend-Following Effect* exit (entry then chandelier: reset stop to `trail_extreme ± mult·ATR(14)` each bar) into the S&R engine as a new GRP8 block, off by default; entry/exits stay untouched. Added per-bar ratchet re-issue `strategy.exit(id, from_entry=…, stop=…)` keyed to `openExitOrders[fromId]` — engine semantics make this overwrite work with no engine edit.

## Results (BTCUSD H1, baseline = prod file, no changes)
| Gate | window | baseline PF | trail mult | trail PF | notes |
|---|---|---|---|---|---|
| G1 2wk | 2025-04-01→14 | 0.750 (−3542) | 2.0 → **PASS** PF 1.26 +2106 | — | 2.0/4.0 pass; 1.0/1.5/2.5/3.0 fail — optimizer-of-one-window smell |
| 1wk stress | shock 04-07→13 | — | 2.0: PF 1.48 | — | passes (same window family as G1) |
| 1wk stress | range 06-23→29 | | 2.0: PF 1.30 | — | passes |
| 1wk stress | trend 05-19→25 | **1.14 (+1271)** | 2.0: **PF 0.13 (−6603)** | — | **trail converts profit → disaster** |
| G2 1mo | 2025-04-01→30 | 0.62 (−8614) | 2.0: **1.18 (+1886)** | 4.0: 0.99 FAIL | 2.0 passes, 4.0 fails |
| G3 3mo | 2025-04-01→06-30 | 0.89 | 2.0: 0.81; 4.0: 0.86 | — | **both FAIL, no better edge than baseline** |
| Rework BE-lock | 1wk trend | — | 1.0: 0.48, 1.5: 0.13, 2.0: 0.11 | — | breakeven-lock after 1×ATR profit does NOT fix trend crater |

## Why it fails
1. **Regime asymmetry**: chandelier wins only in shock/range weeks (stop re-tightens to cap reversal) but gives
   back fixed-TP gains in trend weeks, where the S&R *fixed* TP is actually the correct exit.
2. **Trend-week proof**: baseline on the same trend week = `PF 1.14 net +1271 (16 trades)`. Enabling the trail
   made it `PF 0.13 net −6603`. The mechanic actively destroys a profitable week for the only symbol tested.
3. **G2 pass detail**: run-132's long-side edge (longs PF 1.595 15 trades) came from a handful of extended runs;
   the long-side ATR trail helps only a strong trend + in April's window, not structurally general.
4. **Ladder rule**: 3-strikes → stop; the rework sweep (BE-lock at 1.0/1.5/2.5 mult) still fails the trend week.

## What NOT to conclude
- NOT a contradiction of the repo: the repo's Trend-following works on daily *close* with 10-bar ATR and sector ETFs;
  our engine is 1h S&R zone, single-symbol, and already has a zone-based SL/TP that the trailer duplicates.
- The input-key finding: the `run-*.mjs` runner declares inputs by **title string**, not variable name
  (`--input "ATR Trailing Exit — ratchet stop…=true"`). Wrong key = silently runs with defaults (this cost a first
  misleading "identical" result before titles were used).

## What it means for the promotion ladder
- From run-119→144 stays all-RED. **No ATR-trail / no chandelier variant gets a spot next to the ladder.**
- ATR trailing never beats the 1yr baseline (PF 1.14, +20911) at any mult/grace/engage/BE combination (best PF 1.00).
- SPX500 stays untouched.
- GRP8 gets or stays `input.bool(false…)`; it is **off** in every prod file so any change is inert.

## New findings this session (runs 137–144)
1. **v2 SL-side + v3 engagement-gate**: fixed the trend-week crater (0.13 → 1.07) and range-week (1.30 → 1.94) BUT still loses on the shock/G1/G2 gate windows and never beats the 1yr baseline (best 1yr PF 1.00 vs baseline 1.14). Conclusion: the zone TP on BTCUSD H1 already does the exit job better; any trail caps the edge.
2. **Side regime is the real edge on BTC H1**: baseline 1yr +20.9k comes almost entirely from SHORTs (+21.7k, longs −0.8k). `trade_long=false` (short-only) → PF 1.27, +22.9k, the only config that beats the 1yr baseline. Gate-confirmed? April gate windows still fail for *all* configs — that's the engine's April regime (longs carry Q1, shorts the rest), and seasonality is already ruled overfit (13 points, needs 3+yr to re-test).
3. **All other functions are negative**: Trend Filter (1.03), ATR Cap (kills N), Zone Age (PF 2.90 but N=10, not promotable), False Breakout exit (1.06).

## Open threads / next experiments
- Short-only is a legitimately testable improvement against the full-year gate (G4 1yr: PF 1.27 vs 1.14). It fails the fixed 2wk/1mo April windows only because BTC's April IS a long regime; a robust gate for BTC needs either a window-shifting evaluation or a regime filter with >3yr of data. Consider: add `i_trade_long` default-off as a PROD candidate, evaluate on SPX-adjacent history, and only promote once it clears a full-year 3-if-sequence.
- File `releases/pine/BTCUSD/v2026-08-02-atr-trail/tradingview-script.pine` is the canonical GRP8 research file (v4 = SL+BE+engage-gate). Kept as reference.

## Files
- Test file: `~/signal-algo-trade/releases/pine/BTCUSD/v2026-08-02-atr-trail/tradingview-script.pine` (kept as a strawman reference)
- Ledger: `~/signal-algo-trade/backtest-ledger.csv` runs 125–136
- Source: /tmp/opencode/trend-following-effect-in-stocks.py