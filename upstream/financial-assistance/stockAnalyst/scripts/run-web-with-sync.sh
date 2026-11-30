#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

LOCK_FILE="data/run-all.lock"
LOG_FILE="logs/run-web-with-sync.log"

mkdir -p logs

{
  date -u +"%Y-%m-%dT%H:%M:%SZ"
  if [[ -f "$LOCK_FILE" ]]; then
    echo "Lock present ($LOCK_FILE); skipping sync."
  else
    echo "Starting background sequential sync..."
    (
      touch "$LOCK_FILE"
      trap 'rm -f "$LOCK_FILE"' EXIT
      echo "[$(date -u +"%Y-%m-%dT%H:%M:%SZ")] Background sync started" >>"$LOG_FILE"
      node dist/cli.js all:sequential || echo "Sequential sync failed"
      echo "[$(date -u +"%Y-%m-%dT%H:%M:%SZ")] Background sync finished" >>"$LOG_FILE"
    ) >>"$LOG_FILE" 2>&1 &
    echo "Background sync PID $! (logs: $LOG_FILE)"
  fi
  echo "Starting Next.js server..."
} >>"$LOG_FILE" 2>&1

# Also surface to stdout so callers see immediate status.
if [[ -f "$LOCK_FILE" ]]; then
  echo "Lock present ($LOCK_FILE); skipping sync."
else
  echo "Background sync started (PID $!) — tail $LOG_FILE for progress."
fi
echo "Starting Next.js server (logs: $LOG_FILE)..."

npm run web:start >>"$LOG_FILE" 2>&1
