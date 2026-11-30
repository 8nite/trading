---
title: WTI flip backtest — longs-only rejected, graph refreshed
date_modified: 2026-10-10
tags: [mt4, wti, backtest, direction-split, flip-rejected, graphify]
status: active
related: [mt4-profitability-fix-plan-2026-09-05, m3-mt4-calibration-sweeps-2026-08-26, backtest-direction-findings-2026-06-18]
---

# WTI long/short flip test — 2026-10-10: REJECTED

Question: WTI short-only is the biggest live loser (30d n=32, -642, PF 0.61).
Would flipping to longs-only make profit?

## Method

- Variant: copy of live `WTI_v2026-08-14-overlap-session.pine` with only the two
  direction bools flipped (`i_trade_long false→true`, `i_trade_short true→false`),
  kept at `/tmp/opencode/wti-flip/WTI_v2026-08-14-overlap-session-LONGS.pine`.
  Live file untouched. Runner: `/tmp/opencode/wti-flip/backtest-wti-flip.mjs`
  (copy of `signal-api/scripts/backtest-direction-split.mjs` + WTI entries).
- Data: `WTI_GMT+0_NO-DST_M1_merged.csv` (verified sorted, 491,995 bars).

## Results (raw points, no costs)

| Window | SHORT (live) | LONG (flipped) |
|---|---|---|
| 2026-07-23→08-23 | N=4, WR 25%, PF 1.22, +2.7 | N=8, WR 0%, PF 0.00, −19.1 |
| 2026-07-01→08-23 | N=3, WR 0%, PF 0.00, −18.2 | — |
| 2025-08-23→2026-08-23 | N=1, loss −10.7 | N=1, loss −6.0 |

**Verdict: flip REJECTED.** Longs never win in any window (0/8, 0/1).
The flipped variant failing to produce flow (N=1/yr) is itself disqualifying.

## Caveats (do not over-claim)

- Full-year N=1/side is degenerate: the 2026 CSV region is hole-riddled
  (45/99 weekdays holed Apr–Aug 2026, see `wti-m1-backfill-2026-08-23`),
  and outcomes are window-start path-dependent (07-01 vs 07-23 starts differ
  on identical shared bars — one-position state carries in).
- Runner is pine-interpreter signal-level only: no Go confirmation/TP path,
  no spread/commission. Directional conclusion only, not P&L projection.

## Related findings this session

- SPX shorts-only flip was already tried and removed
  (`spx500-rejected-config-removed-2026-07-20`: R:R inverted, doesn't transfer).
- XAU direction flip already tested both ways, all lose
  (`backtest-direction-findings-2026-06-18`: long PF 0.45 / short PF 0.50).
- Evidence-backed alternative is regime-conditional direction, not permanent
  flip (`backtest/Regime-Correlation-Study.md` mirror-image finding).
  DX vol-regime Module B (only proven +0.07 PF case) was never promoted and
  needs Go parity + ladder — scoped, not started.
- USDINDEX longs flip is live as learn-mode experiment, review due 10-30.

## Pocket attribution (2026-10-12) — 09:00 ET shorts are 0/14

103 post-A1 WTI SHORT fills, actual broker PnL:

- Sizing amplification: IS avg 0.07 lots / −$1.05 per trade → OOS avg 0.94
  lots / −$14.39 per trade. Same PF (~0.7) — edge didn't worsen, size did
  (baseline-replay prophecy live: correct sizing × PF<1 = fast bleed).
- 09:00 ET hour: n=14, ALL lost, net −719 (avg −51.33). Other 89 trades:
  net +104 (avg +1.17). Pocket persists across sizing eras (−4 at 0.07 lots,
  −53..−75 at ~1.1 lots). P(0/14 | WR 20%) ≈ 4%.
- Tuesday +286 vs Mon/Wed/Thu bleed (watch item, small N). Max loss run: 12.

Cheapest intervention: session carve-out of 09:00–10:00 ET via `i_session`
(one-line input, already Go-honored — session_skipped counters prove it),
reversible. Needs approval (config change). Sizing cap until edge ≥1.0 is
the capital-protection companion.

## H1 trend-filter Stage 1 (2026-10-10) — INCONCLUSIVE, harness can't see live flow

Recreated the wiped experiment (`/tmp/opencode/wti-h1trend/WTI_h1trend.pine`,
live WTI + `H1 Trend Filter`, 17 added / 0 removed lines; polarity mutant;
runner `backtest-wti-h1trend.mjs` with input overrides). Baseline re-validated
exactly (04-01→04-14: N=1, +14.9 = note's +14.92). August 2026:

| Config | N | Net |
|---|---|---|
| Baseline | 1 | −6.1 |
| +H1 trend | 0 | — (filters the only loser) |
| Polarity mutant | 0 | — (gate discriminates, not vacuous) |

INCONCLUSIVE again: baseline N=1 resolves nothing. Structural finding —
backtest CSV yields ~1 trade/mo while live fires ~30/mo (Sept bars 38–40%
flat; holes; no Go confirmation path in pine replay). This harness cannot
validate the filter either way. Cheapest real test: shadow mode — log what
the gate WOULD block on live flow for 2–4 weeks (uses live bars, no execution).
Do not promote on backtest data.

## Regime-guard rerun on post-fix data (2026-10-10) — filters trim, none fix

Re-ran `wti-regime-guard-post-hoc-2026-07-20` guards on 103 post-A1 WTI SHORT
closes (script `/tmp/opencode/wti-flip/regime-guard-rerun.py`, actual broker
PnL, entry-time info only). Self-correction during the run: first pass leaked
skipped-trade outcomes into cooldown state (overstated K=2,M=2 at +98); fixed
version (skipped trades never enter state = live behavior) below.

IS 07-20→09-01 / OOS 09-01→now (frozen guards, MA subset needs entry price):

| Guard | IS | OOS |
|---|---|---|
| base | n=65, −68, PF 0.70 | n=38, −547, PF 0.69 |
| cooldown K=2,M=2 | n=4, −2, PF 0.74 | n=4, −2, PF 0.81 |
| MA50 (entry ≤ MA50) | n=22, −50, PF 0.47 | n=26, −81, PF 0.93 |

Reading: K=2,M=2 doesn't create edge — it throttles flow to ~10% and survivors
still lose (PF ≤0.81). MA50 is the best trimmer (OOS PF +0.24, meets the note's
≥0.1 gate) but stays PF <1.0: a loss-trimmer, not a fix. No guard ships as "the
fix"; MA50 is a candidate loss-cap layer for a combined proposal only.

## Graph hygiene

`signal-algo-trade/memory` graphify graph refreshed 2026-10-10 (was Aug 6):
665 → 1206 nodes / 1294 edges, 144 communities, 184 files (8 chunk workers).
