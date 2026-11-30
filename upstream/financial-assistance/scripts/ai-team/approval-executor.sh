#!/bin/bash
# AI Team — approval executor (run by cron every 15 min).
# Polls the dashboard for approved-but-not-yet-executed approvals
# (GET /api/ai-team/approvals?status=approved&unexecuted=1) and executes the
# mechanically-mappable allowlist fixes. Results are POSTed back to
# /api/ai-team/executions so the dashboard shows executed + result in the
# approval history and fix audit. Items the executor cannot map (needs-agent)
# are left for the next daily brief agent, which receives them via precheck.
set -o pipefail

AI_TEAM_DIR="/home/herbert/financial-assistance/scripts/ai-team"
AI_DASH="${DASHBOARD_URL:-https://trading-dashboard.nexvision.cc}"
AI_KEY="${INGEST_API_KEY:-}"
LOG="/home/herbert/financial-assistance/logs/approval-executor.log"
LOCK="/home/herbert/financial-assistance/.cron_locks/approval-executor.lock"
SIGNAL_DIR="/home/herbert/signal-algo-trade"

[ -f "$AI_TEAM_DIR/ai-team-common.sh" ] && source "$AI_TEAM_DIR/ai-team-common.sh" 2>/dev/null
if [ -z "$AI_KEY" ] && [ -f /home/herbert/financial-assistance/.env ]; then
  set -a; source /home/herbert/financial-assistance/.env; set +a
  AI_KEY="${INGEST_API_KEY:-}"
fi

mkdir -p "$(dirname "$LOCK")" "$(dirname "$LOG")"
exec 200>"$LOCK"
flock -n 200 || exit 0

ts() { date '+%Y-%m-%d %H:%M:%S %Z'; }
log() { echo "[$(ts)] $*" >> "$LOG"; }

[ -z "$AI_KEY" ] && { log "no INGEST_API_KEY — skip"; exit 1; }

# ── Fetch approved, unexecuted approvals ──────────────────────────────
# Same robustness as ai-team precheck (-m 45 + retries): /api/ai-team/approvals
# is cheap but shares the box with cold fan-outs; -m 20 caused false
# "unreachable" skip streaks (2026-09-19).
PAYLOAD=$(curl -sf -m 45 --retry 2 --retry-delay 2 -H "X-API-Key: $AI_KEY" \
  "$AI_DASH/api/ai-team/approvals?status=approved&unexecuted=1" 2>/dev/null)
if [ -z "$PAYLOAD" ]; then
  log "fetch failed (dashboard unreachable) — skip"
  exit 0
fi

COUNT=$(echo "$PAYLOAD" | /usr/bin/python3 -c "import json,sys; d=json.load(sys.stdin); print(len(d.get('approvals') or []))" 2>/dev/null)
[ -z "$COUNT" ] && COUNT=0
[ "$COUNT" -eq 0 ] && exit 0
log "picked up $COUNT approved-unexecuted approval(s)"

# ── Execute each; POST result back ────────────────────────────────────
echo "$PAYLOAD" | /usr/bin/python3 -c "
import json, sys
d = json.load(sys.stdin)
for a in d.get('approvals') or []:
    print(json.dumps(a))
" 2>/dev/null | while IFS= read -r line; do
  ID=$(echo "$line" | /usr/bin/python3 -c "import json,sys; print(json.loads(sys.stdin.read()).get('id',''))" 2>/dev/null)
  ACTION=$(echo "$line" | /usr/bin/python3 -c "import json,sys; print(json.loads(sys.stdin.read()).get('proposed_action',''))" 2>/dev/null)
  [ -z "$ID" ] && continue
  log "executing: $ID — $ACTION"

  RESULT=""
  case "$ID" in
    mt4.ack-cleanup*)
      # Safe: mark stale ACK → CONSUMED via compaction (registry §fixes)
      if [ -x "$SIGNAL_DIR/apply-compact.sh" ]; then
        OUT=$(cd "$SIGNAL_DIR" && /usr/bin/timeout 300s ./apply-compact.sh 2>&1)
        RC=$?
        RESULT="apply-compact.sh exit=$RC: $(echo "$OUT" | tail -3 | tr '\n' ' ')"
      else
        RESULT="apply-compact.sh not found — skipped"
      fi
      ;;
    mt4.restart-collector*)
      # Risky: rollout restart signal-api (rollback: rollout undo)
      OUT=$(/usr/bin/timeout 60s kubectl rollout restart -n algotrade deploy/signal-api 2>&1)
      RC=$?
      if [ $RC -eq 0 ]; then
        OUT2=$(/usr/bin/timeout 180s kubectl rollout status -n algotrade deploy/signal-api --timeout=150s 2>&1)
        RC2=$?
        RESULT="rollout exit=$RC, status exit=$RC2: $(echo "$OUT2" | tail -2 | tr '\n' ' ')"
      else
        RESULT="rollout failed exit=$RC: $(echo "$OUT" | tail -2 | tr '\n' ' ')"
      fi
      ;;
    *)
      # Needs agent judgment (configmap swap paths, ledger rows, dashboard
      # model updates, thesis changes...) — daily brief agent handles it.
      RESULT="needs-agent: no mechanical executor mapping; daily brief agent will act (visible in next fix log)"
      ;;
  esac
  [ -z "$RESULT" ] && RESULT="executed (no output)"
  log "result: $ID -> $RESULT"

  RESP=$(/usr/bin/python3 - "$ID" "$RESULT" "$AI_KEY" <<'PYEOF' 2>&1
import json, os, sys, urllib.request
aid, res, akey = sys.argv[1], sys.argv[2], sys.argv[3]
body = json.dumps({"id": aid, "execution": res}).encode()
req = urllib.request.Request(
    os.environ.get("AI_DASH", "https://trading-dashboard.nexvision.cc") + "/api/ai-team/executions",
    data=body, method="POST",
    headers={"Content-Type": "application/json", "X-API-Key": akey})
try:
    with urllib.request.urlopen(req, timeout=45) as r:
        print(r.read().decode()[:200])
except Exception as e:
    print(f"report failed: {e}")
PYEOF
)
  log "reported: $ID -> $RESP"
done
