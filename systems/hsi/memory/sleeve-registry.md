---
title: HSI Sleeve Promotion and Demotion Registry
date_modified: 2026-08-21
tags: [hsi, sleeves, promotion, demotion, kill-criteria, s1, s2, s4, architecture-a4]
status: active
related: [hsi-multi-strategy-plan-2026-08-17.md, INDEX.md]
---

# HSI Sleeve Promotion & Demotion Registry

This registry tracks the active paper-trading sleeves for the HSI Options Lab, per Architecture A4 (`hsi-sleeve-promotion`).

## 1. Candidate Sleeves Overview

| Sleeve ID | Strategy Name | Role / Core Mechanism | Target DTE | Delta Range | Activation Date | Status |
|-----------|---------------|-----------------------|------------|-------------|-----------------|--------|
| `s1_control` | S1 Control Arm | Naked directional (multi-horizon blend + IV gate) | 4–11 DTE | 0.40Δ (CALL / PUT) | 2026-06-01 | Baseline (Active) |
| `s2_spread` | S2 DTE/IV-Discipline | Extended horizon directional (wider holding window) | 30–45 DTE | 0.20–0.30Δ (CALL / PUT) | 2026-08-21 | Paper Evaluation |
| `s4_ivsell` | S4 IV-Extreme Premium Sell | Variance Risk Premium harvest when IV percentile ≥ 75% | 30–45 DTE | 0.20–0.25Δ (Credit Sell) | 2026-08-21 | Paper Evaluation |

---

## 2. Sleeve Specifications & Activation Parameters

### Sleeve: `s4_ivsell` (IV-Extreme Premium Sell)
- **Activation Date:** 2026-08-21
- **Paper Window Definition:** First 20 paper trades on SIMULATE account (`HK.HSI` options).
- **Entry Construction:**
  - Regime trigger: `iv_percentile >= 0.75` (top quartile IV).
  - Target DTE: 30–45 DTE (monthly cycle).
  - Target Delta: 0.20–0.25Δ out-of-the-money options / credit spreads.
  - Skip Behavior: When `iv_percentile < 0.75`, skips with `reason_code: "NO_EDGE"` and detail `"S4 IV-extreme sleeve inactive: iv_pct < 0.75"`.
- **Kill Rule & Demotion Criteria:**
  - **Threshold:** 20-trade net-negative paper window (Net Realized P&L < 0 HKD across the 20-trade window, or Win Rate < 40% after 20 completed trades).
  - **Auto-Demote Procedure:**
    1. Immediately remove `--strategy s4_ivsell` from automated cron / runner schedules.
    2. Set `strategy.sleeves.s4_ivsell.enabled: false` in `config/settings.yaml`.
    3. Mark journal rows and registry status as `DEMOTED_TO_RESEARCH`.
    4. Move any active sleeve state files to `data/state/archive/s4/`.
    5. Alert AI-team daily brief with trade breakdown and autopsy summary.
- **One-Line Rollback Command:**
  ```bash
  # S4 Rollback: revert runner to s1_control and deactivate s4 sleeve
  uv run python scripts/run_signal.py --no-telegram --strategy s1_control
  ```

---

### Sleeve: `s2_spread` (DTE/IV-Discipline)
- **Activation Date:** 2026-08-21
- **Paper Window Definition:** First 20 paper trades on SIMULATE account (`HK.HSI` options).
- **Entry Construction:**
  - Target DTE: 30–45 DTE (or fallback to longest available listed expiry ≥ 14 DTE).
  - Target Delta: 0.30Δ (CALL / PUT directional).
  - IV Gate: Buyer IV gate disabled (`iv_gate_enabled: false` — does not block on elevated IV).
  - Conviction Gate: Min confidence 0.10.
- **Kill Rule & Demotion Criteria:**
  - **Threshold:** 20-trade net-negative paper window (Net Realized P&L < 0 HKD across the 20-trade window, or Win Rate < 40% after 20 completed trades).
  - **Auto-Demote Procedure:**
    1. Immediately remove `--strategy s2_spread` from automated cron / runner schedules.
    2. Set `strategy.sleeves.s2_spread.enabled: false` in `config/settings.yaml`.
    3. Mark journal rows and registry status as `DEMOTED_TO_RESEARCH`.
    4. Move any active sleeve state files to `data/state/archive/s2/`.
    5. Alert AI-team daily brief with trade breakdown and autopsy summary.
- **One-Line Rollback Command:**
  ```bash
  # S2 Rollback: revert runner to s1_control and deactivate s2 sleeve
  uv run python scripts/run_signal.py --no-telegram --strategy s1_control
  ```

---

## 3. Operational Demote Path & Invariance Guarantees

1. **State Isolation:** All sleeve state files are isolated by strategy code and code namespace. `s1_control` state files are never touched or modified during `s2_spread` or `s4_ivsell` execution.
2. **Journal Attribution:** Every journal row (`kind: "decision"`, `kind: "skip"`, `kind: "trade"`, `kind: "monitor"`) carries an explicit `strategy_id` attribute.
3. **Control Invariance:** Pinned inputs to `s1_control` produce bit-identical decision rows before and after sleeve runs, verified via `scenario_s1_invariance`.
4. **Dashboard Zero-History Rendering:** When a sleeve has 0 completed paper trades, the trading dashboard renders an explicit zero-history card ("no paper trades yet") without collapsing or hiding the sleeve.
