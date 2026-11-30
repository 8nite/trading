---
date_modified: 2026-10-28
tags: [backtest, spx500, session-filter, stage1, sr-breakout-v1]
status: stage1-complete
related: [deployment-spx500-sizing-2026-10-28, spx500-gate-override-2026-07-29]
---

# SPX500 session-filter Stage 1 (2026-10-28)

Question from the sizing investigation: live SPX500 fills cluster 13:30–19:55Z
(US hours). Does restricting entries to the US cash session improve the edge?
Live pine `signal-api/strategy/SPX500_v2026-07-29-minsl-fix.pine`, generic
CSV runner (`scripts/run-generic-backtest.mjs`), input binding by exact title
`Trading Session (ET)` (validated: N drops when set, so the filter binds).

## Results

| Phase/Filter | Window (Dates) | Trades (N) | WR (L/S) | PF | Net Profit | Max DD | Avg Trade |
|---|---|---|---|---|---|---|---|
| Baseline (all hours) | 2025-04-06 to 2025-04-13 (shock week) | 280 (L142/S138) | 39.6% | 0.58 | −1204.08 | — | −4.30 |
| Session 0930–1200 ET | same | 57 (L30/S27) | 35.1% | 0.58 | −291.75 | — | −5.12 |
| Session 0930–1600 ET | same | 136 (L70/S66) | 41.9% | 0.69 | −437.25 | — | −3.21 |

(Points P&L, `slippage=1` per live pine; Max DD not emitted by the runner.)

## Null result first (fail-fast record)

Same live pine on calm real data (`SPX500_RECENT_M1.csv`, 2026-04-24 to
2026-05-08, 9,124 bars): **N=1** (one SHORT, −18.10). The live config
starves outside volatility — consistent with live SPX500 starvation gaps
(Oct 02→15, Oct 16→26). Session variants are uncomparable at N=1, so the
shock week (which fires) was used instead.

## Read

- 0930–1600 ET lifts PF 0.58 → 0.69 and WR 39.6 → 41.9 on one shock week:
  overnight/off-hours trades are the worst slice. Directionally favorable,
  **not promotion-grade** (PF still < 1.0, single regime, N=136).
- 0930–1200 ET keeps PF flat at lower N — the afternoon contains the
  better trades in this window.
- Verdict: Stage-1 signal only. Next (not this session): Stage 3 — same
  three configs over a 6-week multi-regime window (shock + post-shock +
  grind) before any live `Trading Session (ET)` change. M4 gates apply to
  any Pine/config promotion. MFE/MAE exit-asymmetry analysis deferred to
  that campaign (needs a per-trade-dump driver; the generic runner prints
  summary only).
