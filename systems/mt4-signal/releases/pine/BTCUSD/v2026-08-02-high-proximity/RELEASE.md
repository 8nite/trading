# v2026-08-02-high-proximity — BTCUSD research (REJECTED — zero variance, structural)

**Status: REJECTED.** Complete no-op at every threshold on both original and shifted windows.
The metric has **zero variance** across zone-breakout entries — closes are at recent extremes
*by construction*. This was the 7th and final BTC experiment; it completes the structural theorem.

## Results

| prox_max | Original window PF | Shifted window PF |
|---|---|---|
| baseline (off) | 1.130 | 1.180 |
| 0.5% | 1.130 | — |
| 1.0% | 1.130 | 1.180 |
| 2.0% | 1.130 | 1.180 |
| 4.0% | 1.130 | — |

Identical to baseline everywhere. Zero trades blocked at any threshold.

## Why (the structural reason)

Zone-breakout entries fire when `close > zone_hi` (long) or `close < zone_lo` (short). The zone
is built from the recent N-bar range. So breaking the zone puts close at/near the N-bar extreme
**by construction** — the high-proximity condition is always satisfied. No variance → no
discriminating power. **Same failure mode as IBS** (Module C, which was also ~0 for all entries
because breakouts close near the breakout extreme).

## THE STRUCTURAL THEOREM (the session's final BTC conclusion)

For a zone-breakout strategy, a filter/sizing signal can discriminate ONLY if it measures a
property **not determined by the entry mechanic itself**. Across 7 experiments:

| Signal class | Example | Result | Structural reason |
|---|---|---|---|
| Entry-bar position | IBS, high-proximity | **NO-OP** | Forced to extremes by breakout → zero variance |
| Entry-bar strength | velocity, body/range | **FAIL** | Anti-correlated (strong breakouts get faded) |
| External regime/sentiment | vol-regime, funding | **FAIL** | Removes profitable momentum trades |
| Linear per-trade sizing | ATR-sizing, velocity-sizing | **FAIL** | Scale-invariant (PF = Σ(signal·win)/Σ(signal·loss)) |
| Exit change | time-exit | **ARTIFACT** | Window-boundary-dependent; no shifted-window replication |

**Implication: BTCUSD H1 zone-breakout is at its efficient frontier for the current entry+exit
logic.** The ONLY theoretically-remaining lever is **consolidation-FORMATION properties**
(tightness/ATR during zone build, boundary touch count) — signals measuring the zone's *creation*,
not the breakout bar. These require modifying the zone-detection loop (deeper change, untested).

## Do NOT pursue on BTCUSD (exhaustively closed)
- Any filter measuring the breakout bar's position or strength (no-op or anti-correlated).
- Any external-state regime/sentiment filter (removes profitable momentum trades).
- Any linear per-trade sizing rule (scale-invariant theorem).
- Single-window exit-logic claims without shifted-window validation.

## What COULD still work (different research mode, untested)
- Consolidation-formation signals: pre-breakout ATR, zone touch-count, zone-age-with-retests.
  Requires zone-detection-loop changes (not a drop-in filter). Higher effort.
- Multi-timeframe confirmation (H1 breakout aligned with H4/D1 structure).
- Different entry paradigm entirely (not zone-breakout).
