---
title: Cron audit + nightly healer 2026-09-19
date_modified: 2026-09-19
tags: [crontab, cron-audit, nightly-healer, ai-team, auto-fix, registry, pipelines]
status: active
related: [system-workflows-pipelines-2026-09-19, ai-team-dashboard-2026-08-04, ai-team-llm-decisions-2026-08-08]
---

# Cron audit + nightly healer — 2026-09-19

## 1. Cron-vs-pipeline verification (host `crontab -l`, 186→190 lines + k8s)

All flows match the documented pipelines in
[[system-workflows-pipelines-2026-09-19]]:
- **FM**: morning 08:00 → main 13:00 (`fm-brief.sh` wraps `fundmanager-cron.sh`
  / `trading-cron.sh` — verified in script source) → decision 13:15 → eod
  16:30 → regulatory-shadow 17:35 → fm-research 18:05 → push-stocks 19:00.
  Ordering sane, no overlaps (main has 120m timeout, self-limits ~110m).
- **HSI**: signal+monitor `*/15` EDT 21–23 Sun–Thu / 00–03 Mon–Fri (= HKT
  09:00–11:45 / 12:00–15:45 ✓) → pnl 03:30 → push-hsi 03:35 → hsi-daily 04:35
  → hsi-decision 05:00 ✓. Retrain Sun 04:00, feature-review monthly 1st ✓.
- **MT4**: monitor 09:00/13:00 → brief 10:00 → decision 10:15 ✓.
- **Social**: pull `:00/:30` → engine `:15/:45` (5/15-min lag by design ✓),
  both LIVE `DRYRUN=0` ✓.
- **k8s**: `dashboard-alerts */5` → `/api/alerts/evaluate` ✓;
  `signals-compactor 0 4 * * *` (algotrade ns, `cron-compact-run.sh`) ✓.
- `mt4-mirofish-context.py` has NO cron line — dormant by design (guarded
  `MT4_MIROFISH_ENABLED=0`), not a bug.

## 2. Issues found in logs (2026-09-19)

- **approval-executor "dashboard unreachable" 5× today 04:00–10:00 ET**
  (`financial-assistance/logs/approval-executor.log`). Dashboard healthy at
  10:46 ET (200, 0.3s) → transient overnight (saturated-node cold fan-out,
  known gotcha) or executor timeout too tight. Impact: approved fixes stall
  while executor skips. Nightly healer checks executor liveness (§3).
- push-hsi failures 2026-08-27/28 (Mongo timeout) — stale, self-recovered.
- social-signals 02:17 dashboard 503 + snapshot TimeoutError — transient,
  fell back to local compute (by design).
- Alpaca SIP warnings + trailing-stop HWM cancel — known benign (IEX fallback).
- `polymarket-fetch/watchdog` share ns `trading` — unrelated project, note only.
- HSI futures Sunday line `*/15 17-23 * * 0` (= Mon 05–11 HKT pre-open) —
  harmless, note only.

## 3. Nightly healer (NEW, installed 2026-09-19)

Day-end LLM auto-fix sweep. Gap it fills: nothing watched late pipelines
(17:35–19:00) or the full day's log fallout; per-system briefs run at phase
time and never look back.

- **Script**: `financial-assistance/scripts/ai-team/nightly-heal.sh
  <mt4|fund-manager|hsi>` — same scaffold as `fm-brief.sh` (ai_precheck →
  ai_brief_agent → ai_emit, via `ai-team-common.sh`). No phase command to
  wrap; nightly DATA_CTX covers late-pipeline verification + today's log scan
  + executor liveness + today's-brief dedup. Phase `nightly` is free-form —
  no dashboard change needed (briefId + AI-team tab accept it; verified
  `lib/ai-team.ts`, `emit-brief.py`).
- **Cron** (host, Mon–Fri, staggered vs precheck contention):
  `0 20` mt4 / `20 20` fund-manager / `40 20` hsi (ET). 20:00 ET = after
  last pipeline (push-stocks 19:00).
- **Safety**: registry.md allowlist is binding (safe auto / risky ≤3 +
  verify-or-rollback + retro approval / manual_only → 24h approvals).
  Hard nevers: strategy configs, thresholds, live orders, keys, deletes.
  First run: Mon 2026-09-21 20:00 ET (Sat 09-19 install day: no run).
## 4. Efficiency recheck — duplication + blind gates FIXED (2026-09-19 11:00 ET)

- **No exact-duplicate cron lines** (count-2 pairs are intentional AM/PM
  windows). `mt4-mirofish-context.py` still unscheduled (dormant by design).
- **FIXED — double FM run**: `trading-cron.sh` (13:00 main) re-ran the FULL
  `fundmanager-cron.sh` as a pre-step → 2nd Telegram macro brief daily +
  duplicate metrics flush + redundant sleeves/alerts/calibration. New
  `--pretrade` mode (CB status + log-only brief + pre-event check, no
  Telegram); trading-cron passes `--pretrade`. Dry-run verified 11:00 ET
  (54s, redundant steps skipped, brief logged only). First live run Mon
  2026-09-21 13:00 ET.
- **FIXED — approval-executor false skips**: fetch `-m 20` no-retry →
  `-m 45 --retry 2 --retry-delay 2` (precheck parity), POST timeout 20→45.
- **FIXED — blind CB gate**: `risk.circuit_breakers --status` timed out
  (exit=124) almost daily since 09-11 across morning/eod/pretrade (direct
  run: 5–8s ok) → timeout 30s→120s. Verify Mon: no `cbstatus Failed` lines.
- Left alone (trivial/harmless): per-minute codex-symlinks (idempotent),
  MIROFISH_ENABLED=0 no-op (arming path), HSI futures Sunday line,
  polymarket ns-sharing, FM decision-vs-main overlap (agent-handled).
- Kill switch: comment out the 3 cron lines.
