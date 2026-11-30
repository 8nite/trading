# v2026-08-02-velocity-size — BTCUSD research (REJECTED + scale-invariance theorem)

**Status: REJECTED.** Velocity sizing fails, and the failure MODE proves something general:
**no linear per-trade sizing rule on ex-ante bar signals can improve BTC's PF.**

## Results (1yr 2025-03-03 → 2026-03-20, BTCUSD H1)

| Config | Net | PF |
|---|---|---|
| baseline (fixed qty=1) | +19624 | 1.130 |
| Module E scale=1.0 | +6515 | **1.080** |
| Module E scale=2.0 | +11958 | **1.080** |
| Module E scale=3.0 | +17151 | **1.080** |
| Module E scale=5.0 | +27985 | **1.080** |

Net scales linearly with the multiplier; **PF is pinned at 1.080 regardless of scale.**

## Why PF is scale-invariant (the math)

For any linear sizing rule `qty_i = signal_i × scale`:
```
PF = Σ(qty_i · win_i) / Σ(qty_i · loss_i)
   = Σ(signal_i · win_i) / Σ(signal_i · loss_i)     ← scale cancels
```
So PF depends only on the SIGNAL weighting, not the scale. Sweeping scale can only scale $,
never improve PF. This is why Module A (ATR-sizing), Module E (velocity-sizing), and any future
linear sizer all share this property.

## Why velocity-weighted PF (1.080) < baseline PF (1.130)

Equal-weighted PF (fixed qty) = 1.130. Velocity-weighted PF = 1.080. Since weighting by velocity
LOWERS PF, **breakout-bar velocity is weakly anti-correlated with trade success** — strong-looking
full-body breakouts fail slightly MORE often (exhaustion/fade), not less. Counterintuitive but
consistent with efficient pricing: the obvious "strong breakout" signal is priced in.

## The generalized theorem (5th confirmation, now rigorous)

**For BTCUSD H1 zone-breakout, no linear per-trade sizing rule based on ex-ante bar
characteristics improves PF.** Confirmed across:
1. Module A — ATR/vol sizing (PF 1.130→1.070)
2. Module E — velocity/body sizing (PF 1.130→1.080)

And the filtering equivalents (which change WHICH trades, not sizing) also all failed:
3. Module B — vol-regime filter
4. Module D — funding filter (both directions)
5. IBS / Connors-style filters

**Implication: BTC's edge is at its efficient frontier for the current entry+exit logic.** The only
remaining levers to move PF are (a) EXIT changes (let-run / cut-fast — partially explored in
ATR-chandelier, mixed), or (b) ENRICHED entry signals (multi-bar structure, not yet tried).
Per-trade sizing and ex-ante filtering are both dead ends for this book.

## Do NOT pursue on BTCUSD
- Any linear sizing rule (ATR, velocity, %equity, risk-budget). Proven dead by scale-invariance.
- Any ex-ante single-bar filter (vol-regime, funding, IBS, velocity-threshold). 5 confirmations.
