---
date_modified: 2026-06-18
tags: [hsi, infra, gateway, opend, futu, cron, reliability, alerting]
related: [[hsi-options-fixes-2026-06-15]], [[hsi-options-fixes-2026-06-11]], [[2026-06-15-vixie-cron-ignores-tz]]
---

# HSI Gateway Auto-Restart + Outage Alerting

## What happened (the incident)

OpenD (the Futu broker gateway on `127.0.0.1:11111`) went down on
**2026-06-15 ~21:00 EDT** and stayed down for **~49 hours** until
**2026-06-17 ~22:00 EDT**. Recovery was manual (someone restarted it).

Impact during the outage:
- **60 trading-cron fetch timeouts** (5 min CPU burn each)
- **60 position-monitor timeouts** (same retry-then-die pattern)
- **2 missed daily P&L reports** (2026-06-16, 2026-06-17)
- **Zero alerts** — fully silent for 2 days

## Root cause

`hsi/scripts/hsi-gateway.sh` already contained a complete, correct
`ensure_gateway()` helper (health check via `ss`, `setsid nohup` restart,
socket-bind wait), but **no cron script sourced it**. The file header claimed
it was "sourced by hsi-cron.sh / hsi-monitor-cron.sh / hsi-pnl-cron.sh" —
aspirational, not actual. The fix was started on 2026-06-17 but never finished.

Compounding it: nothing raised an alert on `ECONNREFUSED`. Both the monitor
and the trading crons retried OpenD ~50× for 5 minutes each, then the cron
`timeout` killed them. The position monitor provides zero value during a
gateway outage.

## What was changed (2026-06-18)

1. **`hsi-gateway.sh`** — added two new exported functions:
   - `alert_gateway_down [caller]` — sends one Telegram alert per incident,
     then quiet for `GATEWAY_ALERT_COOLDOWN` (default 1h) so a multi-hour
     outage does not spam every 15-min cycle. No-op if
     `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID` unset or send script missing.
     Telegram is HTTP — independent of OpenD — so the alert path works during
     an OpenD outage.
   - `mark_gateway_up` — clears incident state (`/tmp/hsi-gateway-state/`)
     so the next outage is treated as a fresh incident with a new alert.
   Cooldown state is tracked in `/tmp/hsi-gateway-state/{down_since,last_alert}`.

2. **All three cron wrappers** (`hsi-cron.sh`, `hsi-monitor-cron.sh`,
   `hsi-pnl-cron.sh`) now `source hsi-gateway.sh` and call `ensure_gateway`
   as **Step 0**, before any broker contact:
   - On success → `mark_gateway_up` and proceed.
   - On failure → `alert_gateway_down`, log, release lock, **exit 3**
     (distinct from 124 timeout / 1 generic). The monitor in particular now
     fast-fails in seconds instead of burning 5 min.

## What this prevents

- Future OpenD outages auto-recover (one restart attempt per cron run).
- If restart fails, the human learns within ~15 min via Telegram, not 2 days.
- Cron CPU is no longer burned retrying a dead socket for 5 minutes × N runs.
- Missed P&L reports become visible (the alert explicitly names the cron).

## Gotchas to respect

- **Contract**: `hsi-gateway.sh` requires the caller to define `log()` and
  `ts()` and to have already `source`d `hsi/.env`. All three cron wrappers
  already do both, so the source-and-call pattern drops in cleanly.
- **Telegram env vars** must be in `.env` for alerts to fire. If unset,
  `alert_gateway_down` is a silent no-op (by design — don't crash the cron
  on a missing notifier).
- **Exit code 3** is now reserved for gateway-down across all three crons.
  Any external monitor/alerting that parses cron exit codes should treat 3
  as "OpenD unreachable" distinct from 124 (timeout) and 1 (generic fail).
- **Cooldown state is in `/tmp`** — clears on reboot, which is fine: a fresh
  boot is a natural incident boundary.

## Files touched

- `hsi/scripts/hsi-gateway.sh` — added `alert_gateway_down`, `mark_gateway_up`,
  cooldown tunables.
- `hsi/scripts/hsi-cron.sh` — source + Step 0 guard.
- `hsi/scripts/hsi-monitor-cron.sh` — source + Step 0 guard.
- `hsi/scripts/hsi-pnl-cron.sh` — source + Step 0 guard.

## Related fixes shipped the same day

- [[hsi-options-fixes-2026-06-18]] — order idempotency, exit journaling,
  README stop/TP docs. (companion note)
