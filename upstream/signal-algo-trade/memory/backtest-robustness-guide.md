---
title: Robust Backtesting & Promotion Guide (MT4 Signal Strategy)
date_created: 2026-08-01
date_modified: 2026-08-21
tags:
  - methodology
  - backtest
  - calibration
  - promotion
  - reference
  - tradingchart
  - prod-gate
  - bar-gap
status: authoritative
aliases:
  - Backtest SOP
  - Calibration Ladder
related:
  - "[[Strategy-Optimization-Process]]"
  - "[[strategy-optimization-methodology]]"
  - "[[stretagy-optimize]]"
  - "[[LATEST-SUMMARY]]"
  - "[[Algo-Trading-Architecture]]"
  - "[[MT4-Executor-EA]]"
---

# Robust Backtesting & Promotion Guide

The single authoritative SOP for calibrating, validating, and promoting an MT4
signal strategy from a blank candidate to **PROD**. Supersedes the scattered
ladders in `Strategy-Optimization-Process.md`, `strategy-optimization-methodology.md`,
and `stretagy-optimize.md` (those remain as historical detail; this is the canon).

> **Goal:** find a strategy that is *profitable AND sustainable* — survives
> multiple regimes, isn't a lucky-parameter spike, and degrades gracefully
> rather than blowing up on the tail event.

---

## 0. The System

| Part | Where | Role |
|---|---|---|
| **Strategy** | `signal-api/strategy/<SYMBOL>_vYYYY-MM-DD-label.pine` | Pure price-action S&R breakout, Pine. Exactly one active `.pine` per symbol. |
| **Backtest engine** | `/home/herbert/tradingchart` (systemd `tradingchart.service`, port `:3000`) | Local Pine runner mimicking TradingView. **Never use TradingView.** |
| **Backtest API** | `POST http://localhost:3000/api/backtest` | `{ symbol, from, to, scriptPath, inputs }` → performance + logs + trades. |
| **Runners** | `tradingchart/scripts/backtests/run-<instrument>-backtest.mjs` | Thin CLI wrappers over the API. Universal: `run-backtest.mjs`. |
| **Release archive** | `releases/pine/<INSTRUMENT>/vYYYY-MM-DD-label/tradingview-script.pine` | Promoted, versioned, immutable snapshots. |
| **Ledger** | `backtest-ledger.csv` (append-only) | One row per unique run. Never overwrite. |
| **Progress board** | `strategy-progress.md` | Live candidate table. |
| **Candidate notes** | `memory/backtest/<INSTRUMENT>/<candidate_id>.md` | Per-candidate memory (see §8). |

**Health check before any run:**
```bash
systemctl --user is-active tradingchart.service          # must be: active
curl -s http://localhost:3000/api/backtest/symbols       # lists XAUUSD,BTCUSD,USA500,USDINDEX,WTI + H1 + dated subsets
```

> **Engine realism (B2, deployed 2026-08-21):** stop-loss orders on gap-through
> bars (bar opens beyond the trigger) now fill at the bar's **open**, not the
> trigger — strictly worse for the trader, matching real markets. Non-gap bars
> still fill at the trigger, so **gap-free windows produce identical results**
> (proven: WTI/BTCUSD/USDINDEX 1mo pre==post). The engine caches at startup
> (static ESM import) — restart `tradingchart.service` after editing
> `server/pine/strategy.js`. Details + validation evidence:
> [[engine-bargap-fix-2026-08-21]]. Engine self-test:
> `node ~/tradingchart/scripts/tests/test-bar-gap-stop-fill.mjs` (20/20).

### Preset windows (built into every runner)

| Preset | Window | Notes |
|---|---|---|
| `1wk-shock` / `1wk-trend` / `1wk-range` | 1 week each | Regime-specific smoke tests |
| **`2wk`** | 2025-04-01 → 2025-04-14 | **Ladder gate 1** |
| **`1mo`** | 2025-04-01 → 2025-04-30 | **Ladder gate 2** |
| **`3mo`** | 2025-04-01 → 2025-06-30 | **Ladder gate 3** |
| `6mo` | 2025-04-01 → 2025-09-30 | Optional robustness |
| **`1yr`** | 2025-03-03 → 2026-03-20 | **Ladder gate 4 (final)** |

Any explicit `YYYY-MM-DD YYYY-MM-DD` pair overrides presets.

### Standard command

```bash
cd /home/herbert/tradingchart
node scripts/backtests/run-backtest.mjs --symbol XAUUSD 2wk \
  --script /home/herbert/signal-algo-trade/tradingview-script.pine \
  --input "Min Breakout Distance (%)=0.12; Confirmation Bars=3; Enable Debug Logs=true"
```

---

## 1. Non-Negotiable Rules

1. **Memory-first.** Read this file + relevant `memory/backtest/<INSTRUMENT>/` notes + `LATEST-SUMMARY.md` before touching code. Do not rediscover.
2. **tradingchart only.** Never TradingView (it can't be scripted, can't be version-locked, hides internals).
3. **Pure price action.** S&R / consolidation breakout only. No RSI/MACD/SMA patches to "fix" poor results.
4. **One change at a time.** Every candidate differs from its parent by exactly ONE thing.
5. **Append, never overwrite.** Ledger + memory notes are append-only. Old failures are evidence, not clutter.
6. **Count every trial.** Record `trial_count_to_date`. High trial count ⇒ treat the headline PF/Sharpe as inflated.
7. **Stable region, not single peak.** A winning param must have acceptable neighbors. A spike is overfit.
8. **Lock the holdout.** Final out-of-sample window is tested ONCE under parameter lock. No peek-and-retune.
9. **Tick-unit sanity.** Before promote, re-check every tick-based param (`i_min_sl`, etc.) against the live `symbol-spec.tick_size` — not the runner's hardcoded `mintick=0.01`. (Cost 3 weeks of WTI bleed in 2026-07; see [[LATEST-SUMMARY]].)

---

## 2. The Calibration Ladder

Four gates, escalating window size. **Promote only when the current gate PASSES.
Never expand the window on a failing candidate.**

```
   2wk ──PASS──> 1mo ──PASS──> 3mo ──PASS──> 1yr ──PASS──> §7 Promotion
    ▲             ▲             ▲             ▲
    │ FAIL        │ FAIL        │ FAIL        │ FAIL
    └─────────────┴─────────────┴─────────────┘
                 ROLLBACK to 2wk + §5 Rework
```

### Gate criteria (PASS / FAIL)

| Gate | Window | Min N | PF | Net | Max DD | "No trades" trigger |
|---|---|---|---|---|---|---|
| **G1 Smoke** | `2wk` | ≥ 5 | ≥ 1.0 | > 0 | ≤ 5% | 0 trades in the window → too restrictive, rework |
| **G2 Confirm** | `1mo` | ≥ 10 | ≥ 1.0 | > 0 | ≤ 8% | 0 trades in any 7-day stretch → rework |
| **G3 Stability** | `3mo` | ≥ 20 | ≥ 1.0 | > 0 | ≤ 12% | 0 trades in any rolling 7 days → rework |
| **G4 Final** | `1yr` | ≥ 24 | ≥ 1.0 | > 0 | ≤ 15% | 0 trades in any rolling 14 days → rework |

> PF target is **1.0 minimum, ~1.2+ preferred.** A robust PF≈1.2 beats an
> overfit PF≈3.0 in live markets. Do not chase the headline number.

### Explicit FAIL triggers (→ rollback to 2wk, §5)

- **Not profiting:** net P&L ≤ 0 at the current gate.
- **PF < 1.0** at the current gate.
- **No trades for a week** (7 consecutive days, 0 fills) at G2+ — strategy is starving.
- **N below the gate minimum** — too few trades to trust (even if PF looks good).
- **Drawdown exceeds the gate cap.**
- **One or two trades dominate** the result (≥ 60% of net from a single trade) — fragile.
- **Catastrophic single trade:** a loss > 2× the gate's Max DD cap.

### Stage 0 — Pre-flight (do once, before G1)

1. **Instrument character:** price level, daily range %, session hours, 24/7 vs equity-hours.
2. **Zone visualizer** (`run-<instrument>-zones.mjs`) on a volatile + a calm day. Zones must look structurally meaningful before any sweep.
3. **Friction calibration** (see §6 of `CLAUDE.md`): commission type/value + slippage realistic for the price level.
4. **Baseline template:** copy the closest compatible release (see §1.1 of `stretagy-optimize.md`).

---

## 3. Running Each Gate

### G1 — 2wk smoke
Goal: prove the strategy *generates sensible trades*, not that it's profitable yet.
```bash
node scripts/backtests/run-backtest.mjs --symbol <SYM> 2wk \
  --script <pine> --input "Enable Debug Logs=true"
```
- N ≥ 5 confirms zones form and entries fire.
- Manually audit 3 random trades in the debug log: are entries at real zone breaks? Are skips logged with reasons?
- If N=0 → §5 triage (filters too strict). Do not expand.

### G2 — 1mo confirm
Goal: stability across ~2 regimes. Watch WR(L) vs WR(S) separately.
```bash
node scripts/backtests/run-backtest.mjs --symbol <SYM> 1mo --script <pine>
```

### G3 — 3mo stability
Goal: survives a quarter spanning multiple regimes (trend + range + at least one shock).
```bash
node scripts/backtests/run-backtest.mjs --symbol <SYM> 3mo --script <pine>
```
- Check **per-month breakdown** — if 2 of 3 months are negative and one lucky month carries it, that's a red flag (record it; may still pass gate but flags §4 robustness checks).

### G4 — 1yr final
Goal: long-range validation. This is the archival headline number.
```bash
node scripts/backtests/run-backtest.mjs --symbol <SYM> 1yr --script <pine>
```
- Run the **regime split**: which months/concentration of trades? (XAUUSD legitimately fires only ~12×/yr around macro shocks — that's a *feature*, not a fail; see §9.)

---

## 4. Robustness Checks (required before promotion, run at/after G3)

A gate-pass alone is **not** enough. Run these before §7:

| Check | How | Pass |
|---|---|---|
| **Stable region** | Test ±1 step on every tuned param (e.g. LB 100→80/120/150; MinBreak 0.12%→0.10/0.14/0.16%) | Neighbors still PF ≥ 0.8 and net > 0 |
| **Multiple regimes** | Confirm the G3 window contains trend + range + shock; report PF per regime | Known where it works *and* where it fails |
| **Walk-forward** | Tune on months 1–3, lock, test month 4; roll forward | OOS net ≥ 50% of in-sample net |
| **No trade concentration** | Top trade = net? Drop top trade, still profitable? | No single trade > 60% of net |
| **Trial awareness** | `trial_count_to_date` logged; if > ~20, discount Sharpe/PF mentally | Recorded honestly |
| **Cross-instrument sanity** (if generalizable) | Test on adjacent instrument (BTC↔ETH, USA500↔NAS100) | Stated explicitly if instrument-specific |
| **Shifted-window replication** ★ (added 2026-08-02) | Re-run the candidate vs baseline on a window shifted +1mo and +3mo from the original | Effect persists (ΔPF ≥ 0) on BOTH shifted windows. A no-op on shifted windows = cold-start/boundary artifact, REJECT. |

> **Catastrophic vetoes (reject immediately, regardless of PF):** one trade dominates; OOS collapses vs in-sample; DD inconsistent with live tolerance; result depends on unrealistic friction; **effect vanishes on a shifted window (cold-start artifact — the 2026-08-02 time-exit case: original-window PF 1.130→1.170 looked real, was 100% from trades spanning the window-start boundary; no-op on every shifted window)**.

---

## 5. Failure → Rework Protocol

When any gate FAILS, **do not expand the window.** Roll back to 2wk and rework.

### 5.1 Triage by failure signature

| Symptom | Likely cause | First action |
|---|---|---|
| `N = 0` (starving) | Filters too strict / wrong session / MinTP or MinBreak too high / **tick-unit bug** | Lower thresholds; check `symbol-spec.tick_size`; check [[spx500-tp-too-close-false-alarm-2026-07-27]] pattern |
| Many trades, uniformly negative | Commission/slippage structurally wrong, or target/stop logic inverted | Verify friction scaling; check TP/SL signs |
| Good entries, bad exits | TP too close, SL too wide, no false-breakout exit | Rework exit logic |
| Bad entries | Weak breakout confirmation, wrong direction filter | Rework confirm_bars / MinBreak / long-vs-short |
| Suspicious zones | Histogram/bucket/merge logic broken | Fix zone detection *before* any param sweep |
| Lucky-only profit | 1–2 trades carry it | Reject; not robust |

### 5.2 Rework loop (max 3 materially different attempts per gate window)

1. Read the debug log first — never guess.
2. Diagnose via §5.1.
3. Change **one** thing.
4. Re-run the **same** failing window (e.g. `2wk`).
5. Log both old + new report (append ledger row).
6. If still failing after 3 distinct attempts → **escalate to research (§5.3)** or switch validation slice (avoid fitting one window's noise).

### 5.3 Online / external research (when local rework stalls)

When 3 attempts fail or a gate keeps regressing, research how experienced
traders implement the failing component. **Research is allowed for** price-action
mechanics only — NOT a license to bolt on indicators.

Allowed research topics:
- breakout confirmation / close-acceptance logic
- retest entry mechanics
- false-breakout handling & failed-breakout re-entry
- session filters & peak-liquidity windows
- objective zone-strength / volume-profile rules
- trailing-stop / ATR-exit design (relevant to SPX500 redesign)

How to use research (disciplined):
1. **Write down** the borrowed idea + source (URL/book).
2. **Translate** it into objective, testable Pine rules.
3. **Test on the same failing window first** (`2wk`).
4. **Compare** the new report vs the previous best on that window.
5. Keep only if PF improves by ≥ 0.1 with no DD regression — else drop.
6. Log the source + rationale in the candidate note (§8).

> Sources to prefer: quantitative trading blogs, prop-firm methodology posts,
> published S&R/breakout studies, TradingView Docs (Pine mechanics only — not for
> *running* tests), and prior in-repo notes (`memory/backtest/`,
> `algorithmic-strategy-research-prop-firms.md`).

### 5.4 Running paid / "deep-rework" continuation (2026-08-02, ATR-chandelier case)

**A FAIL verdict is not the end of the day.** Session-doctrine: when a gate fails,
keep reworking/calibrating instead of freezing the candidate — but each attempt
follows §5.1→5.2, and every (attempt, window, verdict) gets a ledger row.

Case study — `btcusd-2026-08-02-atr-trail` (ledger run 128→144):
- **Attempt 1 (raw chandelier):** replaced the zone TP with the ATR trail → G1
  passed (PF 1.26) but crashed the trend week (PF 0.15) + G3 (0.81). FAIL.
- **Attempt 2 (SL-side only):** kept the zone TP, trailed only the stop
  mon=engine `strategy.exit` re-issue keeps the bracket → trend week still 0.31. FAIL.
- **Attempt 3 (engage-gate):** trail turns on only after ≥ 1×ATR to the good,
  with a BE floor → trend week 1.07, range week 1.94 (fixed), but all gate
  windows (2wk/1mo) still lost, and 1yr best PF 1.00 < baseline 1.14. FAIL.
- **Attempt 4 (native params not trail):** short-only `trade_long=false` → the
  ONLY test to beat the 1yr baseline (PF 1.27, +22.9k vs 1.14, +20.9k), but it
  fails the April gate windows (regime split: longs carry Q1, shorts carry the
  rest). Logged as CANDIDATE, rework continues.
- Lesson written down: on a profitable 1yr baseline, an exit-side ATR trail is
  capped-edge (it re-truncates the biggest winner); **the lever was the side
  split, not the exit**. Regime filter is overfit-proofed only with ≥ 3yr of data.

**Rework continuation rules absorbed:**
- Every rework attempt still obeys "one change at a time" (ad monkey).
- Compare vs **the previous best on the same window**, not just vs baseline.
- A parameter that only wins at a specific gate window is a regress/overfit
  signal (⇒ log trial-count; re-check on G3/1yr before believing).
- When the *mechanic* has been exhausted (exit side), pivot the search to a
  different axis (side / session / zone-strength) rather than burning trials on
  the same axis.

---

## 6. Sustainability Criteria (profitable ≠ promotable)

A strategy can pass all gates and still be **unsustainable**. Before §7, confirm:

| Sustainability axis | Bar |
|---|---|
| **Frequency** | Trade cadence matches design. A "1 trade / 6 months" backtest is real edge but operationally dead — size the lot or accept dormancy (XAUUSD model). |
| **Equity curve shape** | Net positive AND monotonic-ish; no single cliff > gate DD cap. |
| **DD recovery** | Worst DD recovers within the same gate window (no open-ended drawdown at window end). |
| **Friction sensitivity** | Re-run G3 with commission +20%. Still net > 0? If a small friction bump flips it negative, the edge is too thin to deploy. |
| **Regime honesty** | Documented where it works / where it goes dormant / where it loses. Deployment gated to favorable regimes if needed. |
| **Tail survivability** | Worst single trade + worst concurrent exposure is a loss the live account can absorb. |

---

## 7. PROD Promotion + Version Bump

**Only when all of the following are true**, promote:

- [ ] G1→G4 all PASS (current candidate, not a different one)
- [ ] §4 robustness checks pass (stable region, walk-forward, no concentration, regime coverage)
- [ ] §6 sustainability confirmed (friction sensitivity, tail survivability)
- [ ] Debug log shows believable entries & exits
- [ ] Friction assumptions realistic for the instrument
- [ ] `trial_count_to_date` recorded; result is not a single-param spike
- [ ] Final out-of-sample holdout tested ONCE under parameter lock — and passed
- [ ] **Tick-unit recheck:** every tick-based param validated against live `symbol-spec.tick_size`

### Promotion steps (version bump → PROD)

1. **Version the release** (immutable archive):
   ```
   releases/pine/<INSTRUMENT>/vYYYY-MM-DD-<short-label>/tradingview-script.pine
   ```
   `cp` the validated script in; freeze it. Update `releases/pine/INDEX.md` + instrument `RELEASE.md`.
2. **Align runtime:** exactly one `.pine` per symbol in `signal-api/strategy/`:
   ```
   signal-api/strategy/<SYMBOL>_vYYYY-MM-DD-<label>.pine
   ```
   Must match the archived release byte-for-byte in logic.
3. **Update ledger + progress:** append the promotion row to `backtest-ledger.csv`; mark candidate `Promoted→PROD` in `strategy-progress.md`.
4. **Memory:** write the promotion candidate note (§8) + update `LATEST-SUMMARY.md` headline.
5. **Live gate (post-deploy):** define explicit rollback triggers for the first 2–4 weeks live:
   - net P&L negative over 2 weeks → rollback
   - 0 fills for 7+ days (when not a documented dormant regime) → investigate/rollback
   - WR collapses > 15 pts below backtest → investigate
6. **Graphify:** rebuild the memory graph (`/graphify memory`) so the new release node is reachable.

> If **any** gate fails *after* a prior pass, drop back to 2wk and rebuild step by step. A regression is a new candidate, not a patch.

---

## 8. Reporting & Memory Protocol

### Every gate run → performance table

| Gate | Window | N | WR (L/S) | PF | Net | MaxDD | AvgTrade |
|---|---|---|---|---|---|---|---|

### Comparison ledger (append-only, `backtest-ledger.csv`)

| RunID | Candidate | Parent | Window | Main Change | N | WR(L/S) | PF | Net | DD | Verdict |

Auto-log a run:
```bash
node /home/herbert/signal-algo-trade/scripts/run-and-log-backtest.mjs \
  --run-id run-NNN --candidate-id <sym>-YYYY-MM-DD-x --instrument <SYM> \
  --phase <exploratory|confirmation|expansion> --gate "2wk|1mo|3mo|1yr" \
  --window-start YYYY-MM-DD --window-end YYYY-MM-DD \
  --source-template <template.pine> --script-path <script.pine> \
  --main-change "one sentence" --trial-count-to-date N \
  --mark-best --best-window "2wk" \
  --verdict "..." --next-action "..." \
  -- node /home/herbert/tradingchart/scripts/backtests/run-<sym>-backtest.mjs 2wk
```

### Candidate memory note (REQUIRED for every promoted/kept candidate)

`memory/backtest/<INSTRUMENT>/<candidate_id>.md`:
```markdown
---
candidate_id: [[<sym>-YYYY-MM-DD-x]]
parent: [[<parent_id>]]
instrument: [[<INSTRUMENT>]]
phase: exploratory | confirmation | expansion
gate: 2wk | 1mo | 3mo | 1yr
pf: <PF>
net_profit: <NET>
trials: <trial_count_to_date>
date: YYYY-MM-DD
regime: bull | bear | range | shock | mixed
tags: [backtest, instrument/<SYM>, regime/<R>]
---
# Candidate: <id>
- Main Change: ...
- Verdict: ...
## Metrics
| Window | PF | Net | N | DD |
## Observations
- parent [[...]], instrument index [[<SYM>-Strategy-Index]]
- what worked / failed
- (if researched) borrowed idea + source URL
```

---

## 9. Instrument-Specific Quick Reference (current PROD baseline)

| Instrument | Timeframe | Direction | Key config | 1yr PF | Net/contract | Cadence | Note |
|---|---|---|---|---|---|---|---|
| XAUUSD | M1 | longs only | LB=200, MinBreak=0.12%, confirm=3, minConsol=2 | 2.21 | +$57 | ~1–3/mo (shock events) | Dormant in calm regimes — **by design** |
| BTCUSD | H1 | both | LB=100 | 1.25 | +7184pts | regime-sensitive | MinTP must be regime-aware ($120k price) |
| USA500 / SPX500 | M1 | both | LB=100 | ~0.50 @ $7465 | −403pts | starves at high price | **Concept redesign pending** (trailing/ATR exit) |
| USDINDEX | H1 | both | LB=100 | 1.60 | + | dormant DX 97–103 | Re-eval if DX breaks range |
| WTI | M1 | shorts only | LB=500, AP=30%, RR=2.5, FB exit, i_min_sl=600 | 3.00%/mo | +$2.12 | low WR, big wins | tick_size=0.001 — tick params critical |

> **2026-08-02 BTCUSD addendum:** baseline 1yr = PF 1.14, +20.9k, but that's ≈ shorts-only
> (`trade_long=false` → PF 1.27, +22.9k). Longs (−0.8k) are pure noise on H1. ATR-chandelier
> trailing never beats this baseline (best PF 1.00); archived as `releases/pine/BTCUSD/v2026-08-02-atr-trail/`.
> April gate windows fail for ALL configs (regime split: longs Q1, shorts rest). Do not treat the
> 2wk/1mo April fail as the rework signal until a shorter-window regime gate is justified.

> See `strategy-optimization-methodology.md` §"Instrument Status" + each `memory/backtest/<INSTRUMENT>/` for full calibration history. **Do not rediscover** the lessons there (no shorts on XAUUSD, H1 for crypto, no trend filters, etc.).

---

## 10. Glossary

- **PF** — Profit Factor = gross wins ÷ gross losses. ≥1.0 = profitable.
- **WR (L/S)** — Long win-rate % / Short win-rate %, reported separately.
- **MaxDD** — Maximum drawdown % over the window.
- **OOS** — Out-of-sample: a window the params were *not* tuned on.
- **Walk-forward** — repeated tune-on-past / test-on-next rolling validation.
- **Stable region** — a param neighborhood where nearby settings also work.
- **Holdout** — the single final OOS window, tested once under lock.
- **tick_size** — live broker tick increment; every tick-based Pine param must be checked against it, not the runner's hardcoded mintick.

---

*Source-of-truth links: [[Strategy-Optimization-Process]] · [[strategy-optimization-methodology]] ·
[[stretagy-optimize]] · [[LATEST-SUMMARY]] · [[Algo-Trading-Architecture]] · [[MT4-Executor-EA]] ·
[[spx500-tp-too-close-false-alarm-2026-07-27]] (tick-unit lesson) ·
[[btcusd-h1-recalibration-2026-07-24]] · [[wti-2026-07-04-recalib]]*
