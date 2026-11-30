#!/bin/bash
# HSI model retrain — weekly cron, age-gated by strategy.retrain_every_days.
#
# Reads the already-fetched HSI history parquet (kept fresh by the daily
# hsi-cron.sh fetch step) and retrains all horizon models with --force when the
# current 3d model is older than retrain_every_days (default 14). No gateway
# dependency: training is offline on the parquet, so OpenD being down does not
# block a retrain.
#
# Schedule (crontab): weekly, off-market. Sunday 04:00 EDT = Sunday 16:00 HKT
# (markets closed Sat/Sun). The age gate makes it a no-op on the off week.
#   0 4 * * 0 /bin/bash /home/herbert/financial-assistance/hsi/scripts/hsi-retrain-cron.sh >> .../logs/hsi-retrain.log 2>&1
set -o pipefail

LOG="/home/herbert/financial-assistance/hsi/logs/hsi-retrain.log"
LOCK="/home/herbert/financial-assistance/hsi/.cron_locks/hsi-retrain.lock"
WORKDIR="/home/herbert/financial-assistance/hsi"
PY="$WORKDIR/.venv/bin/python"

MAIN_TIMEOUT=10m
KILL_AFTER=30s
MAX_LOG_SIZE=10000000   # 10MB

ts() { date '+%Y-%m-%d %H:%M:%S %Z'; }
log() { echo "[$(ts)] $*" >> "$LOG"; }

cleanup() {
    log "[cleanup] Received signal"
    pkill -P $$ 2>/dev/null
    rm -f "$LOCK"
    exit 130
}
trap cleanup SIGTERM SIGINT

mkdir -p "$(dirname "$LOCK")" "$(dirname "$LOG")"
if [ -f "$WORKDIR/.env" ]; then
    set -a; source "$WORKDIR/.env"; set +a
fi

# Stale lock
if [ -f "$LOCK" ]; then
    LOCK_AGE=$(($(date +%s) - $(stat -c%Y "$LOCK" 2>/dev/null || echo 0)))
    if [ "$LOCK_AGE" -gt 3600 ] 2>/dev/null; then
        log "[cleanup] Removing stale lock (age=${LOCK_AGE}s)"
        rm -f "$LOCK"
    fi
fi

exec 200>"$LOCK"
if ! flock -n 200; then
    log "[SKIP] Another retrain instance running"
    exit 0
fi

# Log rotation
if [ -f "$LOG" ]; then
    LOG_SIZE=$(stat -c%s "$LOG" 2>/dev/null || echo 0)
    if [ "$LOG_SIZE" -gt "$MAX_LOG_SIZE" ]; then
        mv "$LOG" "${LOG}.$(date '+%Y%m%d-%H%M%S')"
        log "[rotate] Log rotated (was ${LOG_SIZE} bytes)"
    fi
fi

echo "" >> "$LOG"
echo "RETRAIN CRON START: $(ts)" >> "$LOG"
cd "$WORKDIR"

# ── Age gate: only retrain when the 7d model is older than retrain_every_days ──
# Emits "DUE" or "SKIP <days>" on stdout (parsed below).
AGE_DECISION=$($PY - <<'PY' 2>>"$LOG"
import json, sys
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, "src")
from hsi.config import load_settings
cfg = load_settings()
max_age = int(cfg["strategy"].get("retrain_every_days", 14))
model_dir = Path(cfg["data"].get("model_dir", "data/models"))
mp = model_dir / "hsi_model_7d.joblib"  # shortest horizon = canary for age gate
try:
    import joblib
    trained_at = joblib.load(mp).get("trained_at") if mp.exists() else None
    if trained_at:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(trained_at).astimezone(timezone.utc)).days
    else:
        age = 10**9  # no model -> always due
except Exception:
    age = 10**9
print("DUE" if age >= max_age else f"SKIP {age}")
PY
)
if [[ "$AGE_DECISION" == SKIP* ]]; then
    log "[retrain] $AGE_DECISION days old — below retrain_every_days gate. No-op."
    echo "RETRAIN CRON END: $(ts) | no-op ($AGE_DECISION)" >> "$LOG"
    flock -u 200; rm -f "$LOCK"
    exit 0
fi
log "[retrain] models due ($AGE_DECISION). Retraining all horizons with --force."

/usr/bin/timeout --signal=TERM --kill-after=$KILL_AFTER $MAIN_TIMEOUT \
    $PY scripts/train_model.py --force --horizons 7,10,14,28 >> "$LOG" 2>&1
EXIT=$?
if [ $EXIT -eq 0 ]; then
    log "[retrain] OK"
else
    log "[retrain] FAILED (exit=$EXIT) — keeping prior models on disk"
fi
echo "RETRAIN CRON END: $(ts) | exit=$EXIT" >> "$LOG"

flock -u 200
rm -f "$LOCK"
exit $EXIT
