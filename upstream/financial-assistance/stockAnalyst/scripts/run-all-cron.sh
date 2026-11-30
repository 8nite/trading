#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

mkdir -p logs
LOG_FILE="logs/run-all-cron.log"

{
  date -u +"%Y-%m-%dT%H:%M:%SZ"
  echo "Running stock-analyst all job"
  echo "Building TypeScript..."
  npm run build
  node dist/cli.js all
  echo "Run finished"
} >>"$LOG_FILE" 2>&1
