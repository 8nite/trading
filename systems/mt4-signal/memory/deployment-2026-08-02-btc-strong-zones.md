---
title: "Deployment 2026-08-02 — BTCUSD i_min_signal 15→80 (strong-zones)"
date_modified: 2026-08-02
tags: [deployment, btcusd, promotion, formation-property, configmap]
related:
  - "[[vol-target-and-regime-filter-2026-08-02]]"
  - "[[backtest-robustness-guide]]"
  - "[[deployment-2026-07-20]]"
---

# Deployment 2026-08-02 — BTCUSD strong-zones (i_min_signal 15→80)

**What shipped:** BTCUSD strategy default `i_min_signal` 15 → 80 (require stronger consolidation
zones before trading their breakouts). First BTC promotion from the formation-property research.

**ConfigMap:** `signal-api-strategy` (ns algotrade) — old key `BTCUSD_v2026-05-28-h1.pine`
REPLACED by `BTCUSD_v2026-08-02-strong-zones.pine`. Pod rolled: `signal-api-5cbb49d768-sht2q`
(started 2026-08-03T01:33:44Z).

## Why (the research basis)

Formation-property signal — the ONLY signal class with genuine variance on BTC zone-breakouts
(see [[vol-target-and-regime-filter-2026-08-02]] §"structural theorem"). 7 prior single-bar /
external-state signals all failed (no-op or anti-correlated). Zone strength discriminates:

| Window | baseline PF | i_min_signal=80 PF | ΔPF |
|---|---|---|---|
| Original 1yr | 1.130 | 1.230 | +0.10 |
| Shifted +1mo | 1.180 | 1.340 | +0.16 |
| Shifted +3mo | 1.240 | 1.360 | +0.12 |
| H2-only | 1.210 | 1.480 | +0.27 |

Passes shifted-window doctrine check (§4) — effect persists AND strengthens on shifted windows
(opposite of the time-exit artifact). Net +44–56%. 214 trades (was 257). April still fails
(known regime issue, all configs lose April).

## Files

- `signal-api/strategy/BTCUSD_v2026-08-02-strong-zones.pine` (live runtime; old file removed)
- `releases/pine/BTCUSD/v2026-08-02-strong-zones/tradingview-script.pine` (immutable archive,
  sha256 `ec5a4daeb29d7387cddbfa31ce38e42917efc374f30691e02de0623cdc2e9dc1`)
- Prior `releases/pine/BTCUSD/v2026-05-28-h1/` retained as rollback target.
- ConfigMap backup: `/tmp/opencode/cm-signal-api-strategy-BACKUP-pre-btc-strong-zones.yaml`

## Rollback

`kubectl replace -f <clean manifest from releases/pine/BTCUSD/v2026-05-28-h1/>` (restore old key)
+ rollout restart. Or: copy old release back into `signal-api/strategy/`, regenerate CM from dir,
replace, restart. The old pod config is gone (pod restarted), so rollback = re-deploy the old file.

## Deploy gotcha (DURABLE LESSON — do not repeat)

**`kubectl apply -f <partial-manifest>` on a ConfigMap REPLACES the data map, it does NOT merge
by key.** During this deploy, `kubectl create cm --from-file=<one BTC file> --dry-run=client -o yaml
| kubectl apply -f -` DROPPED the other 5 instruments from the live CM (only BTC remained).

- Cause: `kubectl apply` uses a 3-way strategic merge; keys absent from the applied manifest AND
  absent from the last-applied-configuration annotation are treated as deletions.
- No outage occurred (the old pod kept serving from its in-memory config until the rollout restart,
  which happened AFTER the CM was fixed) — but it was a near-miss.
- **Correct method for CM updates:** generate the FULL manifest from the canonical source dir and
  `kubectl replace` (not apply):
  ```
  kubectl create cm signal-api-strategy -n algotrade --from-file=signal-api/strategy/ --dry-run=client -o yaml \
    | kubectl replace -f -
  ```
- `kubectl replace` on a clean manifest (no resourceVersion) does an unconditional full overwrite —
  reliable, no merge surprises. This is what worked here.
- Add a checksum annotation to the Deployment for future auto-restart on CM change (deferred).

## Watch items (post-deploy)

1. **BTC signal cadence** — expect ~17% fewer signals (214 vs 257 over 1yr ≈ same ratio live).
   If cadence drops BELOW operational (long gaps with no trades), the live regime may favor a
   lower threshold (try 50). Rollback path above.
2. **Signal quality** — live PF should trend toward the backtested 1.23+ (vs prior ~1.13).
   Confirm over 1–2 months of live data.
3. **April-style shock months** — will still lose (regime issue, not param-specific). Do not
   roll back solely on a shock-month loss; check the non-shock months.
