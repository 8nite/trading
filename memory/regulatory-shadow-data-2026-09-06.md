---
title: Regulatory shadow data pilot — CFTC COT and SEC Schedule 13D
date_modified: 2026-09-07
tags: [fund-manager, regulatory, shadow-data, cftc, cot, sec, schedule-13d, provenance, point-in-time]
status: active
related: [practitioner-techniques-research-2026-08-02, mirofish-fm-forecast-pilot-2026-09-03, fm-analysis-accuracy-plan-2026-09-05]
---

# Regulatory shadow data pilot (2026-09-06)

## Scope and boundary

This is a **research/oversight-only** feed. It does not import into, read from,
or write to Fund Manager score, debate, signal, order, position, or risk paths.
Promotion requires a separate point-in-time research and approval task.

The dashboard and a guarded host collector schedule were deployed on
2026-09-07. That operational rollout did not add a strategy flag, modify a
trading configuration, or change live trade behavior.

## Components

| Layer | Location | Responsibility |
|---|---|---|
| Host collector | `~/financial-assistance/scripts/regulatory_shadow.py` | Reads CFTC and SEC public records, preserves source timing/provenance, appends an immutable local audit, then optionally posts to the dashboard. |
| Dashboard ingest | `POST /api/ingest/regulatory-shadow` | Validates bounded `regulatory-shadow/v1` payloads and performs immutable canonical writes. |
| Dashboard reader | `lib/regulatory-shadow.ts` | Typed data access, payload validation helpers, freshness/no-filing status. |
| Dashboard page | `app/fund-manager/regulatory-data/page.tsx` | Dedicated **SHADOW ONLY** sub-tab. |

Dashboard-owned collections:

- `regulatory_shadow_runs`: immutable collection-run audit, keyed `run:<run_id>`.
- `regulatory_shadow_observations`: canonical observations, keyed
  `cot:<market>:<report_date>` or `schedule13d:<accession>`.
- `regulatory_shadow_status`: replaceable `latest` read model only.

An exact replay is idempotent. Different content for an existing run or
canonical observation returns HTTP 409 before a partial write occurs.

## Point-in-time rules

### CFTC COT

- Uses the public Disaggregated Futures Only API (`72hh-3qpy`) for:
  - COMEX Gold: `088691`
  - NYMEX WTI Physical: `067651`
- Stores open interest plus managed-money long, short, spread, net, net/OI and
  weekly long/short change.
- `available_at` and `first_seen_at` are the actual timestamp at which this
  collector first obtained the row. They are carried forward from the local
  immutable audit on later collections, so a retry does not falsely mutate the
  canonical row.
- The regular Friday 15:30 America/New_York release time is stored only as
  `release_at_estimate` with `release_at_estimate_is_estimated: true`.
  It must never be used as an exact historic availability timestamp because
  holiday release schedules vary.

### SEC Schedule 13D

- Resolves current FM candidate tickers through SEC `company_tickers.json`,
  then reads each issuer's `data.sec.gov/submissions/CIK*.json`.
- Accepts `SCHEDULE 13D`, `SCHEDULE 13D/A`, and legacy `SC 13D` forms.
- Stores issuer/ticker/CIK, form, filing date, accession, primary document,
  SEC archive link, source hash and timestamps.
- `available_at` equals SEC `acceptanceDateTime` in UTC. `first_seen_at` is
  separately retained.
- First phase deliberately uses `extraction_status: metadata_only`. It does
  **not** infer reporting owners, ownership percentages, activist intent, or
  filing-text facts from heterogeneous documents.

## Operations and rollout

Safe public-source wiring check, with no local or dashboard write:

```bash
cd ~/financial-assistance
./algo-trading/.venv/bin/python scripts/regulatory_shadow.py \
  --tickers SIEB --lookback-days 14 --dry-run
```

The normal collector appends to
`~/.financial-assistance/regulatory-shadow/runs.jsonl` before attempting its
authenticated dashboard push. A failed push therefore leaves a retryable local
audit.

### Deployed state, 2026-09-07

- Dashboard image:
  `registry.nexvision.cc/8nite/trading-dashboard:regulatory-shadow-20260907`
  (`sha256:fdb663a38b940f59e77009011330191cd3406050de9d492cf4d731c8eeba0346`).
- Kubernetes rollout completed at 1/1 ready with live `/api/health` HTTP 200
  and all six dashboard sources `ok`.
- One live collection at `2026-09-07T19:28:32Z` scanned 50 candidate tickers,
  collected CFTC `2/2`, found four metadata-only Schedule 13D filings, and
  inserted six immutable dashboard observations.
- SEC status is `partial` only because `SMLR` was not in the SEC ticker
  directory. This is retained as a source error; do not silently substitute a
  CIK.
- The host schedule is exactly one weekday 17:35 ET entry:

  ```cron
  35 17 * * 1-5 REGULATORY_SHADOW_ENABLED=1 /bin/bash /home/herbert/financial-assistance/scripts/regulatory-shadow-cron.sh >> /home/herbert/financial-assistance/logs/regulatory-shadow.log 2>&1
  ```

  The wrapper captures `REGULATORY_SHADOW_ENABLED` before sourcing `.env`,
  requires `INGEST_API_KEY`, takes an `flock`, and has a 180-second timeout
  plus a 30-second kill-after grace period. Set the crontab flag to `0` to
  disarm future runs. The pre-install crontab backup is mode 600 at
  `/home/herbert/cron-backups/crontab-pre-regulatory-shadow-20260907T153114-0400.txt`.

## Validation at implementation

- Public dry run on 2026-09-06: CFTC `2/2` and SEC `1` Schedule 13D filing for
  SIEB, with no local audit file created and no dashboard push.
- Dashboard: 90 Vitest tests, TypeScript check, Next production build.
- Collector plus neighboring MiroFish shadow regression suite: 35 pytest
  tests.
- Deployment and production ingest verification on 2026-09-07: rollout 1/1,
  health HTTP 200, immutable Mongo counts of one run/two COT/four filings,
  and authenticated in-pod rendering of the shadow banner, COT/13D tables,
  and the honest `SMLR` warning.

## Known constraints

- This data is visibility and future replay research, not evidence of
  incremental alpha.
- COT is weekly and delayed. SEC 13D is event-driven and can be several
  business days after the underlying ownership event.
- Do not backfill either source as though collection time were historic
  availability. Backfilled COT needs an explicitly estimated/reconstructed
  availability model and a separate leakage review.
- The separate, no-code research proposal is
  [canonical in Financial Assistance](../../financial-assistance/memory/regulatory-shadow-integration-proposal-2026-09-07.md).
