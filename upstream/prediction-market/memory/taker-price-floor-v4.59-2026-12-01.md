---
title: Taker price floor v4.59 — stop the longshot bleed
date_modified: 2026-12-01
tags: [polymarket, strategy, paper-trading, ev, price-floor, k8s, deploy]
status: active
related: [INDEX, unified-parity-v4.56-v4.57-2026-11-29, pilot-recon-retention-2026-12-01, real-money-pilot-checklist-2026-09-30, live-halt-and-resume-plan-2026-10-25]
---

# Taker price floor (`v4.59-taker-floor`) — 2026-12-01

## Diagnosis (post-v4.57 honest regime)

Attribution over the 2.7 days after `v4.57-twap-parity` (cash-truth: fills +
tape `SETTLE credited=$`, 2,057 windows, −$3,280 matches the equity delta
−$3,332 to the dollar):

| Cut | Result |
|---|---|
| Entry price 0-9¢ | **−9.99¢/share** |
| Entry price 10-19¢ | **−9.61¢/share** |
| Entry price 20-29¢ | **−4.7 to −6.5¢/share** |
| Entry price 30-39¢ | −2.3¢/share |
| Entry price 40-44¢ | −0.6¢/share |
| Entry price **45-49¢** | **+2.64¢/share** |
| Entry price 50-54¢ | +0.12¢/share |
| Settlement source | gamma −$1,832 / fallback −$1,467 (both lose; not the cause) |
| Exit vs hold | exits ≈ flat, held inventory is the drag |

The relationship is monotone in **both** regimes (14d pre-fix: 10¢ +0.26¢ →
40¢ +8.30¢ → 45¢+ +6.65¢), so it is a structural favorite-longshot bias, not
a 3-day artifact. The model's claimed edge (10-24¢ on those tickets) is
overconfident: cheap contracts are systematically overpaid. Fees (V2,
~1.5-1.7¢/share) then finish them off.

Counterfactual on the same 2.7 days: floor 0 → **−$3,272**; floor 30¢ →
−$529; floor 40¢ → **+$122**; floor 45¢ → **+$190**.

## Fix (one knob, one gate)

- `ENGINE_TAKER_MIN_PRICE_CENTS` (new, default `0` = legacy): micro-bets
  below the floor are skipped with a `technique: "price_floor"` INFO tape row
  (symmetric to the existing `price_cap` row). Applies to the baseline AND
  the MiroFish-adjusted candidate (both go through
  `_microbet_block_reason`).
- `engine/config.py`: alias + documented key (so `debug/set-config` works).
- `engine/strategy.py`: `TAKER_MIN_PRICE_CENTS` default, `taker_min_price`
  property (override seam), `price_floor` block reason + tape row.
- `tests/test_strategy.py::test_taker_blocked_below_price_floor` (floor blocks
  the 22¢ longshot with a tape row; floor off still trades). Full suite
  **690 passed**.
- `k8s/polymarket.yaml`: `ENGINE_TAKER_MIN_PRICE_CENTS="45"`, image pins
  bumped (both containers) to `v4.59-taker-floor`.

## Deploy

- Image `registry.nexvision.cc/8nite/prediction-market:v4.59-taker-floor`
  (`sha256:5a034d28…`), applied 2026-12-01T20:30Z, Recreate.
- New Gate-1 anchor `2026-12-01T20:30:30Z` (`polymarket-55b9fb565d-gvpkv`,
  0 restarts, 8/8 threads, `last_tick_error: null`).
- Live flags untouched: `ENGINE_LIVE_TRADING_ENABLED=0`,
  `ENGINE_LIVE_AUTO_PILOT=0`, wallet $187.46, standing halt still set.
- Verify: `printenv ENGINE_TAKER_MIN_PRICE_CENTS` → `45`; tape shows
  `micro-bet skipped @29c < floor 45c (edge 23.7c)` within 90s; no sub-45
  BUY fills.

## What this does and does not fix

- **Stops the bleed**: expected ~−$1.2k/day → roughly break-even to +$70/day
  on the 2.7d replay. Volume drops ~88% (≈800 bets/day at 5 shares).
- **Does not create edge**: the remaining 45-60¢ band is thin (+1.7¢/share;
  higher in the pre-fix epoch). A real edge (maker entries = zero fee, or a
  better fair model) is still required before live.
- Settlement still falls back to spot TWAP on ~43% of windows — it pollutes
  P&L but is not the loss driver (both subsets lose).
- Watch: if the 45-60¢ band prints negative over the next 3-7 days, revert
  the floor to 0 and treat directional micro-bets as having no edge.

## Early live observation (first 20 min after 20:30Z)

- 473-500 `price_floor` skips, concentrated at 1-12¢ (the worst buckets).
- 2 fills, both legal (47¢, 48¢); no sub-floor BUY.
- Fill rate ≈ 12% of the old flow (as predicted by the 12% share share ≥45¢);
  expected daily volume ~800-4,000 shares depending on volatility.
- Health green (8/8 threads, p95 ~600ms), live flags still 0/0, halt intact.

