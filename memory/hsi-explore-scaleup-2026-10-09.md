---
title: HSI low-trade diagnosis + dashboard sleeve visibility + s5 explore scale-up
date_modified: 2026-10-09
tags: [hsi, dashboard, s5-explore, no-edge, conviction-gate, sleeve-attribution]
status: active
related: [hsi-no-trade-limbo-v07u-2026-08-06, hsi-decisions-tab-2026-07-24]
---

# HSI low-trade diagnosis (2026-10-09)

User saw "the same trade every day" and asked why so few trades + dashboard help.

## Diagnosis (838 s1 decisions, last ~30 sessions, from journal)

- final_prob mean 0.495, sd 0.017 → 86% NO_EDGE skips (705/817).
- Blend cancels: model 0.63 (w0.14) vs TA 0.26 (w0.10) vs fundamental 0.44.
- Conviction ≥0.15 passes **0/838** (30d max 0.107). 106 directional fires all
  gated: CONVICTION_LOW 53, IV_EXTREME 33, EXPIRY_CONC 6, NO_LIQUID 2.
  → s1_control **zero fills in ~30 sessions**.
- Dead signals eat ~28% weight voting ~0.5: econ_events sd=0 (gated, weightless
  filler), volatility sd 0.02, fundamental sd 0.01. EWM-span-3 + relative
  combine compress further.
- "Same trade": s5 explore_fill = 1 forced 1-lot/day after HOLD days; dashboard
  had no sleeve column so forced fills looked like real signals.

## Dashboard changes (this repo)

- `lib/hsi.ts`: `fillSleeve()` / `isForcedExplore()` helpers; `HSISummary` gains
  `s1Fills30d`, `s5Fills30d`, `lastS1FillDate` (both Mongo + file paths).
- `app/hsi-options/page.tsx`: header adds s1/s5 split + last-s1-fill stats;
  trades table adds Sleeve column (`s5 forced` badge vs `s1`).
- `app/hsi-options/decisions/page.tsx`: fixed stale texts (band [0.47–0.53],
  conviction 0.15 gate).
- `tests/hsi.test.ts`: helper unit tests + s1+s5==total invariant.

## Upstream change (~/financial-assistance/hsi, user-approved: scale s5)

- `explore_fill`: `max_per_day: 2`, `min_gap_minutes: 60` (was 1/day).
- `src/hsi/explore.py`: `fills_today_times()` (timed fill list; `has_fill_today`
  kept as wrapper) + `load_explore_budget()` (watcher-file override, clamped) +
  self-check asserts.
- `scripts/run_signal.py`: gate on count < max_per_day + gap; defaults
  (1/60) preserve legacy behavior when unset. Safety gates unchanged.
- s1 control arm untouched. Kill switch unchanged (`enabled:false`).
- Takes effect on next HKT cron (runs from working tree). Revert: set
  `max_per_day: 1`.

## Watcher (2026-10-09, user-approved: auto-tune within guardrails)

- `scripts/watch_explore.py` (dry-run default; `--apply` writes
  `data/state/explore_budget.json`, which run_signal prefers over yaml).
- Rules (pure `decide()`, stepwise ±1/day): s1 filled in-window → 1 (stand
  down); s5 net(last 10 closes) < −400 → 1 (pull back); drought + s5 avg <
  1.5/day → +1 up to cap 3. Bounds: max_per_day [1,3], gap fixed 60m, qty
  never touched, s1 gates never touched.
- Cron `0 4 * * 1-5` EDT (`--apply`, log `logs/hsi-watch-explore.log`).
- First run 10-09: budget 2→3 (drought, s5 avg 0.80/day, net −17).
- `tests/test_explore_watcher.py`: 5 pytest (step-up/cap/stand-down/pull-back/
  hold + journal metrics with close-dedup).
- Dashboard visibility: push-hsi.py attaches budget → ingest upserts
  `hsi_state` `explore_budget` → `getHSIExploreBudget()`/`parseExploreBudget()`
  → one-line strip on HSI overview (vitest-covered). No `hsi_state` readers
  existed, so the new doc is collision-free.

## Backward test of the scale-up (2026-10-09, journal replay, no simulator)

- **Delayed-entry replay** (same contract, entry shifted +60min using recorded
  15-min monitor marks, same exit bid; 16/20 s5 closes evaluable, 4 skipped
  for missing later marks): actual **+282** vs delayed **+381** (+99 over 16
  fills, ~+6/fill). Not uniformly better — e.g. 10-09 PUT stop-out worsens
  −79→−135 (delayed entry caught the peak). Verdict: 60-min spacing does not
  degrade entries; gap rule is safe.
- **Bootstrap on the 20 realized s5 outcomes** (mean +13.4/fill, 10W/10L,
  20k resamples per 20 sessions): 1/day med +259 (p10 −117); 2/day med +528
  (p10 −26); 3/day med +800 (p10 +119). Scaling steepens the experience curve
  AND tightens the left tail — under the i.i.d. assumption.
- Caveats: same-day fills share session/lean (correlated — effective N
  smaller than nominal); real 2nd fills may pick different strikes as the
  chain moves; 3-open-position cap and evening time may block some 3rd fills.
