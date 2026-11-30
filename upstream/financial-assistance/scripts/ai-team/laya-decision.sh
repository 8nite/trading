#!/bin/bash
# MT4 Signals — Laya SHADOW decision job (manual / future cron, file-only).
# Mirrors mt4-decision.sh but NEVER posts: dashboard saveDecision() upserts by
# {system}|{date}, so a POST would clobber the live muse-spark row. Compare the
# shadow JSON against .ai-team/decision-mt4.json offline instead.
# NOT installed in crontab yet — run manually until temp-refit + active-signal
# state prove out (see trading-dashboard memory laya-shadow-decisions-*).
set -o pipefail

SYSTEM="mt4"
AI_TEAM_DIR="/home/herbert/financial-assistance/scripts/ai-team"
DECISION_FILE="/home/herbert/financial-assistance/.ai-team/decision-mt4-laya.json"
AI_LOG="/home/herbert/financial-assistance/logs/ai-team-mt4-laya.log"
LOCK="/home/herbert/financial-assistance/.cron_locks/ai-team-mt4-laya.lock"
export LAYA_PY="${LAYA_PY:-/home/herbert/.venvs/laya/bin/python}"

source "$AI_TEAM_DIR/ai-team-common.sh"
ai_load_env
mkdir -p "$(dirname "$DECISION_FILE")"

if ! ai_lock "$LOCK"; then exit 0; fi
trap 'rm -f "$LOCK"' EXIT

ai_log "=== MT4 Laya shadow start $(ai_ts) ==="
ai_precheck "$SYSTEM"
/usr/bin/python3 "$AI_TEAM_DIR/laya-decide.py" \
  --system "$SYSTEM" --state-dir "$AI_STATE_DIR" --out "$DECISION_FILE" >> "$AI_LOG" 2>&1
rc=$?
ai_log "=== MT4 Laya shadow end $(ai_ts) rc=$rc ==="
exit $rc
