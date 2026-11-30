---
title: Regulatory shadow data pilot — CFTC COT and SEC Schedule 13D
date_modified: 2026-09-07
tags: [fund-manager, regulatory, shadow-data, cftc, cot, sec, schedule-13d, provenance, point-in-time]
status: active
related: [fundmanager-calibration-policy, mirofish-fm-shadow-sop-2026-09-04]
---

# Regulatory shadow data pilot (2026-09-06)

## Boundary

`scripts/regulatory_shadow.py` is a standalone public-data collector. It never
imports or calls Fund Manager signal/debate/order/risk code, and it never
writes `algo_trading` trading collections. Its only persistent outputs are:

1. An immutable local audit at
   `~/.financial-assistance/regulatory-shadow/runs.jsonl`.
2. The authenticated dashboard ingest endpoint
   `POST /api/ingest/regulatory-shadow`.

The collector now has a guarded weekday cron entry and the matching dashboard
is deployed. No Fund Manager strategy flag, decision configuration, or live
trade behavior changed.

## Data contract

The collector emits `regulatory-shadow/v1`.

| Feed | Scope | Point-in-time rule |
|---|---|---|
| CFTC Disaggregated Futures Only | COMEX Gold (`088691`) and NYMEX WTI Physical (`067651`) | `available_at` is the collector's actual initial observation. The normal Friday 15:30 ET timing is stored separately as an explicitly estimated value. |
| SEC issuer submissions | Current Fund Manager candidate tickers, Schedule 13D / 13D-A metadata | `available_at` is SEC `acceptanceDateTime` in UTC. |

For COT, raw source rows are hashed and managed-money long/short/spread/net,
net/OI, open interest, and weekly long/short changes are recorded. For SEC,
issuer/ticker/CIK, form, filing date, accession, document link, primary
document, source hash, and timestamps are retained. Filing text is not parsed
in this phase, so no ownership percentage or activist-intent claim is made.

Canonical dashboard identities are `cot:<market>:<report_date>` and
`schedule13d:<accession>`. Exact replays are accepted; changed canonical
content is rejected. The collector reads original first-seen values from the
local audit before later pushes so unchanged records do not falsely conflict.

## Safe use and deployed operations

```bash
cd ~/financial-assistance
./algo-trading/.venv/bin/python scripts/regulatory_shadow.py \
  --tickers SIEB --lookback-days 14 --dry-run
```

`--dry-run` has no local or dashboard write. Normal execution writes the local
audit first, then pushes only when `INGEST_API_KEY` is set.

### Rollout, 2026-09-07

- Dashboard image:
  `registry.nexvision.cc/8nite/trading-dashboard:regulatory-shadow-20260907`
  (`sha256:fdb663a38b940f59e77009011330191cd3406050de9d492cf4d731c8eeba0346`).
- The one-time production run at `2026-09-07T19:28:32Z` scanned 50 Fund
  Manager candidates, collected CFTC `2/2`, found four metadata-only filings,
  and pushed six immutable observations. The local audit contains the exact
  source hashes and timestamps.
- SEC remains honestly `partial`: `SMLR` was missing from the SEC ticker
  directory. Do not infer or substitute a CIK.
- One guarded cron entry is installed at 17:35 America/Toronto on weekdays:

  ```cron
  35 17 * * 1-5 REGULATORY_SHADOW_ENABLED=1 /bin/bash /home/herbert/financial-assistance/scripts/regulatory-shadow-cron.sh >> /home/herbert/financial-assistance/logs/regulatory-shadow.log 2>&1
  ```

  The wrapper reads that enable flag before `.env`, requires an ingest key,
  serializes with `flock`, and limits the collector to 180 seconds with a
  30-second termination grace. Change the crontab value to
  `REGULATORY_SHADOW_ENABLED=0` to make future scheduled runs no-ops. The
  mode-600 rollback backup is
  `~/cron-backups/crontab-pre-regulatory-shadow-20260907T153114-0400.txt`.

## Verification

- Offline tests cover import isolation, source shape failure, COT/SEC timing,
  valid no-filing states, result/error bounds, immutable audit retry, and
  dashboard payload authentication.
- Live dry run on 2026-09-06 returned CFTC `2/2` and SIEB Schedule 13D `1`;
  no audit or dashboard write occurred.
- Post-deploy verification confirmed dashboard health HTTP 200, one immutable
  run, two COT rows, four filing rows, and a rendered SHADOW ONLY page with
  the `SMLR` warning.
- This remains an oversight/research feed. A separate point-in-time backtest
  must demonstrate incremental value before any integration with decisions.
  The proposed method is
  [[regulatory-shadow-integration-proposal-2026-09-07]].
