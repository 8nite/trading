---
title: HSI M4 promotion verdict — no promotion
date_modified: 2026-08-27
tags: [hsi, m4, promotion, calibration, no-promotion, sleeve-registry]
status: active
related: [hsi-m3-calibration-sweeps-2026-08-26, m3-ranking-recommendations-2026-08-26, hsi-multi-strategy-plan]
---

# HSI M4 promotion outcome

M4 selected **Branch B: no HSI sleeve was promoted**. The complete
claim-bearing record is
`artifacts/backtests/calibration/verdicts/hsi-no-promotion.md`.

## Evidence

- `s1_control`: best full-year row `S1-combo-a`, PF 0.305599, net
  -4701.1, n=69. This is below the PF >1.3 bar.
- `s2_spread`: best full-year row `S2-dl40-ds20`, PF 0.330767, net
  -947.2, n=14. This is below the PF bar and the n>=24 ranking floor.
- `s4_ivsell`: `S4-short-20-l10` returned PF 11.249501/8.363745/9.522514
  across seeds 42/43/44, with net +363.0 to +438.9 and n=7–8. It passes
  the literal PF/seed sub-bar, but remains ineligible at n=7 and is not
  faithfully representable by the live single-option selector: the test
  uses separate long/short credit-spread deltas.

## Live safety

`hsi/config/settings.yaml` is byte-identical to the M4 pre-snapshot
(sha256 `a036d2c8dd6730ff12f36052315e168e95607ed3aeed6f9882cc4f110c2b6067`).
The sleeve registry and HSI cron lines are unchanged. The supervised
`uv run python scripts/run_signal.py --no-telegram` check exited 0 and
captured `signal_run_done` in
`artifacts/backtests/calibration/hsi/m4-hsi-no-promotion-dry-check-final-20260827T142720Z.log`.

No rollback applies because no live HSI value or schedule changed.
