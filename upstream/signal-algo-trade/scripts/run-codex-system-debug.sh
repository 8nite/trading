#!/bin/bash
set -euo pipefail

REPO_ROOT="/home/herbert/signal-algo-trade"
PROMPT_FILE="$REPO_ROOT/prompts/codex-system-debug-prompt.txt"
LOG_ROOT="$REPO_ROOT/logs/codex-system-debug"
LOCK_FILE="$LOG_ROOT/.lock"
OPENCODE_BIN="/home/herbert/.opencode/bin/opencode"
MODEL="opencode-go/muse-spark-1.3-contributor"
VARIANT="max"

mkdir -p "$LOG_ROOT"

exec 9>"$LOCK_FILE"
if ! flock -n 9; then
  echo "[$(date -Iseconds)] Skipping opencode system debug run because a previous run is still active."
  exit 0
fi

if [ ! -x "$OPENCODE_BIN" ]; then
  echo "[$(date -Iseconds)] opencode binary not found at $OPENCODE_BIN"
  exit 1
fi

if [ ! -f "$PROMPT_FILE" ]; then
  echo "[$(date -Iseconds)] Prompt file not found at $PROMPT_FILE"
  exit 1
fi

export HOME="/home/herbert"
export PATH="/home/herbert/.opencode/bin:/home/herbert/.local/bin:/usr/local/bin:/usr/bin:/bin"

RUN_ID="$(date '+%Y%m%d-%H%M%S')"
RUN_DIR="$LOG_ROOT/$RUN_ID"
mkdir -p "$RUN_DIR"
cp "$PROMPT_FILE" "$RUN_DIR/prompt.txt"

echo "[$(date -Iseconds)] Starting opencode system debug run"
echo "[$(date -Iseconds)] Workspace: $REPO_ROOT"
echo "[$(date -Iseconds)] Model: $MODEL"
echo "[$(date -Iseconds)] Run directory: $RUN_DIR"

set +e
"$OPENCODE_BIN" run \
  --model "$MODEL" --variant "$VARIANT" \
  --dangerously-skip-permissions \
  --dir "$REPO_ROOT" \
  < "$PROMPT_FILE" > "$RUN_DIR/session.log" 2>&1
status=$?
set -e

# Capture final output
tail -20 "$RUN_DIR/session.log" > "$RUN_DIR/final-message.txt" 2>/dev/null || true

echo "[$(date -Iseconds)] opencode system debug run finished with status $status"
exit "$status"
