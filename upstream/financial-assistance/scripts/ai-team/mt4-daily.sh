#!/bin/bash
# MT4 Signals — AI Team daily review (Mon–Fri 10:00 ET).
# Analyzes signal-api health, signal flow (starvation/ack gaps), win-rate vs
# calibration, recent backtest activity; writes long-form memory + brief to dashboard.
set -o pipefail

SYSTEM="mt4"
WORKDIR="/home/herbert/signal-algo-trade"
MEMORY_DIR="$WORKDIR/memory/ai-team"
BRIEF_FILE="/home/herbert/financial-assistance/.ai-team/brief-mt4.json"
AI_LOG="/home/herbert/financial-assistance/logs/ai-team-mt4.log"
LOCK="/home/herbert/financial-assistance/.cron_locks/ai-team-mt4.lock"

source /home/herbert/financial-assistance/scripts/ai-team/ai-team-common.sh
ai_load_env
mkdir -p "$MEMORY_DIR"

if ! ai_lock "$LOCK"; then exit 0; fi
trap 'rm -f "$LOCK"' EXIT

ai_log "=== MT4 AI daily start $(ai_ts) ==="

# Rotate log at 10MB
if [ -f "$AI_LOG" ]; then
  SIZE=$(stat -c%s "$AI_LOG" 2>/dev/null || echo 0)
  if [ "$SIZE" -gt 10000000 ]; then
    mv "$AI_LOG" "$AI_LOG.$(date '+%Y%m%d-%H%M%S')"
    ls -t "$AI_LOG".* 2>/dev/null | tail -n +4 | xargs rm -f 2>/dev/null
  fi
fi

ai_precheck "$SYSTEM"

# Daily signal-engine monitor (existing lightweight check) if present
if [ -x "$WORKDIR/scripts/run-daily-trade-monitor.sh" ]; then
  ai_log "[monitor] running daily trade monitor"
  ( cd "$WORKDIR" && /usr/bin/timeout 300s ./scripts/run-daily-trade-monitor.sh ) >> "$AI_LOG" 2>&1 || \
    ai_log "[monitor] exited non-zero (non-fatal)"
fi

# Data context for the brief agent
DATA_CTX='System data to analyze (read what exists; quote from it):
- ~/signal-algo-trade/logs/ — tail each recent log (daily-trade-monitor*.log)
- ~/signal-algo-trade/optimization-cron.log — optimization runner log (cron writes to repo root, NOT logs/)
- ~/signal-algo-trade/memory/LATEST-SUMMARY.md — deployment + promotion state
- ~/signal-algo-trade/memory/TODO-followups.md — open items
- ~/signal-algo-trade/backtest-ledger.csv — recent runs (tail 20)
- ~/signal-algo-trade/strategy-progress.md, optimization-state.json — strategy status
- Dashboard precheck JSONs (see prompt) — health/quality/actions for mt4
Behavior focus: signal starvation, ack/consume gaps, stale symbols, WR vs calibration,
open_price=0, circuit breaker, pending promotions/ConfigMap swaps.
IMPORTANT verification notes:
- The executor EA polls with timeframe=M1 for all symbols; signal-api AUTO-MAPS to the
  strategy timeframe (H1) server-side (strategyTimeframe reads TIMEFRAME: H1 header).
  Do NOT flag 'H1 published vs M1 poll' as a bug — verify with an actual poll first
  (curl /api/v1/signals/poll?symbol=X&timeframe=M1 returns H1 signals when the strategy
  is H1). Signals EXPIRED-but-never-consumed with source != api-strategy-engine
  (e.g. source=debug-test/poll-test) are TEST artifacts from agent debugging — ignore.
- XAUUSD zones=2..4/breakouts=0 is the M1 long-only strategy being selective in a
  non-long-friendly regime (12+ days). Not a bug; flag only if bars go stale.
- Starvation watch: check precheck actions.json for 'mt4-symbol-starvation'.
  A live symbol with 0 signals in 7d + engine breakouts>0/signals=0 is filter-bound:
  apply registry fix mt4.starvation-loosen (risky, one ladder rung at a time).
  Standing directive 2026-09-30: prefer flow (even small losses) over silence.'

ai_brief_agent "$WORKDIR" "$SYSTEM" "" "$DATA_CTX" "$MEMORY_DIR" "$BRIEF_FILE"
agent_rc=$?

ai_emit "$SYSTEM" "" "$BRIEF_FILE"
emit_rc=$?

ai_log "=== MT4 AI daily end $(ai_ts) agent_rc=$agent_rc emit_rc=$emit_rc ==="
exit $emit_rc
