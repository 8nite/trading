# CLAUDE.md

This file provides high-level guidelines and best practices for Claude Code (claude.ai/code) when working in the Algo Trading Project.

---

## 1. Project Overview

- **Project Core:** Algo Trading — Short Signal (S&R Breakout)
- **Strategy Concept:** Pure price action using consolidation breakouts. Consolidation bar count equals Support & Resistance (S&R) strength. No technical indicators (no MACD, RSI, SMA, etc.).
- **Data/Broker:** MT4.
- **Architecture:** 
  - **Bar Publisher:** MT4 publisher EA uploads closed `M1` bars to `signal-api`. It does not calculate the strategy locally.
  - **Signal System:** `signal-api` stores bars, scans `signal-api/strategy/` for the per-symbol Pine file, maps that Pine configuration into the backend S&R breakout engine, and writes generated signals to its store.
  - **Trading System:** MT4 executor EA polls `signal-api`, checks for an active signal, places the broker order locally, and acknowledges consumption.

### Runtime Signal Flow

1. MT4 publisher EA sends closed bars to `POST /api/v1/bars/ingest`
2. `signal-api` recalculates the active Pine-backed S&R breakout strategy from the stored bar series
3. If a signal is generated, `signal-api` publishes it to the signal store
4. MT4 executor EA polls `GET /api/v1/signals/poll`
5. When a signal is found, the executor places the trade in MT4 and sends `POST /api/v1/signals/ack`

### Strategy Source

- The active backend strategy artifact should live as `signal-api/strategy/<SYMBOL>_vYYYY-MM-DD-label.pine`
- Keep only one `.pine` file per symbol in `signal-api/strategy/`
- If more than one file matches a symbol prefix such as `XAUUSD*.pine`, `signal-api` should log a warning
- Keep each file aligned with the promoted Pine release under `releases/pine/`
- `signal-api` should derive its runtime signal configuration from those Pine releases, not from drifting hardcoded defaults

### Source of Truth

The markdown files under `memory/`, together with the graphify knowledge graph built from them (`graphify-out/`), are the definitive source of truth for strategy decisions, plans, experiment history, and durable project knowledge.

For any non-trivial task or request, follow this memory workflow. The main agent is responsible for it end to end — do not skip steps:

1. **Before starting:** Search `memory/` and read the relevant notes to load context before proposing architectural changes, debugging systemic issues, changing strategy rules, or running any operational action (deploys, compactions, config sweeps). Consult the graphify report (`graphify-out/GRAPH_REPORT.md`) for god nodes and community structure when the task is architectural. Treat memory as the long-term brain — consult it before acting. If you find a documented SOP or procedure in memory (e.g. `memory/signals-jsonl-compaction-procedure-*.md`), follow it instead of inventing a new approach.

2. **While working:** Use memory context to inform decisions, avoid repeating past mistakes, and stay consistent with prior work. Whenever you learn durable information, update the relevant memory file promptly instead of waiting until the end. **Do not append new durable information to a single catch-all file.** Choose or create a topic-specific file in the right folder:
   - Backtest results/candidates → `memory/backtest/<INSTRUMENT>/<run_or_candidate>.md` (mirror the candidate IDs in `strategy-progress.md`)
   - Deployments / live-ops changes → `memory/deployment-<topic>-YYYY-MM-DD.md`
   - Live troubleshooting / incidents → `memory/<topic>-YYYY-MM-DD.md` (e.g. `xauusd-signal-ack-gap-2026-06-15.md`)
   - Standing operational knowledge / procedures → `memory/<topic>.md` (e.g. `signals-jsonl-compaction-procedure-2026-06-15.md`, `MT4-Executor-EA.md`)
   - Daily/weekly monitor summaries → `memory/daily-monitor-YYYY-MM-DD.md` / `memory/weekly-log-analysis-YYYY-MM-DD.md`
   - Keep `memory/LATEST-SUMMARY.md` as the rolling handoff doc: headline, current blockers, pending decisions, critical context.

3. **Before reporting back:** Do a final memory pass and record any useful new information — significant findings, root causes, calibration results, workflow decisions, or completed work worth remembering — so the next session recovers it without chat history. After any significant memory update, refresh the knowledge graph so `graphify-out/graph.json`, `GRAPH_REPORT.md`, and the obsidian wiki stay current. The full markdown→graph rebuild runs through the `/graphify` skill (`/graphify memory --update` for incremental, `/graphify memory` for a full rebuild); the standalone `graphify` CLI only re-extracts code, not markdown. If graphify is unavailable, fall back to a manual wikilink pass (add/refine relevant `[[wikilinks]]`, keep titles/aliases/tags consistent).

4. **Keep repo artifacts aligned with memory:**
   - active runtime strategy files in `signal-api/strategy/` (exactly one `.pine` per symbol)
   - promoted releases in `releases/pine/`
   - run history in `backtest-ledger.csv`
   - progress state in `strategy-progress.md`
   - instrument calibration in `releases/pine/INDEX.md`

Provide step-by-step progress tables for multi-part tasks in responses.

---

## 2. Strategy Design Best Practices

To avoid common algorithmic trading pitfalls like overfitting and ensure robust signal generation:

1. **Keep it Simple and Objective:** Code must rely on objective, strict mathematical rules for price action (e.g., 1M candle close outside a dense price bucket). Avoid subjective "eyeballing" constraints.
2. **Limit Parameters (Avoid Curve-Fitting):** A strategy with 10+ rigid parameters is highly prone to overfitting past noise. Keep parameters tunable, minimalist, and logically sound (e.g., Lookback Window, Min Zone Strength, Target Distance).
3. **Log Everything Crucial:** Signal scripts must generate exhaustive logs to prove their structural integrity. When a signal triggers or is skipped, the log must show exact zone bounds (`zone_high`/`zone_low`), strength (`bar_count`), directional logic, and detailed `SKIP` reasons.
4. **No Indicators:** Rely strictly on OHLC inputs. If S&R zones are failing, fix the underlying time-weighted bucket logic; do not patch it with lagging indicators.

---

## 3. The Backtesting Routine

**Rule #1: Never use TradingView to test or debug.** Use the local Pine Script runner (`/home/herbert/tradingchart`).

### Strict Testing Ladder
The goal is to fail fast and avoid wasting time on full-quarter sweeps when a script has execution logic errors.

#### Performance Reporting Protocol
For **every** backtest phase (Stages 1-6 and Phase 4 filter additions), you MUST report results in this format:

| Phase/Filter | Window (Dates) | Trades (N) | WR (L/S) | PF | Net Profit | Max DD | Avg Trade |
|---|---|---|---|---|---|---|---|
| Stage/Filter | YYYY-MM-DD to YYYY-MM-DD | | | | | | |

*Definitions: **WR (L/S)**: Long Win Rate % / Short Win Rate %; **PF**: Profit Factor; **Max DD**: Maximum Drawdown %; **Avg Trade**: Average trade return in % or points.*

### The 6-Stage Ladder
1. **Stage 1 (Smoke Test):** 2-week window. Check for execution errors, logical signal generation, and realistic slippage/commission impact.
2. **Stage 2 (Repair Loop):** Max 3 iterations. Fix one logic/parameter error at a time. If PF < 0.5, revert to core logic research.
3. **Stage 3 (Validation):** 6-week window. Ensure the Stage 2 fixes are stable across different price action regimes.
4. **Stage 4 (In-Sample Quarter):** 1 full quarter (e.g., Jan-Mar). Target: **PF >= 1.0** and **N >= 30**.
5. **Stage 5 (Out-of-Sample):** Test on the *following* quarter (e.g., Apr-Jun). Validates against overfitting.
6. **Stage 6 (Generality):** Test on at least one other instrument with the same settings (if applicable) or recalibrate per Section 5.

### Backtesting SOP Checklist
- [ ] **Data Integrity:** Verify 1M data coverage for the entire window.
- [ ] **Execution Quality:** Check logs for "Price skipped" or "No volume" errors in the Pine runner.
- [ ] **Slippage Check:** Ensure `slippage` is > 0 for high-priced assets.
- [ ] **Regime Check:** Identify if the window was Trending, Ranging, or High-Volatility.
- [ ] **Manual Audit:** Inspect at least 3 random trades on a chart to verify zone breakout logic.

### Avoiding Overfitting & Bias
- **Model Realistic Friction:** In your Pine scripts, explicitly model slippage, bid-ask spreads, and commissions as accurately as possible. For cheap assets, raw cash slippage can destroy the edge—utilize correct fractional percentages.
- **Out-of-Sample Testing & Walk-Forward:** Over-optimizing early will destroy out-of-sample data edge. Stop hunting for the "perfect" parameter. A robust version with a PF of ~1.2 is generally much safer in live markets than an overfitted 3.0 PF.
- **Market Regime Awareness:** Price action breakout strategies shouldn't be forced into sideways/dead markets. Ensure testing covers varying market regimes (high volatility shocks, low volatility mean-reversions).

---

## 4. Debugging & Versioning

### Fail-Fast Debugging Strategy
If backtests show erratic results, classify the failure quickly without brute-forcing solutions:
- `N = 0`: Filters are overly restrictive. Check session time limits or minimum zone TP constraints.
- *Uniform negative PnL*: Ensure commission calculation hasn't structurally broken due to scaling logic discrepancies inside the interpreter.
- *Suspicious Signals*: Visualize the zones (e.g., a CSV or local chart overlay) manually before trusting wide-scale backtest results.

### Archival & Tracking
- Store detailed instrument-specific tuning parameters and historical notes inside `releases/pine/INDEX.md` or similar component repositories. Do not clutter this top-level rule document.
- When validating a reliable, vetted configuration resulting in N>=30 and PF>=1.0, construct a backed-up snapshot title formatted as `tradingview-script best YYYY-MM-DD.pine`.

---

## 5. New Instrument Onboarding

When adding a new instrument, follow this calibration-first sequence. **Do not skip steps.**

### Phase 1 — Visual calibration (before any parameter sweep)

1. **Understand the instrument's character** — check daily range %, price level, session hours, 24/7 vs equity hours.
2. **Run the zone visualizer** (`run-<instrument>-zones.mjs`) on 2–3 sample days:
   - One volatile day (e.g. news event, high-range day)
   - One calm day (low daily range)
   - Inspect: How many zones are detected? Are zone widths realistic? Are breakout signals on visible consolidation areas?
3. **Adjust zone detection parameters** until zones look meaningful:
   - Too few zones / zones too wide → reduce `Lookback Bars (N)` or increase `Price Buckets`
   - Zones fragmented into noise → increase `Min Zone Strength` or `Zone Active Threshold`
   - Everything merges into one zone → lower `Zone Active Threshold` or lower LB

### Phase 2 — Pure S&R + breakout baseline

**Rule: Start with the minimal strategy. No retest, no trend bias, no body confirm, no session filter.**

Default settings for a new instrument:
- `Wait for Retest Entry = false` — direct breakout entry only
- `Trend Bias = false` — no direction filter
- `Body-Confirmed Breakout = false`
- `Trading Session = ''` — 24/7, no filter
- `False Breakout Exit = false`

Run the 2-week high-volatility backtest. Target: N ≥ 5 trades (confirms the instrument forms zones). PF ≥ 0.5 is acceptable at this stage — we are checking signal generation, not edge.

### Phase 3 — TP and SL calibration

Once zones are confirmed to form correctly:
1. Set `Min TP Distance (%)` to at least 2× the round-trip commission percentage. Example: 0.2% RT commission → MinTP ≥ 0.30%.
2. Set `Max Stop Loss (pts)` to the 75th-percentile zone width × 1.5 (from zone visualizer output).
3. Re-run the 2-week window. Compare trade count and PF.

### Phase 4 — Add filters one at a time

Add only ONE filter per iteration. Re-run the same 2-week window after each addition:

| Order | Filter | When to add |
|-------|--------|-------------|
| 1 | Session filter | After N ≥ 10 baseline. Restrict to peak-liquidity hours. |
| 2 | Retest entry | After session filter confirmed. Expect WR to rise, N to fall. |
| 3 | Trend bias | Only if L-PF and S-PF diverge significantly (one side < 0.8). |
| 4 | Min Breakout Distance | If too many 1-bar-reversal false breakouts visible in logs. |

**Only add complexity if it improves PF by ≥ 0.1 on the same window.** If it doesn't help, disable it.

> **BTC lesson (2026-03-28):** Session filter hurt BTC (24/7 best). Retest entry killed BTC signals entirely — fast BTC trends don't pull back to zones. The same filter that transformed USA500 (PF 0.42→3.41) destroyed BTC. Always validate each filter on the specific instrument. Do not assume a successful USA500 feature will work on a new instrument.

### Phase 5 — Expand dataset

After PF ≥ 1.0 with N ≥ 10 on the 2-week window:
1. Expand to 1 month, then 2 months.
2. If PF stays ≥ 1.0, run the 1-year full dataset.
3. Document results in `releases/pine/INDEX.md` and memory.

### Interpreter: commission and slippage scaling

| Instrument price | Commission setting | Slippage setting | Reason |
|---|---|---|---|
| > $1000 (e.g. USA500, XAUUSD, BTCUSD) | `cash_per_contract, 2.05` — OR — `percent, 0.1` for spot crypto | `slippage=1` is fine (0.02% at $5000) | Raw-unit slippage is negligible at high price |
| $100–$500 (e.g. DX ~103) | `percent, 0.04` | `slippage=0` | 1 raw-unit slippage = ~1% at $103 — destroys all trades |

**BTC/crypto specifically:** Use `commission_type=percent, commission_value=0.1` (spot exchange 0.1% per side = 0.2% RT).

### Pine script release convention

```
releases/pine/<INSTRUMENT>/vYYYY-MM-DD-short-label/tradingview-script.pine
```

Copy from the most recent validated script of a compatible instrument. Update:
- Strategy title and header comments
- `commission_type` and `slippage` (instrument-specific)
- All input defaults (LB, MinTP, MinBreak, Session, Retest)
- Set `i_use_retest = false` and `i_trend_bias = false` for Phase 2 start

---
## Daily Health Check Findings Log (appended by health-check runs)

### 2026-08-26
- 17:01Z daily monitor (IMPROVED — publisher + engine recovered; EXECUTOR still dead): SignalTrader synth-fills + ingests all 5 live symbols (fresh M1 17:00:00Z, live_strategy=true); engine scans all 5 every ~30s (XAUUSD M1 zones=6 br=0; SPX500 M1 zones=17 br=0; WTI M1 zones=10 br=9 sig=0 session_skipped=476 [0300-1100Z, 17:00Z out of window = design]; USDINDEX H1 zones=1 br=9; BTCUSD H1 zones=1 br=12). **EXECUTOR = FAIL: ZERO SignalExecutor logs in last 500 — no poll heartbeats, last ack 08-21T13:48Z ticket 249254025; the single remaining failure point.** H1 scans + per-symbol direction/session configs CONFIRMED INTENTIONAL (strategy/ *_h1.pine + long/short-only flags + WTI session). 0 engine signals since 08-24T08:49Z (~2 trading days). 2 ACTIVE social WTI SHORTs (00:15Z @80.464, 08-25T00:45Z @84.586) unacked/unofferable (max_age=300), auto-cancel unimplemented. Positions 0 OPEN (462 total, all CLOSED). Store 35,054 lines / 11.4M — fastest growth of outage (+~6k/+4.8M in ~4h), watch toward 20MB. Pods 1/1 0 restarts, compactors Completed. MT4 terminal access required (executor restart + real ticks).
- 05:02Z health check: 7 PASS / 0 WARN / 0 FAIL. signal-api 1/1 Running 0 restarts; signals.jsonl 12,991 lines / 4.3M healthy (retention caps holding); engine scanning all 5 live symbols every ~30s; 0 OPEN positions. STILL FABRICATED DATA: SignalTrader "Synth fill ... (no MT4 ticks)" for all 8 symbols — real MT4 feed down since 08-21, 0 engine signals since 08-24T08:45Z (0 published today). 2 stale ACTIVE social-svc WTI SHORTs (08-26T00:15 + 08-25T00:45, latter >24h old) never consumed — social-sig auto-cancel path still unimplemented. MT4 terminal access required; EA recompile cannot be done from this machine.
- 13:04Z daily monitor (WORSE — 5 FAIL): **MT4 terminal FULLY SILENT since ~07:56Z** — ZERO SignalTrader and ZERO api-strategy-engine logs after 07:56:30Z; even server-side synth fills stopped ~08:00Z (no longer fabricating). Zero SignalExecutor logs in last 500 (no poll heartbeats; last ack 08-21 13:48 ticket 249254025). All 5 M1 bar feeds stale ~5.5h (XAUUSD 07:24, BTCUSD 07:24, USDINDEX 07:56, WTI 07:25, SPX500 07:28Z). Engine last scans: XAUUSD M1 zones=5 breakouts=0; SPX500 M1 zones=16 breakouts=0; WTI M1 zones=14 breakouts=1 signals=0 session_skipped=357; USDINDEX H1 zones=1 breakouts=9 signals=0; BTCUSD H1 — NOTE: USDINDEX/BTCUSD now scanned on H1 timeframe (verify intentional Pine change). 2 ACTIVE social WTI SHORTs (08-26T00:15Z @80.464, 08-25T00:45Z @84.586) still unacked; poll(executor-11646892) still returns newest as offerable. signals.jsonl 19,967 lines / 6.6M healthy; compactors OK. Pod 1/1 Running 0 restarts. Root cause MT4-terminal-side; needs MT4 terminal access.

### 2026-08-25
- ALL 5 live symbol M1 bar feeds STALE 26-32h (XAUUSD 08-24T10:57Z, BTCUSD 08-24T04:27Z, USDINDEX 08-24T09:32Z, WTI 08-24T08:49Z, SPX500 08-24T06:41Z) as of 08-25T13:01Z — worst outage recorded. SignalTrader v3.10 synth-fills only EURUSD/GBPUSD/USDJPY (live_strategy=false). Engine input-starved, 0 engine signals since 08-24T08:45Z. Root cause MT4-terminal-side; needs MT4 terminal access.
- NEW: social-svc WTI SHORT sig_20260825T004502 published 08-25T00:45:05Z ACTIVE, no ack ~12h; executor poll max_age_seconds=300 → found=false (never offerable), not auto-cancelled (08-21 BTCUSD social cancel precedent exists). Investigate cancellation path.
- signals.jsonl 15,975 lines / 5.0M, healthy; daily compactor exit 0.
- 17:03Z UPDATE (daily monitor run): Feeds no longer stale — SignalTrader now synth-fills ALL 8 symbols and bars ARE inserted for the 5 live symbols (bars_inserted=1, live_strategy=true). Engine ACTIVE again on all 5 symbols (~30-60s scan cycle) but computing on FABRICATED bars — 0 engine signals published today, any engine signal would be on fake prices. WTI scan: signals_generated=3 but all session-skipped (config session=0300-1100 UTC; run was out-of-window). Executor polls all 5 symbols each 5s; ACTIVE social WTI signal DISPATCHED to executor 17:00:47Z (sig_20260825T004502) but age>max_age_seconds=300 → unexecutable, still no ack ~16h. No ack/order/ticket anywhere since 08-21. signals.jsonl 22,187 lines / 6.9M (grew +5.5k/4h from ingest+dispatch logs; watch toward 20MB). Critical: do NOT read fresh bar timestamps as MT4 recovery — real ticks still absent, MT4 terminal access still required.

### 2026-08-21
- XAUUSD/BTCUSD/USDINDEX bar ingestion stopped ~2026-08-20T17:15Z. SignalTrader EA v3.04 now synth-fills bars only for EURUSD/GBPUSD/USDJPY/SPX500/WTI. Executor still polls all 5 symbols (200 OK). Root cause is MT4-terminal-side (EA not sending those 3 symbols' bars). Cannot fix from this machine; needs MT4 terminal access.
- signals.jsonl 10,807 lines / 3.6M, healthy. daily compactor exit 0.
