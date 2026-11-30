---
title: Polymarket health cron (ai-manager) — 2026-11-21
date_modified: 2026-11-21
tags: [polymarket, health, cron, ai-manager, automation]
status: active
related: [polymarket-health-check-2026-11-19, polymarket-infra-unstick-2026-11-19, INDEX]
---

# Polymarket health cron (ai-manager, 2026-11-21)

Autonomous twice-weekly health sweep over the Polymarket system. Created
2026-11-21; no code changes, no deploys — config record only.

- **ai-manager id**: `cron_4dybbaqemwr5mt2l` (harness `opencode`,
  model `opencode-go/muse-spark-1.3-contributor#xhigh`, `auto: true`,
  `enabled: true`)
- **Schedule**: `0 2 * * 2,4` = Tue & Thu 02:00 host-local ET
- **Workdir**: `upstream/prediction-market` (canonical tree; reads
  `upstream/prediction-market/AGENTS.md` — memory-first, HK egress proxy
  `18.166.252.24:8888` mandatory, prod cluster = VPS kubeconfig only)
- **Inline prompt** (verbatim): `help to chk if there issues with polymarket
  system. help to judge what is best to do / fix and fix it without asking
  questions.`
- **Source of truth**: `~/.ai-manager/manager.json`; verify/edit via
  `GET/PATCH http://127.0.0.1:4000/api/cronjobs/cron_4dybbaqemwr5mt2l`

Context: read-only verdict [[polymarket-health-check-2026-11-19]] was NO
(gates unchanged since Oct-28; fetch-stall class + dead-tag + watchdog blind
spot open). This cron is the autonomous follow-up — it may fix issues
in-session without asking, so its runs can change system state where the
11-19 check was analysis-only.
