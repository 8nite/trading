#!/bin/bash
# Fund Manager shadow-research pipeline, once each weekday after the US close.
# Steps: collect evidence snapshot + theses -> evaluate maturing forecasts ->
# refresh the automatic promotion gate. Writes only fm_research_* shadow
# collections. Never scores, debates, or orders. The engine tilt stays at
# zero until a gate opens on real resolved evidence (see research/promotion.py).
#
# Arms: FM_RESEARCH_ENABLED=1 (collect) and FM_RESEARCH_LLM=1 (analyst) on the
# crontab line. Emergency brake (engine side): FM_RESEARCH_SIGNALS_KILL=1.
set -o pipefail

WORKDIR="/home/herbert/financial-assistance"
ALGO="$WORKDIR/algo-trading"
PY="$ALGO/.venv/bin/python"
LOCK="$WORKDIR/.cron_locks/fm-research.lock"

log() {
  echo "[$(date '+%Y-%m-%d %H:%M:%S %Z')] fm-research: $*"
}

mkdir -p "$(dirname "$LOCK")"

# Same host configuration used by the other Fund Manager wrappers.
if [ -f "$WORKDIR/.env" ]; then
  set -a
  # shellcheck disable=SC1091
  source "$WORKDIR/.env"
  set +a
fi
if [ -f "$ALGO/.env" ]; then
  set -a
  # shellcheck disable=SC1091
  source "$ALGO/.env"
  set +a
fi

if [ "${FM_RESEARCH_ENABLED:-0}" != "1" ]; then
  log "disabled (FM_RESEARCH_ENABLED!=1), no-op"
  exit 0
fi
if [ ! -x "$PY" ]; then
  log "ERROR: algo-trading venv python is unavailable"
  exit 1
fi

exec 200>"$LOCK"
if ! flock -n 200; then
  log "SKIP: another research run is already running"
  exit 0
fi

cd "$ALGO" || { log "ERROR: cannot cd $ALGO"; exit 1; }
fail=0

log "step 1/3: collect snapshot + theses (limit 5)"
/usr/bin/timeout --signal=TERM --kill-after=30s 12m \
  "$PY" -m research.market_brief --limit 5
rc=$?
[ "$rc" -eq 0 ] && log "collect completed" || { log "ERROR: collect exited $rc"; fail=1; }

log "step 2/3: evaluate maturing forecasts"
/usr/bin/timeout --signal=TERM --kill-after=30s 12m \
  "$PY" -m research.evaluation
rc=$?
[ "$rc" -eq 0 ] && log "evaluate completed" || { log "ERROR: evaluate exited $rc"; fail=1; }

log "step 3/3: refresh promotion gates"
/usr/bin/timeout --signal=TERM --kill-after=30s 3m \
  "$PY" -m research.promotion status
rc=$?
[ "$rc" -eq 0 ] && log "refresh completed" || { log "ERROR: refresh exited $rc"; fail=1; }

[ "$fail" -eq 0 ] && log "pipeline done" || log "pipeline finished WITH ERRORS"
exit "$fail"
