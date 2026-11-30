---
title: System health crons (ai-manager) — all 6 systems, 2026-11-21
date_modified: 2026-11-21
tags: [health, cron, ai-manager, automation, polymarket, fund-manager, mt4, hsi, mirofish, stockanalyst]
status: active
related: [polymarket-health-cron-2026-11-21, polymarket-health-check-2026-11-19, INDEX]
---

# System health crons (ai-manager, 2026-11-21)

Six autonomous twice-weekly health sweeps, one per trading system.
Created 2026-11-21 (first four) + two siblings same day; no code
changes, no deploys — config record only.
The Polymarket sibling is recorded in detail in
[[polymarket-health-cron-2026-11-21]]; this doc covers the shared
pattern plus the three new siblings.

Shared pattern (all six): harness `opencode`, schedule `0 2 * * 2,4`
= Tue & Thu 02:00 host-local ET, model
`opencode-go/muse-spark-1.3-contributor#xhigh`, `auto: true`,
`enabled: true`, inline prompt pattern `help to chk if there issues
with <system> system. help to judge what is best to do / fix and fix
it without asking questions.`

| System | ai-manager id | Workdir (canonical tree) | Upstream memory entry point |
|---|---|---|---|
| Polymarket | `cron_4dybbaqemwr5mt2l` | `upstream/prediction-market` | `upstream/prediction-market/memory/INDEX.md` |
| Fund Manager | `cron_9wv9x5wdmwr64dgw` | `upstream/financial-assistance/algo-trading` | `upstream/financial-assistance/algo-trading/memory/` |
| MT4 Signals | `cron_a6ew938mwr64dh2` | `upstream/signal-algo-trade` | `upstream/signal-algo-trade/memory/LATEST-SUMMARY.md` |
| HSI Options | `cron_52pz4e96mwr64dha` | `upstream/financial-assistance/hsi` | `upstream/financial-assistance/hsi/memory/` |
| MiroFish | `cron_a73atf3emwr66cpq` | `upstream/mirofish` | `PILOT.md` + `upstream/financial-assistance/memory/` (FM integration) |
| Stock evaluation (StockAnalyst) | `cron_sxqpo48kmwr66cpv` | `upstream/financial-assistance/stockAnalyst` | no dedicated row in [[INDEX]] table; host-level `upstream/financial-assistance/memory/MEMORY.md` |

Canonical dir mapping per [[INDEX]] "System | Canonical code home"
table (2026-10-28 `upstream/` move; `~` compat symlinks kept, so
workdirs resolve either way).

- **Source of truth**: `~/.ai-manager/manager.json`; verify/edit via
  `GET/PATCH http://127.0.0.1:4000/api/cronjobs/:id`
- **Behavior note** (from the Polymarket sibling): these crons may fix
  issues in-session without asking, so their runs can change system
  state — unlike the read-only [[polymarket-health-check-2026-11-19]]
  verdict (NO: gates unchanged since Oct-28) that motivated the
  Polymarket job.
- **2026-11-29**: the 15m `mirofish-slot-watchdog` status POST now retries
  3× with 2s/4s backoff (`scripts/mirofish-slot-watchdog.py`, tests in
  `tests/test_mirofish_slot_watchdog.py`) after a one-off 00:45Z `HTTPError`
  made an otherwise healthy run exit 1. Host-side script only — no image
  deploy. Live verified via the 01:30Z scheduled run (exit 0).
