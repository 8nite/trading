---
date_modified: 2026-06-18
tags: [hsi, execution, journaling, idempotency, risk, docs]
related: [[hsi-gateway-autorestart-2026-06-17]], [[hsi-options-fixes-2026-06-15]], [[hsi-options-fixes-2026-06-11]], [[hsi-build-session-2026-06-06]]
---

# HSI Options Fixes — 2026-06-18

Companion to [[hsi-gateway-autorestart-2026-06-17]]. Four code/doc fixes
shipped after the 2026-06-17 log review found operational + correctness bugs.
All verified with behavioral unit tests run inline.

## Fix 1 — Order idempotency (pre-submission dedup)

**Problem:** On 2026-06-05 the same CALL 25200 (`HK.HSI260629C25200000`)
was submitted **4×** across retries within a single run, with distinct
`order_id`s (7975707, 7975710, + 2 malformed). The retry logic checked *open
positions* (empty until an order fills) rather than *orders already placed*,
so every retry re-submitted.

**Fix:** `hsi/src/hsi/execution.py`
- New `_already_submitted_today(journal_dir, today, code)` scans today's
  `trades-*.jsonl` for a prior row with the same `code` and `status=="SUBMITTED"`.
- `execute_trade` calls it as a guard; on hit raises `RiskBlock` with a clear
  "idempotency: … already SUBMITTED today — skipping to prevent duplicate fill".
- `DRY_RUN` and `ERROR` rows do not count (no order reached the exchange).

**Caller:** `hsi/scripts/run_signal.py` now catches `RiskBlock` separately
from generic exceptions — logs as `execute_skipped` (info), not `execute_failed`
(error). The cron still exits 0 and sends its Telegram report with `result=None`.
No infinite-retry risk.

**Verified:** duplicate SUBMITTED → True; fresh code → False; DRY_RUN/ERROR
rows → False. (inline test, 2026-06-18)

## Fix 2 — Exit journaling completeness

**Problem:** Exit rows were written by `position_monitor._journal_actions`, but
the row schema diverged from the SUBMIT side in two ways that broke downstream
consumers:
1. No `status` field — so `_load_entry_costs` could not tell a CLOSE from an
   open, and kept re-loading closed positions as if still open.
2. No `realized_pnl_hkd` field — so `_check_daily_loss` (and any P&L
   aggregator) could not sum realized losses from closes. The daily 5,000 HKD
   loss cap was effectively blind to exits.

**Fix:** `hsi/src/hsi/position_monitor.py`
- `_journal_actions` now writes:
  - `status`: `"CLOSED"` for fills with an `order_id`, `"MONITOR"` for
    HOLD/NO_QUOTE/ERROR audit rows.
  - `realized_pnl_hkd`: `(current_bid - entry_cost) × qty`, only for actual
    CLOSE fills (not for dry snapshots).
- `_load_entry_costs` rewritten: a row with `status in ("CLOSED","ERROR")`
  now **pops the code from the open-positions dict** (supersedes any prior
  SUBMITTED row), rather than only skipping that one line. Updated docstring
  documents both row shapes (SUBMIT-side vs monitor-side).

**Verified:** CLOSE_STOP fill → status=CLOSED, realized_pnl_hkd=-300.0;
prior SUBMITTED row for same code dropped from open list; HOLD row →
status=MONITOR, realized_pnl_hkd=None; daily-loss cap correctly raises
RiskBlock summing a CLOSE row's -6000 HKD against the 5000 cap. (inline
tests, 2026-06-18)

## Fix 3 — README stop/TP docs reconciled with config

**Problem:** `hsi/README.md` said "per-position 50% stop / 150% take-profit"
(stale, pre-2026-06-11). `config/settings.yaml` actually uses DTE-bucketed
stops (30/35/40% stop, 80/100/150% take-profit, trailing stops, DTE-urgency).

**Fix:** README strategy section now shows the DTE-bucket table and the
DTE-urgency rule, and notes the legacy 50%/150% is a fallback only.

**Gotcha preserved:** the legacy `stop_loss_pct: 0.50` / `take_profit_pct: 1.50`
keys in `settings.yaml` are **intentionally kept** as fallbacks if the
`stops_by_dte` lookup fails — do not delete them.

## Fix 4 — Verification: broken 14d/28d models already retired

**Verified, no code change.** `data/models/hsi_model.metrics.json` marks
both `14d` (val_auc 0.125) and `28d` (insufficient val data) as
`usable: false`. `model.py` lines 63-78 set `self.model = None` for unusable
models (they return 0.50 at predict). No 14d/28d `.joblib` files exist on
disk — only `hsi_model_3d.joblib` and `hsi_model_7d.joblib`. The gate from
[[hsi-options-fixes-2026-06-15]] is working as designed.

## Test summary

All changes verified 2026-06-18 with inline tests:
- bash `-n` syntax: OK on all 4 shell scripts.
- python imports: OK (`execution`, `position_monitor`, `model`).
- 6 behavioral tests: idempotency (2), exit journaling (3), daily-loss
  integration (1) — all PASS.
- Gateway helpers load as functions when sourced.

## Still open (not addressed here)

- **Put side untested** — 0 puts ever traded; the `< 0.45 → put` branch is
  unverified in production.
- **Single-expiry concentration** — every position targets the same monthly.
- **Event-gate size multipliers** — not yet verified to propagate to order
  qty on HIGH/CRITICAL event days (no such day has occurred since the
  2026-06-10 upgrade).
- **`journal.py` module** — still TODO per README file map; the journaling
  logic currently lives inline in `execution.py` + `position_monitor.py`.
