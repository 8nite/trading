#!/bin/bash
# FM MiroFish shadow cron wrapper — gateway up -> forecast -> resolver.
# Guard: no-ops unless FM_MIROFISH_ENABLED=1 (set on the crontab line).
# Exit status: non-zero when service startup, the forecast, or the resolver
# fails — cron-level monitoring sees a missed forecast. The resolver still runs
# after a failed forecast so older matured forecasts keep resolving.
# See ~/trading-dashboard/MIROFISH-FM-PLAN.md §10–§11.
set -o pipefail

LOG_DIR="/home/herbert/trading-dashboard/logs"
GW="/home/herbert/mirofish/glm_gateway/run-gateway.sh"
ZEP_LOCAL="/home/herbert/mirofish/zep_local/run-zep-local.sh"
RUNDIR="/home/herbert/financial-assistance/scripts/mirofish"
PY="/home/herbert/financial-assistance/algo-trading/.venv/bin/python"

mkdir -p "$LOG_DIR"

# Ingest key for dashboard pushes (never echoed; sourced from FA .env)
if [ -f /home/herbert/financial-assistance/.env ]; then
  set -a
  # shellcheck disable=SC1091
  source /home/herbert/financial-assistance/.env
  set +a
fi

if [ "${FM_MIROFISH_ENABLED:-0}" != "1" ]; then
  echo "[$(date '+%F %T')] fm-mirofish disabled (FM_MIROFISH_ENABLED!=1) — no-op"
  # Heartbeat even when guarded OFF, so the dashboard shows stack status.
  "$PY" "$RUNDIR/fm_mirofish_status.py" || true
  exit 0
fi

rc=0
# The gateway is the only holder of the real token; start if down.
"$GW" start || { echo "[$(date '+%F %T')] WARN: gateway failed to start"; rc=1; }
# Local Zep-compatible memory (replaces Zep Cloud for the graph stage).
"$ZEP_LOCAL" start || { echo "[$(date '+%F %T')] WARN: zep-local failed to start"; rc=1; }

"$PY" "$RUNDIR/fm_mirofish_status.py" || true

if [ "$rc" -eq 0 ]; then
  "$PY" "$RUNDIR/fm_mirofish_forecast.py" || rc=1
else
  echo "[$(date '+%F %T')] WARN: skipping forecast — required services down"
fi

# Resolver never needs the gateway; always run it so matured forecasts resolve.
"$PY" "$RUNDIR/fm_mirofish_resolver.py" || rc=1

exit "$rc"
