---
title: WTI direction flip 2026-10-14 — shorts-only to longs-only (live, user-directed)
date_modified: 2026-10-14
tags: [wti, direction-flip, configmap, deployment, live]
status: deployed-validating
related: [btcusd-learn-mode-2026-09-30, usdindex-learn-mode-2026-09-30, daily-monitor-2026-10-27]
---

# WTI flip longs-only — 2026-10-14 (live per user directive "Flip live now")

## Trigger

Last-20 WTI CLOSED (all SHORT, per `/api/v1/positions` 2026-10-14):
WR 10% (2/20), net -$770.68, PF 0.30, avg win +$161.57 / avg loss -$60.77.
TP dist/lot 1.617 vs SL 0.608 (RR ~2.66). Naive negation ≈ +$770 / 90% / PF 3.38.
All 20 SHORT into a rising tape. Feed 100% synthetic since Aug (single-regime caveat stated, user accepted).

## Change (direction only, no param changes)

`signal-api/strategy/WTI_v2026-08-14-overlap-session.pine` →
`WTI_v2026-10-14-flip-long.pine` (exactly-one rule kept):
`i_trade_long` false→**true**, `i_trade_short` true→**false**.
Session 0300-1100 ET, min_sl 600, TP 0.25%, RR 2.5, all filters kept.
README Active Strategies WTI row updated (was stale: named the 05-28 file).

## Deploy

1. Backup: `/tmp/opencode/cm-backup-pre-wti-flip-20261014.yaml` + `/tmp/opencode/WTI_v2026-08-14-overlap-session.pine.bak`.
2. Full-replace: `kubectl create cm signal-api-strategy --from-file=<dir> --dry-run=client -o yaml | kubectl replace -n algotrade -f -` → exactly one `WTI_*.pine` key.
3. `kubectl rollout restart -n algotrade deploy/signal-api` → rolled clean.

## Verification (same session)

- healthz: `status ok`, 5 symbols, `warnings None`, risk gate ACTIVE/enabled.
- Store intact post-restart: signals_total 672 (no wipe; pod had already recycled 21h prior, Oct-08 do-not-restart order stale).

## Gotcha

- Pod age was 21h at flip time — the Oct-08 "DO NOT restart (RAM-only)" order had expired via natural recycle. Always check pod age + signals_total before honoring a stale restart blocker.

## Review / rollback

- Live tally 2026-10-27: 5/9 closed LONGs green, net +478.40 (10-26: 5/8 +542.25 after WTI +151.90 close; 10-27: WTI -63.85 close → 5/9 +478.40 — see [[daily-monitor-2026-10-27]]). Still above revert bar (WR 56% ≥ 40%, net > 0).
- Review after 20 closed LONGS (≈2-3 weeks at current pace): if WR < 40% or net < 0, re-tighten or revert — flip thesis (uptrend persistence) failed.
- Rollback: restore `/tmp/opencode/WTI_v2026-08-14-overlap-session.pine.bak` to `signal-api/strategy/`, delete flip file, full-replace CM, rollout restart.
