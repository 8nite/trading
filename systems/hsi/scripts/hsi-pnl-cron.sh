#!/bin/bash
# HSI daily P&L summary — sends telegram report at end of day (HKT 15:30).
# Reads today's journal, queries open positions + current quotes, computes
# realized + unrealized P&L, formats and sends via Telegram.
set -o pipefail

# Logs are written to $LOG (the canonical "always write here" file). The crontab
# entry redirects `2>&1` to the same file so cron-level stdout/stderr land in
# the same stream as the Python logger output. This is the contract used by
# hsi-cron.sh as well — keep them in sync if you change the path.
LOG="/home/herbert/financial-assistance/hsi/logs/hsi-pnl.log"
LOCK="/home/herbert/financial-assistance/hsi/.cron_locks/hsi-pnl.lock"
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
    log "[SKIP] Another pnl instance running"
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
echo "PNL CRON START: $(ts)" >> "$LOG"

cd "$WORKDIR"

# ── Ensure the Futu OpenD gateway is up ──
# The P&L report queries live positions/quotes from OpenD. During the
# 2026-06-15..17 outage this cron timed out twice and two daily P&L reports
# went missing silently. Fast-fail + alert if OpenD is unreachable.
# shellcheck source=hsi-gateway.sh
source "$WORKDIR/scripts/hsi-gateway.sh"
if ensure_gateway "pnl"; then
    mark_gateway_up
else
    log "[gateway] DOWN — aborting P&L run (auto-restart failed)"
    alert_gateway_down "pnl"
    flock -u 200; rm -f "$LOCK"
    exit 3    # gateway-down exit code
fi

/usr/bin/timeout --signal=TERM --kill-after=$KILL_AFTER $MAIN_TIMEOUT \
    $PY scripts/daily_pnl.py >> "$LOG" 2>&1
EXIT=$?
if [ $EXIT -eq 0 ]; then
    log "[pnl] OK"
elif [ $EXIT -eq 124 ] || [ $EXIT -eq 137 ]; then
    log "[pnl] TIMED OUT"
else
    log "[pnl] FAILED (exit=$EXIT)"
    alert_cron_failure "pnl" "$EXIT"
fi
echo "PNL CRON END: $(ts) | exit=$EXIT" >> "$LOG"

flock -u 200
rm -f "$LOCK"
exit $EXIT
