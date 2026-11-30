# Strategy Optimization Workflow

This file is the working SOP for creating a new Pine strategy or improving an existing one in this repo.

---

## 0. Optimization Goal

- Trade **both long and short** breakouts on every instrument.
- Target **2–5 trades per week** across the portfolio — quality signal, not noise.
- Short side must be validated per-instrument independently. Require WR ≥ 40% and positive net PnL on the confirmation gate before declaring shorts viable on that instrument.
- Do not disable shorts system-wide because one instrument failed. XAUUSD shorts are disabled for instrument-specific fundamental reasons (persistent macro uptrend); every other instrument is evaluated fresh.
- When the full optimization loop completes (all instruments done), the automated cron pauses unless the loop cap and a documented new objective allow a restart.

### Short-Side Investigation Protocol

Before re-testing shorts on any instrument:

1. Check §13 of this file for instrument-specific short-side lessons.
2. Review `strategy-progress.md` for prior short attempts on that instrument.
3. Consider adding a directional filter as a quality gate before enabling shorts (e.g. price below X-bar high, or below a recent swing high, before shorting a broken support zone).
4. In the exploratory gate, test longs-only vs shorts-only vs combined. Always report WR(L) and WR(S) separately in the results table.
5. Only combine L+S if combined PF ≥ standalone-long PF × 0.90 — shorts must not dilute the long edge.
6. If shorts alone show WR < 35% on any gate, drop them immediately for that instrument. Do not patch with extra filters. Re-evaluate next loop.

### Automated Optimization Loop (Cron)

The cron job currently runs daily at **2:00 AM America/Toronto**. State is tracked in `optimization-state.json`.

When all instruments reach `completed`, `stalled`, or intentionally `skipped` (`phase = all_done`), the script:
1. Checks `loop_iteration` against `MAX_LOOP_ITERATIONS` (default: `4`).
2. Exits cleanly and writes `optimization-last-run.md` when the next loop would exceed the cap.
3. Only restarts from the first instrument when the cap permits, or when a human deliberately raises the cap / resets state after adding new data or a new research objective.
4. Injects the current goal and memory-first strategy rules into the Claude prompt for the next loop.

Do not let cron blindly refit the same completed windows. A restart must be tied to new multi-regime data, a documented framework change, or an explicit research objective.

Progress across all cycles is visible in `backtest-ledger.csv` (append-only) and in `memory/backtest/<INSTRUMENT>/`.

---

## Non-Negotiable Rules

1. Verify the current phase and rules in the local `memory/` vault before editing code.
2. If the relevant memory note does not exist, note that gap and fall back to the latest local rules in `CLAUDE.md`, `releases/pine/INDEX.md`, instrument release notes, and the current progress/ledger files.
3. Use the local Pine runner at `/home/herbert/tradingchart`. Do not use TradingView for testing or debugging.
4. Stay with pure price action and S&R breakout logic. Do not patch poor results by adding RSI, MACD, SMA, or similar indicators.
5. Keep debug logs rich enough to prove why a trade triggered, why it was skipped, and what price did after entry.
6. Promote only versioned Pine files under `releases/pine/<INSTRUMENT>/vYYYY-MM-DD-label/` and keep `signal-api/strategy/<SYMBOL>_vYYYY-MM-DD-label.pine` aligned with the promoted release.
7. Keep a live progress table, a backtest ledger, and durable notes in `memory/` from the first baseline run onward. Do not rely on chat history.
8. Count every tested variation. Reworking until a window turns green without logging the trial count is data snooping.
9. Do not trust a single lucky parameter point. Prefer a stable region where nearby settings also work.
10. Reserve a final locked out-of-sample test where no further tuning is allowed after the parameters are chosen.

## 1. Start From a Real Template

Never start from a blank Pine file unless there is no compatible template.

Use the closest existing release as the base:

| Instrument Type | Suggested Template |
|---|---|
| Gold / metals | `releases/pine/XAUUSD/v2026-03-25-best/tradingview-script.pine` |
| US index / equity index | `releases/pine/USA500/v2026-03-26-initial/tradingview-script.pine` |
| Dollar index / low-priced macro index | `releases/pine/DXUSD/v2026-03-29-close-acceptance/tradingview-script.pine` |
| Crypto / 24-7 market | `releases/pine/BTCUSD/v2026-03-28-initial/tradingview-script.pine` |

Example:

```bash
cp /home/herbert/signal-algo-trade/releases/pine/BTCUSD/v2026-03-28-initial/tradingview-script.pine \
  /home/herbert/signal-algo-trade/tradingview-script.pine
```

Immediately update:

- strategy title and header comments
- instrument-specific commission and slippage
- default inputs for lookback, Min TP, Min Breakout, session, and SL cap
- direction defaults if the instrument is clearly one-sided
- `Wait for Retest Entry = false` and `Trend Bias = false` for a fresh baseline unless there is already strong instrument-specific evidence

## 2. Do a Fast Calibration Before the First Backtest

Before the optimization loop:

1. Understand the instrument character: price level, daily range, session hours, 24/7 vs market-hours only.
2. Run a zone visualizer on at least one volatile day and one calm day if a runner exists.
3. If no runner exists, copy an existing one such as:
   - `/home/herbert/tradingchart/scripts/research/run-dx-zones.mjs`
   - `/home/herbert/tradingchart/scripts/research/run-btc-zones.mjs`
4. Check whether zones look meaningful:
   - Too few or too wide: reduce `Lookback Bars (N)` or increase `Price Buckets`
   - Too noisy: increase `Min Zone Strength` or `Zone Active Threshold`
   - Everything merges into one zone: lower `Zone Active Threshold` or reduce lookback

Do not start parameter sweeps until zones look structurally correct.

## 3. Required Optimization Loop

Treat the 1-week test as a fast exploratory gate. Do not expand the window until the current gate is positive.

| Gate | Window | Goal | If Fail |
|---|---|---|---|
| Exploratory | 1 week on 1m | Positive net profit, PF >= 1.0, and enough trades to inspect | Rework and go back to Step 1 |
| Confirmation | 2 weeks on 1m | Still positive with stable entries/exits | Rework and go back to Step 1 |
| Expansion 1 | 1 month on 1m | Positive net profit and acceptable DD | Rework and restart from 1-week |
| Expansion 2 | 2 months on 1m | Positive net profit and stable PF | Rework and restart from 1-week |
| Expansion 3 | 6 months on 1m | Strategy still survives multiple regimes | Rework and restart from 1-week |
| Expansion 4 | 1 year on 1m | Long-range validation and archival result | Rework and restart from 1-week |

Important:

- If 1 week is profitable only because of 1 or 2 lucky trades, treat it as inconclusive.
- If `N = 0`, the strategy is too restrictive, not necessarily good.
- If net profit is positive but PF is weak or drawdown is extreme, do not promote it.
- For production promotion, still run the repo-level quarter and out-of-sample checks from `CLAUDE.md`.
- Cap repair loops on the same exact window. After 3 materially different attempts, either switch to root-cause research or move to a different validation slice to avoid fitting noise.
- Do not select a final candidate from only one arbitrary week. Before calling a setup "promising," test at least 2 to 3 distinct short windows covering different regimes when data is available.

## 4. How To Run Backtests

Use the nearest existing runner in `/home/herbert/tradingchart/scripts/backtests/` or copy one to a new `run-<instrument>-backtest.mjs`.

Useful starting points:

- `/home/herbert/tradingchart/scripts/backtests/run-backtest.mjs`
- `/home/herbert/tradingchart/scripts/backtests/run-csv-backtest.mjs`
- `/home/herbert/tradingchart/scripts/backtests/run-dx-backtest.mjs`
- `/home/herbert/tradingchart/scripts/backtests/run-btc-backtest.mjs`
- `/home/herbert/tradingchart/scripts/backtests/run-usa500-backtest.mjs`

Examples:

```bash
node /home/herbert/tradingchart/scripts/backtests/run-dx-backtest.mjs \
  2025-04-01 2025-04-07 \
  --script /home/herbert/signal-algo-trade/tradingview-script.pine
```

```bash
node /home/herbert/tradingchart/scripts/backtests/run-dx-backtest.mjs \
  2025-04-01 2025-04-07 \
  --script /home/herbert/signal-algo-trade/tradingview-script.pine \
  --input "Enable Debug Logs=true"
```

Pick any 1-week period in `tradingchart` for the first loop, but prefer a liquid period where the instrument actually moved enough to test breakout logic.

## 5. What To Check In the Report

For every gate, record the performance report in this format:

| Phase/Filter | Window (Dates) | Trades (N) | WR (L/S) | PF | Net Profit | Max DD | Avg Trade |
|---|---|---|---|---|---|---|---|
| Example | YYYY-MM-DD to YYYY-MM-DD | | | | | | |

Also keep a comparison ledger:

| Version | Source Template | Main Change | Window | PF | Net Profit | Max DD | Notes |
|---|---|---|---|---|---|---|---|
| Baseline | BTCUSD v2026-03-28-initial | Raw copy | 1 week | | | | |
| Candidate A | BTCUSD v2026-03-28-initial | Higher Min Breakout | 1 week | | | | |

Store the final accepted reports in:

- `releases/pine/INDEX.md`
- the instrument `RELEASE.md`
- task notes or comparison notes used for future import checks
- `/home/herbert/signal-algo-trade/backtest-ledger.csv`
- **Obsidian Memory Vault**: `memory/backtest/<INSTRUMENT>/<run_id_or_candidate_id>.md` (MUST memorize results when testing is done)

### 5.1 The Candidate Note Template (Memory)

Every candidate MUST have a dedicated note in the Obsidian vault. Use this structure to enable correlation analysis:

```markdown
---
candidate_id: [[<CANDIDATE_ID>]]
parent: [[<PARENT_ID>]]
instrument: [[<INSTRUMENT>]]
phase: exploratory | confirmation | expansion | research
gate: 1 week | 2 weeks | 1 month | 2 months | 6 months | 1 year
pf: <PROFIT_FACTOR>
net_profit: <NET_PROFIT>
trades_n: <N>
date: YYYY-MM-DD
regime: bull | bear | range | shock
tags:
  - backtest
  - regime/<REGIME>
  - instrument/<INSTRUMENT>
---

# Candidate: <CANDIDATE_ID>

- **Main Change**: <ONE_SENTENCE_CHANGE>
- **Verdict**: <ONE_SENTENCE_VERDICT>

## Metrics Table
| Window | PF | Net | N | DD |
|---|---|---|---|---|
| <WINDOW> | | | | |

## Observations
- Link to [[<PARENT_ID>]] (parent candidate)
- Link to [[<INSTRUMENT>-Strategy-Index]]
- Notes: <WHAT_WORKED_WHAT_FAILED>
```

---

## 6. How To Follow and Track Progress

Every optimization task should maintain a simple progress board. Update it after each meaningful change, backtest, or blocker.

Minimum progress table:

| Item | Candidate ID | Status | Current Gate | Last Result | Next Action | Notes |
|---|---|---|---|---|---|---|
| Baseline copy | `[[btc-2026-04-07-a]]` | Done | 1 week | PF=0.82, Net=-145 | Rework entry filter | copied from BTC template |
| Candidate B | `[[btc-2026-04-07-b]]` | In progress | 1 week | pending | test Min Breakout 0.18% | only one change from A |

Tracking rules:

1. Give every candidate a unique ID such as `<instrument>-<date>-<letter>` or `<instrument>-<date>-<short-label>`.
2. **Always wikilink candidates** (`[[candidate-id]]`) in the progress board.
3. Mark only one candidate as the active work item at a time.
4. Keep status explicit: `Todo`, `In progress`, `Blocked`, `Done`, `Dropped`.
5. If a candidate is dropped, keep the row and state why it was dropped.
6. When moving from 1 week to 2 weeks to 1 month and beyond, update the same row or add a continuation row so the gate progression is visible.
7. If a task is blocked by missing data, missing memory documentation, or broken runner output, log the blocker before doing more edits.

Recommended places to keep the progress table:

- the current task note
- the relevant instrument `RELEASE.md`
- a working comparison note used during optimization
- `/home/herbert/signal-algo-trade/strategy-progress.md`

## 7. Coordination and Correlation (The Strategy Graph)

To find correlations between strategies and market regimes, we use Obsidian's **Graph View**.

### 7.1 Linking Up the Research Tree

1. **Parent-Child Links**: By always linking a candidate to its `parent`, we create a tree of evolution. This shows which "branches" of research are most successful.
2. **Regime Correlation**: By tagging candidates with `#regime/bull` or `#regime/range`, we can see clusters in the graph. If all successful candidates for BTC link to `#regime/bull`, we know the strategy has a bullish bias.
3. **Common Ancestors**: If multiple successful instruments all derive from the same `v2026-03-25-best` template, it validates the core logic's robustness.

### 7.2 How To Read the Graph

- **Clusters**: Densely connected areas indicate stable, robust strategy families.
- **Outliers**: Isolated nodes often indicate overfit "lucky" parameter spikes.
- **Bridge Nodes**: Templates or key candidates that spawn many successful descendants are "high-conviction" points.

---

## 8. How To Track Backtest Performance and Keep the Previous Best

Use a backtest ledger with one row per unique run.

A unique run means:

- a specific script version
- a specific input set
- a specific date window

Never overwrite an older result. Append a new row instead.

Minimum backtest ledger:

| Run ID | Candidate ID | Parent | Window | Main Change | Trades (N) | WR (L/S) | PF | Net Profit | Max DD | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|
| `run-001` | `btc-2026-04-07-a` | template | 2025-11-01 to 2025-11-07 | raw copy baseline | 7 | 71/0 | 1.90 | 420 | 2.1% | keep as baseline |
| `run-002` | `btc-2026-04-07-b` | `btc-2026-04-07-a` | 2025-11-01 to 2025-11-07 | Min Breakout 0.18% | 5 | 80/0 | 2.05 | 460 | 1.8% | new best on 1 week |

Best-so-far rules:

1. Keep a clearly marked baseline row from the initial copied template.
2. Keep a clearly marked best row for each window:
   - best 1-week
   - best 2-week
   - best 1-month
   - best 2-month
   - best 6-month
   - best 1-year
3. Compare every new run against:
   - the immediately previous run on the same window
   - the current best run on the same window
4. Do not call a candidate "best" just because it wins on 1 week. It must survive the longer gates.
5. If a run repeats the exact same config and window, write why it was rerun:
   - data corrected
   - bug fixed
   - debug validation only
6. If a new run is worse than the current best, keep it in the ledger and mark it `rejected` or `research only`.

To avoid repeating work, record at minimum:

- source template path
- script path tested
- exact input overrides
- backtest window
- report metrics
- short conclusion
- next action

The working rule is simple: check the ledger first, then decide the next test. Do not re-run old ideas blindly.

Recommended command:

```bash
node /home/herbert/signal-algo-trade/scripts/log-backtest-run.mjs \
  --run-id run-001 \
  --candidate-id btc-2026-04-07-a \
  --instrument BTCUSD \
  --phase exploratory \
  --gate "1 week" \
  --window-start 2025-11-01 \
  --window-end 2025-11-07 \
  --source-template /home/herbert/signal-algo-trade/releases/pine/BTCUSD/v2026-03-28-initial/tradingview-script.pine \
  --script-path /home/herbert/signal-algo-trade/tradingview-script.pine \
  --input-overrides "Enable Debug Logs=false" \
  --main-change "raw copy baseline" \
  --trial-count-to-date 1 \
  --trades-n 7 \
  --wr-long-pct 71.4 \
  --profit-factor 1.90 \
  --net-profit 420 \
  --max-drawdown 2.1 \
  --avg-trade 60 \
  --verdict "keep as baseline" \
  --next-action "test second 1-week window" \
  --notes "first baseline run"
```

Auto-run and auto-log command:

```bash
node /home/herbert/signal-algo-trade/scripts/run-and-log-backtest.mjs \
  --run-id run-001 \
  --candidate-id btc-2026-04-07-a \
  --instrument BTCUSD \
  --item "Baseline copy" \
  --status "Done" \
  --phase exploratory \
  --gate "1 week" \
  --window-start 2025-11-01 \
  --window-end 2025-11-07 \
  --source-template /home/herbert/signal-algo-trade/releases/pine/BTCUSD/v2026-03-28-initial/tradingview-script.pine \
  --script-path /home/herbert/signal-algo-trade/tradingview-script.pine \
  --input-overrides "Enable Debug Logs=false" \
  --main-change "raw copy baseline" \
  --trial-count-to-date 1 \
  --mark-best \
  --best-window "1 week" \
  --verdict "keep as baseline" \
  --next-action "test second 1-week window" \
  --next-command "node /home/herbert/tradingchart/scripts/backtests/run-btc-backtest.mjs 2025-11-08 2025-11-15" \
  --notes "auto-logged from runner output" \
  -- node /home/herbert/tradingchart/scripts/backtests/run-btc-backtest.mjs 2025-11-01 2025-11-07
```

## 8. Additional Robustness Controls

The base workflow above is necessary but not sufficient. Add the following controls so the process is harder to overfit.

### 8.1 Trial Counting and Multiple-Testing Control

Track:

- how many script variants were tested
- how many parameter combinations were tested
- how many windows were searched before selecting the current favorite

Minimum rule:

- every candidate must record `trial_count_to_date`
- every promoted result must state how many competing ideas were rejected before it was chosen

If tooling is available, compute a trial-aware metric such as a Deflated Sharpe Ratio. If not, at least record the number of trials and treat high trial counts as a warning that the raw Sharpe or PF may be inflated.

### 8.2 Stable Region, Not Single Peak

When a candidate looks strong, test nearby settings instead of only the exact winning values.

Examples:

- if `Lookback Bars (N)=100` looks best, also check 80, 120, and 150
- if `Min Breakout=0.15%` looks best, also check 0.12%, 0.18%, and 0.20%

Keep the candidate only if the surrounding area is still acceptable. A narrow spike is fragile and likely overfit.

### 8.3 Walk-Forward Validation

Before promotion, run a chronological walk-forward check:

1. choose an in-sample training window
2. choose the next out-of-sample test window
3. tune only on the in-sample portion
4. lock the parameters
5. evaluate once on the next out-of-sample portion
6. roll forward and repeat

When possible, include a small gap or purge period between train and test windows to reduce leakage from overlapping market structure.

The purpose is not to find the best historical curve. The purpose is to see whether performance survives repeated forward passes.

### 8.4 Final Parameter Lock

Once a candidate wins the exploratory and expansion gates:

1. freeze the script logic
2. freeze the parameters
3. run the final out-of-sample validation
4. do not modify the strategy after seeing that result

If the locked out-of-sample result fails, mark the candidate as failed and start a new candidate. Do not quietly tune and rerun the same final holdout.

### 8.5 Regime Coverage

Do not validate only on one type of market.

At minimum, the research pack should include:

- one trending window
- one ranging or quiet window
- one shock or high-volatility window

This does not mean the strategy must excel in all regimes. It means you must know where it works, where it fails, and whether deployment should be regime-limited.

### 8.6 Cross-Instrument Sanity Check

If the strategy is intended to generalize, test at least one adjacent instrument before promotion.

Examples:

- BTCUSD idea checked on ETHUSD
- USA500 idea checked on NAS100
- XAUUSD idea checked on another metal or a nearby risk-on macro instrument

If the setup is instrument-specific, state that explicitly in the release notes instead of implying broad robustness.

### 8.7 Catastrophic Veto Rules

Reject a candidate immediately if any of the following happens:

- positive profit but trade count is too low to trust
- one or two trades dominate the whole result
- out-of-sample performance collapses relative to in-sample
- drawdown is inconsistent with live deployment tolerance
- performance depends on unrealistic slippage or fee assumptions

Robust means survivable, not just profitable on paper.

## 9. If Performance Is Negative, Rework Immediately

If the performance report is negative, do not expand the backtest window. Go back to Step 1 and rework.

Rework order:

1. Check the debug log first.
2. Decide whether the problem is entry quality, exit quality, bad friction settings, or broken zone detection.
3. Change one thing at a time.
4. Re-run the same 1-week window.
5. Keep the old report so the change can be compared honestly.

Failure triage:

- `N = 0`: filters are too strict, session is wrong, or Min TP / Min Breakout is too high
- Many trades, uniformly bad PnL: commission, slippage, or target/stop logic may be structurally wrong
- Good entries but bad exits: rework TP selection, SL placement, false-breakout exit, or timeout logic
- Bad entries: rework breakout confirmation, close acceptance, retest behavior, Min Breakout, or trade direction filter
- Suspicious zones: fix the histogram / bucket / merge logic before testing more filters

## 10. Debugging Requirements

The Pine debug log should make it easy to inspect the strategy without guessing.

At minimum, log:

- extracted zone count
- zone range: `zone_low` and `zone_high`
- zone strength / bar count
- breakout direction
- why a trade was skipped
- entry price, stop, target, and risk distance
- exit reason
- a short post-entry trace so the next few bars after entry can be reviewed

If necessary, add temporary logs such as:

- close price 1, 2, 3, 5, and 10 bars after entry
- whether price re-entered the broken zone
- whether the nearest target zone was too close to justify the trade

## 11. Research Rules For Improvements

If local rework is not enough, research how traders implement similar consolidation-breakout or S&R-breakout logic.

Research is allowed for:

- breakout confirmation logic
- retest entry logic
- close-acceptance logic
- false-breakout handling
- session filters
- side filters such as long-only or short-only behavior by instrument
- objective zone-strength rules

Research is not a license to add unrelated indicators. Keep the strategy explainable in price-action terms.

When external research changes the design:

1. Write down what idea was borrowed.
2. Translate it into objective rules.
3. Test it first on the same 1-week window.
4. Compare the new report with the previous report before keeping it.

## 12. Promotion Checklist

Only promote a candidate when all of the following are true:

- the latest tested version is positive on the current gate
- the debug log shows believable entries and exits
- friction assumptions are realistic for the instrument
- the change log explains what was changed and why
- the comparison ledger keeps both baseline and improved reports
- the total number of tested variations is recorded
- the candidate survives a walk-forward or repeated forward-style validation
- the final holdout was tested under parameter lock
- the result is not a single-parameter spike with weak neighboring settings
- the Pine file is archived under `releases/pine/<INSTRUMENT>/vYYYY-MM-DD-label/`
- the runtime copy in `signal-api/strategy/` matches the promoted release

If any gate fails after a previous pass, drop back to the 1-week loop, rework, and rebuild confidence step by step.

## 13. Instrument-Specific Lessons

### 13.1 XAUUSD (Gold)

These rules were confirmed by Stage 1–Expansion testing conducted on the full 2025-03-03 to 2026-03-20 dataset (run-041 through run-047).

**Session filter: REMOVE for XAUUSD**

Gold is a 24/7 market. The `Trading Session (ET)` filter at `0935-1600 ET` blocked ~97% of all signals and was the root cause of zero live signals. Leave session blank for gold. Do not reinstate a session filter without testing across multiple regime windows.

**confirm_bars must be 3 for XAUUSD**

- confirm_bars=1 (baseline): N=18 over 6mo, PF=0.82 — negative
- confirm_bars=2: N=13, PF=0.97 — marginal
- confirm_bars=3: N=13, PF=1.82 over 6mo; N=12, PF=2.21 over 1yr — **the correct value**

The 3-bar confirmation filter eliminates false breakouts during flash crashes and early-phase panic moves. Without it, the strategy tries to go long on brief recovery bounces during falling markets (e.g., the Apr 7-8 tariff crash).

**min_break_pct=0.12% is correct — do not lower**

- At 0.05%: N=78/yr, PF=0.30 — noise floor
- At 0.08%: N=36/yr, PF=0.56
- At 0.10%: N=21/yr, PF=0.80
- At 0.12%: N=12/yr, PF=2.21 — optimal quality gate

0.12% at $3200 gold = $3.84 required clearance per M1 bar. This is only achievable during high-volatility shock events. Accept it. Lowering this threshold captures noise, not edge.

**XAUUSD is a shock-event strategy**

The strategy fires almost exclusively during macro shock events (tariff announcements, Fed decisions, geopolitical spikes). During normal trending or ranging gold markets, the min_break_pct filter keeps the strategy silent. This is correct behavior, not a bug.

- Shock week (Apr 7-13, tariff spike): N=5, WR=100%, PF=Infinity
- Calm trend week (May 19-25): N=0
- Summer range week (Jun 23-29): N=0
- Full 1yr: N=12 trades, all concentrated in Mar-Apr 2025

Expected trade frequency: approximately 1–3 trades per month around macro events. Accept this sparsity in live deployment.

**Shorts are harmful for XAUUSD**

- Longs only: PF=0.82 (6mo)
- Longs + Shorts: PF=0.55 (6mo), SHORT WR=28%

Gold's directional uptrend (driven by de-dollarization and real yield dynamics) makes short breakouts of support zones unreliable. They generate false breaks against the trend. Keep `Trade Shorts=false`.

**min_consol=2 is better than 3 for volume**

- min_consol=2 + confirm_bars=3: N=12/yr, PF=2.21 (production config)
- min_consol=3 + confirm_bars=3: N=7/yr, PF=2.47

The quality gain from min_consol=3 is marginal vs the loss of 5 trades. Use min_consol=2.

**Do not increase lookback beyond 200 bars**

- 200 bars: PF=2.21
- 500 bars: PF=0.21
- 1000 bars: PF=0.23

Longer lookback widens buckets, making zones coarser. The broader zone boundaries at higher lookback produce lower quality breakouts. 200 M1 bars (≈3.3 hours) is the correct resolution for gold S&R zone detection.

**Losing trade patterns to watch for**

1. Pre-shock downmoves: Going long during the initial falling phase of a macro event (price bounces briefly through a zone but trend is still down). Example: Apr 4-8 long entries during the tariff crash. These cannot be filtered by current parameters alone.

2. ATH-area false breakouts: Going long at unprecedented price levels where there is no historical S&R reference. Example: Apr 17-30 trades near $3300-$3500 ATH. Zone quality at ATH is meaningless because price has never been there before.

Both pattern types produce losses of $9-$14 each. The remaining edge comes from catching decisive directional moves with 3+ bars of momentum confirmation.

**Production command to validate current config**

```bash
node /home/herbert/tradingchart/scripts/backtests/run-xauusd-backtest.mjs 1yr \
  --input "Min Consolidation Bars Before Breakout=2; Min Breakout Distance (%)=0.12; Confirmation Bars=3"
# Expected: N=12, WR=67%, PF=2.21, Net=+57.43
```
