#!/bin/bash
# HSI options cron wrapper — matches the resilience pattern of scripts/trading-cron.sh
# Pipeline: fetch_data → run_signal (default dry-run, --execute only if HSI_LIVE=1) → log
#
# Schedule: 3× daily at HKT 09:35 / 12:00 / 15:00 (set in crontab with TZ=Asia/Hong_Kong).
# Trade window gate: 09:35-11:00 + 14:00-15:30 HKT only. The 12:00 slot is in lunch
# (always refused) — kept as a snapshot signal run for journal continuity.
#
# Default behavior: dry-run (no orders placed). Set HSI_LIVE=1 in env to actually
# place paper orders. NEVER add --force; the time-window gate is there for safety.
set -o pipefail

LOG="/home/herbert/financial-assistance/hsi/logs/hsi-cron.log"
LOCK="/home/herbert/financial-assistance/hsi/.cron_locks/hsi-cron.lock"
WORKDIR="/home/herbert/financial-assistance/hsi"
PY="$WORKDIR/.venv/bin/python"

# Config
MAIN_TIMEOUT=15m
KILL_AFTER=30s
MAX_LOG_SIZE=20000000   # 20MB
RETRY_COUNT=1
LOCK_STALE_AGE=43200    # 12h

# Helpers
ts() { date '+%Y-%m-%d %H:%M:%S %Z'; }
log() { echo "[$(ts)] $*" >> "$LOG"; }

# Signal handling
cleanup() {
    log "[cleanup] Received signal — killing children"
    pkill -P $$ 2>/dev/null
    rm -f "$LOCK"
    echo "TRADING CRON END: $(ts) | interrupted" >> "$LOG"
    exit 130
}
trap cleanup SIGTERM SIGINT

# Pre-flight
mkdir -p "$(dirname "$LOCK")" "$(dirname "$LOG")" "$WORKDIR/logs"
if [ -f "$WORKDIR/.env" ]; then
    set -a; source "$WORKDIR/.env"; set +a
fi

# Stale lock
if [ -f "$LOCK" ]; then
    LOCK_AGE=$(($(date +%s) - $(stat -c%Y "$LOCK" 2>/dev/null || echo 0)))
    if [ "$LOCK_AGE" -gt "$LOCK_STALE_AGE" ] 2>/dev/null; then
        log "[cleanup] Removing stale lock (age=${LOCK_AGE}s)"
        rm -f "$LOCK"
    fi
fi

# Acquire lock
exec 200>"$LOCK"
if ! flock -n 200; then
    log "[SKIP] Another instance running (lock held)"
    exit 0
fi

# Log rotation
if [ -f "$LOG" ]; then
    LOG_SIZE=$(stat -c%s "$LOG" 2>/dev/null || echo 0)
    if [ "$LOG_SIZE" -gt "$MAX_LOG_SIZE" ]; then
        mv "$LOG" "${LOG}.$(date '+%Y%m%d-%H%M%S')"
        log "[rotate] Log rotated (was ${LOG_SIZE} bytes)"
        ls -t "${LOG}."* 2>/dev/null | tail -n +4 | xargs rm -f 2>/dev/null
    fi
fi

echo "" >> "$LOG"
echo "========================================" >> "$LOG"
echo "HSI CRON START: $(ts)" >> "$LOG"
echo "========================================" >> "$LOG"

# Skip the lunch window entirely (12:00-13:00 HKT). The market is closed, the
# pipeline would just produce a "HOLD" decision + "ABSOLUTE block" log line.
# No point burning 3 fetches and 3 OpenD connections for a guaranteed no-op.
HOUR=$(date +%H)
if [ "$HOUR" = "12" ]; then
    log "[skip] Lunch break (12:00-13:00 HKT); HKEX closed"
    flock -u 200; rm -f "$LOCK"
    exit 0
fi

cd "$WORKDIR"

# ── Step 0: Ensure the Futu OpenD gateway is up ──────────────────────
# Source the gateway helper and try to (re)start OpenD if it is not listening.
# If it cannot be brought up, alert once per incident and skip this run —
# every downstream step (fetch, signal, execute) needs the gateway.
# shellcheck source=hsi-gateway.sh
source "$WORKDIR/scripts/hsi-gateway.sh"
if ensure_gateway "cron"; then
    mark_gateway_up
else
    log "[gateway] DOWN — aborting cron run (auto-restart failed)"
    alert_gateway_down "cron"
    flock -u 200; rm -f "$LOCK"
    exit 3    # distinct exit code: gateway-down (vs 124 timeout / 1 generic)
fi

# ── Step 1: Fetch data ──────────────────────────────────────────────
log "[fetch] Refreshing HSI history + option chain"
/usr/bin/timeout --signal=TERM --kill-after=$KILL_AFTER 5m \
    $PY scripts/fetch_data.py >> "$LOG" 2>&1
FETCH_EXIT=$?
if [ $FETCH_EXIT -eq 0 ]; then
    log "[fetch] OK"
else
    log "[fetch] FAILED (exit=$FETCH_EXIT) — signal run will be skipped"
    log "[skip] aborting cron run"
    alert_cron_failure "fetch" "$FETCH_EXIT"
    flock -u 200; rm -f "$LOCK"
    exit $FETCH_EXIT
fi

# ── Step 2: Run signal (default dry-run; --execute only if HSI_LIVE=1) ──
log "[signal] Running HSI signal pipeline"
EXEC_FLAG=""
if [ "${HSI_LIVE:-0}" = "1" ]; then
    EXEC_FLAG="--execute"
    log "[signal] HSI_LIVE=1 — orders will be placed"
else
    log "[signal] dry-run (set HSI_LIVE=1 in env to actually place orders)"
fi
/usr/bin/timeout --signal=TERM --kill-after=$KILL_AFTER $MAIN_TIMEOUT \
    $PY scripts/run_signal.py $EXEC_FLAG --notify-mode never >> "$LOG" 2>&1
SIGNAL_EXIT=$?
if [ $SIGNAL_EXIT -eq 0 ]; then
    log "[signal] OK"
elif [ $SIGNAL_EXIT -eq 124 ] || [ $SIGNAL_EXIT -eq 137 ]; then
    log "[signal] TIMED OUT (exit=$SIGNAL_EXIT)"
else
    log "[signal] FAILED (exit=$SIGNAL_EXIT)"
    alert_cron_failure "signal" "$SIGNAL_EXIT"
fi

echo "TRADING CRON END: $(ts) | signal_exit=$SIGNAL_EXIT" >> "$LOG"
echo "========================================" >> "$LOG"

flock -u 200
rm -f "$LOCK"
exit $SIGNAL_EXIT
