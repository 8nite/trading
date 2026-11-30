---
title: AI Team precheck unreachable + missing HSI quote — fixed 2026-09-10
date_modified: 2026-09-10
tags: [ai-team, hsi, precheck, quality, actions, scripts, bugs-fixed]
status: active
related: [ai-team, ai-team-mt4-consumers-precheck-2026-09-09]
---

# AI Team precheck: quality/actions unreachable + no HSI quote — fixed 2026-09-10

## Symptom

HSI LLM decision run (05:00 ET 2026-09-10) filed three errors on the dashboard:

- `precheck-hsi-quality.json unreachable`
- `precheck-hsi-actions.json unreachable`
- `no HSI quote in precheck-hsi-market.json (model journal used)`

Files were 24-byte `{"error":"unreachable"}`. Same pattern hit mt4 on 2026-09-09
10:15 ET. Later curls in the same precheck (health/market/exposure) succeeded.

## Root cause

- `/api/quality` has **no cache** (`app/api/quality/route.ts`): every call is a full
  validators + health + Mongo/MT4 fan-out. Measured cold on 2026-09-10: quality
  **12.5s**, actions **16.5s**; `/api/actions` has a 30s TTL + single-flight but the
  first cold call pays full compute.
- They are the **first two** curls in `ai_precheck`, on a pod whose connections are
  cold at 05:00 ET, with the pod also running 8s health probes and the `*/5` alerts
  evaluator (which re-pays `getActionItems()`). Old budget was `curl -sf -m 20` with
  no retry → the two heaviest calls timed out/500'd, later warmed calls passed.
- `/api/market` deliberately has **no HSI** (lib/market.ts = MT4 signal-api symbols +
  SPY/QQQ only). `hsi-decision.sh` DATA_CTX implied the HSI quote was in that file, so
  the agent flagged its absence. HSI index level actually lives in
  `~/financial-assistance/hsi/data/processed/hsif_snapshots.jsonl` (last row:
  `last`/`bid`/`ask`/`cash_last`/`prev_close`).

## Fix (host scripts; effective next cron run, no restart)

- `scripts/ai-team/ai-team-common.sh` `ai_precheck`: all dashboard curls now
  `-m 45 --retry 2 --retry-delay 2` (curl retries timeouts + 5xx by default).
- `scripts/ai-team/hsi-decision.sh` DATA_CTX:
  - HSI quote source = `$WORKDIR/data/processed/hsif_snapshots.jsonl` (read LAST row)
  - `precheck-hsi-market.json` documented as cross-asset only, contains NO HSI.

## Verification

Sourced `ai_precheck hsi` live into a temp state dir on 2026-09-10: all 7 JSONs
captured with real data (quality 1307B / 5 sources, actions 1493B / 5 items,
health 909B, market 6495B, exposure 2449B) in **14s total** — no unreachable files.

## Gotchas

- `scripts/ai-team/*` is **untracked** in the financial-assistance git repo — edits
  are on-disk only, nothing to commit.
- `ai_log` requires the wrapper to define `$AI_LOG` before sourcing the common file
  (sourcing standalone prints `line 25: : No such file or directory`).
- Dashboard-side follow-up if it recurs: add the same 30s TTL/SWR cache to
  `/api/quality` that `/api/actions` and `/api/health` already have (needs image
  rebuild + deploy).
