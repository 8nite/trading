#!/bin/bash
# Host-stack watcher: gateway + zep-local + sidecar stay up or get restarted.
# Runs every 5 min from cron, then execs the status heartbeat so the dashboard
# always reports post-recovery state. Trading logic untouched — process
# supervision only. Flap guard: max 3 restarts/hour per component, then the
# component is left down and LOUD in the log (dashboard shows it via status).
# See ~/trading-dashboard/MIROFISH-FM-PLAN.md deviations (2026-10-09).
set -o pipefail

GW_SH="/home/herbert/mirofish/glm_gateway/run-gateway.sh"
ZEP_SH="/home/herbert/mirofish/zep_local/run-zep-local.sh"
SIDECAR="mirofish"
STATE="/home/herbert/.mirofish/stack-watch.json"
LOCK="/home/herbert/financial-assistance/.cron_locks/stack-watch.lock"
STATUS_PY="/home/herbert/financial-assistance/scripts/mirofish/fm_mirofish_status.py"
VENV_PY="/home/herbert/financial-assistance/algo-trading/.venv/bin/python"
MAX_RESTARTS_PER_HOUR=3

mkdir -p "$(dirname "$LOCK")"
exec 200>"$LOCK"
if ! flock -n 200; then echo "[$(date '+%F %T')] watch held — skipping"; exit 0; fi

ts() { date '+%F %T'; }
rc=0

flap_ok() { # flap_ok <comp> -> 0 if a restart is allowed now
  local comp="$1" now hour count start
  now=$(date +%s)
  count=$(python3 -c "import json,sys; d=json.load(open('$STATE')) if __import__('os').path.exists('$STATE') else {}; c=d.get('$comp',{}); print(c.get('count',0))" 2>/dev/null || echo 0)
  start=$(python3 -c "import json; d=json.load(open('$STATE')); print(d.get('$comp',{}).get('window_start',0))" 2>/dev/null || echo 0)
  if [ -z "$start" ] || [ "$start" = "None" ] || (( now - start > 3600 )); then
    start=$now; count=0
  fi
  if (( count >= MAX_RESTARTS_PER_HOUR )); then return 1; fi
  python3 -c "
import json, os
p = '$STATE'
d = json.load(open(p)) if os.path.exists(p) else {}
d['$comp'] = {'count': $((count + 1)), 'window_start': $start}
json.dump(d, open(p, 'w'))
" 2>/dev/null
  return 0
}

watch_proc() { # watch_proc <name> <health-cmd...> -- <start-cmd...>
  local name="$1"; shift
  local health=() start=() sep=0
  for a in "$@"; do
    if [ "$a" = "--" ]; then sep=1; continue; fi
    if [ "$sep" = "0" ]; then health+=("$a"); else start+=("$a"); fi
  done
  if "${health[@]}" > /dev/null 2>&1; then
    echo "[$(ts)] $name up"
    return 0
  fi
  echo "[$(ts)] $name DOWN — restarting"
  if ! flap_ok "$name"; then
    echo "[$(ts)] $name FLAP (>${MAX_RESTARTS_PER_HOUR}/h) — left down, needs a human"
    rc=1
    return 1
  fi
  # Close the lock fd for daemon-spawning start commands: children inherit fd
  # 200 across exec, and an orphaned daemon holds the flock forever (watcher
  # skips every run, supervision dead, heartbeat stale — zep-local 2026-10-09).
  if 200>&- "${start[@]}" > /dev/null 2>&1; then
    sleep 2
    if "${health[@]}" > /dev/null 2>&1; then
      echo "[$(ts)] $name recovered"
      return 0
    fi
  fi
  echo "[$(ts)] $name restart FAILED"
  rc=1
  return 1
}

GW_URL="${GATEWAY_URL:-http://172.17.0.1:8488}"
ZEP_URL="${ZEP_LOCAL_URL:-http://172.17.0.1:8490}"

watch_proc gateway curl -sf -m 8 "$GW_URL/healthz" -- "$GW_SH" start
watch_proc zep-local curl -sf -m 8 "$ZEP_URL/healthz" -- "$ZEP_SH" start
watch_proc sidecar bash -c "docker inspect -f '{{.State.Running}}' $SIDECAR 2>/dev/null | grep -q true" -- docker start "$SIDECAR"

# Heartbeat always runs last so the dashboard reports post-recovery state.
"$VENV_PY" "$STATUS_PY" || rc=1
exit "$rc"
