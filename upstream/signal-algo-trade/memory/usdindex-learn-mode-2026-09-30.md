---
title: USDINDEX learn mode 2026-09-30 — funnel relaxed for flow over selectivity
date_modified: 2026-09-30
tags: [usdindex, learn-mode, configmap, starvation, deployment]
status: deployed-unverified
related: [[deployment-2026-06-27]], [[usdindex-h1-validated-2026-06-27]], [[LATEST-SUMMARY]]
---

# USDINDEX learn mode — 2026-09-30

## Directive

User 2026-09-30: trade volume beats silence for learning — "better to make loss
trades rather nothing at all". Standing rule until revoked: prefer flow (even small
losses) over starvation. Risk gate + lot caps stay ON; never loosened.

## Trigger

- Last USDINDEX signal 2026-08-20 (41d starved, EXPIRED unacked). 17 signals lifetime,
  3 fills / 0 wins / -$2.64.
- Engine scans every ~30s on H1: `zones=10 breakouts=7 signals=0 published=0`, all
  skip counters 0 → breakouts die in the uncounted confirmation/TP/direction path.

## Change (one learn-ladder rung, all gates relaxed one step)

`signal-api/strategy/USDINDEX_v2026-06-27-h1.pine` → `USDINDEX_v2026-09-30-learn.pine`
(exactly one file per symbol, per strategy/README.md):

| Param | Was (validated) | Learn | Note |
|---|---|---|---|
| i_confirm_bars | 3 | 1 | single-bar confirm |
| i_min_signal | 15 (Medium+) | 5 (Weak+) | weak zones allowed |
| i_min_tp_pct | 0.30 | 0.10 | |
| i_min_break_pct | 0.05 | 0.02 | |
| i_cooldown | 3 | 0 | no post-fakeout suppression |
| i_min_consol | 2 | 1 | |
| i_bo_margin | 0.3 | 0.1 | |
| i_min_rr | 1.5 | 1.0 | fallback TP preserved (no TP=None) |
| i_trade_long | false | true | 1y L-PF=0.43 bleed accepted as learning cost |

## Deploy (playbook from [[deployment-2026-06-27]])

1. Backup: `/tmp/opencode/cm-backup-20260930.yaml` (6 keys, 248KB)
2. `kubectl create configmap ... --dry-run=client` + `kubectl apply` — NOTE: apply
   does NOT delete absent keys. Old `USDINDEX_v2026-06-27-h1.pine` key persisted and
   caused a `multiple strategy files matched` warning (loader used the learn file,
   alphabetically-last per runtime.go:90). Fixed via explicit
   `kubectl patch --type=json -p='[{"op":"remove","path":"/data/USDINDEX_v2026-06-27-h1.pine"}]'`.
3. `kubectl rollout restart deployment/signal-api -n algotrade` → rolled out clean.
4. Verified: healthz `warnings: None`; USDINDEX scans now `breakouts=47 signals=0`
   (was 7) — funnel widened 6.7×. Signals need H1 closes to confirm; expect flow
   within hours, not minutes.

## Gotcha (do not rediscover)

- ConfigMap swap via `kubectl apply` never removes a renamed key. Always patch-remove
  the old `<SYMBOL>_*.pine` key after a versioned rename, or the loader warning fires
  (and a future loader change could pick the wrong file).

## Rollback

Re-apply `USDINDEX_v2026-06-27-h1.pine` from git HEAD via the same swap
(full-replace + patch-remove learn key) + rollout restart.

## Review

30d (2026-10-30): if longs drag net with no learning value, re-disable longs first
(smallest rung back), then re-tighten CB/min_signal.
