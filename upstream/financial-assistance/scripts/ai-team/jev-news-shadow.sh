#!/bin/bash
# Jev news pre-filter shadow (top-50 universe, advisory-only).
# Same inputs as news-benefit.sh, verdicts from Jev SystemOne (free tier)
# into algo_trading.jev_news_shadow + jev_news_shadow_outcomes.
# Guarded OFF by default (JEV_SHADOW_ENABLED=1 on the crontab line to arm;
# JEV_ENABLED=1 arms call_jev). Advisory-only: rows never enter the score
# blend, debate, or sizing.
set -o pipefail

WORKDIR="/home/herbert/financial-assistance/algo-trading"
PY="/home/herbert/financial-assistance/algo-trading/.venv/bin/python"
STATE_DIR="/home/herbert/financial-assistance/.ai-team"
LOG="/home/herbert/financial-assistance/logs/jev-news-shadow.log"
LOCK="/home/herbert/financial-assistance/.cron_locks/jev-news-shadow.lock"

source /home/herbert/financial-assistance/scripts/ai-team/ai-team-common.sh
ai_load_env

mkdir -p "$STATE_DIR" "$(dirname "$LOCK")" "$(dirname "$LOG")"

if ! ai_lock "$LOCK"; then exit 0; fi
trap 'rm -f "$LOCK"' EXIT

cd "$WORKDIR" || exit 1

ts() { date '+%Y-%m-%d %H:%M:%S %Z'; }
echo "[$(ts)] === jev-news-shadow start ===" >> "$LOG"

if [ "${JEV_SHADOW_ENABLED:-0}" != "1" ]; then
  echo "[$(ts)] disabled (JEV_SHADOW_ENABLED!=1) — no-op" >> "$LOG"
  exit 0
fi
if [ "${JEV_ENABLED:-0}" != "1" ]; then
  echo "[$(ts)] disabled (JEV_ENABLED!=1) — no-op" >> "$LOG"
  exit 0
fi

TRADING_DATE=$(TZ="America/New_York" date +%F)

# Preflight: fail fast with a clear message if the provider code regressed
# (2026-11-06 incident: ImportError on call_jev killed the whole run).
"$PY" -c "from signals.agents.llm_router import call_jev" >> "$LOG" 2>&1 || {
  echo "[$(ts)] PREFLIGHT FAIL: call_jev not importable — provider code regressed, aborting" >> "$LOG"; exit 1; }

"$PY" -m signals.jev_news_shadow collect --date "$TRADING_DATE" >> "$LOG" 2>&1 || {
  echo "[$(ts)] collect failed" >> "$LOG"; exit 1; }

# Resolve the last 8 dates (idempotent upserts; immature rows skip honestly).
for i in 1 2 3 4 5 6 7 8; do
  D=$(date -d "$TRADING_DATE -$i days" +%F)
  "$PY" -m signals.jev_news_shadow resolve --date "$D" >> "$LOG" 2>&1 || true
done

# Head-to-head table (Jev vs LLM pilot) — the standing re-read, every run.
"$PY" -m signals.jev_news_shadow compare >> "$LOG" 2>&1 || true

echo "[$(ts)] === jev-news-shadow end ===" >> "$LOG"
