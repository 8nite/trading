---
title: Backtest lab repair + Phase-2 flags — 2026-08-16
date_modified: 2026-08-16
tags: [fund-manager, backtest, lab, fidelity, baseline, trailing-stop-bug, mongo, phase2, flags]
status: active
related: [INDEX, fund-manager-profitability-review-2026-08-13, fund-manager-deploy-sell-trail-2026-08-13]
---

# Backtest lab repaired + 6m baseline (2026-08-16)

Phase 1 of the profitability plan. Lab verified; baseline reproduces the live
disease. Phase 2 (six flag-gated improvements) builds on this.

## backtest-mongo fix
- mongo:8.0 latest tag STILL has the kernel≥6.19 check (SERVER-121912); host
  kernel is 7.0.0-28. **mongo:8.0.12 specifically** starts fine (fix landed in
  that patch). Container recreated: `docker run -d --name backtest-mongo
  --restart unless-stopped -p 27118:27017 -v .../.mongodata:/data/db mongo:8.0.12`.
- Data intact: bt_daily_bars 101 tickers 2020-06→2026-07 (schema: {ticker,
  bars:{"YYYY-MM-DD":{o,h,l,c,v}}}); prior 1y checkpoints/orders preserved.

## Sync live→backtest (~/financial-assistance/algo-trading-backtest)
- Copied signals/engine.py, execution/orders.py, execution/risk.py from live
  (2026-08-13/14 versions). Backups: `*.pre-sync-20260816.bak` next to each
  (backtest repo files are git-UNTRACKED — .bak is the only rollback).
- Kept backtest fork signals/social.py (bt_social cache; API differs from
  live social.evaluate — engine's overlay import fails → silently off in sim).
- Broker (backtest/broker.py) extended for the 8/13 order lifecycle:
  `_OrderRecord` (accepted→filled|canceled, `type` property alias),
  get_order_by_id (raises _OrderNotFound w/ status_code=404),
  cancel_order_by_id, get_orders(req.after filter, CLOSED semantics),
  SimAccount.long/short_market_value, SimPosition.unrealized_plpc,
  synthetic filled sell records on bracket stop/TP exits → import_alpaca_orders
  mirrors them → 30d rebuy cooldown parity with live. Orders dict persisted in
  checkpoint state()/load_state().
- inject.py: get_live_entry_price patched → sim bar close / holding last mark
  (was a lookahead: live IEX returns REAL today's price into frozen-clock sim).
- inject.py: engine.THESIS_SELL_OVERLAY_PATH pointed at nonexistent path —
  live path resolves ABOVE the repo (parent³ = financial-assistance/memory)
  so the LIVE 2026 thesis file leaked into 2023+ sims (DECK blocked).
- smoke.py: no longer deletes bt_daily_bars (immutable cache).
- .env aligned: RISK_PER_TRADE=0.05, TOP_CANDIDATES=100, SIGNAL_TOP_N=30,
  MAX_BUYS_PER_DAY=4, ATR_STOP_MULTIPLIER=3.0, TRAIL_STOP_*, ORDER_SYNC_*.

## Verification
- 14/14 path tests (/tmp/opencode/test-sell-paths.py, scratch DB
  algo_trading_backtest_pathtest): bracket fill next open, record lifecycle,
  HWM, trail fire (needs hwm ≥ price/0.75 AND plpc ≥ +15%), sell doc sync,
  bracket-stop import (idempotent), checkpoint resume, cancel, 404.
- 28d smoke 2023-04→05: +5.03%, 9 orders, sync clean.

## LIVE BUG found: trailing stop gap-through + effective +53% activation
trail_profit_stops gates on CURRENT plpc ≥ TRAIL_STOP_ACTIVATE (0.15) BEFORE
checking price ≤ hwm×0.75. Two consequences: (1) a winner that gaps from >+15%
to <+15% (or negative) NEVER exits — falls to −12% auto-exit/thesis-skip;
(2) trail can only fire when hwm ≥ price/0.75 AND price ≥ 1.15×entry →
effective activation ≈ +53% peak. Explains "winners round-trip" persistence.
Fixed in Phase 2 (EXIT_CHANDELIER).

## 6m baseline (2026-02-09→2026-08-08, deterministic, live-mirrored params)
- Sim: **+4.02%** vs SPY **+12.79%**; 16 buys, 5 closed exits — ALL bracket
  stop-losses (0 take-profits at 6×ATR, 0 signal sells, 0 trail fires);
  win rate 20%; 11 open at end. Heat cap 18% binds at ~8 positions (matches
  live "maxpos 8" observation).
- Fidelity vs live 36 orders: buy-ticker overlap only 2/12 (DECK, CRS) —
  STRUCTURAL: sim universe mcap ≥$10B excludes live's small/mid caps (OPXS
  ~$1B, USLM, CVSA, INGR); candidates are current-snapshot (no point-in-time
  Stock Analyst history stored). Sim is valid for RELATIVE A/B (same harness,
  same universe), NOT absolute live replication.
- Sim behavior mirrors live disease: underdeployment + winners exited by stops.

## Known sim biases (documented, acceptable for A/B)
news zeroed+renormalized; fundamentals/universe = current snapshot; market_regime
frozen 1 doc (risk_on static → REGIME changes must compute from bars, not
market_regime); thesis overlay off; fast mode skips LLM debate.

## Run commands
- Fidelity/A-B: nohup env BACKTEST_SKIP_DEBATE=1 .venv/bin/python -c "...harness.run(start,end,universe_size=120,top_n_candidates=30,resume=False)"
- Path tests: .venv/bin/python /tmp/opencode/test-sell-paths.py
- Live-vs-sim compare: .venv/bin/python /tmp/opencode/fidelity-compare.py

# Phase 2 — six flag-gated improvements (2026-08-16, live repo)

All implemented in LIVE repo (~/financial-assistance/algo-trading), default
OFF (bit-identical behavior), env-gated, then re-synced to backtest repo:

| Flag | File | What |
|---|---|---|
| TECH_MOMENTUM_V2 | signals/technical.py | momentum(12-1,±30%→±1) 0.30 + rs_spy(±20%) 0.15 + 52wH(0.8-1.0) 0.15 + rsi_trend((v-50)/25) 0.10 + ema 0.15 + macd 0.10 + vol 0.05; score_version field in result |
| REGIME_TREND_GATE | signals/engine.py spy_trend_gate() | SPY weekly close vs 40w SMA (≥45 bars), 1h cache, permissive on error; blocks NEW buys, sells pass; computed from bars = point-in-time safe |
| EXIT_CHANDELIER | execution/orders.py _chandelier_levels() + trail_profit_stops routing | 22d-high − 3×ATR(daily); activation on PEAK gain ≥ 5% (fixes gap-through + effective +53% bugs); ATR_TARGET_MULTIPLIER rebound to CHAN_TP_MULT=12 at import when on |
| EXIT_TIGHTEN | execution/orders.py | (a) thesis-intact skip only above EXIT_HARD_FLOOR=-0.18; (b) _market_vol_multiplier(): SPY 20d realized vol >25% ann → risk ×0.5 (Barroso-Santa-Clara), 1h cache |
| EARNINGS_BLACKOUT | signals/engine.py | get_upcoming_earnings().days_until ≤3 (EARNINGS_BLACKOUT_DAYS) → skip buy |
| RANK_CONCENTRATION | signals/engine.py | final − buy_bar < RANK_MIN_MARGIN=0.10 → skip |

New: signals/technical.fetch_bars_daily (Alpaca Day + yfinance 1d fallback).
Engine: buy_threshold()/signal_side() helpers; process_candidate(trend_gate=)
param; run_signal_pass computes gate_state once.

Tests: tests/test_phase2_flags.py — 23 tests, ALL PASS (+92 pre-existing
regression tests pass). Gotchas learned: importlib.reload mutates the SAME
module object (never assert on a pre-reload reference after a second reload);
patch module attrs AFTER reload; _market_vol_multiplier cache ts must be
time.time() to be fresh.

Backtest repo: re-synced engine/technical/orders; inject.py patches
fetch_bars_daily → barstore daily bars (native format, ≤ frozen now()).
All-flags-on 5-day sim verified (trend gate computed, margin skips visible).
backtest/sweep_flags.py: sequential A/B sweep (wipes state cols, preserves
bt_daily_bars), metrics: ret/CAGR/Sharpe/maxDD/win/exit-mix vs SPY →
sweep_flag_results.json.

## Phase-3 (IN PROGRESS)

### Results so far (deterministic, BACKTEST_SKIP_DEBATE=1; sweep_flag_results.json)
6m window 2026-02-09→2026-08-08 (SPY +12.03%, Sharpe 1.68):

| config | ret% | sharpe | maxDD% | verdict |
|---|---|---|---|---|
| baseline | +4.02 | 0.78 | −5.31 | reproduces fidelity run exactly |
| TECH_MOMENTUM_V2 | **+11.83** | **1.12** | −10.99 | WINNER on 6m |
| REGIME_TREND_GATE | +4.02 | 0.78 | −5.31 | inert (SPY>40wSMA whole window — bull) |
| EXIT_CHANDELIER | −0.80 | −0.20 | −3.85 | ret down, DD better, trail fires 12× |
| EXIT_TIGHTEN | +3.00 | 0.60 | −5.96 | ~neutral (stale cache — see bug #5) |
| EARNINGS_BLACKOUT | +4.02 | 0.78 | −5.31 | zero triggers, zero cost — keep as insurance |
| RANK_CONCENTRATION | −1.97 | −0.91 | −3.60 | HURTS (starves book) — DROP |

5y window 2021-07-09→2026-07-09 (SPY +84.68%, Sharpe 0.80):

| config | flags | ret% | sharpe | maxDD% | win% |
|---|---|---|---|---|---|
| baseline | (none) | +92.26 | 0.94 | −30.95 | 48.3 |
| TECH_MOMENTUM_V2 | V2 | +143.73 | 1.08 | −29.45 | 55.6 |
| REGIME_TREND_GATE | GATE | +92.26 | 0.94 | −30.95 | 48.3 (stale-cache dup — see #5) |
| EXIT_CHANDELIER | CHAN | +51.07 | 0.77 | **−16.74** | 52.7 |
| EXIT_TIGHTEN | TIGHTEN | +74.95 | 0.82 | −29.61 | 44.9 |
| combo | V2+GATE | +110.21 | 0.98 | −29.06 | 52.7 |
| combo | V2+CHAN | +105.31 | 1.03 | −21.15 | 49.0 |
| combo | V2+TIGHTEN | +150.69 | 1.13 | −28.67 | 51.8 |
| combo | V2+GATE+CHAN | +73.06 | 0.83 | −20.95 | 48.4 |
| combo | V2+GATE+TIGHTEN+CHAN+BLACKOUT | +78.73 | 0.88 | −21.90 | 48.6 |
| **combo (tuned)** | **V2+CHAN w/ CHAN_ATR_MULT=4.0, CHAN_MIN_GAIN=0.10** | **+165.12** | **1.22** | **−21.54** | **61.2** |

**WINNER = V2 + CHANDELIER, CHAN_ATR_MULT=4.0, CHAN_MIN_GAIN=0.10**:
+165% vs SPY +85%, Sharpe 1.22, maxDD −21.5% (vs baseline −31%). Wide chandelier
(4×ATR) + later activation (+10% peak) lets winners run; the trail alone fixes DD.
Gate/tighten/blackout add little on top — the simpler config is better.
RANK_CONCENTRATION dropped (starved the book on both windows).

### Sweep-harness bugs found+fixed (2026-08-16, all in backtest repo)
1. sweep_flags.py originally reused the SimulatedBroker singleton → configs
   compounded (day-1 pos=11). Fix: inj.reset() + importlib.reload of
   technical/engine/orders/risk/harness per config, env set BEFORE reload.
2. Reload flow re-imported engine with UNPATCHED signals.news → live yfinance
   calls every candidate (slow + errors). Fix: patch get_news_score BEFORE
   reloading engine in sweep_flags.run_config.
3. **Live-account leak**: engine's module-level
   `from execution.risk import get_trading_client` bypassed inject's patch when
   engine was already imported → held-position check queried the REAL Alpaca
   paper account (RMD/CRS wrongly "held" on a fresh sim book). Fix: inject.py
   now also patches sys.modules["signals.engine"].get_trading_client if
   present. (Lazy-import flow unaffected.)
4. Background procs: plain nohup& / setsid get silently killed when the bash
   tool call is interrupted/times out. Reliable pattern: FOREGROUND per-config
   runs (`.venv/bin/python -m backtest.sweep_flags START END --only FLAG`,
   ~20-25 min each on 5y) — resumable via results-file append.
5. **Frozen-clock cache bug**: spy_trend_gate + _market_vol_multiplier cached
   on time.time() (REAL wall clock) → with the frozen sim clock they computed
   ONCE on sim day 1 and served one stale value for the whole run. The gate's
   5y result was a dup of baseline (2021 SPY above SMA → gate open forever).
   Fix: key on datetime.now() (frozen per sim day). MUST re-validate any
   EXIT_TIGHTEN/gate result computed before ~2026-08-16 23:46 (the fix time);
   the 6m EXIT_TIGHTEN row above is STALE.

### DONE (2026-08-17) — 5y combos + winner selected + DEPLOYED to paper
- Ran all remaining 5y singles + 4 combos + tuned param probe (see table above).
- **WINNER: TECH_MOMENTUM_V2=1 + EXIT_CHANDELIER=1 with CHAN_ATR_MULT=4.0,
  CHAN_MIN_GAIN=0.10** → +165.1%, Sharpe 1.22, maxDD −21.5%, win 61.2%.
  Beats SPY (+84.7%) nearly 2×; best Sharpe; DD cut from −31% baseline.
- GATE/TIGHTEN/BLACKOUT: marginal or negative on top of V2+CHAN — keep the
  config SIMPLE. RANK_CONCENTRATION dropped.
- Walk-forward: winner beats SPY in BOTH halves — 2021-07→2023-07 (bear)
  +16.4% vs SPY +3.8%, DD −15.2%; 2023-07→2026-07 (bull) +107.1% vs SPY
  +77.5%, Sharpe 1.46. Not overfit to one regime.
- **DEPLOYED to paper** (live algo-trading/.env, 2026-08-17):
  TECH_MOMENTUM_V2=1, EXIT_CHANDELIER=1, CHAN_ATR_MULT=4.0, CHAN_MIN_GAIN=0.10.
  Verified with a REAL file invocation from CWD=root (cron-style):
  RISK_PER_TRADE=0.05, TECH_MOMENTUM_V2=True, EXIT_CHANDELIER=True,
  CHAN_ATR_MULT=4.0, CHAN_MIN_GAIN=0.1, ATR_TARGET_MULTIPLIER=12 (stretched TP).
  IMPORTANT: python-dotenv find_dotenv resolves from the CALLING FILE's dir,
  NOT CWD — `python -c` tests from CWD=root misleadingly show code defaults;
  real main.py invocation loads algo-trading/.env correctly. Cron path fine.
- test_flags_default_off updated: pins env to "0" (pop fails — module
  load_dotenv re-reads live .env after deploy). 23/23 tests pass.

### ─── LEFT TO DO (post-deploy) ───
1. Forward paper tracking 2-4 weeks vs sim expectations (next 13:00 ET pass
   = Monday 2026-08-17 runs new logic). Watch: momentum-v2 buy rates (more
   signals), chandelier trail exits (~12× vs 0 before), stretched TP (12×ATR).
2. Optional: debate-ON full-fidelity validation of winner (LLM ~$0.5-1/sim-day;
   only if forward tracking looks off vs expectations).
3. Optional: risk/strategy_version.py bump to record the deployed config
   (env flags are the switch; version system is param-only today).
4. Housekeeping: move /tmp/opencode/{test-sell-paths,fidelity-compare}.py
   into backtest repo; graphify refresh of memory.
5. Consider syncing backtest repo files once more after any live edits.
