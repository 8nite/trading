#!/bin/bash
# Trading cron wrapper — resilient, timeout-guarded, self-healing
# Full pipeline: news_scraper → algo_signals → market-learning → adaptive-trading
#                → telegram-notify → structured_journals → agent_review → graphify
# FIXED 2026-05-21: Changed model to opencode/deepseek-v4-flash-free with variant max
# UPDATED 2026-08-05: Model -> opencode-go/deepseek-v4-flash (0731 build)
# UPDATED 2026-08-27: Model -> opencode-go/muse-spark-1.2-contributor
# UPDATED 2026-09-10: Model -> opencode-go/deepseek-flash (DeepSeek V4.1 Flash)
# UPDATED 2026-09-15: Model -> opencode-go/deepseek-v4-flash (deepseek-flash retired server-side 09-11)
# UPDATED 2026-05-31: Added news scraping, signal pipeline, structured journal, AI agent review
set -o pipefail

# cron PATH lacks ~/.local/bin (rtk, opencode helpers) — export it so agent
# plugin checks resolve inside cron-spawned runs.
export PATH="/home/herbert/.local/bin:$PATH"

LOG="/home/herbert/financial-assistance/logs/trading-cron.log"
LOCK="/home/herbert/financial-assistance/.cron_locks/trading-cron.lock"
OPENCODE="/home/herbert/.opencode/bin/opencode"
MODEL="opencode-go/deepseek-v4-flash"
VARIANT="max"
WORKDIR="/home/herbert/financial-assistance"

# ── Config ──────────────────────────────────────────────────────────
MAIN_TIMEOUT=45m        # Max time for market-learning + adaptive-trading + telegram
GRAPHIFY_TIMEOUT=10m    # Max time for graphify update
KILL_AFTER=30s          # SIGKILL delay after SIGTERM
MAX_LOG_SIZE=50000000   # 50MB — rotate if larger
RETRY_COUNT=1           # Retry failed main run once
LOCK_STALE_AGE=43200    # 12h — force-remove stale lock files older than this (seconds)

# ── Helpers ─────────────────────────────────────────────────────────
ts() { date '+%Y-%m-%d %H:%M:%S %Z'; }
log() { echo "[$(ts)] $*" >> "$LOG"; }

# ── Signal handling ─────────────────────────────────────────────────
cleanup() {
    log "[cleanup] Received signal — killing child processes"
    pkill -P $$ 2>/dev/null
    rm -f "$LOCK"
    echo "" >> "$LOG"
    echo "========================================" >> "$LOG"
    echo "TRADING CRON END: $(ts) | main_exit=130 (interrupted)" >> "$LOG"
    echo "========================================" >> "$LOG"
    log "[cleanup] Done"
    exit 130
}
trap cleanup SIGTERM SIGINT

# ── Pre-flight ──────────────────────────────────────────────────────
mkdir -p "$(dirname "$LOCK")" "$(dirname "$LOG")" "$WORKDIR/logs"

# Load credentials
if [ -f "$WORKDIR/.env" ]; then
    set -a; source "$WORKDIR/.env"; set +a
fi

# Remove stale lock files (older than LOCK_STALE_AGE seconds)
if [ -f "$LOCK" ]; then
    LOCK_AGE=$(($(date +%s) - $(stat -c%Y "$LOCK" 2>/dev/null || echo 0)))
    if [ "$LOCK_AGE" -gt "$LOCK_STALE_AGE" ] 2>/dev/null; then
        log "[cleanup] Removing stale lock file (age=${LOCK_AGE}s > ${LOCK_STALE_AGE}s)"
        rm -f "$LOCK"
    fi
fi

# Acquire lock (non-blocking)
exec 200>"$LOCK"
if ! flock -n 200; then
    log "[SKIP] Another instance is running (lock held). Exiting."
    exit 0
fi

# Log rotation
if [ -f "$LOG" ]; then
    LOG_SIZE=$(stat -c%s "$LOG" 2>/dev/null || echo 0)
    if [ "$LOG_SIZE" -gt "$MAX_LOG_SIZE" ]; then
        mv "$LOG" "${LOG}.$(date '+%Y%m%d-%H%M%S')"
        log "[rotate] Log rotated (was ${LOG_SIZE} bytes)"
        # Keep only last 5 rotated logs
        ls -t "${LOG}."* 2>/dev/null | tail -n +6 | xargs rm -f 2>/dev/null
    fi
fi

echo "" >> "$LOG"
echo "========================================" >> "$LOG"
echo "TRADING CRON START: $(ts)" >> "$LOG"
echo "========================================" >> "$LOG"

# Kill stale opencode processes from previous failed runs (older than 2 hours)
STALE_PIDS=$(pgrep -f "opencode.*run.*(market-learning|adaptive-trading|graphify)" 2>/dev/null || true)
if [ -n "$STALE_PIDS" ]; then
    for pid in $STALE_PIDS; do
        ELAPSED=$(ps -o etimes= -p "$pid" 2>/dev/null || echo 0)
        if [ "$ELAPSED" -gt 7200 ]; then
            log "[cleanup] Killing stale trading run PID $pid (elapsed=${ELAPSED}s)"
            kill "$pid" 2>/dev/null || true
        fi
    done
    sleep 2
fi

cd "$WORKDIR"

# ── Pre-step: News Scraping (new!) ───────────────────────────────────
log "[pre-news] Scraping Yahoo Finance headlines..."
( cd /home/herbert/financial-assistance/algo-trading && \
  /usr/bin/timeout --signal=TERM --kill-after=10s 120s \
    .venv/bin/python -m data.news_scraper --append --limit 15 \
) >> "$LOG" 2>&1
NEWS_EXIT=$?
if [ $NEWS_EXIT -eq 0 ]; then
    log "[pre-news] News scraped and appended to market-learning"
else
    log "[pre-news] News scraper exited $NEWS_EXIT (non-fatal, continuing)"
fi

# ── Pre-step: Fundamentals refresh (P1: SEC filings → LLM summaries) ─
# Refreshes 10-K/10-Q/8-K summaries for current holdings + candidates.
# Hits MongoDB cache first; only calls SEC + LLM when stale.
# Capped at FUNDAMENTALS_LLM_MAX_PER_RUN LLM calls per run.
log "[pre-fundamentals] Refreshing SEC-sourced fundamentals for candidates..."
( cd /home/herbert/financial-assistance/algo-trading && \
  /usr/bin/timeout --signal=TERM --kill-after=15s 180s \
    .venv/bin/python -m signals.fundamentals --refresh-watchlist \
) >> "$LOG" 2>&1
FUND_EXIT=$?
if [ $FUND_EXIT -eq 0 ]; then
    log "[pre-fundamentals] Fundamentals refresh completed"
else
    log "[pre-fundamentals] Fundamentals refresh exited $FUND_EXIT (non-fatal, continuing)"
fi

# ── Pre-step: Algo signal run ────────────────────────────────────────
log "[pre-signals] Running algo-trading signal pipeline..."
/usr/bin/timeout --signal=TERM --kill-after=30s 600s \
    /home/herbert/financial-assistance/algo-trading/.venv/bin/python \
    /home/herbert/financial-assistance/algo-trading/main.py run \
    >> "$LOG" 2>&1
SIGNALS_EXIT=$?
if [ $SIGNALS_EXIT -eq 0 ]; then
    log "[pre-signals] Signal pipeline completed"
else
    log "[pre-signals] Signal pipeline exited $SIGNALS_EXIT (non-fatal, continuing)"
fi

# ── Pre-step: FundManager — circuit breaker check + fresh macro brief ──
# --pretrade runs CB status + log-only macro brief (no Telegram double-ping)
# + pre-event check; sleeves/alerts/metrics/calibration are morning-covered.
# If it fails, the trading cron still completes.
log "[fundmanager] Checking circuit breaker + sending macro brief..."
( cd /home/herbert/financial-assistance && \
  /usr/bin/timeout --signal=TERM --kill-after=15s 180s \
    /home/herbert/financial-assistance/scripts/fundmanager-cron.sh --pretrade \
) >> "$LOG" 2>&1
FM_EXIT=$?
if [ $FM_EXIT -eq 0 ]; then
    log "[fundmanager] Circuit breaker + brief check completed"
else
    log "[fundmanager] FundManager check exited $FM_EXIT (non-fatal)"
fi

# ── Main trading run ────────────────────────────────────────────────
run_main() {
    log "[main] Starting market-learning → adaptive-trading → telegram-notify (timeout=${MAIN_TIMEOUT})"
    /usr/bin/timeout --signal=TERM --kill-after=$KILL_AFTER $MAIN_TIMEOUT \
        $OPENCODE run --dangerously-skip-permissions \
        -m "$MODEL#$VARIANT" \
        "IMPORTANT CONTEXT: The Yahoo Finance news scraper has already run and appended the latest headlines to memory/market-learning/memory.md (look for 'Yahoo Finance News Roundup' at the bottom). The algo-trading signal pipeline (ETL + signals/engine.py with multi-agent debate) has already run and generated BUY/SELL signals in MongoDB.

New tools available for your use:
- Python script 'python -m ai.agent <question>' lets you query our AI trading agent for structured analysis (technicals, fundamentals, risk, screening).
- Python script 'python -m ai.chat --test <question>' lets you send analysis requests through the agent.
- Python script 'python -m data.trade_schema --convert-all' converts free-form journals to structured JSON.

Now: Run the market-learning skill: /market-learning. Then run the adaptive-trading skill: /adaptive-trading. Then notify me via Telegram with a summary of the market insights and trading decisions made today: /telegram-notify." \
        >> "$LOG" 2>&1
    return $?
}

MAIN_EXIT=0
for attempt in $(seq 1 $((RETRY_COUNT + 1))); do
    run_main
    MAIN_EXIT=$?
    if [ $MAIN_EXIT -eq 0 ]; then
        log "[main] Completed successfully (attempt $attempt)"
        break
    elif [ $MAIN_EXIT -eq 124 ] || [ $MAIN_EXIT -eq 137 ]; then
        log "[main] TIMED OUT after ${MAIN_TIMEOUT} (attempt $attempt, exit=$MAIN_EXIT)"
    else
        log "[main] FAILED (attempt $attempt, exit=$MAIN_EXIT)"
    fi
    if [ $attempt -le $RETRY_COUNT ]; then
        log "[main] Retrying in 30s..."
        sleep 30
    fi
done

# ── Post-step: Structured trade journal conversion (new!) ─────────────
log "[post-schema] Converting journals to structured format..."
( cd /home/herbert/financial-assistance/algo-trading && \
  /usr/bin/timeout --signal=TERM --kill-after=10s 60s \
    .venv/bin/python -m data.trade_schema --convert-all \
    --output /home/herbert/financial-assistance/memory/trading-journal/trades-structured.json \
) >> "$LOG" 2>&1
SCHEMA_EXIT=$?
if [ $SCHEMA_EXIT -eq 0 ]; then
    log "[post-schema] Journals converted to structured JSON"
else
    log "[post-schema] Schema conversion exited $SCHEMA_EXIT (non-fatal)"
fi

# ── Post-step: AI Agent position review (new!) ────────────────────────
log "[post-agent] Running AI agent position review..."
( cd /home/herbert/financial-assistance/algo-trading && \
  /usr/bin/timeout --signal=TERM --kill-after=10s 120s \
    .venv/bin/python -c "
import sys
sys.path.insert(0, '.')
try:
    from ai.agent import get_agent
    agent = get_agent()
    result = agent.run('List my current positions and assess portfolio risk. Check the circuit breaker status.')
    print(str(result)[:1500] if result else 'No response')
except Exception as e:
    print(f'Agent error: {e}')
" ) >> "$LOG" 2>&1
AGENT_EXIT=$?
if [ $AGENT_EXIT -eq 0 ]; then
    log "[post-agent] Agent position review completed"
else
    log "[post-agent] Agent review exited $AGENT_EXIT (non-fatal)"
fi

# ── Graphify update ─────────────────────────────────────────────────
log "[graphify] Checking for memory changes..."
GRAPHIFY_CHECK=$(/usr/bin/python3 -c "
import sys
sys.path.insert(0, '$WORKDIR')
try:
    from graphify.detect import detect_incremental
    from pathlib import Path
    result = detect_incremental(Path('memory'))
    changed = result.get('new_total', 0)
    print(f'Changed files: {changed}')
    if changed > 0:
        print('update_needed')
except Exception as e:
    print(f'graphify detect error: {e}')
" 2>&1)
log "[graphify] $GRAPHIFY_CHECK"

if echo "$GRAPHIFY_CHECK" | grep -q "update_needed"; then
    log "[graphify] Running update (timeout=${GRAPHIFY_TIMEOUT})..."
    /usr/bin/timeout --signal=TERM --kill-after=$KILL_AFTER $GRAPHIFY_TIMEOUT \
        $OPENCODE run --dangerously-skip-permissions \
        -m "$MODEL#$VARIANT" \
        "/graphify memory --update" \
        >> "$LOG" 2>&1
    GF_EXIT=$?
    if [ $GF_EXIT -eq 0 ]; then
        log "[graphify] Updated successfully"
    elif [ $GF_EXIT -eq 124 ] || [ $GF_EXIT -eq 137 ]; then
        log "[graphify] TIMED OUT after ${GRAPHIFY_TIMEOUT} — will retry next run"
    else
        log "[graphify] FAILED (exit=$GF_EXIT) — will retry next run"
    fi
elif echo "$GRAPHIFY_CHECK" | grep -q "Changed files: 0"; then
    log "[graphify] No changes — skipped"
else
    log "[graphify] Detect failed — skipping update"
fi

# ── Post-run summary ────────────────────────────────────────────────
echo "" >> "$LOG"
echo "========================================" >> "$LOG"
echo "TRADING CRON END: $(ts) | main_exit=$MAIN_EXIT" >> "$LOG"
echo "========================================" >> "$LOG"

# Release lock
flock -u 200
rm -f "$LOCK"

exit $MAIN_EXIT
