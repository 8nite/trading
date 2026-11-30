#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

LOCK_FILE="data/run-all.lock"

# Exit if another run is active
if [[ -f "$LOCK_FILE" ]]; then
  echo "Lock present ($LOCK_FILE); exiting."
  exit 0
fi

touch "$LOCK_FILE"
trap 'rm -f "$LOCK_FILE"' EXIT

LOG_FILE="logs/run-all-sequential.log"
mkdir -p logs

{
  date -u +"%Y-%m-%dT%H:%M:%SZ"
  echo "Starting sequential run"
  node dist/cli.js all:sequential
  echo "Run finished"
} >>"$LOG_FILE" 2>&1
