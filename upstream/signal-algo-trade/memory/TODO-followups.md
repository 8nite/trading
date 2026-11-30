---
title: "TODO / followups — open items from 2026-08-02 session"
date_modified: 2026-08-02
tags: [todo, followup, backlog, tracking, reminders]
status: active
related:
  - "[[deployment-2026-08-02-btc-strong-zones]]"
  - "[[vol-target-and-regime-filter-2026-08-02]]"
  - "[[practitioner-techniques-2026-08-02]]"
  - "[[backtest-robustness-guide]]"
  - "[[LATEST-SUMMARY]]"
---

# TODO / followups — open items

Prioritized by readiness. Tick when done; do not silently delete.

## A. Ready when trigger hits (no work until then)

### A1. Promote DX Module B (vol-regime) — ★ highest-value pending
- **Trigger:** ~1 month of fresh DX H1 data collected (or live DX PF re-confirmed ≥ 1.20).
- **Action:** copy `releases/pine/DXUSD/v2026-08-02-voltarget-regime/` → new dated release;
  flip `i_use_vol_regime` default `false → true`; bump ConfigMap key `USDINDEX_v2026-06-27-h1.pine`
  → `USDINDEX_v2026-09-XX-volregime.pine`; deploy via the corrected replace-from-dir method.
- **Why:** PF 1.20→1.27 on full year (filtered 6 false breakouts), validated on the only available
  year. Can't true-holdout now (full year used); needs fresh data to confirm.
- **Context:** [[vol-target-and-regime-filter-2026-08-02]], runs 149-151.

### A2. WTI Module B re-test
- **Trigger:** WTI M1 history extends beyond the current 4 months (need ≥ 8-12mo for power).
- **Action:** re-run `WTI_v2026-08-02-voltarget-regime` Module B at z>2.0 on the extended window.
- **Why:** inconclusive now (z>2.0 never triggered in the narrow window; same chop-bleed structure
  as DX where it won). Worth re-testing once data allows.
- **Context:** runs 152-154.

## B. Watch items (passive — monitor, act only if degraded)

### B1. BTC strong-zones post-deploy validation — ✅ ROLLED BACK 2026-08-11
- **Outcome:** strong-zones never validated live (0 signals in 9 days at i_min_signal=80,
  then 0 in 5 more days at the 08-05 hand-edit =50). B1 rollback trigger ("cadence drops
  below operational") met. Rolled back to `v2026-05-28-h1` (i_min_signal=15).
- **Open caveat:** rollback unblocks signal GENERATION but CONSUMPTION remains capped by
  the H1/M1 poll mismatch — EA polls `timeframe=M1` for BTCUSD; server filters H1 signals
  out of M1 polls (`file_store.go:623`). EA broker-push required to finish the fix.
- **Do NOT re-promote strong-zones** without recalibrating i_min_signal to actual live
  zone-strength distribution. Backtest PF lift was never observed live.
- **Context:** [[deployment-2026-08-11-btcusd-rollback]], [[deployment-2026-08-02-btc-strong-zones]].

## C. Deploy hygiene (do at next deploy cycle)

### C1. Add ConfigMap checksum annotation to signal-api Deployment
- **Action:** add `checksum/config: <sha of configmap>` annotation to the pod template, updated on
  each CM change (or use a reloader). Makes ConfigMap updates auto-restart the pod.
- **Why:** the 2026-08-02 deploy near-miss (manual restart needed; partial-manifest `kubectl apply`
  dropped instruments). Auto-restart removes the manual step + the "is the pod reading the new
  config?" ambiguity.
- **Context:** [[deployment-2026-08-02-btc-strong-zones]] "Deploy gotcha".

### C2. Remove SPX500 cruft key from ConfigMap
- **Action:** `kubectl create cm signal-api-strategy --from-file=<dir-without-SPX> | kubectl replace -f -`.
- **Why:** SPX500 file still in CM but excluded from `INSTRUMENTS` env — dead weight, no release
  archive, the exact drift that caused the 7/29 collector-400 issue. User declined earlier;
  re-confirm before removing.
- **Context:** [[spx500-collector-400-fix-2026-07-29]].

## D. Research backlog (untested levers — higher effort)

### D1. Consolidation-formation research mode (the last BTC lever)
- **Action:** modify the zone-detection loop to expose new formation signals: **zone touch-count**
  (how many times price tested the boundary before breaking) and **pre-breakout ATR/tightness**
  (per-bar volatility during the zone's formation). Backtest as filters/sizers with shifted-window
  validation from the start.
- **Why:** the structural theorem ([[vol-target-and-regime-filter-2026-08-02]]) says only formation
  properties can discriminate BTC breakout quality. `i_min_signal` (zone strength) was the first
  formation win — these are the next candidates in the same class.
- **Effort:** ~half-day+ (zone-detection loop change, not a drop-in filter).
- **Pre-flight:** before sweep, verify the candidate signal has VARIANCE across entries (the lesson
  from IBS/high-prox/zone-width — all zero-variance no-ops).

### D2. Multi-timeframe confirmation
- **Action:** require H1 breakout to align with H4/D1 structure (e.g. H1 long only when H4 close >
  H4 SMA). Untested.
- **Why:** structural entry enrichment (not single-bar). The strategy currently runs single-TF.

### D3. Funding pipeline reuse (built, unused)
- **Action:** the funding sidefeed (interpreter `funding` built-in + `run-funding-backtest.mjs` +
  BTC dataset) is reusable for any book where funding might carry signal.
- **Why:** BTC rejected it (momentum book). A future mean-reverting crypto book could use it. Keep
  the pipeline; revisit only if such a book appears.
- **Context:** [[practitioner-techniques-2026-08-02]] §C1.

## E. Methodology already codified (reference, not action)

- **Scale-invariance theorem:** no linear per-trade sizing rule improves PF ([[vol-target-and-regime-filter-2026-08-02]]).
- **Shifted-window replication check:** in [[backtest-robustness-guide]] §4 (catastrophic veto if
  effect vanishes on shifted window).
- **Structural theorem (BTC):** single-bar + external-state signals exhaustively closed (7 experiments).
- **ConfigMap deploy method:** use `kubectl replace` from canonical dir, not `kubectl apply` partial.
