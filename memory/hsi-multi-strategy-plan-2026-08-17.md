---
title: HSI multi-strategy paper-lab implementation plan (2026-08-17)
date_modified: 2026-08-17
tags: [hsi, options, multi-strategy, attribution, sleeves, paper-trading, exits, slippage, pnl, dashboard, iv-percentile, simulation, plan]
status: active
related: "[[INDEX]], [[hsi-no-trade-limbo-v07u-2026-08-06]], [[profitability-research-round2-2026-08-14]], [[profitability-impl-round2-2026-08-14]], [[hsi-trades-table-fields-fix-2026-08-12]], [[social-v2-hsi-traces-fm-mt4-2026-08-14]]"
---

# HSI options multi-strategy paper-lab plan — 2026-08-17

Diagnosis → user decisions → 6-phase implementation contract. Host system:
`~/financial-assistance/hsi`. Dashboard: this repo. **End goal: positive stable
avg-day P&L.** Paper account stays LIVE trading — losses are tuition, but must
be attributable per strategy.

## Diagnosis evidence (journal: ~/financial-assistance/hsi/memory/trades/)

| Period | Trades | Result (HKD) |
|---|---|---|
| Jun 25–29 (v07) | 3 PUTs | +615, −660, +180 |
| Jun 30–Jul 6 | 1 PUT | **−1,055** (stop −46% trigger → −83.7% realized; close pending/deferred 4d through pre_open/AHT) |
| Jun 6–29 | 2 CALLs | **~−2,300 untracked** (SUBMITTED, never journaled closed → invisible to P&L) |
| Aug 7–17 (v07u/v07v) | 4 PUTs | −245, −285, −215, −380 — 0/4, all `[forced]` conf 0.04–0.07 vs rally |

Realized known ≈ −2,045; true ≈ −4,300. Root causes ranked:
1. Testing-phase relaxations left live (conviction 0.03, band 0.53/0.47,
   spread 0.60 — settings.yaml comments admit "profitability not the goal").
2. Negative-expectancy construction: naked long, 4–11 DTE, buy at ask on
   illiquid chain, −25% premium stop; 52.6% backtest WR ≈ coin flip after
   spread+theta+slippage (realized stop slippage −26/−27/−26/−46/−56/−84%).
3. Exits execute in pre_open/AHT on one-sided marks (Aug 17: bid 91/ask 118,
   20pp slip; close_session field proves it).
4. No regime/cooldown gate: consecutive same-direction stop-outs, no
   between-day breaker (daily_loss 5000 HKD never trips at ~300/trade).
5. Accounting bugs: pnl.py double-counts duplicate CLOSED rows (Aug 7 + Aug 10
   both journaled order 8195217); expired-unclosed positions never realized.
6. Aug 17: engine wants PUT at final ~0.44 all morning; only v07v IV_EXTREME
   gate (iv_pct ≥ 0.75) is blocking entries. Model retrain was DUE Aug 16
   (trained Aug 2, 14d cadence) — VERIFY.

## User decisions (2026-08-17)

- Paper account → keep trading, collect attributable result data.
- Multiple strategies in PARALLEL, each independently trackable.
- Backtest/replay: simulate only up to 3 months back (not 5y).
- Dashboard: P&L card fix + IV percentile display this round.

## Phase 1 — Attribution infra (host)

1. `strategy_id` on EVERY journal row (trade/monitor/skip/decision) +
   per-strategy config snapshot (reuse decision-trace pattern from
   [[social-v2-hsi-traces-fm-mt4-2026-08-14]]).
2. Per-strategy state + budgets (max positions, size); shared daily-loss cap;
   position_monitor loop manages all sleeves' positions.
3. `pnl.py`: per-strategy P&L + **dedupe closes by order_id** (Aug 7/10 bug) +
   **auto-EXPIRED reconciliation** (positions past expiry → realized from
   broker history; backfill the two June CALLs now).

## Phase 2 — Execution quality (benefits ALL sleeves)

4. Stop triggers only on two-sided sane quotes (bid>0, ask>0, spread check);
   NO stop-close execution in pre_open/AHT — queue for regular session.
5. Close re-price ladder: unfilled after N cycles → re-price bid − buffer
   (ends deferred-saga bleed).
6. Per-strategy cooldown: 3 same-direction stop-outs in 5 sessions → 48h
   direction block (journaled skip reason).

## Phase 3 — Sleeves (parallel, small size each)

| ID | Hypothesis | Construction | Status |
|---|---|---|---|
| S1 control | current v07v blend has residual edge | unchanged rules, **conviction gate 0.03→0.15** | live first |
| S2 | DTE/IV discipline > signal tuning | 30–45 DTE 20–30Δ directional, exits 50% profit / 21 DTE / 2× stop | after sim; paper chain quotes ~4 strikes → single-leg long first if long-DTE unquoted |
| S3 | mechanical intraday momentum (Gao JFE 2018) | first-30-min trend (existing `src/hsi/intraday.py`), near-ATM short DTE, same-session exit | live first |
| S4 | VRP on blocked days | SELL 20–30Δ spread when iv_pct ≥ 0.75 (IV_EXTREME dead time = test bed) | after sim sanity |

## Phase 4 — 3-month replay (`scripts/sim_replay.py`)

7. Window 2026-05-17 → today. Real chain parquets exist only Jul 14+ →
   BS-synthesize earlier 8 weeks from underlying history + IV (hsi_iv/VHSI
   proxy). Costs: entry at ask / exit at bid + slippage distribution measured
   from the journal itself.
8. Per-sleeve: net PF, expectancy/trade, **avg-day P&L**, WR, max DD.
   Promotion: net PF > 1.3 AND ≥100 sim trades; demote/kill sleeves on
   20-trade net-negative paper windows.

## Phase 5 — Dashboard (this repo)

9. HSI tab: per-strategy P&L cards (realized/unrealized/slippage/WR/avg-day)
   + TRUE total P&L (dedup + expired-unclosed included).
10. IV percentile display (from `hsi_iv` Mongo + live iv_pct in decision rows).
11. `scripts/push-hsi.py`: carry strategy_id + IV fields → Mongo `hsi_trades`.

## Phase 6 — Loop

12. Weekly per-sleeve review wired into ai-team HSI brief; promote/demote/kill
    rules documented registry-style (mirror scripts/ai-team/registry.md).

## Implementation status (2026-08-17, SHIPPED)

Phases 1+2+3(S1)+4(v1)+5 all implemented and verified. Host: `~/financial-assistance/hsi`.

- **Phase 1**: `strategy_id` on every journal row (trade/skip/decision/monitor/
  close) — `journal.py` (`get_strategy_id`, new kwarg), `execution.py`
  (`execute_trade`), `position_monitor.py` (PositionAction + `_load_entry_costs`
  + `_confirm_closing_positions` + `_journal_actions`). `pnl.py` rewritten:
  order_id dedupe (kills Aug 7/10 double-count), auto-EXPIRED reconciliation
  (June CALLs realized −2,300), per-strategy `StrategyPnL` breakdown. Verified
  vs journal: realized −4,345 HKD, 10 trades, 2W/8L, avgW +398 / avgL −643.
- **Phase 2**: `cooldown.py` (3 same-dir CLOSED losses in 5d window → 48h block,
  data-derived, no state file; direction derived from option code index 12 for
  pre-attribution rows); position_monitor close-execution policy: session gate
  (only morning/afternoon), unconditional two-sided mark (ask<=0 → defer),
  wide-spread defer (>100% mid), re-price ladder (cancel via
  `modify_order(op=CANCEL)` + re-place at bid−2% after 3 pending cycles;
  `client.cancel_order` added). All paths stub-tested.
- **Phase 3**: settings v07v→v07w, `strategy_id: s1_control`, conviction gate
  0.03→0.15 (restored), `close_execution` + `cooldown` config sections.
- **Phase 4**: `scripts/sim_replay.py` — 3-month BS replay (63 trading days),
  journal decisions + 20d-MA fallback signal, max-per-date IV from
  iv_history.jsonl, costs entry/exit 2%. Result: S1 control PF 1.02 (breakeven,
  real losses came from slippage the 2% model understates), **S2 spread PF 1.92
  (+38)**, **S4 iv-sell 100% WR +305 PF inf (avg-day +4.83)** — sells premium
  on Jun 30/Jul 6 high-IV days. S3 excluded (needs 5m bars, no 3mo history).
  S4's live analog: run_signal IV_EXTREME gate days (Aug 17 morning).
- **Phase 5**: dashboard `lib/hsi.ts` — `getHSIStrategyPnL()` (per-sleeve cards:
  realized/WR/avgW/avgL/trades + TOTAL incl. expired-unclosed) +
  `getHSICurrentIVPct()` (live iv_pct from decision rows). HSI page new
  "Strategy P&L (per-sleeve attribution)" section + IV percentile badge.
  `push-hsi.py` window 31d→91d (June CALLs now reach live dashboard).
- **Deploy**: image `registry.nexvision.cc/8nite/trading-dashboard:hsi-multistrat-20260817`,
  rollout OK; live site verified showing s1_control −4,345 / TOTAL −4,345 incl.
  −2,300 expired-unclosed. Host dry-run + monitor dry-run clean.

### Open follow-ups
- S2/S4 live-on-paper sleeves (need a second runner; S2 needs the paper chain
  to quote 30–45 DTE strikes — fallback single-leg long).
- S3 intraday sleeve: live on paper first, promote on 20-trade window.
- sim_replay v2: real spread model from journal fills (entry markup 0.6–7.8%,
  stop slippage −26..−84% distribution) instead of flat 2%.
- 5y backtest remains blocked on chain IV history (only listings captured).

## Execution order + verification

- Order: Phase 1+2 (host) → Phase 5 (dashboard, parallel) → Phase 4 sim →
  S2/S4 activation → Phase 6.
- Verify host changes: dry-run cron cycle + forced-scenario tests (existing
  patterns in hsi memory); variant bump v07v → v07w per attribution rule.
- Verify dashboard: dev-server + Playwright sweep same-bash-invocation rule,
  then build + deploy new image (retag rule from [[ai-team-dashboard-2026-08-04]]).
- Gotchas that apply: ALL journal writers must use `hkt_today()` (grep
  `date.today()` in src/hsi + scripts when touching journal paths); live band
  is `strategy.signal_threshold` (decision.* keys dead for run_signal.py);
  HSI real fills have NO `kind` key (`isRealTrade` rule in lib/hsi.ts);
  duplicate-CLOSED dedupe must match BOTH host pnl.py and dashboard lib/hsi.ts.
