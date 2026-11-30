#!/bin/bash
# HSI position monitor — checks open HSI option positions and closes at stop/take-profit.
# Default: dry-run (logs what it would do).
# Set HSI_LIVE=1 in env to actually place closing SELL orders on the paper account.
set -o pipefail

# Logs are written to $LOG (the canonical "always write here" file). The crontab
# entry redirects `2>&1` to the same file so cron-level stdout/stderr land in
# the same stream as the Python logger output. This is the contract used by
# hsi-cron.sh as well — keep them in sync if you change the path.
LOG="/home/herbert/financial-assistance/hsi/logs/hsi-monitor.log"
LOCK="/home/herbert/financial-assistance/hsi/.cron_locks/hsi-monitor.lock"
WORKDIR="/home/herbert/financial-assistance/hsi"
PY="$WORKDIR/.venv/bin/python"

MAIN_TIMEOUT=5m
KILL_AFTER=30s
MAX_LOG_SIZE=10000000   # 10MB

ts() { date '+%Y-%m-%d %H:%M:%S %Z'; }
log() { echo "[$(ts)] $*" >> "$LOG"; }

cleanup() {
    log "[cleanup] Received signal"
    pkill -P $$ 2>/dev/null
    rm -f "$LOCK"
    exit 130
}
trap cleanup SIGTERM SIGINT

mkdir -p "$(dirname "$LOCK")" "$(dirname "$LOG")"
if [ -f "$WORKDIR/.env" ]; then
    set -a; source "$WORKDIR/.env"; set +a
fi

# Stale lock
if [ -f "$LOCK" ]; then
    LOCK_AGE=$(($(date +%s) - $(stat -c%Y "$LOCK" 2>/dev/null || echo 0)))
    if [ "$LOCK_AGE" -gt 1800 ] 2>/dev/null; then
        log "[cleanup] Removing stale lock (age=${LOCK_AGE}s)"
        rm -f "$LOCK"
    fi
fi

exec 200>"$LOCK"
if ! flock -n 200; then
    log "[SKIP] Another monitor instance running"
    exit 0
fi

# Log rotation
if [ -f "$LOG" ]; then
    LOG_SIZE=$(stat -c%s "$LOG" 2>/dev/null || echo 0)
    if [ "$LOG_SIZE" -gt "$MAX_LOG_SIZE" ]; then
        mv "$LOG" "${LOG}.$(date '+%Y%m%d-%H%M%S')"
        log "[rotate] Log rotated (was ${LOG_SIZE} bytes)"
    fi
fi

echo "" >> "$LOG"
echo "MONITOR CRON START: $(ts)" >> "$LOG"

# Skip lunch window (12:00-13:00 HKT). HKEX is closed; no quotes change;
# no orders can be filled. Burning a cron cycle for nothing.
HOUR=$(date +%H)
if [ "$HOUR" = "12" ]; then
    log "[skip] Lunch break (12:00-13:00 HKT); HKEX closed"
    flock -u 200; rm -f "$LOCK"
    exit 0
fi

cd "$WORKDIR"

# ── Ensure the Futu OpenD gateway is up before touching the broker ──
# The position monitor used to retry OpenD ~50× for 5 minutes during outages
# before the cron timeout killed it. The gateway helper fast-fails in seconds
# and auto-restarts OpenD; if recovery fails we alert and skip.
# shellcheck source=hsi-gateway.sh
source "$WORKDIR/scripts/hsi-gateway.sh"
if ensure_gateway "monitor"; then
    mark_gateway_up
else
    log "[gateway] DOWN — aborting monitor run (auto-restart failed)"
    alert_gateway_down "monitor"
    flock -u 200; rm -f "$LOCK"
    exit 3    # gateway-down exit code
fi

EXEC_FLAG=""
if [ "${HSI_LIVE:-0}" = "1" ]; then
    EXEC_FLAG="--execute"
    log "[monitor] HSI_LIVE=1 — closing orders will be placed"
else
    log "[monitor] dry-run"
fi

/usr/bin/timeout --signal=TERM --kill-after=$KILL_AFTER $MAIN_TIMEOUT \
    $PY -m hsi.position_monitor $EXEC_FLAG >> "$LOG" 2>&1
EXIT=$?
if [ $EXIT -eq 0 ]; then
    log "[monitor] OK"
elif [ $EXIT -eq 124 ] || [ $EXIT -eq 137 ]; then
    log "[monitor] TIMED OUT"
else
    log "[monitor] FAILED (exit=$EXIT)"
    alert_cron_failure "monitor" "$EXIT"
fi
echo "MONITOR CRON END: $(ts) | exit=$EXIT" >> "$LOG"

flock -u 200
rm -f "$LOCK"
exit $EXIT
