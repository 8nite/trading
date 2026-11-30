---
title: SPX500 R-gate + sizing fix plan
date_modified: 2026-10-28
tags: [mt4, spx500, sizing, risk-gate, oversight, r-multiples, signal-api, spec]
status: active
related: [mt4-signal-fix-2026-08-21, mt4-profitability-fix-plan-2026-09-05, awesome-systematic-trading-port-g1-verdicts-2026-08-01]
---

# SPX500: keep live, halve size, R-denominated gates (2026-10-28)

User decision: **do NOT roll back** SPX500 despite the tripped 2026-07-29
rollback gate. Improve instead. This doc records the diagnosis, the
dashboard-side fix (shipped here), and the upstream spec (applies in
`~/signal-algo-trade`, canonical home — this repo cannot change live sizing).

## Diagnosis (live fill-level data, 37 closed SPX500 positions)

| Regime | Trades | Lots | Net | WR | Avg win / loss | PF |
|---|---|---|---|---|---|---|
| Jun 09 – Aug 30 | 27 | 0.07 | +$77.51 | 48% | +$14.83 / −$8.24 | 1.67 |
| Sep 10 – Oct 26 | 10 | ~0.5 | −$151.45 | 30% | +$82.81 / −$57.27 | 0.62 |

Same strategy (`sr-breakout-v1`, M1, ~12pt SL / ~21pt TP). The 2026-09-06
tick-value fix (`mt4-tickvalue-20260906`) moved SPX500 0.07 → ~0.5 lots, so
dollar risk/trade went **~$8 → ~$59**. Normal variance at 7× size tripped a
gate calibrated in fixed dollars to the old regime.

Supporting findings:
- The "catastrophic" −$58.65 (Oct 26) is **designed risk, not anomaly**:
  0.49 lots × 12pt SL × $10/pt/lot = $58.80. Any full stop at current sizing
  breaches the $40 cap by construction.
- **Exit asymmetry**: recent losers ride full SL + 1–3pt slippage (Sep 10:
  −14.9pt excursion); winners bank ~14pt vs ~21pt TP. Partial-profit exits vs
  full stops bleed at size.
- **Chop**: Oct 2 fired three SHORTs within ~1h into one adverse move
  (−$33/−$38/−$63). Mix flipped long-biased (21/27 LONG in summer grind-up)
  to short-heavy (7/10 SHORT in autumn range).

Sizing-invariant verdict (2026-10-28 live recompute, 20/20 signal-joined):
**PF 0.67, net −2.16R, worst single −1.24R** — losing stretch, not edge death.
Gate trip was a sizing artifact. Halving size restores the gate's meaning.

## Dashboard fix (this repo, done 2026-10-28, needs deploy)

`lib/actions.ts`: SPX500 detectors re-denominated in **R multiples**
(R = realized pnl / designed risk from the trade's own signal SL × lots).
- `spxDesignedRisk()` (exported, tested): signal SL distance preferred,
  position open/SL fallback, null when unknowable (pre-v2.09 open_price=0).
- Net gate: `net < -$30` → **`netR < -4`** (−$30 ÷ ~$8/R ≈ −3.75R, rounded;
  derivation pinned by test). PF < 0.5 unchanged (already dimensionless).
- Catastrophic: single < −$40 → **stop overrun < −1.5R** (gap/slip anomaly;
  normal full stop ≈ 1.0R no longer fires).
- Coverage guard: <15/20 joinable → legacy dollar gate with "dollar
  fallback" label (never go dark silently).
- New 12th fan-out leg: `cachedMT4Signals(200, undefined, "SPX500")`
  guarantees join coverage (shared 100-leg is cross-symbol, would trim old
  SPX500 signals). Item IDs unchanged (`mt4-spx500-override`,
  `mt4-spx500-catastrophic-loss`).
- Tests: 9 new in `tests/oversight.test.ts` (full-stop no-fire, overrun
  fires, net-R-only trip, PF-only trip, dollar fallback, holding, helper
  unit tests, constant-derivation pin). `tsc` clean, file 42/42 green.

After deploy, live board should read **holding (info)**: PF 0.60, net
−$200.65 (−2.1R), no overrun — instead of the false critical. (Pre-deploy
recompute was PF 0.67/−2.16R; one more full stop landed before rollout.)

## Upstream changes (APPLIED 2026-10-28 in `upstream/signal-algo-trade`)

Sizing formula (`signal-api/internal/api/server.go` `computeSuggestedLots`):
`suggested = balance × EA_MAX_RISK_PCT/100 / riskPerLot`, default 1.0%
(`internal/config/config.go`, `EA_MAX_RISK_PCT`). Live SPX500 was ~0.49 lots
≈ $59 risk (balance ~$5.9k).

1. **Halved SPX500 size (live).** `EA_SYMBOL_RISK_MULT="SPX500:0.5"` parsed
   in config, applied as `riskCap × mult` in `computeSuggestedLots`.
   Deployed as `signal-api:spx500-sizing-20261028`
   (`sha256:7bfb523b…`); unit test pins 0.36 → 0.18 on the 09-05 fill shape.
   Next live SPX500 signal should carry `suggested_lots` ≈ 0.24 at a 12pt
   stop (≈ $29 risk, back under the $40 cap by design). Rollback: unset env
   / prior image `mt4-quarantine-lane-20261027`.
2. **SL-dollar cap (live).** `EA_SYMBOL_RISK_CAP_USD="SPX500:40"`: lots
   clamped so `lots × riskPerLot ≤ $40` (INFO-logged, clamp-not-reject).
   Binds only if balance grows past ~$8k at current SLs.
3. **Same-direction cooldown (live).** `EA_LOSS_COOLDOWN="SPX500:2h"`:
   OPEN re-entry blocked within 2h of a CLOSED-at-loss position for that
   symbol+direction (silent skip on ingest path, 409 `COOLDOWN_ACTIVE` on
   manual publish; CLOSE always exempt). Dashboard `KNOWN_MT4_DENIAL_CODES`
   updated same day so the panel badges it.
4. **EA-input alternative REJECTED** (unchanged): unverifiable MQL compile
   from here + terminal-PC watcher risk for the same effect as the env knob.
5. **Deliberately NOT on `/api/v1/config`**: the
   `TestServedConfigKeysMatchEA` guard pins that key set to exactly what the
   EA parses — new keys would fail it. Knobs verify via pod env +
   `suggested_lots` + pod logs.

## Backtest queue (M4 gates apply — nothing ships without passing)

Stage-1 session triage done 2026-10-28 (live pine, real data):
shock-week 0930–1600 ET lifts PF 0.58 → 0.69 (N=136, still < 1.0, single
regime — signal only, not promotion-grade); live config starves on calm
real data (N=1 over 2 weeks, matches live starvation gaps). Next: Stage 3
6-week multi-regime before any live session change. Full:
upstream `memory/backtest/SPX500/session-filter-stage1-2026-10-28.md`.
Remaining: TP1-partial + runner exits (exit asymmetry), zone re-entry rule
(chop). Note: every SPX500 variant has FAILED G1 so far —
this lane earns its way or stays out. MFE/MAE on banked winners vs TP
needs a per-trade-dump driver (generic runner prints summary only).

## Verification queries (dashboard pod, no secrets leave the pod)

Signals+positions join, R summary, spec check — see session notes
2026-10-28 (kubectl exec deploy/trading-dashboard node one-liners against
signal-api with pod-side `SIGNAL_API_KEY`).
