---
date_modified: 2026-10-30
tags: [deployment, spx500, sizing, risk-cap, loss-cooldown, signal-api, sizing-eval]
status: deployed-validating
related: [spx500-gate-override-2026-07-29, mt4-quarantine-lane-2026-10-27, btcusd-learn-mode-2026-09-30]
---

# Deployment: SPX500 sizing halve + risk cap + loss cooldown (2026-10-28)

User directive: keep SPX500 live (no rollback of the 2026-07-29 override),
improve instead. Diagnosis (dashboard-side fill forensics, 37 closed SPX500
positions): the 2026-09-06 tick-value fix moved SPX500 0.07 → ~0.5 lots, so
dollar risk/trade went ~$8 → ~$59 and normal variance tripped the
fixed-dollar gates. Sizing-invariant verdict: PF 0.67, net −2.16R — losing
stretch, not edge death. Dashboard gates re-denominated in R the same day
(see trading-dashboard `memory/spx500-r-gate-and-sizing-2026-10-28.md`).

## Code changes (`signal-api/`)

- `internal/config/config.go`: `SymbolRiskMults` (`EA_SYMBOL_RISK_MULT`),
  `SymbolRiskCapUSD` (`EA_SYMBOL_RISK_CAP_USD`), `LossCooldowns`
  (`EA_LOSS_COOLDOWN`); `SYM:value` grammar, fail-open skips (quarantine
  convention); accessors `SymbolRiskMult` (default 1.0), `RiskCapUSD`,
  `LossCooldown`. Deliberately NOT echoed on `/api/v1/config` — the
  `TestServedConfigKeysMatchEA` guard pins that key set to exactly what the
  EA parses.
- `internal/api/server.go` `computeSuggestedLots`: `riskCap × mult`;
  post-maxLot clamp to `cap/riskPerLot` (INFO-logged, clamp-not-reject).
  New `cooldownActive()` (CLOSE exempt, winners/expired/opposite-direction
  pass) enforced as silent skip on the ingest loop and 409
  `COOLDOWN_ACTIVE` on manual publish (correlation `cooldown_<ts>`).
- `internal/riskgate/codes.go`: `CooldownActive` (dashboard
  `KNOWN_MT4_DENIAL_CODES` updated same day).
- Tests: 4 api (mult halves 0.36→0.18, cap clamps wide-stop to 0.16,
  mult+cap precedence 0.27, 409 denial shape) + 1 helper decision-table test
  + 3 config grammar tests. Full `go test ./...` green (also repaired stale
  `TestLoadDirParsesCurrentBTCStrategyInputs`, which still pinned the
  retired 2026-05-28 BTC file — re-pinned to live `BTCUSD_v2026-09-30-learn`
  values, verified via temp dump test then removed).

## Live config (`signal-api/k8s/deployment.yaml`)

- `EA_SYMBOL_RISK_MULT="SPX500:0.5"` → full stop ≈ $29 (was $59).
- `EA_SYMBOL_RISK_CAP_USD="SPX500:40"` → backstop (binds only if balance
  grows past ~$8k at current SLs).
- `EA_LOSS_COOLDOWN="SPX500:2h"` → kills Oct-02-style same-direction
  triple-stops.
- Image `registry.nexvision.cc/8nite/signal-api:spx500-sizing-20261028`
  (`sha256:7bfb523b…`). Rollout 1/1, pod 0 restarts, store intact
  (726 signals), all 5 strategies, gate ACTIVE, trader healthy.
- NOTE: live deploy carries `RISK_MAX_POSITIONS_PER_SYMBOL=1` applied
  ad-hoc (not in this yaml) — yaml/env drift predates this change.

## Rollback

Clear the three env vars + rollout restart (sizing/cooldown vanish, code
stays inert), or re-pin image to `mt4-quarantine-lane-20261027` and apply.

## Verify on next SPX500 signal

`suggested_lots` ≈ 0.24 at a 12pt stop (was 0.49); pod log
`suggested_lots clamped to per-symbol risk cap` if a wide stop trips the
cap; `signal skipped: loss cooldown active` on chop re-entry. SPX500 has
fired rarely (starvation gaps) — do not force a signal to check.

## Eval progress (sizing-eval window, human-confirmed direction: no rollback, improve)

- 2026-10-29: first SPX close under new sizing — SPX SHORT 10-29 14:11Z
  CONSUMED closed **−$34.00, inside the $40 cap** (prior close −$61.71
  exceeded it). Eval 1/3. `suggested_lots` ≈ 0.24 still unconfirmed.
  See [[ai-team/2026-10-29-main]] (open question on cap semantics:
  realized-loss reading supported) and [[ai-team/2026-10-30-main]].
- 2026-10-30: dashboard R-gate re-denominated sizing-invariant —
  SPX gate now trips at net **−4.8R < −4R over last 20** (was −$200.93
  fixed-dollar). Eval criterion stays 3 closes. Second proposal
  `mt4.spx-sizing-eval-2026-10-30` supersedes the unanswered 10-29 one;
  rollback deliberately NOT re-proposed per user improve-direction.
