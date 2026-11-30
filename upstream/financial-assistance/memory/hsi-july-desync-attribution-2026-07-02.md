---
date_modified: 2026-07-02T15:55
tags: [hsi, options, desync, attribution, profitability, broker-grounded, conviction-gate, liquidity-guard, multiplier, july, variant]
related: [[hsi-profitability-fixes-2026-06-25]], [[hsi-fixes-2026-06-27]], [[hsi-options-fixes-2026-06-18]], [[hsi-event-gating-upgrade]]
---

# HSI Options — July Desync, Attribution Spine, Profitability Levers (2026-07-02)

Audit of July activity. Found 1 **live, money-losing desync bug** + built the
**attribution spine** the user asked for (so future deep-analysis can show which
lever works) + shipped 3 flagged profitability levers. ALL IMPLEMENTED + verified
live against the broker.

## 🔴 The July bug — optimistic-close desync (real, bleeding)

The 22600 PUT ×5 (July 10 expiry) opened 2026-06-30 (`[forced] conf=0.073`,
order `8059019`). On 2026-07-01 09:00 HKT the monitor fired CLOSE_STOP at
bid=135/`ask=0` (illiquid pre-open), order `8061718`. **The journal marked it
CLOSED with -585 HKD realized — but the order never filled.** The position stayed
open at the broker, unmanaged, for 2+ sessions while the journal falsely claimed
it was closed. Confirmed via Futu API: `position_list_query(acc_id=9080221)`
returned qty=5 throughout; `history_order_list_query` is empty (paper sim
discards order history); `history_deal_list_query` → `"Paper trading does not
support deal data"`.

**Root cause:** `_journal_actions` marked status=CLOSED + booked realized P&L on
order *submission*, not on fill confirmation. Paper-sim limit closes in thin
sessions (pre-open, AHT) routinely fail to fill. The 2026-06-27 "ghost" fix only
handled qty=0 rows; a qty>0 unfilled-close looked like an "orphan" that the
monitor just spammed HOLD "no journal entry" for, with hardcoded bid/ask=0.

### Fix — broker-grounded close state machine (Phase 2.1, `position_monitor.py`)
- A placed close now writes status **`CLOSING`** (provisional, **no realized**),
  not CLOSED. `_load_entry_costs` only pops on `CLOSED`, so a CLOSING position
  **stays managed** (re-checked next cycle).
- New `_confirm_closing_positions()`: each cycle, for any code with a CLOSING
  row, if the broker no longer holds it → promote to `CLOSED` + record realized
  (computed from the CLOSING row's exit bid) + clear sidecar state. Broker
  `position_list` is ground truth (paper sim exposes nothing else).
- **Anti-stacking guard** (`_order_is_pending` via `order_list_query`): if a
  close order is still pending, emit `CLOSE_PENDING` and do NOT place another
  SELL (prevents double-sell). Clears + re-places once the pending order
  vanishes (expired/rejected).
- `pnl.py` + `analyze_attribution.py`: closes now require `status=="CLOSED"`
  (CLOSING excluded) so realized P&L isn't double-counted.

### Live remediation applied (2026-07-02)
- Voided the false 06-30 CLOSE (order 8061718) → `kind=reconcile`,
  `status=CLOSE_VOIDED`. This re-exposed the real open via the original SUBMIT
  row (entry=252, qty=5).
- The monitor then fired CLOSE_STOP correctly (`-72.2% <= -25%`), placed SELL
  `8069359` @70. That order **also did not fill** (AHT) — confirming the bug.
- Reconciled 8069359's row CLOSED→CLOSING and recorded `closing_order_id` in
  sidecar state. Position now safely waits for a liquid window:
  lever F defers while `ask=0`; when two-sided, anti-stacking holds on 8069359
  until it expires/fills, then a fresh marketable close fires. **No double-sell.**
- **Cancelled:** `8069359` cancelled by user (trade password worked). Broker
  confirmed `CANCELLED_ALL`. Anti-stacking guard now clear — next monitor cycle
  in a liquid window places a fresh close.

## 📊 Attribution spine (Phase 1) — "which lever is working?"

The user's core requirement: every change must be measurable for future
deep-analysis. Built the spine:

- **`strategy.variant`** (e.g. `v07a`) baked into every journal row
  (trade/monitor/skip/close). Bump when changing any lever. `src/hsi/journal.py`.
- **`kind:"skip"` rows** with `reason_code` (`CONVICTION_LOW`, `NO_LIQUID_OPTION`,
  `NO_EDGE`, `TIME_WINDOW`, `EVENT_BLOCK`, `EXPIRY_SAFETY`, `EXPIRY_CONC`,
  `MAX_POS`, `DAILY_LOSS`, `IDEMPOTENCY`) + would-be code/qty/conf/final_prob.
  Captures opportunity cost per gate. Skip rows carry no order_id → P&L
  matchers ignore them.
- **Close enrichment:** `close_session` (`pre_open`/`morning`/`lunch`/`afternoon`/
  `closing_auction`/`aht`/`weekend`) + `slippage_vs_trigger` (gap-through past
  stop/take level).
- **`scripts/analyze_attribution.py`**: P&L by variant, skip-reason counts,
  close-session + slippage stats, forced-vs-natural P&L. The deep-analysis tool.

**Immediate insight from the report:** all closed-trade losses came from
`[forced]` entries. Pre-fix all-time realized (after excluding the phantom
22600P close) = **+135 HKD** (3 legit closes: +615/-660/+180); the 22600P is
still open, ~-910 HKD unrealized in the journal's point-math (see multiplier).

## 🎯 Profitability levers (Phase 3) — each flagged + variant-tagged

| Lever | Config | Default | What it does |
|---|---|---|---|
| **E** Conviction gate | `strategy.conviction_gate.{enabled,min_confidence}` | `true / 0.15` | Refuse new entries when `decision.confidence < min`. The 06-30 -loss was `[forced] conf=0.073`. Skips journaled `CONVICTION_LOW`. |
| **F** Liquidity close guard | `strategy.liquidity_close_guard.enabled` | `true` | When a close triggers but `ask==0` (one-sided market), emit `CLOSE_DEFERRED` and wait for a two-sided market instead of taking a garbage bid (cf. 06-30 bid=135/ask=0). `bid==0` still `NO_QUOTE`-skips. |
| **G** DTE tighten | `strategy.target_dte_{min,max}` | `4 / 6` (was 4–10) | Match the only usable (3d) model horizon; less theta/extrapolation. |
| **H** AHT/weekend hardening | (deferred) | — | The -660 weekend gap-through class. Left as a sub-study. |

Verified live: lever F fired during testing (`CLOSE_DEFERRED`, ask=0 in AHT) —
correctly refused a bad fill.

## 📐 Calibration note (NOT a bug — confirmed by user 2026-07-02)

HSI index options are **HKD 50 per index point** (standard HSI); **MHI mini-HSI
options are HKD 10/point**. This is the correct HKEX contract spec — `HK.HSI…`
codes are the 50× standard contract. **Confirmed by user: this is expected, not
a bug.**

Consequence for reading the journals: `pnl.py` / `analyze_attribution.py`
record P&L in **index points × qty** (the journal's `realized_pnl_hkd` field is
really point-P&L, e.g. the 22600P -910 is points). Futu's own `pl_val` reports
true HKD (×50). So:
- **Relative attribution is fully valid** (the 50× is a constant scalar — variant
  comparisons, skip-reason opportunity cost, and win/loss ratios are unaffected).
- Absolute HKD in the journal/Telegram reports are point-denominated; multiply
  by 50 for real HKD exposure.
- `daily_loss_limit_hkd` / `max_position_hkd` are effectively point-denominated
  too — a known calibration choice, left as-is per user.

## ✅ Trade-password correction (2026-07-02)

`FUTU_TRADE_PWD` is **not needed for SIMULATE**. `modify_order(CANCEL)` works
without calling `unlock_trade` — proven live: placed test order `8069852` via
`place_order`, immediately cancelled via `modify_order(op=CANCEL)`, both ret=0.
The earlier failure was a parameter-type bug (passed `int` instead of
`ModifyOrderOp.CANCEL` string to `modify_order_op`), not an auth issue.

`unlock_trade` **does** validate the password even in SIMULATE (tested with
`placeholder123` → `"Wrong trading password"`), but it's never called for
order operations — the client's `unlock()` skips for SIMULATE, and
`modify_order` doesn't call unlock at all.

## Files changed

- `src/hsi/journal.py` — NEW: `get_variant`, `journal_skip`, SKIP_* reason codes.
- `src/hsi/position_monitor.py` — broker-grounded closes (`CLOSING`/`CLOSED` +
  `_confirm_closing_positions`), anti-stacking (`_order_is_pending`), orphan
  reconciliation (`ORPHAN` action + persistence + Telegram alert + proper
  quoting), lever F (`CLOSE_DEFERRED`), close enrichment (session + slippage),
  variant tag, session classifier.
- `src/hsi/execution.py` — `variant` kwarg + tag on trade rows.
- `src/hsi/pnl.py` — skip-row guards; closes require `status=="CLOSED"`.
- `scripts/run_signal.py` — variant, conviction gate (E), skip journaling at
  every decline point, RiskBlock→reason_code mapping, variant to execute_trade.
- `scripts/analyze_attribution.py` — NEW: deep-analysis report.
- `config/settings.yaml` — `variant: v07a`, `conviction_gate`, 
  `liquidity_close_guard`, `orphan`, DTE 4–10 → **4–6**.
- `memory/trades/trades-2026-06-30.jsonl` — voided false CLOSE (8061718).
  Backup: `.bak2`.
- `memory/trades/trades-2026-07-02.jsonl` — reconciled 8069359 CLOSED→CLOSING.
- `data/state/HK_HSI260710P22600000.json` — recreated with `closing_order_id`.

## Verification

- `py_compile` clean on all 6 .py files; `settings.yaml` loads.
- Sims pass: skip-row isolation, conviction gate blocks conf=0.073, session
  classifier (7 cases), slippage (-21.4% for the 06-30 case), orphan state
  round-trip.
- Live monitor (`HSI_LIVE=1`): orphan reconciliation quoted the position
  correctly (bid/ask real, not 0/0); CLOSE_STOP fired; lever F `CLOSE_DEFERRED`
  fired on ask=0; `_order_is_pending('8069359')=True`.
- Live signal dry-run: `variant=v07a` logged; PUT signal with no liquid option
  → `NO_LIQUID_OPTION` skip row journaled with conf/prob.
- `analyze_attribution.py` handles VOIDED/CLOSING/skip rows correctly.

## Open / deferred

- 22600P still open (qty=5, cost=252, nominal=114, −54.8%). Order `8069359`
  cancelled. Anti-stacking guard clear. Next monitor cycle in a liquid window
  places a fresh close.
- 50× multiplier is correct HSI spec (not a bug); see calibration note above.
- AHT/weekend hardening (lever H, sub-study).
