#!/bin/bash
# ============================================================================
# Daily Trade Monitor Runner
# Runs from cron Mon-Fri. Invokes opencode with Muse Spark 1.3 Contributor
# to monitor signal-api health, check active signals, and auto-fix issues.
#
# Prompt:    /home/herbert/signal-algo-trade/prompts/daily-trade-monitor-prompt.txt
# Log file:  /home/herbert/signal-algo-trade/logs/daily-trade-monitor.log
# ============================================================================
set -euo pipefail

REPO_ROOT="/home/herbert/signal-algo-trade"
PROMPT_FILE="$REPO_ROOT/prompts/daily-trade-monitor-prompt.txt"
LOG_FILE="$REPO_ROOT/logs/daily-trade-monitor.log"
RAW_LOG_DIR="$REPO_ROOT/logs/daily-trade-monitor-runs"
LOCK_FILE="$REPO_ROOT/logs/.daily-trade-monitor.lock"
OPENCODE_BIN="/home/herbert/.opencode/bin/opencode"
TIMEOUT_SECONDS=600
TIMEOUT_KILL_AFTER=30

mkdir -p "$(dirname "$LOCK_FILE")"
mkdir -p "$REPO_ROOT/logs"
mkdir -p "$RAW_LOG_DIR"

exec 9>"$LOCK_FILE"
if ! flock -n 9; then
  echo "[$(date -Iseconds)] Skipping daily trade monitor — a previous run is still active (lock held)." >> "$LOG_FILE"
  exit 0
fi

if [ ! -x "$OPENCODE_BIN" ]; then
  echo "[$(date -Iseconds)] FATAL: opencode binary not found at $OPENCODE_BIN" >> "$LOG_FILE"
  exit 1
fi

if [ ! -f "$PROMPT_FILE" ]; then
  echo "[$(date -Iseconds)] FATAL: prompt file not found at $PROMPT_FILE" >> "$LOG_FILE"
  exit 1
fi

export HOME="/home/herbert"
export PATH="/home/herbert/.opencode/bin:/home/herbert/.local/bin:/usr/local/bin:/usr/bin:/bin"

echo "[$(date -Iseconds)] Starting daily trade monitor (Muse Spark 1.3 Contributor)" >> "$LOG_FILE"
echo "[$(date -Iseconds)] Workspace: $REPO_ROOT" >> "$LOG_FILE"
echo "[$(date -Iseconds)] Model: opencode-go/muse-spark-1.3-contributor (variant: xhigh)" >> "$LOG_FILE"

RUN_ID="$(date '+%Y%m%d-%H%M%S')"
RAW_LOG_FILE="$RAW_LOG_DIR/$RUN_ID.log"

set +e
(
  cd "$REPO_ROOT" || exit 1
  timeout -k "$TIMEOUT_KILL_AFTER" "$TIMEOUT_SECONDS" \
    "$OPENCODE_BIN" run \
      --auto \
      --model "opencode-go/muse-spark-1.3-contributor#xhigh" \
      --format json \
      < "$PROMPT_FILE" > "$RAW_LOG_FILE" 2>&1
)
status=$?
set -e

echo "[$(date -Iseconds)] Daily trade monitor finished with exit code $status" >> "$LOG_FILE"
echo "[$(date -Iseconds)] Raw opencode log: $RAW_LOG_FILE" >> "$LOG_FILE"

if [ "$status" -eq 124 ]; then
  echo "[$(date -Iseconds)] WARNING: Trade monitor timed out after ${TIMEOUT_SECONDS}s" >> "$LOG_FILE"
fi

if [ "$status" -ne 0 ]; then
  {
    echo "[$(date -Iseconds)] Last 80 lines from failed monitor raw log:"
    tail -80 "$RAW_LOG_FILE"
  } >> "$LOG_FILE"
fi

exit "$status"
