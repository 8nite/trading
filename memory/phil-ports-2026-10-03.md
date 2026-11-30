---
title: Phil ports 2026-10-03 (calibration, replay, skips, watcher, screening, retro, traps)
date_modified: 2026-10-03
tags: [phil, calibration, replay, skip-reasons, watcher, screening, ai-team, fm, hsi, mt4]
status: active
related: [INDEX, fm-funnel-news-research-2026-09-18, ai-team-fixes-2026-09-09]
---

# Phil ports — 2026-10-03

Ported 7 patterns from `bennyjo/phil` (Apache-2.0) to FM / HSI / MT4 oversight /
dashboard. Polymarket explicitly excluded per user scope.

## What landed (by workstream)

### FM (`~/financial-assistance/algo-trading`)
- `signals/calibration_score.py` (new): pure `brier/brier_delta/buckets/threshold_sweep/blend_sweep/luck_adjusted/score_predictions` + `--labels-json` CLI. Baseline is 0.5 (no-information).
- `signals/calibration.py` `_cli --fit`: attaches in-sample `fit["score"]` (additive key, try/except-guarded). Artifact/report shapes backward-compatible.
- `signals/replay.py` (new): frozen-belief walk-forward, K folds, fold-0 train-only, per-floor `{n_bets,wins,win_rate,brier_delta,cw_return}`.
- `signals/workflow.py`: `SKIP_REASON_TAXONOMY` (10) + `record(..., skip_reason=None)` persisted; `funnel_to_skip_reason()` maps existing funnel statuses (screened_out/data_unavailable/hold/vetoed) to taxonomy. Status/reason untouched.
- `etl/candidates.py`: `CANDIDATE_AUDIT_LANE_N` (default 5) deterministic `hash(ticker+batch_id)` audit lane (`doc["audit_lane"]`), `EXCLUDE_TITLE_PATTERNS` pre-filter, counts in ETL log line. No ranking change.
- `signals/agents/debate.py`: 8-line EVIDENCE TRAPS block in debate prompt (<150 tokens).
- `signals/news.py`: `_format_news_for_prompt` prepends `[first_seen_at/fetch_status]` when present.
- Tests: `tests/test_calibration_score.py` 6 passed; `test_calibration.py + test_workflow.py` 45 passed.

### HSI (`~/financial-assistance/hsi`)
- `src/hsi/calibration_score.py` (new): `decision_to_pwin` (CALL→p, PUT→1-p, HOLD→None), `brier/buckets/threshold_sweep/score_decisions/join_trades_to_decisions`, `--rows-json` CLI.
- `scripts/replay_policy.py` (new): walk-forward over band half-widths (`|p-0.5|>=band`), imports scoring helpers (no duplication).
- `src/hsi/journal.py`: `SKIP_CATEGORY_BAR / SKIP_OUTSIDE_VETO / SKIP_WIDE_SPREAD_VETO` + `SKIP_TAXONOMY` (16 codes); unknown codes map to OTHER with warning, never crash.
- Tests: `test_calibration_score.py` 3 passed; `journal/pnl` slice 4 passed.

### Dashboard (`./lib`, `./tests`)
- `lib/fm-oversight.ts`: optional `score` on `FmCalibrationReport` + defensive passthrough in `mapCalibrationDoc()` + `scoreLine()/calibrationDelta()` exports. Backward-compatible.
- `lib/threshold-replay.ts` (new): pure `scoreThresholds()` walk-forward; `lib/watch-calendar.ts` (new): `WATCH_CALENDAR_JSON` + `isFiring()`; wired into `evaluateAlerts()` as `pending[]` only (no new Telegram).
- `lib/alerts.ts`: `ALERT_KEY_COOLDOWN_H` (6) + `ALERT_DAILY_BUDGET` (6) with per-key `key:<id>:<ETdate>` fingerprints; digest hour + once-per-day contract unchanged.
- `lib/dataquality.ts`: pure `validateLedgerRows()` (stake/price/estProb caps). No behavior change.
- Tests: `npx vitest run` 25 files / 168 tests pass; `npx tsc --noEmit` clean.

### AI-team (`~/financial-assistance/scripts/ai-team/`)
- `registry.md`: HSI band corrected `[0.45,0.55]` → `[0.47,0.53]` (matches `signal_threshold 0.53`); MT4 replay note (STARVATION 7/21d + STUCK 24h retunes need walk-forward evidence; points at dashboard `lib/threshold-replay.ts`); appended `§proposals + §evidence + §strategy-rev` (26 lines).
- `proposals.md` (new): entry format + seed actioned entry. `DEEP-RETRO.md` (new): daily keep/sharpen/revert procedure.

## Gotchas (do not rediscover)
- FM `fit["score"]` is in-sample; first out-of-sample evidence is rows settled after the fit. Use `replay.py --after`-style forward splits before promoting thresholds.
- HSI HOLD rows carry no outcome (excluded from Brier by design); `score_decisions` needs explicit `win` labels or order linkage via `join_trades_to_decisions`.
- Dashboard `threshold-replay.ts` `cwReturn = (winRate-0.5) - SE` is a selection score, not P&L. Do not compare it to Phil's stake-weighted `cw_return`.
- Alerts cooldown checks ET date + previous date (cross-midnight); budget preserves critical-first order.
- Upstream canonical homes hold system internals; this doc records dashboard-side integration only.
