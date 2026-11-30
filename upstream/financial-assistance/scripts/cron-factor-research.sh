#!/usr/bin/env bash
# Weekly factor-research cron (Saturdays 10:00 ET, 14:00 UTC).
# Fetches recent arXiv q-fin.* papers, parses PDFs, runs LLM extraction
# of tradable factors, and persists to MongoDB `factor_research` for the
# debate prompt's FACTOR RESEARCH block.
#
# Part of the QuantMind × FundManager port (2026-06-28).
#
# Cost controls (env vars):
#   FACTOR_RESEARCH_LLM_MAX_PER_RUN=8   # cap LLM calls per run (default 8)
#   LLM_DAILY_COST_CAP_USD=10.0         # global cap (router-enforced)
#   FACTOR_RESEARCH_CATEGORIES=...      # comma-separated arXiv cats
#   FACTOR_RESEARCH_ENABLED=true        # global on/off switch

set -euo pipefail

ROOT="/home/herbert/financial-assistance"
LOG_DIR="$ROOT/logs"
LOG="$LOG_DIR/factor-research.log"
LOCK="$ROOT/.cron_locks/factor-research.lock"

mkdir -p "$LOG_DIR" "$ROOT/.cron_locks"

# flock — non-blocking; skip if already running
exec 9>"$LOCK"
if ! flock -n 9; then
  echo "[$(date -u +%FT%TZ)] SKIP: another factor-research run is in progress" >> "$LOG"
  exit 0
fi

echo "[$(date -u +%FT%TZ)] factor-research started" >> "$LOG"

cd "$ROOT/algo-trading"
.venv/bin/python -m research --refresh --days 7 --max 20 >> "$LOG" 2>&1
RC=$?

echo "[$(date -u +%FT%TZ)] factor-research finished exit=$RC" >> "$LOG"
exit $RC
