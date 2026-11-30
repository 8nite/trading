#!/bin/bash
# HSI Futures poller cron wrapper — runs every 15m 24/5 (Sun evening -> Fri evening)
set -o pipefail

LOG="/home/herbert/financial-assistance/hsi/logs/hsi-futures-poll.log"
LOCK="/home/herbert/financial-assistance/hsi/.cron_locks/hsi-futures-poll.lock"
WORKDIR="/home/herbert/financial-assistance/hsi"
PY="$WORKDIR/.venv/bin/python"

mkdir -p "$(dirname "$LOCK")" "$(dirname "$LOG")" "$WORKDIR/logs"
if [ -f "$WORKDIR/.env" ]; then
    set -a; source "$WORKDIR/.env"; set +a
fi

exec 200>"$LOCK"
if ! flock -n 200; then
    exit 0
fi

/usr/bin/timeout --signal=TERM --kill-after=30s 2m "$PY" "$WORKDIR/scripts/poll_futures.py" >> "$LOG" 2>&1
