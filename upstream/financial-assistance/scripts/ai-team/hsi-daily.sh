#!/bin/bash
# HSI Options — AI Team daily post-close review (Mon–Fri 08:30 UTC = 16:35 HKT).
# Runs AFTER the HKT close so all fills + decisions are settled. Summarizes the
# day's ~28 decision runs: run count, no-trade band respect, fills vs fired signals,
# IV/sentiment context; writes long-form memory + brief to dashboard.
set -o pipefail

SYSTEM="hsi"
WORKDIR="/home/herbert/financial-assistance/hsi"
MEMORY_DIR="$WORKDIR/memory/ai-team"
BRIEF_FILE="/home/herbert/financial-assistance/.ai-team/brief-hsi.json"
AI_LOG="/home/herbert/financial-assistance/logs/ai-team-hsi.log"
LOCK="/home/herbert/financial-assistance/.cron_locks/ai-team-hsi.lock"
TODAY=$(date +%F)

source /home/herbert/financial-assistance/scripts/ai-team/ai-team-common.sh
ai_load_env
mkdir -p "$MEMORY_DIR"

if ! ai_lock "$LOCK"; then exit 0; fi
trap 'rm -f "$LOCK"' EXIT

ai_log "=== HSI AI daily start $(ai_ts) ==="

if [ -f "$AI_LOG" ]; then
  SIZE=$(stat -c%s "$AI_LOG" 2>/dev/null || echo 0)
  if [ "$SIZE" -gt 10000000 ]; then
    mv "$AI_LOG" "$AI_LOG.$(date '+%Y%m%d-%H%M%S')"
    ls -t "$AI_LOG".* 2>/dev/null | tail -n +4 | xargs rm -f 2>/dev/null
  fi
fi

ai_precheck "$SYSTEM"

DATA_CTX="HSI data for date=$TODAY (read what exists; quote from it):
- $WORKDIR/memory/trades/trades-$TODAY.jsonl — today's journal rows (decision/skip/monitor/trade kinds)
- $WORKDIR/memory/trades/ — list recent days for context
- $WORKDIR/data/state/ — state files (sidecars; journal is source of truth)
- $WORKDIR/logs/ — tail recent logs
- $WORKDIR/memory/ — recent notes (e.g. desync attributions, fixes)
- Dashboard precheck JSONs (see prompt) — health/quality/actions for hsi
Behavior focus (from registry.md §hsi):
- ~28 decision runs during HKT market hours; missing hours = anomaly
- kind:'decision' rows carry full 9-signal probs + weights
- HOLD final_prob inside [0.45, 0.55] no-trade band; outside = deviation
- fired CALL/PUT (trade_blocked falsy) → fills; fired-but-unfilled = warning
- NO_EDGE stretch is EXPECTED and OK — do not flag it as an anomaly
- Use python3 to count runs/band violations from the jsonl; do not modify anything"

ai_brief_agent "$WORKDIR" "$SYSTEM" "" "$DATA_CTX" "$MEMORY_DIR" "$BRIEF_FILE"
agent_rc=$?

ai_emit "$SYSTEM" "" "$BRIEF_FILE"
emit_rc=$?

ai_log "=== HSI AI daily end $(ai_ts) agent_rc=$agent_rc emit_rc=$emit_rc ==="
exit $emit_rc
