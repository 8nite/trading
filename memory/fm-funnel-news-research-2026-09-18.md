---
title: FM funnel durability, news provenance, shadow research + evaluation
date_modified: 2026-09-18
tags: [fund-manager, funnel, news, research, evaluation, shadow, dashboard]
status: active
related: [fm-incident-2026-09-17-ingr-reconciliation-and-risk-repairs, regulatory-shadow-data-2026-09-06, fm-m4-promotion-2026-08-27, fm2-core-harness-readiness-2026-08-31]
---

# FM funnel, news, shadow research — 2026-09-18 (code, no live deploy)

Paper-trading Fund Manager robustness pass. Host canonical remains
`~/financial-assistance/algo-trading`; dashboard is read-only. Nothing
deployed, no cron/env/ledger changes, no orders placed or cancelled.

## Host: durable funnel + entry accounting (`signals/workflow.py`, new)

- `WorkflowRun`: per-session lease (`fm_workflow_sessions`, 20-min
  heartbeat), per-ticker funnel rows (`fm_funnel`: screened_out /
  data_unavailable / vetoed / blocked / submitted + reason), holdings-first
  candidate pools (holdings reviewed even outside the ranked universe),
  broker-accepted-only entry counting (`fm_entry_intents`: reserved /
  submitted / unknown / released).
- Unknown-timeout reservations stay `unknown` and set `entry_submission_unknown`
  until broker-truth reconciliation resolves them — a timeout is never treated
  as a rejection. `finish()` reports partial/failed; incomplete runs raise
  instead of reading as clean.
- `signals/engine.py`: records every evaluation to the funnel, abstains
  (`news_unavailable`) instead of scoring on missing news, marks
  `blocked_data` on LLM/risk failure, reserves entries before submit,
  dedupes within the session, blocks new entries when the ETL refresh fails
  (`main.py` still reviews holdings via module-global `_entry_block` —
  `cmd_signals()` stays zero-arg callable, see `test_env_hygiene.py`).
- `execution/orders.py`: deterministic `client_order_id`
  (`fm-entry-<session|ticker hash>`), session-bounds dedup,
  `submission_attempted` / `persistence_error` accounting, fresh-quote gate
  (≤5-min IEX quote or block). `etl/candidates.py`: batch-stamped,
  eligible-flagged universe; raises on missing/empty source instead of
  reusing a stale universe.

## Host: news/market trust (`signals/news.py`, `macro.py`, `fundamentals.py`)

- Publication date unknown is `None`, never now; `fetch_status`
  (ok / no_news / stale / error) is distinct from "no news"; `first_seen_at`
  immutable; multi-ticker dedup via `additional_tickers`; citation
  id/source/URL on scored articles; future-dated articles ignored; schema v2.
- FRED changes are date-aligned; regime is `incomplete` (not a real regime)
  when data is missing. Filing evidence carries SEC accession URLs.

## Host: shadow research + evaluation (both default OFF)

- `research/market_brief.py` (`FM_RESEARCH_ENABLED=1`, LLM opt-in
  `FM_RESEARCH_LLM=1`): completed-session bars only, frozen snapshot +
  5/63/252-session uncalibrated views (bull/base/bear, invalidation,
  counter-evidence), immutable once written. Never orders.
- `research/evaluation.py`: next-session-open to Nth-close vs SPY, Brier /
  hit / alpha, pending/deferred states, resolved rows immutable, overlap
  caveat recorded. Forecast accuracy only — not P&L, never promotion-eligible.

## Dashboard: Research & Workflow tab (read-only)

- `lib/fm-research.ts` (frozen-snapshot citation lookup, safe URLs, per
  version+horizon metrics), `components/FmResearch.tsx` (funnel, market/source
  health, horizon theses, accuracy-not-PnL), `app/fund-manager/research/`
  route, `FundTabs` entry. `tests/fm-research.test.ts`: 8 tests, no Mongo.

## New risk overlay + convention fix

- `check_cash_buffer` (regime min-cash: EXP 20 / TRANS 30 / TIGHT 40 /
  STAG+REC 50%) wired into satellite `run_all_checks`. Ledger/regime outage
  is **permissive with an explicit reason** (`ledger_unavailable_assumed_empty`),
  matching the sibling exposure checks — a fail-closed variant broke the
  pinned `test_run_all_checks_satellite_path_unchanged` and
  `test_cmd_run_preflight_runs_before_trading` (both fixed, no pre-existing
  test logic changed).

## Validation (2026-09-18)

- algo-trading offline gate (`scripts/test_offline.py`, blocks
  secrets/Mongo/sockets, scratch journal): **871 passed, 4 skipped**;
  5 failures, all proven pre-existing on clean HEAD under the offline env
  (verified via `git stash` comparison):
  `test_phase2_flags.py` ×2 (also fail with live env — documented in the
  09-17 incident doc), `test_core_order_state` intent-recovery,
  `test_core_hardening` satellite-heat, import-smoke (offline `MONGO_URI`
  dummy `127.0.0.1:1` is outside that test's permitted-endpoint set — an
  offline-runner artifact, not a code regression).
- dashboard: `vitest` **114 passed** (15 files), `typecheck` clean,
  `next build` clean with the new `/fund-manager/research` route.

## Promotion gate — 2026-09-18 (fully automatic per owner decision)

- OWNER OVERRIDE (explicit, 2026-09-18): no human approval anywhere in the
  loop. The earlier approval-gated design was replaced the same day at the
  owner's direction ("no need my approval, the system should be fully
  automated"). Standing promotion-gate practice (walk-forward, holdout,
  costs, multi-year evidence) is therefore NOT enforced here; the exposure
  is bounded instead (paper account, ±0.03 tilt, short horizon only).
- Host `research/promotion.py`: per version+horizon bars (short 60/20,
  medium 40/12, long 20/8 resolved/cohorts; Brier ≤ 0.23 with margin below
  baseline; hit rate ≥ 55%; alpha ≥ 0) PLUS persistence — bars must pass on
  2 separate refreshes, so one noisy evaluation can never open the gate. Any
  failing refresh resets the streak and closes at once; status older than 7
  days reads closed. `evaluate_tilt` is fail-closed on any doubt. Only
  off-ramp: `FM_RESEARCH_SIGNALS_KILL=1` (kill switch, default off).
- Engine hook (legacy path only, after the social overlay): applies the tilt
  and records `research_tilt` attribution on the signal doc. Calibrated path
  untouched. Dashboard accuracy panel shows a Gate column + the automatic
  bars (computed host-side only). `tests/test_promotion.py`: 23 tests.
- Validation: host **894 passed** (same 5 pre-existing failures), dashboard
  **115 passed**, typecheck clean.
- VERDICT at gate build time: nothing proven yet (collector and LLM OFF,
  no schedule). Superseded below — schedule wired and first evidence flowing.

## Schedule wired + first live run — 2026-09-18 (owner go-ahead)

- `scripts/fm-research-cron.sh` (host): collect (limit 5) → evaluate →
  promotion refresh, flock-guarded, per-step timeouts, log
  `logs/fm-research-cron.log`. Crontab weekdays **18:05 ET** (after
  stockAnalyst 17:30 + regulatory shadow 17:35):
  `FM_RESEARCH_ENABLED=1 FM_RESEARCH_LLM=1 … fm-research-cron.sh`.
  Writes `fm_research_*` shadow collections only.
- Live smoke run found and fixed two defects: `promotion status` CLI rejected
  its own subcommand (now accepted), and ready theses kept a stale
  `current_filings_unavailable` reason via `$set`-merge (base now carries
  `"reason": None`; 2 live rows corrected).
- Binding constraint found: stored fundamentals held only SEC **search-page**
  URLs, which the evidence filter rightly rejects — 8/8 first-run theses
  abstained. Fix: `collect_brief` now force-refreshes (cap
  `FM_RESEARCH_FUND_REFRESH_MAX=8`) only tickers lacking a citable Archives
  filing, using the pipeline's own `get_fundamental_context` (LLM spend still
  capped by `FUNDAMENTALS_LLM_MAX_PER_RUN=10`). Re-run: 18 filings now carry
  Archives citations; first real forecasts exist (**ALSN, INGR ready, 3 views
  each**). Short views mature in ~5 sessions; the gate needs 60 forecasts
  across 20 cohorts twice over, so earliest opening is months out.
- Validation: host **897 passed** (same 5 pre-existing failures), dashboard
  **115 passed**, typecheck clean.

## Not done (no owner action needed unless noted)

- Watch the nightly runs: analyses cap is 3/day (`FM_RESEARCH_MAX_ANALYSES`),
  so universe coverage grows slowly; raise only if LLM spend allows.
- Kill switch if the tilt ever misbehaves: `FM_RESEARCH_SIGNALS_KILL=1`
  (engine side; cron line untouched).
- Live verification: reconciliation behavior, LLM fallback, calibration
  labels, MiroFish/regulatory shadow boundaries (unchanged).
