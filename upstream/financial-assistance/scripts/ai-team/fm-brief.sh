#!/bin/bash
# Fund Manager — AI Team brief wrapper. Wraps the EXISTING phase cron scripts
# (behavior unchanged) and adds the daily AI brief on top.
# Usage: fm-brief.sh <morning|main|eod>
#   morning (08:00 ET) — fundmanager-cron.sh            (pre-market brief + CB check)
#   main    (13:00 ET) — trading-cron.sh                (news→signals→market-learning→adaptive)
#   eod     (16:30 ET) — fundmanager-cron.sh --eod      (snapshot + black-swan)
set -o pipefail

SYSTEM="fund-manager"
PHASE="${1:-main}"
case "$PHASE" in
  morning|main|eod) ;;
  *) echo "usage: fm-brief.sh <morning|main|eod>"; exit 2 ;;
esac

FM_ROOT="/home/herbert/financial-assistance"
WORKDIR="$FM_ROOT/algo-trading"
MEMORY_DIR="$FM_ROOT/memory/ai-team"
BRIEF_FILE="/home/herbert/financial-assistance/.ai-team/brief-fm-$PHASE.json"
AI_LOG="/home/herbert/financial-assistance/logs/ai-team-fm-$PHASE.log"
LOCK="/home/herbert/financial-assistance/.cron_locks/ai-team-fm-$PHASE.lock"
PHASE_LOG="/home/herbert/financial-assistance/logs/${PHASE}-phase.log"

source "$FM_ROOT/scripts/ai-team/ai-team-common.sh"
ai_load_env
mkdir -p "$MEMORY_DIR"

if ! ai_lock "$LOCK"; then exit 0; fi
trap 'rm -f "$LOCK"' EXIT

ai_log "=== FM $PHASE AI start $(ai_ts) ==="

# 1. Run the existing phase script (behavior unchanged, logs preserved)
case "$PHASE" in
  morning) PHASE_CMD="$FM_ROOT/scripts/fundmanager-cron.sh" ;;
  main)    PHASE_CMD="$FM_ROOT/scripts/trading-cron.sh" ;;
  eod)     PHASE_CMD="$FM_ROOT/scripts/fundmanager-cron.sh --eod" ;;
esac

ai_log "[phase] running: $PHASE_CMD"
case "$PHASE" in
  morning) PHASE_TIMEOUT=15m ;;
  main)    PHASE_TIMEOUT=120m ;;  # trading-cron self-limits ~110m worst case (45m x2 retry + steps)
  eod)     PHASE_TIMEOUT=30m ;;
esac
(
  cd "$FM_ROOT"
  /usr/bin/timeout --signal=TERM --kill-after=30s $PHASE_TIMEOUT $PHASE_CMD
) > "$PHASE_LOG" 2>&1
PHASE_RC=$?
ai_log "[phase] exited $PHASE_RC"

# 2. Pre-check AFTER the phase run (so detectors reflect latest state)
ai_precheck "$SYSTEM"

# 3. Data context for the brief agent
DATA_CTX="Phase=$PHASE ran with exit=$PHASE_RC (see $PHASE_LOG tail).
System data to analyze (read what exists; quote from it):
- $PHASE_LOG — tail 200 lines of this phase's log
  (NOTE: fundmanager-cron.sh writes to its OWN log file via log(); its stdout is
  mostly empty, so $PHASE_LOG may legitimately be 0 bytes — not an error. Use
  fundmanager-cron.log below for real phase output.)
- /home/herbert/financial-assistance/logs/algo-trading.log — tail 150
- /home/herbert/financial-assistance/logs/fundmanager-cron.log — tail 100
- Mongo algo_trading: run_logs (today), signals (today), positions (OPEN),
  risk_snapshots (latest), circuit_breaker_state, strategy_versions (deployed),
  llm_calls (recent failures/cost)
- /home/herbert/financial-assistance/memory/market-learning/memory.md — today's market learning
- Dashboard precheck JSONs (see prompt) — health/quality/actions for fund-manager
Phase-specific focus:
- morning: macro brief generated? CB clear? sleeves loaded?
- main: debate all 5 personas voted? signals or explicit no-candidates? TSFA guards?
  positions sync (Mongo == Alpaca)? If drift needs resync, run ONLY the deterministic
  engine command algo-trading/scripts/resync_positions.py (dry-run first, --apply to
  write; never mutate the positions collection by hand — registry §fund-manager)?
  LLM router failures/cost cap?
- eod: risk snapshot flushed? black-swan scan ran? sleeve P&L attribution sane?"

ai_brief_agent "$WORKDIR" "$SYSTEM" "$PHASE" "$DATA_CTX" "$MEMORY_DIR" "$BRIEF_FILE"
agent_rc=$?

ai_emit "$SYSTEM" "$PHASE" "$BRIEF_FILE"
emit_rc=$?

ai_log "=== FM $PHASE AI end $(ai_ts) phase_rc=$PHASE_RC agent_rc=$agent_rc emit_rc=$emit_rc ==="
exit $emit_rc
