---
name: cron-jobs
description: All active cron jobs configured on this machine for work-assistance tasks
type: project
---

# Active Cron Jobs

## ~~Freehunter Job Search~~ (STOPPED 2026-04-15)

Removed — no results after extended run. Scripts remain at `/home/herbert/work-assistance/scripts/freehunter-cron.sh` if needed later.

## ~~Lead Reply Checker~~ (STOPPED 2026-04-15)

Removed — no results after extended run. Script remains at `/home/herbert/work-assistance/scripts/check-lead-replies.js` if needed later.

## Notes

- System timezone: `America/Toronto` (EDT/EST) — cron runs in local time.
- HKT wrapper script uses `TZ=Asia/Hong_Kong date` internally to avoid DST drift.
- To view full crontab: `crontab -l`
- To edit crontab: `crontab -e`
