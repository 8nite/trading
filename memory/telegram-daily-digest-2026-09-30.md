---
title: Telegram daily digest (one summary per system per day)
date_modified: 2026-09-30
tags: [telegram, alerts, digest, hsi, fund-manager, mt4]
status: active
related: [k8s-deploy-2026-07-22, system-workflows-pipelines-2026-09-19]
---

# Telegram daily digest — 2026-09-30

User complaint: too many Telegram messages. New policy: **max 1 summary
message per subsystem per day**. Warning + critical both fold into the
summary; full detail stays in the dashboard (`/api/actions`, overview panel).

## Dashboard (`lib/alerts.ts`, needs redeploy to take effect)

- `evaluateAlerts()` now groups actionable (critical/warning) items by
  `system` and sends ONE summary per system per ET calendar day.
- Gate: sends only at/after `ALERT_DIGEST_HOUR_ET` (default 18 ET — after
  FM close + HSI close), so the single message covers the full session.
  Earlier 5-min CronJob runs accumulate silently (`pending` in result).
- Dedup key in `alerts_sent`: `digest:<system>:<ET-date>`.
- `canonicalSystem()` merges detector short names with health display
  labels (`MT4 Signals`→`MT4`, `HSI Options`→`HSI`,
  `Social Signals`/`Social Sentiment`→`Social`, `Stocks (US)`→`Stocks`) so
  each subsystem truly gets one message. Live-verified 2026-09-30:
  `pending:["MT4","Social"]` (was 3 groups before canonicalization).
- Message is summary-only: counts + one line per item (max 10), no detail
  blob, link to dashboard. Healthy system-day = silence (no "all clear" spam).
- Old per-item cooldown envs removed: `ALERT_COOLDOWN_HOURS`,
  `ALERT_CRITICAL_COOLDOWN_HOURS`. New knobs: `ALERT_DIGEST_HOUR_ET`,
  `ALERT_DIGEST_ENABLED=0` (evaluate-only).
- Test: `tests/alerts-digest.test.ts` (3 cases). Full suite 151 pass.

## Subsystem direct senders (host canonical + vendored `systems/` mirror, in sync)

Live immediately on next cron run (scripts re-sourced each run, no restart):

| Sender | Change | Effect |
|---|---|---|
| HSI `scripts/hsi-cron.sh` | `--notify-mode action` → `never` | per-run (~15min) signal reports off; P&L stays |
| HSI `scripts/daily_pnl.py` | unchanged | IS the HSI daily message (1/day, 03:30) |
| HSI `scripts/hsi-gateway.sh` | gateway + cron-failure cooldown 1h → 24h | max 1/day each |
| HSI `config/settings.yaml` | `alert_cooldown_minutes` 360 → 1440 | orphan monitor max 1/day |
| FM `observability/alerts.py` | `ALERT_DEBOUNCE_HOURS` 6 → 24 | max 1/day per rule |

## Known residual (by design)

- On an HSI alert day there can be 2 HSI messages (P&L report + alert
  digest) — different content, accepted. Everything else is ≤1/day/system.
- `market-analysis/scripts/analyze.py --telegram` (12:00 weekdays) untouched —
  already 1/day, different (news) domain.
- MT4 `run-daily-trade-monitor.sh` has no Telegram path — nothing to change.
- Dashboard change NOT yet deployed — image still sends per-item until
  rebuild (`paper-research-ea-20260924` → new tag) + `kubectl apply`.
  - 2026-09-30: DEPLOYED as `telegram-digest-20260930b` (canonicalization
    fix; first push `...930` superseded before any digest sent). Verified
    live: `/api/alerts/evaluate` holds 7 items as `pending:["MT4","Social"]`
    pre-18:00 ET, `/api/health` OK.
