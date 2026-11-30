---
title: FM 2026-09-17 INGR reconciliation + risk/accounting repairs
date_modified: 2026-09-18
tags: [fund-manager, reconciliation, risk, circuit-breaker, accounting, benchmark, llm-fallback, core-satellite, order-lifecycle]
status: active
related: [fm2-core-harness-readiness-2026-08-31, fm-m4-promotion-2026-08-27, risk-snapshots-dual-writer-fix-2026-08-13, fm-analysis-accuracy-plan-2026-09-05]
---

# FM 2026-09-17: missing INGR + repairs (no ledger writes, no deploy)

## What happened (verified read-only)

- Paper account EOD 2026-09-17: equity **$88,961.89** vs prior close **$96,456.03** (-$7,494.14, -7.77%).
- Missing **77 INGR** (~$7,582.96 at prior close) minus **+$88.82** on the 7 remaining names reconciles to the cent.
- Cash unchanged ($51,601.06); returned broker activity shows no sale/cash credit. INGR last traded ~$99.
- Dry-run `reconcile_positions` (apply=False): broker 7 symbols, `missing_at_broker=[INGR]`, `closed=[]`. Ledger correctly keeps INGR OPEN.
- SPX rose ~1.14% that day. Pre-incident 2026-08-18→09-16: account -2.82% vs SPX price -1.82% (raw equity, adjust cash flows before TWR).

## Still unresolved (manual, evidence-first)

- Why the broker position disappeared. Do NOT invent a sale, add equity back, or rebuy to hide it.
- Confirm via Alpaca position history/statements/corporate-action records; then correct ledger + trade_log with evidence, INGR re-entry stays blocked until then.

## 2026-09-18 follow-up (user-authorized)

- Full broker trail since 2026-08-09: 63 fills + 31 fees. All INGR fills are the 08-10 buy (1+2+5+3+31+35 = 77). Zero INGR sell fills anywhere; Mongo has only the buy, trade_log empty. No ledger close warranted.
- Found live stale order: GTC sell 77 INGR @ $134.64 (opened 08-13, id 22130971), unfilled. User authorized cancel; DELETE returned 204, order in `pending_cancel` at re-check. Re-verify open count on next run.
- Close-metric verdict: no metric said to close. 09-17 held-ticker SELL re-eval produced a BUY (debate-blocked), stop scan clean, thesis health 8 intact. Ledger stays OPEN per reconciler rules.
- AI-team assessment: main + eod briefs both flagged the mismatch (positions-sync fail), applied resync (kept OPEN, correct), raised manual_only reconcile approval, blocked re-entry. They contained it correctly; they cannot close without sell-fill evidence. Real gap: no stale-open-order scan for missing_at_broker names. Proposed AI-team fix: daily scan proposing cancel approval for open orders on missing symbols.

## Fixes applied (code, no live deploy)

- `financial-assistance/algo-trading/risk/circuit_breakers.py`
  - `_load_equity_history` queries BSON datetimes (was ISO strings matching nothing) and parses both shapes.
  - `check_entry_allowed` now persists halt/kill outcomes (manual kill, VIX halt, drawdown kill/halt). Previously only ok/warn saved, so trips vanished from the singleton.
  - `write_snapshot` adds best-effort `cash` + `buying_power` (omitted on broker failure, never blanks dashboard).
- `financial-assistance/algo-trading/execution/risk.py`
  - `log_portfolio_snapshot` now stores `cash` alongside equity/buying_power/positions_value.
- `financial-assistance/algo-trading/signals/agents/debate.py`
  - LLM-unavailable fallback appends `llm_provider_fallback` to `risk_flags`, so outage vetoes don't read as genuine HOLD consensus. Surfaces automatically in the news-impact drill-down.
- `trading-dashboard/lib/health.ts`, `lib/actions.ts`
  - Circuit-breaker down lists now include engine's actual `"halt"` (was only legacy `"halted"`).
- `trading-dashboard/app/fund-manager/page.tsx`
  - Split conflated "Cash / Buying Power" into separate Cash and Buying Power cards; badge treats `"halt"` as down.

## Validation

- algo-trading: `pytest tests/test_risk_equity_phantom.py tests/test_snapshot_writer_completeness.py tests/test_llm_io.py` → 70 passed, 1 skipped.
- dashboard: `npm run typecheck` clean; `npm test` → 14 files, 106 tests passed.
- No files deployed, no cron/env/ledger changes. Both repos still show their pre-existing uncommitted work untouched.

## 2026-09-18: unfilled-order handling audit + fixes (code, no live deploy)

- Live state at audit time: 2 broker-open sells with no local rows (ALSN bracket TP 63 @ $176.95 holding all shares `held_for_orders`; INGR stale GTC in `pending_cancel`), 55 local rows terminal. Hourly sync reported "0 pending" — green while exits were blocked.
- Reproduced in isolation (mocks, no broker writes): naive-BSON-date sync abort; stranded `syncing` claim via `modifiedCount` attr; cancel-race double exposure; cancel-then-partial overfill; premature terminal on budget exhaustion; partial-fill evidence dropped; failed SELL attempts suppressing same-day retry; `qty_available=0` exits 403-looping; reflections recorded on unfilled submits (SELL/trail/auto-exit).
- Fixes in `financial-assistance/algo-trading/execution/orders.py` (surgical, no live orders placed/cancelled):
  - Sync reaps `syncing` claims, normalizes naive `createdAt`, preserves `filled_shares`/`filled_avg_price` on terminal non-fill states, verifies broker state before writing budget-exhaustion terminals, keeps unconfirmed rows `submitted`, and gates re-price on confirmed cancel with post-cancel fill-aware sizing (`remaining = total − max(seen, confirmed)`).
  - Dedup (`_sell_attempted_today`) ignores `rejected/expired/error/cancelled`, so one failed attempt no longer blocks the day's real exit.
  - Trail + auto-exit clamp to broker `qty_available` (fail open on missing fields) and skip with a `held_for_orders` note instead of 403-looping; conflicting-leg resolution still needs a human decision.
  - Reflections now recorded once, in sync, on confirmed exit fills (guarded by `reflection_recorded`); submit-time unrealized snapshots removed from SELL/trail/auto-exit.
  - Sync ends with a read-only broker-open vs local scan: `[RECON]` warns with the count of broker-open orders that have no local row. Report-only — never auto-cancels.
- New `financial-assistance/algo-trading/tests/test_order_sync_safety.py`: 7 regression tests, all passing. Full suite: 833 passed; the only 2 failures (`test_phase2_flags.py` position-size scaling) fail identically on the clean tree — pre-existing, unrelated.
- Still needs a human decision (no autonomous action taken): ALSN TP-leg conflict (cancel/replace TP vs clamp exits) and INGR `pending_cancel` → terminal re-verify after open.
- 2026-09-18 ~14:10Z (user-authorized, market open): cancelled the ALSN TP leg (sell 63 @ $176.95, id 14d89e26) via DELETE → 204, now `canceled`. Shares freed: qty_available 0 → 63. Surprise: Alpaca cancelled the whole bracket OCO-style — the $99.52 stop leg (id e1c2aa48) is also `canceled`, so ALSN currently has NO stop and NO TP. Lesson: cancelling one bracket leg kills both legs; never assume the surviving leg stays live — always re-read both legs. Resolved 2026-09-18 ~14:11Z (user-authorized): re-placed protective stop sell 63 ALSN @ $99.52 GTC (id 35a22bd4), status `new`, 0 filled. Position 63 long, qty_available back to 0 held by the live stop (expected; trail exits skip with a `held_for_orders` note rather than 403-loop while it holds). Net result: stale +48%-away TP removed, genuine $99.52 downside protection restored, no TP on the position.

## Long-term SPX plan (research, not deployed)

- Candidate to test: **60% unlevered SPY core / ≤30% diversified active / 10% T-bills**, monthly rebalance, turnover limits, 1.5–3% single-name sizing.
- Require multi-year walk-forward + untouched holdout, realistic fills/fees/dividends, net excess return/drawdown/vol/turnover, and ablations for news/debate/MiroFish. The +36.1% 42-trade replay is insufficient alone.
- Benchmark as **SPY total return** (dividends included), NYSE-session matched, cash-flow adjusted, FM-sleeve isolated from shared-account activity.
- Do not loosen gates or add leverage because cash is high or one backtest looks strong.
