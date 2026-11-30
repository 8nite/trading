---
title: BTCUSD learn mode 2026-09-30 — funnel relaxed for flow over selectivity
date_modified: 2026-10-01
tags: [btcusd, learn-mode, configmap, starvation, deployment]
status: deployed-partially-verified
related: [[usdindex-learn-mode-2026-09-30]], [[btcusd-config-regression-fix-2026-06-25]]
---

# BTCUSD learn mode — 2026-09-30 (nightly)

## Directive

User 2026-09-30: trade volume beats silence for learning — "better to make loss
trades rather nothing at all". Standing rule until revoked: prefer flow (even small
losses) over starvation. Risk gate + lot caps stay ON; never loosened.

## Trigger

- Last BTCUSD signal 2026-09-23 (7d starved; all 3 that day CONSUMED).
- Engine scans every ~30s on H1: `zones=8 breakouts=24 signals_generated=15`
  but ingest `signals_generated=0 published=0`, all skip counters 0 → candidates
  die in the uncounted confirmation/TP path (same signature DX had pre-loosen).
- Dashboard `mt4-symbol-starvation` warning (7d). Registry §mt4: filter-bound
  funnel (br>0/sig=0) → apply `mt4.starvation-loosen` instead of waiting.

## Change (learn-ladder, one deliberate deviation)

`signal-api/strategy/BTCUSD_v2026-05-28-h1.pine` →
`BTCUSD_v2026-09-30-learn.pine` (exactly one file per symbol):

| Param | Was (validated) | Learn | Note |
|---|---|---|---|
| i_confirm_bars | 3 | **3 (KEPT)** | load-bearing per 2026-06-25 sweep (CB=3 beats CB=1); NOT relaxed |
| i_min_signal | 15 (Medium+) | 5 (Weak+) | weak zones allowed |
| i_min_tp_pct | 0.70 | 0.10 | 0.70% ≈ $590 at $84k killed most publish candidates — prime suspect |
| i_min_break_pct | 0.10 | 0.02 | |
| i_cooldown | 3 | 0 | no post-fakeout suppression |
| i_min_consol | 2 | 1 | |
| i_bo_margin | 0.3 | 0.1 | |
| i_min_rr | 1.5 | 1.0 | fallback TP preserved |
| i_trade_long/short | true/true | unchanged | both already ON |

Validated base: N=192, PF=1.24 H1 full-year (kept in comments). Expect WR to
fall — accepted as learning cost per directive.

## Deploy (playbook from [[usdindex-learn-mode-2026-09-30]])

1. Backup: `/tmp/opencode/cm-backup-20260930-nightly.yaml` (490KB) +
   `/tmp/opencode/BTCUSD_v2026-05-28-h1.pine.bak`.
2. New file written locally (7 param edits + LEARN header, diff-verified;
   parens balanced), old file removed (exactly-one rule), README row updated.
3. `kubectl create cm signal-api-strategy --from-file=<dir> --dry-run=client
   -o yaml | kubectl replace -n algotrade -f -` — full-replace deleted the
   absent old key (verified: exactly one `BTCUSD_*.pine` key, no patch-remove
   needed this time).
4. `kubectl rollout restart -n algotrade deploy/signal-api` → rolled clean,
   new pod 1/1 Running 0 restarts.

## Verification (same night)

- healthz: `status ok`, `strategies.warnings None`, 5 symbols, `stale_symbols=[]`,
  risk gate ACTIVE/enabled.
- BTC scan post-swap: `breakouts 24→56`, `signals_generated 15→38` (funnel
  widened ~2.4× on the first cycles). Zero ERROR/FATAL log lines.
- Publish needs H1 closes: nothing offerable yet (`found=false`), expected.
- Watch: new BTC signals within 7d (else re-tighten or investigate publish path).

## Gotcha (do not rediscover)

- `kubectl replace` without `-n algotrade` targets `default` namespace and
  fails NotFound — always pass `-n`.
- Full-replace (not apply) is what removes a renamed key; apply leaves the
  old key behind (DX 11:00 incident today).

## Rollback

Restore `/tmp/opencode/BTCUSD_v2026-05-28-h1.pine.bak` to
`signal-api/strategy/BTCUSD_v2026-05-28-h1.pine`, delete the learn file,
`kubectl create cm ... | kubectl replace -n algotrade -f -`, rollout restart.
(CM yaml backup also at `/tmp/opencode/cm-backup-20260930-nightly.yaml`.)

## Review

30d (2026-10-30): if WR collapses with no learning value, re-tighten min_tp
first (smallest rung back — it was the prime suspect), then min_signal. CB=3
is never touched without a new sweep.
