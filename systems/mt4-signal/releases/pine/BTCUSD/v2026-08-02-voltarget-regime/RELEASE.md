# v2026-08-02-voltarget-regime — BTCUSD research (REJECTED on BTCUSD)

**Status: REJECTED for BTCUSD.** Both modules degrade PF on the 1yr window and cannot
salvage the April shock gate. Archived as a negative-result reference. Modules may still
help the other books (WTI/DX/XAU) — see `memory/vol-target-and-regime-filter-2026-08-02.md`.

## What this candidate is

Copy of live `BTCUSD_v2026-05-28-h1.pine` + two independently-toggleable modules (GRP8),
both OFF by default (= byte-identical behavior to baseline when toggled off). Built from
the awesome-systematic-trading review (Moskowitz TSMOM; Carver *Systematic Trading*).

- **Module A — Vol-Target Sizing** (`i_use_vol_target`): `qty = clamp(equity × risk% / ATR, min, max)`.
  Replaces fixed qty=1. TSMOM core mechanic; stabilizes risk across regimes.
- **Module B — Vol-Regime Filter** (`i_use_vol_regime`): blocks new entries when
  `ATR-z > threshold` (ATR vs its own N-bar mean, in stdevs). Standard trend-bleed-in-chop fix.

## Results (1yr window 2025-03-03 → 2026-03-20, BTCUSD H1)

| Config | Trades | WR | Net | PF | vs baseline |
|---|---|---|---|---|---|
| Baseline (both OFF) | 257 | 39.3% | +19624 | 1.130 | — (matches live) |
| Module A (risk=0.5%) | 257 | 39.3% | +9769 | 1.070 | FAIL — net halved |
| Module B (z>2.0) | 249 | 38.1% | +3414 | 1.020 | FAIL — net −83% |

April shock gate (2025-04-01 → 2025-04-30): Module B fails across full z sweep
(z=2.0→PF0.37, z=1.0→PF0.42, z=0.5→PF0.32). Baseline April PF=0.49. The filter cannot
discriminate good vs bad trades *within* the shock month.

## Why it failed on BTCUSD (the real signal)

BTCUSD's S&R-zone-breakout edge is inherently **turbulence-loving**:
- Module A sizes *down* in high-vol periods — but BTC's best trades ARE the high-vol breakouts. Dilutive.
- Module B *blocks* turbulent-regime entries — but those 8 blocked trades carried the entire year. Backwards.

The classic trend-following doctrine (vol-target to stabilize, regime-filter to avoid chop)
is correct for chop-bleed books, **backwards for momentum/turbulence books**. BTCUSD H1 here
is the latter. This is consistent with the guide §9 addendum: "BTC regime: longs carry Q1,
shorts rest of year" — a directional/momentum structure, not a mean-reverting one.

## Do NOT tune to force a win

Per robustness guide §5.4: a param that wins only at one gate window = overfit. Here the
modules don't win on ANY window for BTCUSD. Tuning risk% or z-threshold would be curve-fitting
a negative result. Archived as-is.

## Roll-forward candidates

The modules are book-agnostic Pine code. The edge structure differs by book:
- **WTI shorts / DX shorts** — mean-reverting shorts; classic chop-bleed candidates. Module B may help HERE.
- **XAUUSD M1 breakout** — momentum-like BTC; Module A likely also dilutive, Module B uncertain.

Test plan: port this candidate's GRP8 block to WTI and DX release dirs, run same 1yr + gate.
