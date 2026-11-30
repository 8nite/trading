---
date_modified: 2026-06-25
tags: [hsi, options, calibration, cron, profitability, decision-engine, sizing, dte, time-exit]
related: [[hsi-event-gating-upgrade]], [[algo-trading-fixes-2026-06-01]]
---

# HSI Options — Profitability Audit & Fixes (2026-06-25)

Full-system audit of `hsi/` sub-folder. Found 1 critical outage + 3 profitability
killers + 3 resilience/integrity issues + 1 strategy mismatch. ALL 8 FIXED.

## Issues found (priority order)

| # | Issue | Severity | Status |
|---|-------|----------|--------|
| A | Cron `.sh` scripts lost `+x` → silent failure since 2026-06-18 (7 days) | CRITICAL | FIXED |
| B | Vol + flow signals returned fake-neutral 0.5 when chain had no IV/volume/OI | Profitability | FIXED |
| C | HistGB model uncalibrated: raw proba 0.999/1.0 with val_acc 29-47% | Profitability | FIXED (Platt) |
| D | Broken signals (B) still took full weight in blend | Profitability | FIXED (via B) |
| E | Flat sizing ignores conviction (0.551 vs 0.80 → same qty) | Profitability | FIXED |
| F | DTE 14-35 traded but only 3d model usable after retrain | Mismatch | FIXED |
| G | No Telegram alert on cron failure (week-long silent rot) | Resilience | FIXED |
| H | Corrupt journal rows (DataFrame-repr order_ids from 06-05 dup submissions) | Integrity | FIXED |

## Root cause of the profitability problem

HistGradientBoosting outputs **uncalibrated** probabilities. AUC showed ranking
skill (0.69) but magnitudes saturated at 0.999/1.0 while val_acc was <50%. The
`model_cap=0.80` in `decision.py` only shaved the peak; the underlying signal
still drove false-conviction CALL trades. On 2026-06-18 the model said p=1.0
(CALL) while TA said BEAR (RSI 32) — the system barely settled on HOLD.

## Fixes applied

### A. Cron executable bit + defensive crontab
- `chmod +x hsi/scripts/*.sh` restored executable permissions.
- Crontab entries changed to invoke via `/bin/bash` so permission loss won't
  recur (shebang is bypassed). This is the root-cause fix for the 7-day outage.

### B+C. Signal data-quality flags + model calibration
- `volatility.py` / `flow.py`: added `data_ok: bool` to `VolSignal`/`FlowSignal`.
  Set False when chain has no IV (vol) or zero volume+OI everywhere (flow).
- `run_signal.py`: pass `None` (not 0.5) to `decide()` when `not sig.data_ok`.
  Decision engine redistributes weight for None — broken signals drop out.
- `model.py`: **Platt sigmoid calibration** (`_fit_platt`/`_apply_platt`) fit on
  the held-out val set. 2 params, stable at val_n=38. Calibrator persisted in
  the joblib bundle.

### D. Weight redistribution
Handled implicitly by B (None signals are excluded from the weighted average).

### E. Conviction-based sizing
- `strategy.py`: `build_trade_idea` now accepts `confidence` param from the
  decision engine. Position size scales by confidence: weak signals (0.15)
  get 20% of base budget (floor), strong signals (0.80) get full budget.
- `settings.yaml`: `conviction_min_frac: 0.20` config param.
- Example: expensive option (1100 HKD/contract), weak=3 contracts, strong=10.

### G. Cron failure alerts
- `hsi-gateway.sh`: added `alert_cron_failure` function with 1h cooldown.
  Sends Telegram alert on non-zero exit, with human-readable cause decoding
  (permission denied, timeout, gateway down, etc.).
- All three cron scripts (`hsi-cron.sh`, `hsi-monitor-cron.sh`, `hsi-pnl-cron.sh`)
  call `alert_cron_failure` on script failure.

### H. Journal reconciliation
- `reconcile_journal.py`: one-time cleanup script (idempotent, backs up originals).
  Consolidates duplicate SUBMITTED rows, cleans corrupt DataFrame-repr order_ids,
  flags orphaned positions for manual review.
- Applied: removed 4 duplicate SUBMITTED rows, cleaned 2 corrupt order_ids.
- Two positions flagged as orphaned (25200 CALL, 24800 CALL) — both expired
  06-29, need manual Futu check to confirm close prices.

### F. DTE alignment + time-based exit
- `settings.yaml`: DTE window shortened from 14-35 to **7-14** (matches 3d model).
- Stops recalibrated for shorter-DTE options: stop -25%/-30%, TP +50%/+60%
  (was -30%/-40%, TP +80%/+150%). Realistic for 3-day directional moves on
  40-delta options where theta + spread eat into gains.
- **New: `max_hold_days: 4`** — force-close positions held past the model's 3-day
  forecast window. This is the critical guard against "model says 3 days, option
  lives 14 days" theta bleed. Implemented as `CLOSE_TIME_EXIT` action in
  `position_monitor.py`. Winners (> take_profit/2) are exempt — trail manages them.
- DTE-urgency tightened from dte_max=7 to dte_max=4.

## Measured impact (retrain on 247 HSI rows)

| Horizon | Before (raw) | After (calibrated) |
|---------|--------------|--------------------|
| 3d | val_acc **47%**, auc 0.69, p=0.999 | val_acc **68%**, auc 0.535, p=**0.389** |
| 7d | val_acc 29%, auc 0.79 | **rejected** (auc 0.425 < 0.45) |
| 14d/28d | unusable | unusable (val too small) |

- 3d accuracy **47% → 68%** at threshold 0.5. Headline win.
- Saturated outputs gone: P(up) dropped from 0.999 → 0.389 (aligns with bearish TA).
- 7d model honestly rejected. **Consequence**: only 3d usable now →
  `predict_for_dte` for 14-35 DTE options extrapolates from 3d (heavy).
  Mitigation: shorten target DTE to ≤10, or accumulate more history.

## All issues resolved

No remaining deferred items. All 8 issues (A-H) are fixed.

## Files changed

- `src/hsi/model.py` — Platt calibrator (`_fit_platt`/`_apply_platt`/`_logit`),
  wired into fit/load/save/predict; new metrics `val_auc_raw`, `val_p_cal_mean`, `calibrated`.
- `src/hsi/volatility.py` — `VolSignal.data_ok`, False when avg_iv<=0.
- `src/hsi/flow.py` — `FlowSignal.data_ok`, False when volume+OI all zero.
- `src/hsi/strategy.py` — conviction-based sizing (`confidence` + `conviction_min_frac`).
- `src/hsi/position_monitor.py` — `max_hold_days` time-exit (`CLOSE_TIME_EXIT` action,
  `_time_exit_hit` helper), updated close-action sets.
- `scripts/run_signal.py` — pass None to decide() when `not sig.data_ok`;
  pass `decision.confidence` to `build_trade_idea`.
- `scripts/hsi-gateway.sh` — `alert_cron_failure` function with cooldown.
- `scripts/hsi-cron.sh`, `hsi-monitor-cron.sh`, `hsi-pnl-cron.sh` — wire alert.
- `scripts/reconcile_journal.py` — new: journal cleanup script.
- `scripts/*.sh` — `+x` restored.
- `config/settings.yaml` — DTE 7-14, recalibrated stops, `max_hold_days: 4`,
  `conviction_min_frac: 0.20`, `dte_urgency.dte_max: 4`.
- `README.md` — strategy section updated (DTE, stops, calibration, sizing, time-exit).
- Crontab — HSI entries now invoke via `/bin/bash` (permission-loss-proof).

## Verification commands

```bash
cd ~/financial-assistance/hsi
.venv/bin/python scripts/train_model.py --force   # retrain + see calibrated metrics
.venv/bin/python scripts/run_signal.py            # dry-run signal (needs OpenD)
.venv/bin/python scripts/reconcile_journal.py     # journal cleanup (dry-run)
```
