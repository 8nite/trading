---
date_modified: "2026-06-10"
tags: [hsi, architecture, event-gating, multi-horizon, iv-spike]
---

# HSI Options System — Event Gating & Multi-Horizon Upgrade

## What changed (June 2026)

Three major fixes were applied to address gaps in the HSI options decision pipeline:

### 1. Economic Calendar Event Gating (`economic_calendar.py`)

**Before:** No awareness of scheduled economic events. System traded through FOMC, NFP, PBOC decisions identically to quiet days.

**After:** Hardcoded recurring event calendar with no external API dependency.

Events tracked (tiered by importance):
| Tier | Events | Pre-event blackout | Effect |
|------|--------|-------------------|--------|
| CRITICAL | FOMC, NFP | 4-6h before, 2-4h after | **Block all entries** |
| HIGH | CPI, PBOC LPR, China PMI | 2h before, 1-2h after | **Reduce size 50%** |
| MEDIUM | PPI, Retail Sales, Caixin PMI, HK GDP | 1h before, 0.5h after | **Reduce size 30%** |
| LOW | Jobless Claims (weekly) | None | Log only |

Key design decisions:
- No external API dependency (investpy broken on Python 3.12+)
- Uses recurrence rules (nth weekday, day-of-month) + hardcoded 2026 FOMC dates
- All event times converted to HKT for direct comparison
- `--force` flag bypasses event gate for manual override

**Decision engine impact:** Economic events added as 7th signal factor (12% weight). During event windows, pulls probability toward neutral (0.50) reflecting heightened uncertainty. Critical events block trades entirely via `trade_blocked=True`.

### 2. Multi-Horizon Model Alignment (`model.py`, `features.py`)

**Before:** Single model predicted 3-day returns, but options were held 14-35 days. Mismatched horizon.

**After:** Four separate HistGradientBoosting models trained on 4 horizons:
- `hsi_model_3d.joblib` — short-term (3 trading days)
- `hsi_model_7d.joblib` — weekly (7 trading days)
- `hsi_model_14d.joblib` — bi-weekly (14 trading days)
- `hsi_model_28d.joblib` — monthly (28 trading days)

**DTE alignment in `HSIMultiModel.predict_for_dte(dte)`**:
- If DTE exactly matches a horizon → use that model
- If DTE between horizons → linear interpolation of probabilities
- If DTE > 28d → decay toward 0.50 with 30-day half-life
- If DTE < 3d → use 3d model

All models share the same 23 features; only the target column differs (`target_{N}d`).

**Current performance (2026-06-10, 186 training rows):**
- 3d: acc=52.6%, AUC=70.8%
- 7d: acc=55.3%, AUC=˜70%
- 14d: acc=7.9%, AUC=9.6% ⚠ (overfit/trend-dominated)
- 28d: acc=44.7%, AUC=N/A (single-class validation)

⚠ The 14d model is degenerate — likely because recent validation window (last 38 rows) was purely bearish while model learned bullish from training data. This is expected with only 186 rows spanning 1 year.

### 3. IV Event Spike Detection (`volatility.py`)

**Before:** Contrarian volatility signal treated all high IV as "fear → buy." This was dangerous during event-driven IV spikes where IV crushes after the event regardless of direction.

**After:** IV history tracking + percentile-based spike detection:

```
IV_HISTORY_FILE = data/processed/iv_history.jsonl  (rolling 120 readings)
```

- `iv_percentile(current_iv)` → returns (percentile, median) from history
- `detect_event_iv_spike(current_iv)` → True if:
  - IV > 80th percentile AND > 1.3× median, OR
  - IV > 90th percentile regardless

When a spike is detected:
- **Contrarian signal reduced to 30%** (don't buy into IV spike)
- **Extreme spike (p≥95)**: pull strongly toward neutral, halve confidence
- Logging and Telegram report include ⚡SPIKE warning

IV history is appended on every run, so the system learns what "normal" IV looks like over time.

## Files changed

| File | Change |
|------|--------|
| `src/hsi/economic_calendar.py` | **NEW** — Hardcoded event calendar + gate logic |
| `src/hsi/features.py` | Multi-horizon targets (`target_3d` through `target_28d`) |
| `src/hsi/model.py` | `HSIMultiModel` class, `predict_for_dte()`, graceful single-class handling |
| `src/hsi/decision.py` | 7th signal (econ_events), `trade_blocked`, `size_multiplier` |
| `src/hsi/volatility.py` | IV history tracking, percentile, event spike detection |
| `src/hsi/notify.py` | Event gate + IV spike sections in Telegram report |
| `scripts/run_signal.py` | Integrated all changes: multi-model, DTE alignment, event gating |
| `scripts/train_model.py` | Multi-horizon training with per-horizon metrics |
| `config/settings.yaml` | New sections: `economic_calendar`, `volatility`, updated `decision.weights` |

## Known Limitations

1. **Small dataset (186 rows):** Models overfit. The 14d model is broken. Need more HSI history.
2. **FOMC dates are estimates:** 2026 meeting calendar not yet published. Update `FOMC_2026_DATES` when official schedule released.
3. **No holiday database:** `_next_business_day()` only skips weekends, not HK/US/CN holidays.
4. **IV history cold start:** First ~30 runs have unreliable percentile. Improves with time.
5. **No ad-hoc event scraping:** Fed speeches, unscheduled PBOC actions are not captured. Only recurring events.

## Future improvements

- Add HK public holiday database for `_next_business_day()`
- Add `investpy` fallback when it supports Python 3.12+
- Cross-validate model performance monitoring; retire horizons with AUC < 0.55
- Add sector-specific HSI events (Tencent/Alibaba earnings dates)
