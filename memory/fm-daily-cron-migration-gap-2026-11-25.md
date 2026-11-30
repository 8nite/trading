---
title: FM daily pipeline unscheduled after ai-manager migration — repaired
date_modified: 2026-11-25
tags: [fund-manager, cron, ai-manager, incident, scheduling, oversight, paper-trading]
status: resolved
related: [INDEX, system-health-crons-2026-11-21, cron-audit-nightly-healer-2026-09-19, fm-news-fallback-fix-2026-11-19]
---

# Fund Manager daily pipeline unscheduled — 2026-11-25

## Symptom

The paper portfolio looked quiet. It is not empty, but it is cash-heavy and the
daily signal/decision pipeline stopped after 2026-11-20.

Live broker state at 2026-11-25 09:57 UTC (04:57 ET), paper mode verified for
both risk and order clients:

- Equity: **$95,857.85**; cash: **$81,206.73** (~84.8% of equity).
- FM-owned stocks: **INGR 77**, **NFG 62.181320731**, **UTHR 9**.
- Broker-only hedge: **SPY −3** (not in the FM ownership ledger).
- Latest marks / unrealized P&L:
  - INGR: $89.82, **−$1,108.03 (−13.81%)**
  - NFG: $73.82, **−$409.77 (−8.20%)**
  - UTHR: $585.25, **+$656.64 (+14.24%)**
  - SPY short: $707.50, **+$91.60**
- Last filled stock BUY: **FSS, 2026-08-20**. Last stock SELL: NVDA trailing
  stop, 2026-10-14. Last order of any kind: SPY hedge add, 2026-11-19.
- Mongo ownership dry-run matches broker for all three FM stocks;
  `broker_only=[SPY]` is the known hedge. No open broker orders.

## Root cause

The host crontab lines for the Fund Manager phases are commented with
`[migrated to ai-manager]`:

- 08:00 ET `fm-brief.sh morning`
- 13:00 ET `fm-brief.sh main`
- 13:15 ET `fm-decision.sh`
- 16:30 ET `fm-brief.sh eod`
- 20:20 ET `nightly-heal.sh fund-manager`

But `GET http://127.0.0.1:4000/api/cronjobs` returns only the six Tue/Thu 02:00
health-sweep jobs. None of the Fund Manager phase jobs exists in ai-manager.
The migration disabled the old schedules without recreating the replacements.

## Impact and evidence

- `fm_workflow_sessions`, `fm_funnel`, `fm_decisions`, `news_scores`, and
  `metrics_snapshots` all stop at **2026-11-20**.
- Morning/main/EOD/decision logs also stop at 2026-11-20.
- Hourly `snapshot_intraday.py` kept running through 2026-11-24 19:00 ET
  (2026-11-25 00:00 UTC), so equity/risk snapshots and exit scans remained alive.
- Dashboard `/api/health` still reports Fund Manager `ok` because it sees fresh
  risk snapshots; News is `stale` (~108h). This repeats the oversight blind spot
  documented in [[fm-news-fallback-fix-2026-11-19]]: a live risk leg can mask a
  dead signal leg.

## Repair applied — 2026-11-25

Recreated the five core command jobs through the ai-manager API, weekdays ET:

| ET | ai-manager id | Command |
|---|---|---|
| 08:00 | `cron_4yk9y111mwvyqzdr` | `/home/herbert/trading-dashboard/upstream/financial-assistance/scripts/ai-team/fm-brief.sh morning` |
| 13:00 | `cron_9vxz6mb7mwwhc9bd` | `/home/herbert/trading-dashboard/upstream/financial-assistance/scripts/ai-team/fm-brief.sh main` |
| 13:15 | `cron_3mahgx5nmwwhc9bh` | `/home/herbert/trading-dashboard/upstream/financial-assistance/scripts/ai-team/fm-decision.sh` |
| 16:30 | `cron_az6n9ljxmwwhc9bn` | `/home/herbert/trading-dashboard/upstream/financial-assistance/scripts/ai-team/fm-brief.sh eod` |
| 20:20 | `cron_yivf2hjgmwwhc9br` | `/home/herbert/trading-dashboard/upstream/financial-assistance/scripts/ai-team/nightly-heal.sh fund-manager` |

All five use `harness:"opencode"`, `dir:"/home/herbert/trading-dashboard/upstream/financial-assistance"`,
`days:[0,1,2,3,4]` (ai-manager uses **0=Monday**), and `auto:false`. Each was
read back with `GET /api/cronjobs/:id`: schedule and command match,
`enabled=true`. Static checks passed (`test -x`, `bash -n`) and the wrappers'
in-process env load confirms `INGEST_API_KEY` is present without printing it.

The morning job ran successfully at 08:00 ET. The 13:00 main job had been
deleted before its scheduled time (see concurrent-writer incident below), so a
manual main run was started at **13:58 ET** via `POST /api/cronjobs/:id/run`.
Live verification is in progress; success requires a new
`fm_workflow_sessions` date, `fm_funnel` rows, refreshed `news_scores`, and a new
FM main brief. `logs/fm-verify-20261125.py` writes sanitized results to
`logs/fm-verify-20261125.json`.

## Live signal pipeline verified — 2026-11-25 14:04 ET

Manual run `20261125-185227-bd3e4ac5` completed the signal pass:

- 32 candidates; **6 BUY signals**: ALSN, LRN, CVSA, CTAS, URBN, CBOE.
- All six were **blocked by debate veto** (five SELL consensus, one HOLD/SPLIT).
- **0 stock orders.** Funnel: hold 16, data_unavailable 6, vetoed 6,
  screened_out 4.
- One hedge action filled: **SPY buy 1 @ $717.91**, reducing the short from
  −3 to −2 shares.
- News refreshed at 19:01 UTC; dashboard News is now `ok` and FM source is
  ~3 minutes old.
- Broker equity **$96,172.90**, cash **$80,488.82**.
- The wrapper remained in its AI-brief stage at 14:04 ET, then completed
  **exit 0** and wrote `brief-fm-main.json`. The separate market-learning stage
  failed twice on the known `opencode-go/deepseek-v4-flash` outage; this is
  non-fatal to signals/orders.
- The advisory decision job also completed **exit 0**: overall **HOLD**, no
  actionable BUY/SELL. It flagged one remaining pipeline gap: NFG held-name
  re-evaluation output missing for the second straight run.
- Final verification: `pipeline_ran=true`, `brief_updated_today=true`,
  `main_lastStatus=ok`, all 11 restored FM jobs present, dashboard overall
  **ok** with fresh FM and News sources.

## Auxiliary schedules restored — 2026-11-25

The same migration gap had also disabled the FM shadow/research jobs. Restored:

| ET | ai-manager id | Job |
|---|---|---|
| 16:45 | `cron_z7i97ahrmwwhc9bv` | MiroFish forecast wrapper |
| 17:00 | `cron_c2bqkutmmwwhc9ce` | News-benefit analyzer |
| 17:30 | `cron_9tsgv2r6mwwhc9cj` | Jev news shadow |
| 18:00 | `cron_9izq7yrxmwwhc9bz` | MiroFish resolver |
| 18:05 | `cron_iv83w4rvmwwhc9c7` | FM shadow research |

All five are weekday command jobs, `enabled=true`, read back via GET, and pass
static syntax checks. Regulatory-shadow was **not** missing: its 17:35 ET
crontab entry remains active.

## Friday early-close guard

NYSE closes at 13:00 ET on **Friday 2026-11-27**. Created temporary job
`cron_64d9kcwfmwwhc9cn` at 12:00 ET Friday (`days:[4]`). It runs only when the
ET date is exactly `2026-11-27`, executes the normal FM main wrapper, then
self-deletes. The regular 13:00 job remains as a fallback; a successful noon run
acquires the daily session lease, so the 13:00 pass skips duplicate work.

## Concurrent-writer clobber — second failure

At **15:32 UTC (10:32 ET)** another ai-manager job was created
(`cron_j23gvyhsmwwa8fq4`, kp-fairings-shop). Immediately afterward, every FM job
except the morning job returned 404, including the main job before its 13:00 ET
run and the verification job before 13:45 ET. The surviving morning job plus
the new unrelated job are consistent with a stale read-modify-write of
`manager.json`: the other writer snapshotted state after the morning job was
created but before the later FM jobs, then overwrote the file.

Rules:
- Serialize ai-manager writes across sessions; after any outside POST/PATCH,
  re-GET every critical job.
- `days` is **0=Monday**; weekdays are `[0,1,2,3,4]`, Friday is `[4]`.
- Do not treat successful POST responses as durable until a later independent
  read-back confirms the jobs still exist.

The FM jobs were recreated a second time with the corrected day mapping. The
manual 13:58 ET main run is the recovery path for today's missed scheduled run.

## Scope boundary

This repair covered Fund Manager only. The same `[migrated to ai-manager]`
pattern appears on other systems' crontab lines; those schedulers were not
audited or changed here.

## Safety

No secret values were read or printed. Raw crontab output was not retained;
only schedule/target/state fields were emitted. State changes were limited to
ai-manager job creation/patching and one manual paper-account main run. That
run filled one SPY hedge-cover order; all six stock BUY signals were vetoed, so
no stock orders were placed. The verification script lives under ignored
`logs/` and writes only sanitized status JSON.
