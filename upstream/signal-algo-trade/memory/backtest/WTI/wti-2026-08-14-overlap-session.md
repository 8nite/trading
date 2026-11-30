---
title: WTI overlap-session filter — 2026-08-14 deploy
date_modified: 2026-08-14
tags: [wti, session-filter, cost-research, deploy, promoted]
status: active
related: "[[wti-2026-07-04-recalib]], [[../releases/pine/INDEX]]"
---

# WTI London/NY-overlap session filter (2026-08-14)

**Live**: `signal-api/strategy/WTI_v2026-08-14-overlap-session.pine` (ConfigMap rolled
17:08 UTC; live scan confirms `session=0300-1100`, `skipped_no_session` counting).
One change: `i_session ''→'0300-1100'` (ET). Everything else identical to
`v2026-07-04-stops-fix` (min_sl=600, shorts-only, RR 2.5).

## Why

Profitability research round 2 (trading-dashboard `memory/profitability-research-
round2-2026-08-14.md`): WTI RT spread cost ~4bps ≈ highest of all symbols; scalps
below 1h horizon in illiquid hours are structurally net-negative. Pre-registered
the two candidate sessions from the research (not swept post-hoc).

## Evidence (both regimes improve — the promotion gate)

| Window | Config | N | WR(S)% | PF | Net |
|---|---|---|---|---|---|
| 2026-04-01→08-13 in-sample | 24h | 11 | 36.4 | 1.94 | +28.95 |
| 2026 in-sample | **0300-1100** | 5 | 60.0 | **3.68** | +32.63 |
| 2026 in-sample | 0900-1600 | 10 | 40.0 | 2.42 | +35.04 |
| 2025-03→05 OOS (min_sl=60 isolation) | 24h | 45 | 24.4 | 0.78 | −4.64 |
| 2025 OOS | **0300-1100** | 24 | 33.3 | **1.24** | +2.21 |
| 2025 OOS | 0900-1600 | 28 | 17.9 | **0.52** | −6.67 |

- min_sl=600 yields N=0 on 2025 (stops too wide for that regime's prices) → the
  OOS comparison isolates the session factor at min_sl=60, same isolation method
  as the 2026-07-04 recalib.
- **NY-only REJECTED**: improves 2026 but wrecks 2025 (PF 0.52) — regime-locked.
- Overlap is the only variant that flips 2025 from losing to winning.
- Ledger: `backtest-ledger.csv` run-wti-sess-001..006.

## Watch / rollback

- Expect trade frequency ~halved (most signals were off-hours noise).
- Rollback = revert ConfigMap entry to `WTI_v2026-07-04-stops-fix.pine`
  (archived in `releases/pine/WTI/v2026-07-04-stops-fix/`) + rollout restart.
- If 20-trade live window PF < 1.0 → rollback per standing rollback-gate policy.
