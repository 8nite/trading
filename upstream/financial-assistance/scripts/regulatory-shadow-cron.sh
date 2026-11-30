#!/bin/bash
# Regulatory shadow collection, once each weekday after the US close.
# Guard: REGULATORY_SHADOW_ENABLED=1 on the crontab line arms collection.
# This script only writes the local regulatory audit and dashboard regulatory
# collections. It never invokes Fund Manager scoring, debate, or orders.
set -o pipefail

WORKDIR="/home/herbert/financial-assistance"
PY="$WORKDIR/algo-trading/.venv/bin/python"
COLLECTOR="$WORKDIR/scripts/regulatory_shadow.py"
LOCK="$WORKDIR/.cron_locks/regulatory-shadow.lock"
CRON_ENABLED="${REGULATORY_SHADOW_ENABLED:-0}"

log() {
  echo "[$(date '+%Y-%m-%d %H:%M:%S %Z')] regulatory-shadow: $*"
}

mkdir -p "$(dirname "$LOCK")"

# Source the same host configuration used by existing Fund Manager wrappers.
if [ -f "$WORKDIR/.env" ]; then
  set -a
  # shellcheck disable=SC1091
  source "$WORKDIR/.env"
  set +a
fi
if [ -f "$WORKDIR/algo-trading/.env" ]; then
  set -a
  # shellcheck disable=SC1091
  source "$WORKDIR/algo-trading/.env"
  set +a
fi

if [ "$CRON_ENABLED" != "1" ]; then
  log "disabled (REGULATORY_SHADOW_ENABLED!=1), no-op"
  exit 0
fi
if [ ! -x "$PY" ] || [ ! -f "$COLLECTOR" ]; then
  log "ERROR: collector runtime is unavailable"
  exit 1
fi
if [ -z "${INGEST_API_KEY:-}" ]; then
  log "ERROR: INGEST_API_KEY is unset, refusing a local-only scheduled run"
  exit 1
fi

exec 200>"$LOCK"
if ! flock -n 200; then
  log "SKIP: another collection is already running"
  exit 0
fi

log "start (candidate-limit=50, lookback=14d)"
/usr/bin/timeout --signal=TERM --kill-after=30s 180s \
  "$PY" "$COLLECTOR" --candidate-limit 50 --lookback-days 14
rc=$?
if [ "$rc" -eq 0 ]; then
  log "completed"
else
  log "ERROR: collector exited $rc"
fi
exit "$rc"
