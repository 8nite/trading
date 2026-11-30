---
title: MiroFish paper decision wiring — 2026-11-26
date_modified: 2026-11-26
tags: [mirofish, fund-manager, hsi, polymarket, paper-trading, decision-gates, cron, watchdog]
status: active
related: [INDEX, mirofish-top-layer-2026-09-09, mirofish-scheduler-seed-repair-2026-11-26, mirofish-fm-live-pilot-2026-09-08, polymarket-dashboard-2026-09-19]
---

# MiroFish paper decision wiring

User approved making MiroFish a real decision input for Fund Manager, HSI
Options, and Polymarket. No real-money flag was enabled; Polymarket live remains
halted and the advisor forces itself off if live flags ever become truthy.

## Fund Manager

- `signals/mirofish_tilt.py`: hard cap 0.02, strict finite/range checks,
  authoritative Alpaca NYSE calendar with no weekday/UTC fallback.
- `signals/engine.py`: evaluates only non-calibrated, non-held native
  BUY/STRONG_BUY candidates. May downgrade to HOLD; cannot create/strengthen
  SELL or affect holdings/exits.
- `execution/orders.py`: existing ≤10% surviving-BUY reduction retained;
  score and sizing attribution stored on order docs.
- `signals/workflow.py`: `mirofish_tilt` persisted on every funnel row,
  including BUY→HOLD where no signal/order exists.
- `fm_snapshot.py`: point-in-time FM-universe Mongo headlines with
  publication/first-seen provenance; thin holiday fallback remains labelled.

## HSI Options

- Producer emits `hsi-mirofish-rehearsal/v1`: run/session/target session,
  exact seed hash/bytes/staleness, simulation completion, delivery flags.
- Per-session lock + same-session valid-run reuse/re-push; push failure makes
  the run non-decision-grade.
- `hsi.mirofish_gate` accepts only paper/SIMULATE, current target HKEX session,
  completed, fresh-seed, delivered runs. Bad/missing/stale input is neutral.
- `apply_mirofish_gate` shrinks larger sleeves; whole-contract zero blocks as
  `MIROFISH_BLOCK`, including current quantity-one sleeve and s5 explore.
  Direction is unchanged; `--force` bypass is attributed; exits never read it.
- Config enabled with minimum confidence 0.60. Journal/skip rows carry
  structured MiroFish provenance.

## Polymarket

- New `engine/advisor.py` consumes immutable `polymarket-mirofish/v1` 4h BTC+ETH
  artifacts from additive SQLite table `engine_advisor_artifacts`.
- Host producer runs one 3-profile/1-round headless MiroFish simulation every
  4 hours, persists before POST, and forces the HK proxy for engine requests.
- Authenticated `POST /api/engine/advisor/artifact`; bearer token lives only in
  vault `polymarket-advisor-token` and k8s `trading/polymarket-advisor/token`.
- Consumer adjusts paper directional micro-bet P(Up) by ≤3¢, confidence ≥0.2,
  max age 4.5h. It may add/suppress/flip/downsize but never upsize or violate
  the 5-share floor. Maker/arb/risk/live paths are untouched.
- Modes `off|shadow|apply`; live flags force effective mode off.

## Daily reliability

- FM: `cron_z7i97ahrmwwhc9bv`, weekdays 16:45 ET.
- HSI: `cron_hj78mmg5mwx7nns2`, weekdays 06:00 ET.
- Polymarket: `cron_95m5aywlmwxyuhae`, every 4h 24/7.
- Watchdog: `cron_0h97etlrmwxyuhbc`, every 15m. It validates job contracts,
  expected calendars, local canonical artifacts, and delivery; retries one
  missed start per system/session through ai-manager. No automatic retry of
  failed/overdue/quota runs.
- Shared gateway request cap raised 250→600/day so three paper pipelines fit
  inside one trading day; 1M input/output token caps remain unchanged. Gateway
  restarted with the new cap and preserved the day's 162-request usage state.
- Dashboard collections: `mirofish_watchdog:latest` merged into FM status;
  slot states surface on `/mirofish` and overview action items.

## Dashboard honesty

- `/mirofish` now says paper decision engines + advisory hooks, shows HSI seed /
  target provenance and Polymarket advisor mode/artifact, and no longer renews
  stale FM/HSI hook expiry on each read.
- HSI and FM pages describe the real bounded paper influence and attribution.
- Polymarket page shows advisor mode, forecasts, decision counters, and live
  guard state.

## Verification

- Offline: FM 67 focused + 86 producer/sizing tests; HSI 110 full suite; dashboard
  239 vitest + typecheck/build; Polymarket 651 full suite. Additional watchdog
  and producer tests green after live fixes.
- Dashboard deployed as `mirofish-decisions-20261126` digest
  `sha256:fda6a08edf66978dadcb533e0039da4b8c548afcede443693a59df7f111125da`;
  `/api/health` overall ok, all seven sources ok.
- HSI real rehearsal `sim_49d1e6be285b` completed 6 rounds; verdict panic 0.75 /
  sentiment −0.40 / high vol. Live consumer evaluation returns applied factor
  0.50 for target session 2026-11-27. Canonical re-push succeeded after deploy.
- `/api/opportunities` shows the HSI risk hook expiring 2026-11-27T08:00Z and no
  stale FM hook; `/api/actions` shows the expected FM 12-day stall while NYSE is
  closed.
- Polymarket real producer run `sim_88e97080e588` completed 1 round / 6
  actions and posted artifact `pm_7de40ba2d16f42d0b118f70428e88835` (BTC 0.35 /
  conf 0.25, ETH 0.347 / conf 0.30). Engine `v4.53-mirofish` final digest
  `sha256:2636bd4888bdb9bacc4aa4af8ed3b2f4f59c45e630b27cd5a09850244c1ebb62`
  is in apply mode: latest ACTIVE, loaded=1, active/decisions=12,
  low_confidence=0. Live flags remain false and live fills frozen at 114.
  Live tape contains 34 `mirofish_advisor` INFO events with run/seed provenance
  and baseline-vs-adjusted edge/size attribution.
- Watchdog reports FM clean_skip (NYSE holiday), HSI ok, Polymarket ok; overview
  actions show only the expected FM 12-day stall. Producer and watchdog jobs
  are enabled and verified by GET.

See also: [[mirofish-top-layer-2026-09-09]], [[mirofish-scheduler-seed-repair-2026-11-26]]
