#!/bin/bash
# Fund Manager — AI Team LLM decision job (Mon–Fri 13:15 ET, after the 13:00 main run).
# Uses Muse Spark 1.3 Contributor to turn current market + positions + trends into
# per-ticker BUY/SELL/HOLD recommendations for the Alpaca portfolio,
# constrained by decision-rules.md (TSFA guards, thesis health, breaker).
# ADVISORY ONLY — never executes anything; execution stays in the FM pipeline.
# Individual job: this system is never mixed with mt4 or hsi.
set -o pipefail

SYSTEM="fund-manager"
WORKDIR="/home/herbert/financial-assistance/algo-trading"
MEMORY_DIR="/home/herbert/financial-assistance/memory/ai-team/decisions"
DECISION_FILE="/home/herbert/financial-assistance/.ai-team/decision-fm.json"
AI_LOG="/home/herbert/financial-assistance/logs/ai-team-fm-decision.log"
LOCK="/home/herbert/financial-assistance/.cron_locks/ai-team-fm-decision.lock"

source /home/herbert/financial-assistance/scripts/ai-team/ai-team-common.sh
ai_load_env
mkdir -p "$MEMORY_DIR"

if ! ai_lock "$LOCK"; then exit 0; fi
trap 'rm -f "$LOCK"' EXIT

ai_log "=== FM LLM decision start $(ai_ts) ==="

if [ -f "$AI_LOG" ]; then
  SIZE=$(stat -c%s "$AI_LOG" 2>/dev/null || echo 0)
  if [ "$SIZE" -gt 10000000 ]; then
    mv "$AI_LOG" "$AI_LOG.$(date '+%Y%m%d-%H%M%S')"
    ls -t "$AI_LOG".* 2>/dev/null | tail -n +4 | xargs rm -f 2>/dev/null
  fi
fi

ai_precheck "$SYSTEM"

# Market/positions/trends context for the decision agent
DATA_CTX="System data to analyze (read what exists; quote from it):
MARKET (current):
- $AI_STATE_DIR/precheck-fund-manager-market.json — dashboard /api/market quotes
- $AI_STATE_DIR/precheck-fund-manager-health.json — fund-manager source health
POSITIONS:
- $AI_STATE_DIR/precheck-fund-manager-exposure.json — dashboard /api/exposure (fund-manager slice: equity positions)
- ~/financial-assistance/logs/algo-trading.log — tail (debate runs, orders, rejects)
- ~/financial-assistance/logs/fundmanager-cron.log — tail
TRENDS:
- ~/financial-assistance/memory/fundmanager-calibration-policy.md — buy thresholds, risk caps
- ~/financial-assistance/memory/fundmanager-architecture-v2-2026-06-14.md — pipeline + TSFA guards
- ~/financial-assistance/memory/ai-team/decisions/lessons/fund-manager-*.md — read up to the 5 most
  recent settled-outcome lessons (T+5 raw/alpha vs SPY + carry-forward rule); weight recent lessons
  over older ones when they conflict with today's read
- $AI_STATE_DIR/precheck-fund-manager-actions.json — action items (circuit breaker, exposure concentration)
- news sentiment: dashboard /api/quality or fund-manager news-impact context if reachable
Decision focus (decision-rules.md §fund-manager):
- watchlist-only: only tickers the debate pipeline actually scored
- ≤2 BUY recommendations/day; 30d cooldown per ticker; order-dedup idempotency
- SELL only when thesis health ≤ 4 AND overlay evidence; breaker tripped = all HOLD
- news sentiment tilts only within the fixed formula weights (fund 0.50/news 0.20/tech 0.30)
- never propose threshold/weight changes here (that belongs in the daily brief + approvals)
- use python3 to pull Mongo algo_trading rows if the venv is available (run_logs, signals,
  risk_snapshots, circuit_breaker_state) — read-only" 

ai_decision_agent "$WORKDIR" "$SYSTEM" "$DATA_CTX" "$MEMORY_DIR" "$DECISION_FILE"
agent_rc=$?

# Adjudicator critic (tradable days only; skipped/uncontested otherwise)
if [ $agent_rc -eq 0 ]; then ai_adjudicate "$SYSTEM" "$DECISION_FILE"; fi

ai_emit_decision "$SYSTEM" "$DECISION_FILE"
emit_rc=$?

ai_log "=== FM LLM decision end $(ai_ts) agent_rc=$agent_rc emit_rc=$emit_rc ==="
exit $emit_rc
