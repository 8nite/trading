#!/bin/bash
# FundManager — Cron wrapper for the new risk/observability/macro tasks.
# Resilient, timeout-guarded, self-healing. Mirrors trading-cron.sh style.
#
# Runs:
#   1. Pre-market brief   — daily macro events (next 24h) + risk posture
#   2. Circuit-breaker check + auto-halt log
#   3. Metrics flush
#   4. Sleeve attribution (current P&L by sleeve)
#   5. Signal calibration check (CALIBRATION_MODE flag; architecture C1)
#   6. (Optional) Black-swan scan if invoked with --eod
#
# Usage:
#   fundmanager-cron.sh           # morning brief
#   fundmanager-cron.sh --eod     # end-of-day (also runs black-swan)
#   fundmanager-cron.sh --pretrade # light pre-trade gate for trading-cron.sh:
#                                 # CB status + fresh macro brief (log only,
#                                 # no Telegram) + pre-event check. Skips the
#                                 # morning-covered sleeves/alerts/metrics/
#                                 # calibration so the 13:00 main run doesn't
#                                 # duplicate the 08:00 morning run.
set -o pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKDIR="/home/herbert/financial-assistance"
VENV="$WORKDIR/algo-trading/.venv"
PY="$VENV/bin/python"

LOG="/home/herbert/financial-assistance/logs/fundmanager-cron.log"
LOCK="/home/herbert/financial-assistance/.cron_locks/fundmanager-cron.lock"

EOD_FLAG=""
DRY_RUN=""
PRETRADE=""
for arg in "$@"; do
    case "$arg" in
        --eod) EOD_FLAG="1" ;;
        --dry-run) DRY_RUN="1" ;;
        --pretrade) PRETRADE="1" ;;
    esac
done

# ── Config ─────────────────────────────────────────────────────────────
MORNING_TIMEOUT=5m
EOD_TIMEOUT=10m
KILL_AFTER=15s
MAX_LOG_SIZE=10000000   # 10MB
LOCK_STALE_AGE=3600     # 1h

# ── Helpers ─────────────────────────────────────────────────────────
ts() { date '+%Y-%m-%d %H:%M:%S %Z'; }
log() { echo "[$(ts)] $*" >> "$LOG"; }

# ── Signal handling ─────────────────────────────────────────────────
cleanup() {
    log "[cleanup] Received signal — killing children"
    pkill -P $$ 2>/dev/null
    rm -f "$LOCK"
    echo "" >> "$LOG"
    echo "========================================" >> "$LOG"
    echo "FUNDMANAGER CRON END: $(ts) | interrupted" >> "$LOG"
    echo "========================================" >> "$LOG"
    exit 130
}
trap cleanup SIGTERM SIGINT

# ── Pre-flight ──────────────────────────────────────────────────────
mkdir -p "$(dirname "$LOCK")" "$(dirname "$LOG")"

# Load credentials
if [ -f "$WORKDIR/.env" ]; then
    set -a; source "$WORKDIR/.env"; set +a
fi
if [ -f "$WORKDIR/algo-trading/.env" ]; then
    set -a; source "$WORKDIR/algo-trading/.env"; set +a
fi

# Stale lock cleanup
if [ -f "$LOCK" ]; then
    LOCK_AGE=$(($(date +%s) - $(stat -c%Y "$LOCK" 2>/dev/null || echo 0)))
    if [ "$LOCK_AGE" -gt "$LOCK_STALE_AGE" ] 2>/dev/null; then
        log "[cleanup] Removing stale lock (age=${LOCK_AGE}s)"
        rm -f "$LOCK"
    fi
fi

# Acquire lock
exec 200>"$LOCK"
if ! flock -n 200; then
    log "[SKIP] Another fundmanager-cron is running. Exiting."
    exit 0
fi

# Log rotation
if [ -f "$LOG" ] && [ "$(stat -c%s "$LOG" 2>/dev/null || echo 0)" -gt "$MAX_LOG_SIZE" ]; then
    mv "$LOG" "${LOG}.$(date '+%Y%m%d-%H%M%S')"
    log "[rotate] Log rotated"
fi

echo "" >> "$LOG"
echo "========================================" >> "$LOG"
if [ -n "$EOD_FLAG" ]; then
    echo "FUNDMANAGER EOD CRON START: $(ts)" >> "$LOG"
elif [ -n "$PRETRADE" ]; then
    echo "FUNDMANAGER PRETRADE CRON START: $(ts)" >> "$LOG"
else
    echo "FUNDMANAGER MORNING CRON START: $(ts)" >> "$LOG"
fi
echo "========================================" >> "$LOG"

cd "$WORKDIR/algo-trading"

# ── 1. Circuit breaker status (read-only) ────────────────────────────
# 120s (not 30s): this read times out under 08:00/16:30 host contention
# (exit=124 daily since ~09-11, leaving the CB gate blind). Direct runs take
# ~5s; the long timeout only bites when the box is saturated. Non-fatal.
log "[cbstatus] Reading circuit-breaker state..."
( cd "$WORKDIR/algo-trading" && \
  /usr/bin/timeout --signal=TERM --kill-after=$KILL_AFTER 120s \
    $PY -m risk.circuit_breakers --status \
) >> "$LOG" 2>&1
CB_EXIT=$?
if [ $CB_EXIT -ne 0 ]; then
    log "[cbstatus] Failed (exit=$CB_EXIT, non-fatal)"
fi

# ── 2. Sleeve attribution (read-only; skipped in --pretrade: morning covered it) ──
if [ -z "$PRETRADE" ]; then
log "[sleeves] Reading per-sleeve P&L attribution..."
( cd "$WORKDIR/algo-trading" && \
  /usr/bin/timeout --signal=TERM --kill-after=$KILL_AFTER 30s \
    $PY -m sleeves --status \
) >> "$LOG" 2>&1
SLV_EXIT=$?
if [ $SLV_EXIT -ne 0 ]; then
    log "[sleeves] Failed (exit=$SLV_EXIT, non-fatal)"
fi
fi

# ── 3. Daily macro brief ────────────────────────────────────────────
log "[macro] Generating daily macro brief..."
BRIEF_FILE=/tmp/fm_brief_$$.txt
( cd "$WORKDIR/algo-trading" && \
  /usr/bin/timeout --signal=TERM --kill-after=$KILL_AFTER 60s \
    $PY -m macro.events --brief --days 1 \
) > "$BRIEF_FILE" 2>> "$LOG"
BRIEF_EXIT=$?
if [ $BRIEF_EXIT -eq 0 ] && [ -s "$BRIEF_FILE" ]; then
    cat "$BRIEF_FILE" >> "$LOG"
    if [ -z "$DRY_RUN" ] && [ -z "$PRETRADE" ]; then
        python3 "$HOME/.claude/skills/telegram-notify/scripts/send_telegram.py" \
            "$(cat "$BRIEF_FILE")" >> "$LOG" 2>&1
        log "[macro] Brief sent to Telegram"
    elif [ -n "$PRETRADE" ]; then
        log "[macro] Pretrade: brief logged only (morning run already sent it)"
    else
        log "[macro] DRY-RUN: would have sent brief to Telegram"

    # ── 3b. Pre-event hedge alert (if applicable) ────────────────────
    # If a high-impact macro event (FOMC/CPI/NFP/PCE/PPI) is within the
    # pre-event window, push a separate executable alert to Telegram.
    log "[macro] Checking for pre-event hedge alert..."
    ALERT_FILE=/tmp/fm_pre_event_$$.txt
    ( cd "$WORKDIR/algo-trading" && \
      /usr/bin/timeout --signal=TERM --kill-after=$KILL_AFTER 30s \
        $PY -m macro.events --pre-event-alert \
    ) > "$ALERT_FILE" 2>> "$LOG"
    if [ -s "$ALERT_FILE" ] && ! grep -q "no pre-event alert" "$ALERT_FILE"; then
        cat "$ALERT_FILE" >> "$LOG"
        if [ -z "$DRY_RUN" ] && [ -z "$PRETRADE" ]; then
            python3 "$HOME/.claude/skills/telegram-notify/scripts/send_telegram.py" \
                "$(cat "$ALERT_FILE")" >> "$LOG" 2>&1
            log "[macro] Pre-event alert sent to Telegram"
        elif [ -n "$PRETRADE" ]; then
            log "[macro] Pretrade: pre-event alert logged only"
        else
            log "[macro] DRY-RUN: would have sent pre-event alert"
        fi
    else
        log "[macro] No pre-event alert (no qualifying event)"
    fi
    rm -f "$ALERT_FILE"
    fi
else
    log "[macro] Brief generation failed (exit=$BRIEF_EXIT, non-fatal)"
fi
rm -f "$BRIEF_FILE"

# ── 4. Alerts check (skipped in --pretrade: morning covered it) ──────
if [ -z "$PRETRADE" ]; then
log "[alerts] Running alert rules..."
ALERT_OUT=$(/usr/bin/timeout --signal=TERM --kill-after=$KILL_AFTER 60s \
    $PY -m observability._alerts_main --check 2>&1)
ALERT_EXIT=$?
log "[alerts] ${ALERT_OUT}"
if [ $ALERT_EXIT -ne 0 ]; then
    log "[alerts] Alert check failed (exit=$ALERT_EXIT, non-fatal)"
fi
fi

# ── 5. Metrics flush (skipped in --pretrade: morning flushed already) ─
if [ -z "$PRETRADE" ]; then
log "[metrics] Flushing to MongoDB..."
( cd "$WORKDIR/algo-trading" && \
  /usr/bin/timeout --signal=TERM --kill-after=$KILL_AFTER 30s \
    $PY -m observability --flush \
) >> "$LOG" 2>&1
MET_EXIT=$?
if [ $MET_EXIT -eq 0 ]; then
    log "[metrics] Flushed"
else
    log "[metrics] Flush failed (exit=$MET_EXIT, non-fatal)"
fi
fi

# ── 5b. Signal calibration check (architecture C1; CALIBRATION_MODE flag) ──
# When CALIBRATION_MODE=on: checks/refreshes the calibration artifact and
# logs calibrated thresholds as P(win). When off: logs that calibration is
# skipped (legacy blend). Rollback: CALIBRATION_MODE=off (or unset).
# Skipped in --pretrade: morning covered it.
if [ -z "$PRETRADE" ]; then
log "[calibration] Checking calibration status..."
CAL_OUT=$(cd "$WORKDIR/algo-trading" && \
  /usr/bin/timeout --signal=TERM --kill-after=$KILL_AFTER 30s \
    $PY -m signals.calibration --check 2>&1)
CAL_EXIT=$?
echo "$CAL_OUT" >> "$LOG"
if [ $CAL_EXIT -ne 0 ]; then
    log "[calibration] Check failed (exit=$CAL_EXIT, non-fatal)"
fi
fi

# ── 6. End-of-day extras (EOD only) ─────────────────────────────────
if [ -n "$EOD_FLAG" ]; then
    log "[eod] Running black-swan scan..."
    BLACKSWAN_OUT=$(/usr/bin/timeout --signal=TERM --kill-after=$KILL_AFTER 60s \
        $PY -m macro.events --black-swan 2>&1)
    BSE=$?
    log "[eod] ${BLACKSWAN_OUT}"
    if [ $BSE -ne 0 ]; then
        log "[eod] Black-swan scan failed (exit=$BSE, non-fatal)"
    fi

    log "[eod] Running sleeve engine (tag positions, refresh candidates)..."
    ( /usr/bin/timeout --signal=TERM --kill-after=30s 180s \
        $PY "$WORKDIR/scripts/run_sleeves.py" --universe-limit 50 \
    ) >> "$LOG" 2>&1
    SLV_RUN_EXIT=$?
    if [ $SLV_RUN_EXIT -eq 0 ]; then
        log "[eod] Sleeve engine completed"
    else
        log "[eod] Sleeve engine exited $SLV_RUN_EXIT (non-fatal)"
    fi

    log "[eod] Writing equity snapshot..."
    ( cd "$WORKDIR/algo-trading" && \
      /usr/bin/timeout --signal=TERM --kill-after=$KILL_AFTER 30s \
        $PY -c "
import sys
sys.path.insert(0, '.')
from execution.risk import get_account
from risk.circuit_breakers import write_snapshot
acct = get_account()
write_snapshot(equity=acct['equity'], daily_pnl=acct['equity']-acct['last_equity'], source='eod')
print(f'Snapshot: equity=\${acct[\"equity\"]:,.2f} daily_pnl=\${acct[\"equity\"]-acct[\"last_equity\"]:+.2f}')
" ) >> "$LOG" 2>&1
    SNAP_EXIT=$?
    if [ $SNAP_EXIT -ne 0 ]; then
        log "[eod] Snapshot failed (exit=$SNAP_EXIT, non-fatal)"
    fi
fi

# ── Summary ──────────────────────────────────────────────────────────
echo "" >> "$LOG"
echo "========================================" >> "$LOG"
if [ -n "$EOD_FLAG" ]; then
    echo "FUNDMANAGER EOD CRON END: $(ts)" >> "$LOG"
elif [ -n "$PRETRADE" ]; then
    echo "FUNDMANAGER PRETRADE CRON END: $(ts)" >> "$LOG"
else
    echo "FUNDMANAGER MORNING CRON END: $(ts)" >> "$LOG"
fi
echo "========================================" >> "$LOG"

flock -u 200
rm -f "$LOCK"

exit 0
