#!/bin/bash
# Daily news → stock-benefit analysis (top-50 universe, advisory-only).
# One LLM call/day: top-50 candidates + last-24h news_articles → validated
# benefit|harm rows in algo_trading.news_benefit + T+1/T+5 outcomes.
# Guarded OFF by default (NEWS_BENEFIT_ENABLED=1 on the crontab line to arm).
# Advisory-only: rows never enter the score blend, debate, or sizing.
set -o pipefail

WORKDIR="/home/herbert/financial-assistance/algo-trading"
PY="/home/herbert/financial-assistance/algo-trading/.venv/bin/python"
STATE_DIR="/home/herbert/financial-assistance/.ai-team"
LOG="/home/herbert/financial-assistance/logs/news-benefit.log"
LOCK="/home/herbert/financial-assistance/.cron_locks/news-benefit.lock"

source /home/herbert/financial-assistance/scripts/ai-team/ai-team-common.sh
ai_load_env
# Structured single-shot call — high is plenty (xhigh is for debates/briefs).
AI_VARIANT="high"

mkdir -p "$STATE_DIR" "$(dirname "$LOCK")" "$(dirname "$LOG")"

if ! ai_lock "$LOCK"; then exit 0; fi
trap 'rm -f "$LOCK"' EXIT

# Module imports (signals.*, db.*) resolve from the algo-trading root.
cd "$WORKDIR" || exit 1

ts() { date '+%Y-%m-%d %H:%M:%S %Z'; }
echo "[$(ts)] === news-benefit start ===" >> "$LOG"

if [ "${NEWS_BENEFIT_ENABLED:-0}" != "1" ]; then
  echo "[$(ts)] disabled (NEWS_BENEFIT_ENABLED!=1) — no-op" >> "$LOG"
  exit 0
fi

TRADING_DATE=$(TZ="America/New_York" date +%F)
INPUT="$STATE_DIR/news-benefit-input.json"
RAW="$STATE_DIR/news-benefit-raw.json"
VALID="$STATE_DIR/news-benefit-valid.json"

"$PY" -m signals.news_benefit input --date "$TRADING_DATE" --out "$INPUT" >> "$LOG" 2>&1 || {
  echo "[$(ts)] input build failed" >> "$LOG"; exit 1; }

TICKERS=$(python3 -c "import json;print(len(json.load(open('$INPUT'))['universe']))")
ARTICLES=$(python3 -c "import json;print(len(json.load(open('$INPUT'))['articles']))")
if [ "$TICKERS" = "0" ] || [ "$ARTICLES" = "0" ]; then
  echo "[$(ts)] nothing to analyze (tickers=$TICKERS articles=$ARTICLES) — no LLM spend" >> "$LOG"
  exit 0
fi

# Backticks would execute inside the unquoted heredoc — neutralize like ai-team-common.
cat > "$STATE_DIR/prompt-news-benefit.txt" <<EOF
[CURRENT DATE: $TRADING_DATE (America/New_York trading date)]

You are the daily news-benefit analyzer. You turn the last 24h of headlines
into per-ticker benefit|harm notes for the top-50 Fund Manager universe.
You are ADVISORY — you never score, rank, buy, sell, or size anything.

INPUT (universe tickers + fresh articles with ids):
$(cat "$INPUT" | tr '`' "'")

TASK: write ONLY this JSON to $RAW (valid JSON, no fences):
{"items": [{"ticker": "SYM", "direction": "benefit|harm",
  "magnitude": 0.0-1.0, "horizon": "T+1|T+5",
  "reason": "<=140 chars, names the news event",
  "invalidation": "<=160 chars, what proves this wrong",
  "article_ids": ["<=8 ids from the input"]}]}

RULES:
- Universe-only: every ticker must come from the input universe list. Omit
  tickers with no material news (absence = neutral, no row owed).
- Both sides: emit benefit rows AND harm rows where the news warrants it.
- One row per ticker max. Max 50 rows. No other keys — never emit
  lots/shares/qty/order/exec/shell/http or any trading directive.
- Quote only input article ids. Unknown = omit the row, never guess.
EOF

( cd "$WORKDIR" && /usr/bin/timeout --signal=TERM --kill-after=15s 20m \
  "$AI_OPENCODE" run --auto -m "$AI_MODEL#$AI_VARIANT" \
  "$(cat "$STATE_DIR/prompt-news-benefit.txt")" ) >> "$LOG" 2>&1

if [ ! -s "$RAW" ]; then
  echo "[$(ts)] LLM produced no output — no rows stored" >> "$LOG"
  exit 1
fi

"$PY" -m signals.news_benefit validate --in "$RAW" --date "$TRADING_DATE" --out "$VALID" >> "$LOG" 2>&1 || {
  echo "[$(ts)] validation failed — no rows stored" >> "$LOG"; exit 1; }

"$PY" -m signals.news_benefit store --in "$VALID" >> "$LOG" 2>&1 || {
  echo "[$(ts)] store failed" >> "$LOG"; exit 1; }

# Resolve the last 8 dates (idempotent upserts; immature rows skip honestly).
for i in 1 2 3 4 5 6 7 8; do
  D=$(date -d "$TRADING_DATE -$i days" +%F)
  "$PY" -m signals.news_benefit resolve --date "$D" >> "$LOG" 2>&1 || true
done

echo "[$(ts)] === news-benefit end ===" >> "$LOG"
