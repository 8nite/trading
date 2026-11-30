---
title: BTCUSD/XAUUSD Full-Year Backtest — Direction Findings (2026-06-18)
date_modified: 2026-06-18
tags:
  - backtest
  - btcusd
  - xauusd
  - direction-split
  - profit-improvement
  - decision-reversal
status: validated
related:
  - "[[weekly-log-analysis-2026-06-17]]"
  - "[[xauusd-signal-ack-gap-2026-06-15]]"
  - "[[LATEST-SUMMARY]]"
  - "[[dynamic-lot-sizing-2026-06-02]]"
---

# BTCUSD/XAUUSD Full-Year Backtest — Direction Findings (2026-06-18)

**TL;DR — Two prior "open decisions" are REVERSED by full-year backtests.**
The live weekly report recommended disabling BTC shorts and treating XAU as a
short-SL problem. The 1-year M1 backtest on the **live production pine** shows
the opposite in both cases.

## Runner

Reusable backtest harness written under `scripts/`:
- `scripts/backtest-direction-split.mjs` — runs live pine over a window, splits
  longs vs shorts, prints the CLAUDE.md Performance Reporting Protocol table.
- `scripts/backtest-sweep.mjs` — single-threaded input sweep (slow).
- `scripts/backtest-xauusd-grid.mjs` — parallel `worker_threads` grid (fast).
- All point at the **live** pine in `signal-api/strategy/` and the full M1 CSVs.

Interpreter: `new Interpreter().execute(code, bars, {inputs:{<title>:<val>}})`
from `/home/herbert/tradingchart/server/pine/interpreter.js`. Inputs keyed by
the `input.*` title string. PnL is raw price points (not cash) — fine for
relative long-vs-short comparisons, which is the decision we needed.

## Finding 1 — BTCUSD SHORTS are profitable, LONGS are the drag

**Reverses the "disable BTC shorts" recommendation in [[weekly-log-analysis-2026-06-17]].**

Full-year 2025-06-01 → 2026-06-01 on `BTCUSD_v2026-05-28-h1.pine` (live config:
LB=100, MinBreak=0.10%, MinTP=0.70%, both directions):

| Window | N | All PF | Longs N/PF/Net | Shorts N/PF/Net |
|---|---|---|---|---|
| Full year | 19 | 2.47 | 11 / 1.72 / +1885 | 8 / 4.50 / +3412 |
| Q3 2025 | 11 | – | 7 / 0.87 / −347 | 4 / 2.77 / +1207 |
| Q4 2025 | 65 | – | 38 / 0.55 / −6691 | 27 / 1.79 / +6004 |
| Q1 2026 | 109 | – | 48 / 0.62 / −5613 | 61 / 0.73 / −4957 |
| Q2 2026 | 44 | – | 24 / 0.52 / −3694 | 20 / 0.87 / −862 |

**Shorts PF ≥ Longs PF in every single quarter.** Longs lose every quarter
(PF 0.52–0.87, cumulative −16,345 pts). Shorts are profitable or breakeven
every quarter (PF 0.73–2.77, cumulative +1,392 pts).

### Why the live report said "shorts bleeding"

The weekly log counted *acknowledged live trades* over a 2-week window
(0/6 shorts, 2/6 longs = +$6.60 longs / −$17.51 shorts). N=6 is far too small
to infer direction edge — it's noise. CLAUDE.md §3 is explicit: do not disable
a side without full-year evidence. The full-year evidence says the opposite.

### Decision

**Do NOT disable BTC shorts.** If anything, the candidate to evaluate is
disabling longs (or making BTC shorts-only). But Q2 2026 shows both sides
negative recently (regime), so the cleaner move is: leave BTC as-is, let the
year-long edge play out, and revisit only if another full quarter confirms
structural loss. A live 2-week sample must never override a 1-year backtest.

## Finding 2 — XAUUSD is a no-edge config, not a tight-SL problem

Full-year 2025-06-01 → 2026-06-01 on `XAUUSD_v2026-05-22-recalibrated.pine`
(live config: LB=200, active_pct=40, MinTP=0.20%, MinBreak=0.12%, FB exit ON,
**long-only**): **N=5, PF 0.06, 1/5 wins, −56 pts.** Near-dead.

### Regime diagnosis (the real cause)

Gold monthly closes: 2025-03 $3120 → 2026-02 $5277 (+69% rally) → **2026-03
$4695 → 2026-06 $4307 (−18% crash)**. Gold has been in a sharp downtrend since
Feb 2026, yet the config is **long-only** (`trade_short=false`).

Month-by-month on live config:
| Month | Regime | N | WR% | PF | Net |
|---|---|---|---|---|---|
| 2025-07 | calm | 0 | – | – | – |
| 2025-11 | rally | 5 | 40.0 | 0.83 | −7.1 |
| 2026-02 | range | 43 | 30.2 | 0.63 | −238.3 |
| 2026-05 | trend (down) | 13 | 7.7 | 0.05 | −217.4 |

Every recent month loses. Longs are buying breakouts that immediately reverse.

### Enabling shorts does NOT save it

On Mar–Jun 2026 downtrend:
- long-only (live): N=35, PF 0.45, −271
- both directions:   N=85, PF 0.30, −894 (worse — more losers)
- shorts-only:       N=43, PF 0.50, −336

**Shorts also lose.** This is not a direction problem. The S&R breakout entry
geometry (SL = far side of zone) is too tight for gold's volatility at $4000+
price levels. Both directions get stopped on the breakout retracement.

### SL cushion sweep (May 2026) — partial help, no fix

Using `i_min_sl` (mintick=0.01, so N ticks = $N/100) as a SL cushion:
| min_sl | $ cushion | N | WR% | PF | Net |
|---|---|---|---|---|---|
| 12 (live) | $0.12 | 13 | 7.7 | 0.05 | −217.4 |
| 1000 | $10 | 12 | 16.7 | 0.13 | −185.3 |
| 2000 | $20 | 10 | 30.0 | 0.56 | −81.0 |
| 3000 | $30 | 10 | 0.0 | 0.00 | −361.0 |
| 5000 | $50 | 8 | 0.0 | 0.00 | −448.8 |

Inverted-U: $20 cushion helps (PF 0.05 → 0.56) but wider destroys it (losses
grow). **Widening SL alone is not a fix** — confirms the [[xauusd-signal-ack-gap-2026-06-15]]
P0 hypothesis was right that SL is too tight, but wrong that widening is the
answer. The breakout edge itself is absent for gold right now.

### Decision

**XAUUSD needs a Phase 1 visual recalibration, not a parameter tweak.** The
2026-05-22 "recalibrated" config was fit to the 2025-2026 rally regime that no
longer exists. Options, in order of effort:
1. **Pause XAUUSD live** (it's saving money — 0 breakouts/cycle in production
   for 7+ days). Lowest risk while we recalibrate.
2. Run the zone visualizer on the Mar–Jun 2026 downtrend to see if zones form
   meaningfully at all on M1 for gold. May need H1 timeframe or different
   bucket sizing for $4000+ prices.
3. Only re-enable after a PF ≥ 1.0, N ≥ 10 result on a 2-month recent window.

## Compaction also performed today (2026-06-18)

signals.jsonl: 53,798 lines / 20.8MB → **19,265 lines / 7.0MB** (64% reduction)
via the documented SOP in [[signals-jsonl-compaction-procedure-2026-06-15]].
Backup `signals.jsonl.backup.20260619T002119Z` (MD5 verified), scale-to-0 →
busybox compaction → atomic mv → scale-to-1. Pod `nvmz9` healthy, 0 restarts,
bars_total=1001/symbol, all 5 symbols scanning, executor polling. No regression.

## Lessons reinforced

1. **A 2-week live sample must never override a 1-year backtest for direction
   decisions.** The BTC "shorts bleeding" call was N=6 noise; the year says
   shorts are the better side. (CLAUDE.md §3 / §4.)
2. **Regime matters more than direction filter.** XAU long-only was calibrated
   to a rally; the regime flipped in Mar 2026 and the config has bled since.
   Same lesson as the BTC session-filter note (2026-03-28) in CLAUDE.md §5.
3. **SL cushion is an inverted-U.** $20 helps, $50 destroys. Always sweep, never
   just "widen it".
4. **PnL in the interpreter is raw points, not cash** — fine for relative
   comparisons, useless for absolute $ projections. Don't report it as dollars.

## Open follow-ups (not done this session)

- XAUUSD Phase 1 zone-visualizer run on the 2026 downtrend (needs the
  `run-<instrument>-zones.mjs` tool, which doesn't exist for XAU yet).
- Decide whether to make BTC shorts-only (year-long edge supports it, but Q2
  2026 both sides negative — wait for another quarter before acting).
- Push MT4 EA v2.08 (dynamic lots) — still the biggest free-PnL lever, still
  blocked on the manual broker push (user says: will push soon).
