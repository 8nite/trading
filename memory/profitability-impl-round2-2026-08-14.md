---
title: Profitability round-2 implementation — HSI v07v, social gates v2, WTI session filter
date_modified: 2026-08-14
tags: [hsi, social, wti, implementation, iv-gate, intraday-momentum, price-confirmation, session-filter, deploy]
status: active
related: "[[INDEX]], [[profitability-research-round2-2026-08-14]], [[social-v2-hsi-traces-fm-mt4-2026-08-14]], [[hsi-no-trade-limbo-v07u-2026-08-06]]"
---

# Research round-2 shipped (2026-08-14)

Three systems changed from `profitability-research-round2-2026-08-14`.

## 1. HSI v07v (host: ~/financial-assistance/hsi)

1. **Intraday session-momentum signal (10th factor, w=0.10)** — new
   `src/hsi/intraday.py::session_momentum`: 5m bars via Futu, session-so-far
   return + first-30-min return (Gao et al. JFE 2018), normalized by prev
   session's range fraction → prob_up clamped [0.30, 0.70]. Wired:
   decision.py (weights/probs/veto/rationale), journal.py decision rows,
   run_signal.py §5b. Bounded so it can tip the blend but never dominate.
2. **IV-percentile gate (buyer's mirror of the seller's IVR>50 rule)** —
   run_signal.py §9b + settings.yaml `strategy.iv_gate`: block new entries at
   iv_pct ≥ 0.75 (skip reason IV_EXTREME), ×0.60 size at ≥ 0.60. Only fires
   when vol signal data_ok (never blocks on missing IV — no limbo regression).
3. `client.hsi_history` **max_count bug fixed** for intraday ktypes (was
   capped at `days` BARS → 3-bar responses for K_5M; now days×80).
4. Variant v07u → **v07v** (journal attribution). Stops untouched — existing
   TP/trail/DTE-urgency already match research (50%/21DTE analog).
   Live dry-run verified: 320 bars fetched, signal computed on real data.

## 2. Social engine gates v2 (this repo scripts/social-signals.py)

- **Price confirmation**: entry requires same-direction move ≥ CONFIRM_ATR×ATR
  (default 0.5) over the last ~45min (M1) / 1h (H1) — unconfirmed spikes are
  fade candidates (unconditional polarity has no next-day edge).
- **Cost floor**: SL distance ≥ COST_FLOOR_MULT×(median bar spread × point_size)
  (default 5×) — blocks structurally net-negative scalps (data-driven from
  signal-api bars, which carry spread+point_size).
- **FOMC/CPI blackout** ±24h: `ECON_BLACKOUT_EVENTS` table (2026 FOMC decision
  days + BLS CPI schedule; re-verify quarterly; env `SOCIAL_ECON_BLACKOUT=0`
  to disable). Blocks sentiment entries around events.
- **Dry-run state-wipe bug fixed**: save_state now skipped in DRYRUN (was
  overwriting live trade state with empty).
- New traces: econ-blackout, cost-floor, no-price-confirmation. All 4 gates
  verified with synthetic harness (/tmp/opencode/social-test).
- Time stop stays 48h (research ceiling 3d — already compliant).

## 3. WTI London/NY-overlap session filter (signal-algo-trade)

- `WTI_v2026-08-14-overlap-session.pine` LIVE (ConfigMap rolled 17:08 UTC;
   live scan `session=0300-1100`). Only change: i_session ''→'0300-1100' ET.
- Evidence (both regimes): 2026 in-sample PF 1.94→3.68; 2025 OOS isolation
  PF 0.78→1.24 (only variant improving both; NY-only REJECTED PF 0.52 OOS).
- Full details: `~/signal-algo-trade/memory/backtest/WTI/wti-2026-08-14-overlap-session.md`;
  ledger run-wti-sess-001..006; releases/pine/INDEX.md updated.

## Watch / rollback

- HSI: expect more PUT/CALL tipping from intraday factor; if v07v underperforms
  v07u on 20-trade window, set decision.weights.intraday: 0 to disable.
- Social: entry frequency will drop further (sparse is CORRECT per research —
  ~4% of symbol-days carry signal). Tune CONFIRM_ATR/COST_FLOOR_MULT via env.
- WTI: ~half the signals (off-hours) gone by design; 20-trade PF<1.0 → revert
  ConfigMap to v2026-07-04-stops-fix.

## Not done (follow-ups from research)

- FM 0.5/0.2/0.3 rank-transform + Platt calibration + quarterly rank-IC
  recalibration (needs labeled signal history accumulation first).
- Guba bearish-tilt (2× weight on negative extremes) for the HSI social overlay.
- HSI 30-45 DTE spread construction (currently naked longs 4-11 DTE) — bigger
  surgery; needs backtest on 5y chain snapshots first.
