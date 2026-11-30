---
title: Awesome Systematic Trading Ports — G1 Backtest Verdicts (2026-08-01)
date_modified: 2026-08-01
tags: [backtest, awesome-systematic-trading, porting, verdict, tradingchart, calendar-strategies]
status: active
related: [awesome-systematic-trading-study, mt4-backtest-guide-2026-08-01, INDEX]
---

# Awesome-Systematic-Trading Ports — G1 Verdicts

## Outcome
All 10 ported strategies **FAIL G1 (2wk)** on tradingchart. None promoted. No evidence of
edge on 2025–26 data. Paper Sharpes (0.2–0.9) do not replicate.
Ledger rows run-109→run-118 in `~/signal-algo-trade/backtest-ledger.csv`.

## Final results (2026-08-01, ledger run-NN)

| Strategy | Best run | Result | Verdict |
|---|---|---|---|
| BTCUSD intraday seasonality | 2wk | N=15 PF=0.27 net −$526.60 | FAIL |
| SPX500 payday anomaly | 1yr | N=14 PF=0.19 net −$199.62 | FAIL |
| XAUUSD TSMOM (252-bar) | 1yr | N=0 (lookback consumes 360-bar window) | FAIL — needs >2yr |
| WTI SMA-210 trend | 4mo | N=0 (73 bars; close below SMA(50) whole window) | FAIL — WTI data |
| SPX500 turn-of-month | 1yr gate | N=12 PF=0.52 net −$187.92 | FAIL — window-dependent (Jun25+ window PF 1.38 was window-picking) |
| SPX500 january barometer | 17mo | N=1 PF=∞ (+$58) | INCONCLUSIVE — 1 decision/yr |
| SPX500 opex-week | 1yr | N=13 PF=0.47 net −$249.95 | FAIL |
| SPX500 crude→equity | 1yr | N=0 — request.security unsupported | FAIL — engine |
| WTI skewness | 4mo | N=0 (252-bar > 73 bars) | FAIL — WTI data (see engine-fix note below) |
| WTI return-asymmetry | 4mo | N=0 (260-bar > 73 bars) | FAIL — WTI data (see engine-fix note below) |

TSMOM mechanics verified with 63-bar lookback: N=2 PF=19.8 (enters, flips, sizes correctly).
Turn-of-month was the only positive lead; official 1yr gate (2025-03-02→2026-03-20) fails it —
the +1.38 PF was a window artifact.

## G1 (2wk preset: 2025-04-01 → 04-14) results

| Strategy | Symbol | N | PF | Net | Note |
|---|---|---|---|---|---|
| Intraday seasonality | BTCUSD | 15 | 0.27 | −$526.60 | 2h-hold (22:00→00:00 UTC), WR 33% |
| Payday anomaly | SPX500 | 0 | — | — | starves: no payday inside 2wk window |
| Time-series momentum | XAUUSD | 0 | — | — | starves: monthly signal cadence |
| SMA-210 trend | WTI | 0 | — | — | WTI data only Apr–Jul 2026 (4 mo) |

Diagnostic full-period runs (NOT SOP — never expand on a failing candidate):
- BTCUSD seasonality 2025-03→2026-07: N=63 (Mar–May 25), PF 0.43, net −$1,493
- SPX500 payday 2025-06→2026-07 (D1): N=14, PF 0.19, net −$199.60

## Root causes
1. **Ladder mismatch:** calibration ladder presets (2wk/1mo/3mo/1yr windows starting
   2025-04-01) are built for the S&R breakout strategies (~1–3 trades/mo). Monthly-cadence
   calendar strategies (TSMOM, payday, turn-of-month, SMA-210) starve in the G1 window —
   N=0 by design, so the gate can never pass.
2. **Cross-sectional edge lost:** skewness/asymmetry/TSMOM rely on ranking a 20–31
   instrument universe and taking quintile extremes. Single-symbol ports keep only the
   "trade when own stat is extreme" remnant.
3. **Regime:** 2025–26 is a trending bull regime; calendar/seasonality effects are
   overwhelmed.
4. **Data depth:** 17 months max (XAUUSD/BTCUSD/USA500/USDINDEX: 2025-03→2026-07; WTI:
   2026-04→2026-07 only). Monthly strategies need years.

## Tradingchart fixes made during this effort (durable value)
- Added `dayofmonth()`, `year()`, `month()` to Pine interpreter (`server/pine/builtins.js`)
- Added `timeframe` param to `POST /api/backtest` (M1 CSV → in-memory D1 aggregation)
  (`server/routes/backtest.js`)
- Added `--timeframe` flag to `run-backtest.mjs` CLI
- Interpreter quirk: `time[1]`/series offsets unreliable on resampled daily bars → use
  `var int prev_month` state instead of `month(time[1])`
- `ta.roc` returns % (×100) — divide by 100 before vol math
- **FIXED 2026-08-01 (engine bugs that silently produced wrong results):**
  1. **Block-style user functions returned null** — `f_qty(...) =>\n    if ...` (arrow +
     NEWLINE + INDENT body) parsed as a single-expression function, so any strategy
     using multi-line function bodies got `qty=NaN` → entries silently rejected
     (N=0 even when signals fired). Root cause: lexer treated `=>` as a line-continuation
     token, suppressing NEWLINE+INDENT. Fix: removed `ARROW` from both continuation
     sets in `server/pine/lexer.js` (CONTINUATION_TYPES + CONTINUATION_LINE_END), and
     taught `parseFuncDef` in `server/pine/parser.js` to detect block-style arrows.
     Verified: XAUUSD S&R baseline unchanged (PF 2.19 1wk-shock), TSMOM qty=24% correct.
  2. **Session filter blocks D1 bars** — aggregated D1 bars carry 00:00 UTC timestamps,
     so any `time(timeframe.period, '0930-1600:...')` check returns null → in_session
     false → daily strategies never fire. For daily-cadence backtests pass
     `--input "Trading Session (ET)="` (empty session = 24h). SPX500 payday with the
     default session gave N=0 on D1; with empty session → N=14 (matches the M1 result).
- TSMOM canonical (252-bar) on 360 daily bars: strategy only "live" from bar ~252
  (Apr 2026) and gold momentum stayed positive → position never flips → N=0 closed
  trades. Not an engine bug — 17 months of data is too shallow for a 12-month-lookback
  monthly strategy. Diagnostic with 63-bar lookback: N=2, PF 19.8 (works mechanically).
- **FIXED 2026-08-01 (engine bug: `ta.stdev`/`ta.variance`/`ta.bb`/`ta.cci` returned null):**
  these builtins delegated their mean computation to an inner `env.callFunc('ta.sma', [source, length], ...)`
  with a fresh args array that **lost `_sourceKey`**, so the inner sma read the shared
  `_arg0` series slot instead of the caller's series. `_arg0` only ever accumulated ~37
  entries (and was polluted by every other inner-callFunc user), so the inner sma returned
  null whenever length>~37 → stdev/bb/cci were null in most scripts (and wrong when they
  weren't). **WTI skewness IE=0 forever was this bug** (sig always null → `sig > 0` never
  true → tail loop never ran), NOT a port bug. Fix: `ta.stdev`/`ta.variance`/`ta.bb`/`ta.cci`
  now compute mean/sumsq directly from the already-keyed series (no inner call), and
  `ta.macd`/`ta.atr`/`ta.stoch` pass explicit per-call source keys (`macdline_<callId>`,
  `atr_tr_<callId>`, `stoch_low_<callId>`). Verified: engine values match raw-CSV Python
  ground truth (WTI ret[-60:] mu=-0.18962 sig=2.75743); BTCUSD S&R H1 identical pre/post
  (259 trades 1yr, 216 trades Jun25→Jun26, Net +22.8K) — no regression on prod strategies.
  Note: prior `N=0` WTI skewness verdicts (run-113/116/117-era) were computed with this bug
  AND on the wrong CSV (`WTI`=old 2025 file vs `WTI26`=2026 file); after the fix the port
  logic is verified correct (IE=1,1,0,−1 at bars 61/70/90/97 on WTI26) but WTI still has
  only ~1 valid monthly evaluation (98 bars, LB=60 → first real IE at bar ~60) → stays
  FAIL on data depth, not on the port.

## Recommendation
Do not promote any of the 10. Keep as research artifacts (`releases/pine/`). If a
calendar strategy is wanted, test the full-period window as a custom date range with
documented caveats, or bring in more history (MongoDB feed / extended CSVs) and a
calendar-aware gate (e.g. "N≥2 signals per quarter" instead of 2wk minimums).
