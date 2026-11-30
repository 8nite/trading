#!/bin/bash
# Alpaca Trade History Report — fetches last 5 days of filled orders, sends to Telegram.
# Designed to be called from cron after the Daily Market Brief (trading-cron.sh).
set -o pipefail

LOG="/home/herbert/financial-assistance/logs/alpaca-trade-history.log"
LOCK="/home/herbert/financial-assistance/.cron_locks/alpaca-trade-history.lock"
WORKDIR="/home/herbert/financial-assistance"
SCRIPT="$WORKDIR/scripts/alpaca_trade_history.py"

TIMEOUT=5m
KILL_AFTER=10s
MAX_LOG_SIZE=5000000    # 5 MB
LOCK_STALE_AGE=3600     # 1 h

# ── Helpers ─────────────────────────────────────────────────────────
ts() { date '+%Y-%m-%d %H:%M:%S %Z'; }
log() { echo "[$(ts)] $*" >> "$LOG"; }

# ── Pre-flight ──────────────────────────────────────────────────────
mkdir -p "$(dirname "$LOCK")" "$(dirname "$LOG")"

# Load Alpaca credentials
if [ -f "$WORKDIR/.env" ]; then
    set -a; source "$WORKDIR/.env"; set +a
fi

# Stale lock cleanup
if [ -f "$LOCK" ]; then
    LOCK_AGE=$(($(date +%s) - $(stat -c%Y "$LOCK" 2>/dev/null || echo 0)))
    if [ "$LOCK_AGE" -gt "$LOCK_STALE_AGE" ] 2>/dev/null; then
        log "[cleanup] Removing stale lock (age=${LOCK_AGE}s)"
        rm -f "$LOCK"
    fi
fi

# Acquire lock (non-blocking)
exec 200>"$LOCK"
if ! flock -n 200; then
    log "[SKIP] Another instance is running. Exiting."
    exit 0
fi

# Log rotation
if [ -f "$LOG" ] && [ "$(stat -c%s "$LOG" 2>/dev/null || echo 0)" -gt "$MAX_LOG_SIZE" ]; then
    mv "$LOG" "${LOG}.$(date '+%Y%m%d-%H%M%S')"
    log "[rotate] Log rotated"
fi

echo "" >> "$LOG"
echo "========================================" >> "$LOG"
echo "ALPACA TRADE HISTORY START: $(ts)" >> "$LOG"
echo "========================================" >> "$LOG"

# ── Run ─────────────────────────────────────────────────────────────
log "[run] Fetching trade history from Alpaca (timeout=${TIMEOUT})"

/usr/bin/timeout --signal=TERM --kill-after=$KILL_AFTER $TIMEOUT \
    /usr/bin/python3 "$SCRIPT" \
    >> "$LOG" 2>&1
EXIT=$?

if [ $EXIT -eq 0 ]; then
    log "[run] Completed successfully"
elif [ $EXIT -eq 124 ] || [ $EXIT -eq 137 ]; then
    log "[run] TIMED OUT after ${TIMEOUT}"
else
    log "[run] FAILED (exit=$EXIT)"
fi

echo "========================================" >> "$LOG"
echo "ALPACA TRADE HISTORY END: $(ts) | exit=$EXIT" >> "$LOG"
echo "========================================" >> "$LOG"

flock -u 200
rm -f "$LOCK"
exit $EXIT
