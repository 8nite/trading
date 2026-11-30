#!/usr/bin/env bash
# Quarterly thesis-review cron (Fridays 18:00 ET, 22:00 UTC).
# Re-scores each holding's thesis file and emits sell-overlay signals
# for any health ≤ 4 to memory/market-signals/thesis_review_signals.json.
#
# Part of the AI Berkshire × FundManager port (2026-06-27).
#
# Cost controls (env vars):
#   THESIS_REVIEW_USE_LLM=true   # use DeepSeek V4 Pro max for richer scoring
#   THESIS_REVIEW_LLM_MAX=10     # cap LLM calls per run (default 10)

set -euo pipefail

ROOT="/home/herbert/financial-assistance"
LOG_DIR="$ROOT/logs"
LOG="$LOG_DIR/thesis-review.log"
LOCK="$ROOT/.cron_locks/thesis-review.lock"

mkdir -p "$LOG_DIR" "$ROOT/.cron_locks"

# flock — non-blocking; skip if already running
exec 9>"$LOCK"
if ! flock -n 9; then
  echo "[$(date -u +%FT%TZ)] SKIP: another thesis-review run is in progress" >> "$LOG"
  exit 0
fi

echo "[$(date -u +%FT%TZ)] thesis-review started" >> "$LOG"

cd "$ROOT/algo-trading"
.venv/bin/python tools/thesis_review.py >> "$LOG" 2>&1
RC=$?

echo "[$(date -u +%FT%TZ)] thesis-review finished exit=$RC" >> "$LOG"
exit $RC
