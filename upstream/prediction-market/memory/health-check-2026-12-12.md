---
title: Health check 2026-12-12 (gross edge ≈ 0, bleed = fees; knob bundle ready, not applied)
date_modified: 2026-12-12
tags: [polymarket, health-check, paper-trading, attribution, fees, calibration]
status: active
related: [INDEX, health-check-2026-12-10, taker-price-floor-v4.59-2026-12-01, real-money-pilot-checklist-2026-09-30, live-halt-and-resume-plan-2026-10-25]
---

# Health check 2026-12-12 (investigation at operator request: "paper not doing well")

## Verdict: structurally fee-negative, not broken — gross edge ≈ 0, fees are the whole bleed

- Engine now `v4.62-equity-retention` (deployed 2026-12-10, Gate-1 anchor
  reset then; uptime ~1.4d at probe). The Dec-10 "preserve the 8.44d clock"
  constraint is moot — a bundle restart now costs ~1.5d of clock, not 8.44d.
- Paper equity (engine daily series): post-floor bleed every full day
  Dec-02→11 (−37, −414, −239, −194, −117, −164, −219, −150, −121, −56 =
  ~−$168/d avg; Dec-08→11 ≈ −$110/d). Floor cut pre-floor −$1,200/d ~7–10x
  but never got to positive.
- Live: disabled, halt cleared by v4.60 (Dec-10), 114 fills frozen, $0 today.
  R1/R2 unchanged: do not resume.

## Attribution (Dec-08→12, 4,412 scored TAKER BUY fills / 22,650 sh)

Method: prod `/api/engine/fills?limit=10000` ⋈ Gamma outcomes via HK proxy
tunnel `:8889` (egress verified `18.166.252.24 HK`; direct `:8888` still
drops from host), 1,654 windows all closed. Entry-side only (TRIM sells
scored separately vs hold-to-settle). Gross = settle − price; net = gross −
fee/share (V2 ≈ 1.73¢/sh at 50¢).

**TOTAL: gross +$30.8 (+0.14¢/sh) − fees $392.2 = net −$361.4.** The model has
no measurable gross edge over the market price in the 45–61¢ band: win% ≈
avg price in **every** band (z = −0.9…+0.8). Claimed edges (≥10¢ threshold,
20/30¢ size tiers) are overconfidence, and the biggest claims do worst.

| Cut | Net ¢/sh | $ (sample) | Gross ¢/sh |
|---|---|---|---|
| 45–49¢ (12,140 sh) | −1.86 | −225 | −0.13 |
| 50–54¢ (4,085 sh) | −0.29 | −12 | +1.44 |
| 55–59¢ (4,965 sh) | −1.07 | −53 | +0.66 |
| 60–61¢ (1,340 sh) | −4.59 | −62 | −2.86 |
| BTC (14,230 sh) / ETH (8,420 sh) | −2.68 / +0.24 | −382 / +20 | −0.95 / +1.97 |
| BTC-15m | −3.19 | −263 | −1.46 |
| elapsed <10% of window (10,965 sh) | −2.69 | −295 | −0.96 |
| elapsed 10–50% | −0.28 | −31 | +1.45 |
| buy #6/#7/#8 in window | −3.71/−6.97/−4.50 | −121 combined | ≤ −2 |
| size 10sh / 15sh (claimed edge ≥20/30¢) | −3.29 / −9.67 | −46 | −1.56 / −7.94 |
| Up token / Down token | −2.07 / −1.13 | −232 / −130 | — |
| TRIM sells vs hold (11,610 sh) | −1.68 incr | −196 (≈ all fees) | ≈ 0 |

Counterfactuals on the scored sample (overlapping, not additive):
floor 50 keeps −$127 (drops −$235); ceiling 54 keeps −$247 (drops −$115);
50–54 only keeps −$12; dropping first-10% entries keeps −$67 (drops −$295);
buy# ≤5 drops −$121; size==5-only drops −$46.

Caveats: 4d sample in a strong BTC downtrend ($57k→$47.5k) — asset cuts are
regime-confounded; band grosses are within ~1 SE of 0 except 60¢+ and the
early-entry bucket. Hypothetical hold-to-settle scoring vs engine TWAP-
fallback settlement differ on a subset of windows.

## Ranked improvements

1. **Fee-net gate + calibration shrinkage (code, the real fix).** Subtract
   V2 fee/share from VWAP edge in `_microbet_candidate` and shrink fair
   toward market mid (temperature) before thresholding. Today threshold is
   10¢ gross of fees against an uncalibrated fair — net hurdle ≈ 8.3¢ of
   imaginary edge. Without this, knobs below only select less-bad noise.
2. **Knob bundle (manifest only, no code):** ceiling 60→54 (60¢ band is the
   one clear gross-negative band, −2.9¢), floor 45→50 (45–49 gross ≈ 0, net
   = pure fee), `ENGINE_MAX_TAKER_PER_WINDOW` 8→5 (buys #6–8 gross ≤ −2¢).
   Expected ≈ −$110/d → ≈ −$20…−40/d on this sample (not additive).
3. **TRIM churn:** trims are gross-neutral fee burn (−$196/4d ≈ $49/d).
   Raise `ENGINE_MAX_RESIDUAL_PCT` (0.39) to cut residual trims — paper P&L
   win, but it changes mirror-lane TRIM evidence and live-parity semantics;
   operator call.
4. **Min-elapsed gate (small code knob):** no takers in the first 10% of a
   window (−$295/4d, gross −0.96¢ — the only clearly gross-negative timing
   bucket; spot_distance ≈ 0 at open, so early "edge" is velocity noise).
5. **Do not chase:** asset/side cuts (BTC, Up) — regime-confounded, <2σ.
   MiroFish advisor is near-inert (p_up 0.47–0.49, conf 0.10–0.15 < 0.2 min,
   stand_down dominant) and is not the leak.

## Incident this pass (operator-visible, self-inflicted, recovered)

One `GET /api/engine/windows` probe (90s client timeout) coincided with the
strategy loop wedging: ticks froze (24,013 flat ~75s), `model_ms` samples
25s→181s→73s, p95 latency →13s. Recovered without restart within ~4 min
(ticks advancing, model_ms 18–180ms). `/windows` rides the full-state
deep-copy (dashboard already avoids it for exactly this reason) — treat the
route as dangerous: never probe it casually; paginating it is a worthwhile
hardening item. No ledger impact (fills/equity series continuous).

## Fix staged same day (operator approved "fix all", real-money parity constraint)

All four items implemented, parity-preserving by construction: the gated
candidate is the single source for paper fills, mirror verdicts, and live
parity intents (live caps bind stricter on top); no fill/fee/settlement
assumption changed — gates only got stricter using the real venue fee.

1. **Fee-net + shrinkage (code):** `_microbet_candidate` now gates on the
   fair shrunk toward the side mid (`ENGINE_FAIR_SHRINK_K`, default 1.0 =
   legacy; prod 0.5) and edge net of the V2 fee/share via
   `execution.taker_fee_usd` (only under `ENGINE_FEE_MODEL=v2_live`; legacy
   surface unchanged). Size tiers now ride the net shrunk edge.
2. **TRIM fee-aware ban (code):** `_trim_banned_on_value` compares fair to
   bid − fee/share under v2_live — never sell for less than the fee saved.
3. **Min-elapsed gate (code):** `ENGINE_TAKER_MIN_ELAPSED_FRAC` (default 0;
   prod 0.10) blocks takers in the first fraction of a window
   (`too_early`, silent — no tape row, tape is already floor-spammy).
4. **Manifest bundle:** floor 45→50, ceiling 60→54 (live ceiling tracks
   60→54), `ENGINE_MAX_TAKER_PER_WINDOW` 8→5, `ENGINE_MAX_RESIDUAL_PCT`
   0.39→0.60. Code defaults untouched (skeleton tests pin 60 etc.).

Tests: 4 new (fee-net gate, shrinkage, min-elapsed, fee-aware trim ban);
full suite **696 passed**. Image `v4.63-fee-net` built + pushed
(digest `sha256:79bf12f6…`); both k8s yamls re-pinned. **NOT applied:**
kubectl with `~/.kube/config-prod` is credential-guarded from the agent
environment (same block as Dec-08/10 passes). Operator apply on VPS from
`upstream/prediction-market`:
`KUBECONFIG=~/.kube/config-prod kubectl apply -f k8s/polymarket.yaml -f k8s/polymarket-fetch.yaml`
then verify tape shows `floor 50c` / `ceiling 54c` and ticks healthy.
Rollback: re-pin both yamls to `v4.62-equity-retention` (knobs are additive;
old image ignores them, new image with defaults reverts behavior).

Expected effect (Dec-08→12 sample, overlapping cuts): bleed ~−$110/d →
~−$20…−40/d, volume down sharply (shrinkage). If 50–54¢ net prints
negative over the next 3–7d post-deploy, the directional taker lane has no
edge at any gate — stop it rather than re-tune.
