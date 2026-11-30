---
date_modified: 2026-06-15
tags: [lessons, cron, timezone, gotcha, system-wide]
projects: [financial-assistance, market-analysis, all]
---

# Lesson: Vixie cron ignores `TZ=` in user crontabs

## The bug

User crontab schedule:
```
TZ=Asia/Hong_Kong */15 9-15 * * 1-5 /home/herbert/financial-assistance/hsi/scripts/hsi-cron.sh
```

This was intended to fire every 15 minutes during HKT 09:00-15:30 Monday-Friday.
**It didn't.** Cron ran in system TZ (EDT, UTC-4) and fired during EDT 9-15,
which is HKT 21:03 — a 12-hour offset in the wrong direction.

## The cause

Vixie cron (the default cron on Debian/Ubuntu) does **not** honor the `TZ=`
environment variable in user crontabs. The `TZ=` prefix is supported in
`/etc/cron.d/` files but is silently ignored in per-user crontabs.

Other crons (vixie/cronie on RHEL, dcron, fcron) may behave differently. The
Ubuntu 24.04 default is vixie.

Verified by:
- `man 5 crontab` documents the `TZ=` syntax but only mentions system-wide
  cron files
- `journalctl -u cron` shows the HSI crontab entries were never invoked
  during their intended window
- Other cron jobs (k3s, gws, market-analysis) that didn't use `TZ=` fired
  correctly on their EDT/UTC schedules

## How to detect this in the future

Symptoms:
- A cron-scheduled script has the right schedule on paper but its log file
  stops getting entries
- `journalctl -u cron | grep <script_name>` shows no invocations during the
  intended window
- Other unrelated cron jobs fire normally (daemon is fine)
- Manual runs of the script work fine

Test in 5 minutes:
```bash
# Will fire only in system TZ, not in HKT
crontab -l | grep "TZ=Asia"
# If you see this, the schedule is wrong.
```

## How to fix

Three options, in order of preference:

### Option 1: Convert to system TZ at scheduling time
Convert HKT 09:00-15:30 to EDT 21:00-03:30 with day-of-week math:
```
# HKT 09:00-11:45 = EDT 21:00-23:45 of previous day
*/15 21-23 * * 0-4 /path/to/script  # Sun-Thu in EDT = Mon-Fri in HKT
# HKT 12:00-15:30 = EDT 00:00-03:30 of same day
*/15 0-3 * * 1-5 /path/to/script    # Mon-Fri in EDT = Mon-Fri in HKT
```

### Option 2: Use `/etc/cron.d/` files
`/etc/cron.d/` files DO honor `TZ=` (it was added for this purpose in vixie
cron). Drop a file with the schedule and TZ:
```bash
# /etc/cron.d/hsi-signal
TZ=Asia/Hong_Kong
*/15 9-15 * * 1-5 herbert /home/herbert/financial-assistance/hsi/scripts/hsi-cron.sh >> /home/herbert/financial-assistance/hsi/logs/hsi-cron.log 2>&1
```
Requires root, but works correctly with TZ.

### Option 3: Let the script gate on TZ internally
Schedule the script to fire often (every 15 min, 24/7) and have the script
itself check the time and exit early if outside the trading window. This
wastes some cron cycles but is the most robust to TZ confusion.

The HSI scripts already do Option 3 (`time_window.py` enforces HKT 9-15).
I went with **Option 1 + Option 3 as defense-in-depth** — fixed the schedule
in crontab AND kept the script's internal gate. If cron is mis-tuned again
in the future, the gate will still refuse.

## What to do for other projects

Check all user crontabs on this server for `TZ=`:

```bash
crontab -l | grep -E "^\s*TZ="
```

If any line starts with `TZ=` and it's a per-user crontab, the TZ is being
ignored. Convert or migrate to `/etc/cron.d/`.

## Related

- `man 5 crontab` — note about `TZ=` being system-file only
- [[hsi-options-fixes-2026-06-15]] — the original incident
