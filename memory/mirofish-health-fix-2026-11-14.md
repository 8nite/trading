---
title: MiroFish health fix — eval refresh + direction consistency + tilt commit
date_modified: 2026-11-14
tags: [mirofish, fund-manager, hsi, mt4, wti, evaluation, brier, shadow]
status: active
related: [mirofish-fm-live-pilot-2026-09-08, mirofish-opencode-finish-reason-fix-2026-10-10, mirofish-top-layer-2026-09-09]
---

## Health (verified 2026-11-14 UTC)

- Gateway `172.17.0.1:8488/healthz`: reachable+ready, 31/250 req, no hard-stop.
- Sidecar `mirofish-fm-live:20260908-r6` Up 6d; zep-local 36 graphs; 5m heartbeat ok.
- Crons: FM forecast `FM_MIROFISH_ENABLED=1` + resolver + heartbeat armed; HSI `MIROFISH_ENABLED=0` OFF by design; MT4 context dormant by design.
- Latest run 2026-11-13 ok (12 rounds, T+1 prob_up 0.51 neutral → correctly no hook, bear-only rule `lib/mirofish-top.ts:106-148`).
- `/home/herbert/mirofish` is a symlink to `upstream/mirofish` — no copy drift.

## Accuracy (refreshed, `~/.mirofish/fm/evaluation-latest.json` n_total 61)

| H | n | Brier | vs 0.5 | vs zero | dir (≥0.5=up) |
|---|---|---|---|---|---|
| t1 | 25 | 0.2565 | -0.0065 | +0.0018 | 0.36 |
| t5 | 22 | 0.2468 | +0.0032 | +0.0167 | 0.55 |
| t20 | 14 | 0.2573 | -0.0073 | -0.0362 | 0.57 |

- Bearish-T+1 actionable n=17, realized-up 0.53 — no edge. CIs straddle 0. Far from §9 126-session gates.
- Old artifact (2026-10-09, n=21, t1 dir 0.67) retired by re-running `fm_mirofish_evaluate.py`.

## Fixes applied

1. **Evaluator direction consistency**: `fm_mirofish_evaluate.py` used strict `p > 0.5` while dashboard `app/fund-manager/page.tsx:117` uses `>= 0.5` (Sep-05 fix). Unified to `>= 0.5`; t1 dir 0.44 → 0.36 now matches dashboard.
2. **Committed Nov-07 tilt work** (was untracked, revert-at-risk): `signals/mirofish_tilt.py` + `tests/test_mirofish_tilt.py` (10 pass) + `memory/mirofish-tilt-and-jev-2026-11-07.md`. Tilt is reduce-only ≤0.02, default OFF in code, ON via host `.env`.
3. **Verified already-fixed**: `fundamentals.py` def above `__main__` (662 vs CLI), `stack-watch.sh:65` carries `200>&-`, dashboard zero-baseline filter + `>=0.5` hit-rate intact.

## Error taxonomy (88 forecasts: 52 ok / 36 non-ok)

- 502 Bad Gateway ×15 (Sep-21→Oct-08 cluster, sidecar era) + 500 ×2 + timeout ×2 + IncompleteRead ×1 — historical transport, currently green; no retry added (fail-closed + logged, resolver skips).
- Graph-build fail ×4 (Sep, Zep-era) — predates local-memory + opencode path; none since.
- Fail-closed correct: snapshot NaN/stale/cutoff/market-closed ×5, no-qualifying-entities ×3 (Chinese prepare message, graph-empty), dryrun ×2, quarantined ×1, no-JSON ×1.

## Downstream

- FM: paper ≤10% BUY cut on bearish T+1 only; latest neutral → no cut. Attribution still unverified — claim zero P&L impact.
- HSI: 2 dryruns 2026-08-18, zero live; advisory gate only.
- WTI/MT4 ("wtc" has zero memory hits — assumed WTI typo): context-only, `mt4ContextToOpportunities()` returns `[]` by design; no predictions flow.
