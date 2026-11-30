#!/bin/bash
# Algo Trading: Weekly review — debug, performance analysis, and fine-tuning
# Runs Tuesday and Friday at 4:30 PM ET via crontab
# FIXED 2026-05-21: Switched from claude to opencode with Qwen3.6 Plus Free
# UPDATED 2026-10-09: Model -> opencode-go/muse-spark-1.3-contributor
set -o pipefail

LOG_FILE="/home/herbert/financial-assistance/logs/algo-trading-review.log"
PROMPT_FILE="/home/herbert/financial-assistance/algo-trading/scripts/review-prompt.txt"
OPENCODE="/home/herbert/.opencode/bin/opencode"
MODEL="opencode-go/muse-spark-1.3-contributor"
VARIANT="max"
LOCK="/home/herbert/financial-assistance/.cron_locks/algo-review.lock"

# ── Config ──────────────────────────────────────────────────────────
REVIEW_TIMEOUT=30m
KILL_AFTER=30s
MAX_LOG_SIZE=20000000  # 20MB

# ── Helpers ─────────────────────────────────────────────────────────
ts() { date '+%Y-%m-%d %H:%M:%S %Z'; }
log() { echo "[$(ts)] $*" >> "$LOG_FILE"; }

# ── Signal handling ─────────────────────────────────────────────────
cleanup() {
    log "[cleanup] Received signal — killing child processes"
    pkill -P $$ 2>/dev/null
    rm -f "$LOCK"
    exit 130
}
trap cleanup SIGTERM SIGINT

# ── Pre-flight ──────────────────────────────────────────────────────
mkdir -p "$(dirname "$LOCK")" "$(dirname "$LOG_FILE")"

# Acquire lock
exec 200>"$LOCK"
if ! flock -n 200; then
    log "[SKIP] Another review instance is running. Exiting."
    exit 0
fi

# Log rotation
if [ -f "$LOG_FILE" ]; then
    LOG_SIZE=$(stat -c%s "$LOG_FILE" 2>/dev/null || echo 0)
    if [ "$LOG_SIZE" -gt "$MAX_LOG_SIZE" ]; then
        mv "$LOG_FILE" "${LOG_FILE}.$(date '+%Y%m%d-%H%M%S')"
        log "[rotate] Log rotated (was ${LOG_SIZE} bytes)"
        ls -t "${LOG_FILE}."* 2>/dev/null | tail -n +4 | xargs rm -f 2>/dev/null
    fi
fi

echo "" >> "$LOG_FILE"
echo "========================================" >> "$LOG_FILE"
echo "Review started: $(ts)" >> "$LOG_FILE"
echo "========================================" >> "$LOG_FILE"

# Kill stale opencode processes from previous failed runs (older than 2 hours)
STALE_PIDS=$(pgrep -f "opencode.*run.*(review|algo.*trading)" 2>/dev/null || true)
if [ -n "$STALE_PIDS" ]; then
    for pid in $STALE_PIDS; do
        ELAPSED=$(ps -o etimes= -p "$pid" 2>/dev/null || echo 0)
        if [ "$ELAPSED" -gt 7200 ]; then
            log "[cleanup] Killing stale opencode PID $pid (elapsed=${ELAPSED}s)"
            kill "$pid" 2>/dev/null || true
        fi
    done
    sleep 2
fi

# ── Run review ──────────────────────────────────────────────────────
if [ ! -f "$PROMPT_FILE" ]; then
    log "[ERROR] Prompt file not found: $PROMPT_FILE"
    exit 1
fi

/usr/bin/timeout --signal=TERM --kill-after=$KILL_AFTER $REVIEW_TIMEOUT \
    "$OPENCODE" run --dangerously-skip-permissions -m "$MODEL" --variant "$VARIANT" \
    --dir "/home/herbert/financial-assistance/algo-trading" \
    < "$PROMPT_FILE" \
    >> "$LOG_FILE" 2>&1
EXIT_CODE=$?

if [ $EXIT_CODE -eq 0 ]; then
    log "[review] Completed successfully"
elif [ $EXIT_CODE -eq 124 ] || [ $EXIT_CODE -eq 137 ]; then
    log "[review] TIMED OUT after ${REVIEW_TIMEOUT} (exit=$EXIT_CODE)"
else
    log "[review] FAILED (exit=$EXIT_CODE)"
fi

echo "Review finished: $(ts) | exit=$EXIT_CODE" >> "$LOG_FILE"

# Release lock
flock -u 200
rm -f "$LOCK"

exit $EXIT_CODE
