#!/bin/bash
# MT4 Signals — AI Team LLM decision job (Mon–Fri 10:15 ET, after the 10:00 review).
# Uses Muse Spark 1.3 Contributor to turn current market + positions + trends into
# per-symbol BUY/SELL/HOLD recommendations for the MT4 signal strategies,
# constrained by decision-rules.md. ADVISORY ONLY — never executes anything.
# Individual job: this system is never mixed with fund-manager or hsi.
set -o pipefail

SYSTEM="mt4"
WORKDIR="/home/herbert/signal-algo-trade"
MEMORY_DIR="$WORKDIR/memory/ai-team/decisions"
DECISION_FILE="/home/herbert/financial-assistance/.ai-team/decision-mt4.json"
AI_LOG="/home/herbert/financial-assistance/logs/ai-team-mt4-decision.log"
LOCK="/home/herbert/financial-assistance/.cron_locks/ai-team-mt4-decision.lock"

source /home/herbert/financial-assistance/scripts/ai-team/ai-team-common.sh
ai_load_env
mkdir -p "$MEMORY_DIR"

if ! ai_lock "$LOCK"; then exit 0; fi
trap 'rm -f "$LOCK"' EXIT

ai_log "=== MT4 LLM decision start $(ai_ts) ==="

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
- $AI_STATE_DIR/precheck-mt4-market.json — dashboard /api/market quotes (crypto/fx/commodities/indices/stocks)
- $AI_STATE_DIR/precheck-mt4-health.json — runtime.bars (stale_symbols), runtime.bars per symbol
POSITIONS:
- $AI_STATE_DIR/precheck-mt4-exposure.json — dashboard /api/exposure open positions (mt4 system slice)
- $AI_STATE_DIR/precheck-mt4-consumers.json — signal-api consumer/EA state (equity, open positions, ea_version per agent)
TRENDS:
- ~/signal-algo-trade/backtest-ledger.csv — recent runs (tail 20): WR, PF per strategy
- ~/signal-algo-trade/memory/LATEST-SUMMARY.md — deployment + promotion state
- ~/signal-algo-trade/logs/ — tail daily-trade-monitor*.log + signal log tails
- ~/signal-algo-trade/strategy-progress.md, optimization-state.json — strategy status
- $AI_STATE_DIR/precheck-mt4-actions.json — action items (starvation/ack/WR detectors)
LOGS (signal-api, X-API-Key: $SIGNAL_API_KEY in env):
- GET https://signal-api.nexvision.cc/api/v1/logs?limit=200 — live sources are
  'SignalTrader' (the EA; RENAMED from SignalExecutor at v3.04 — that source no
  longer exists, do not flag its absence) and 'api-strategy-engine'; the store
  caps at 1000 rows so old INFO is pruned first — absence of old rows is not an
  observability fault. EA online-ness: use precheck-mt4-consumers.json heartbeats.
Decision focus (decision-rules.md §mt4):
- signal-backed entries only (a silent symbol is HOLD, not a counter-trend idea)
- stale bars / starving strategies = HOLD + flag; WR < 10% = no BUY
- regime awareness: XAUUSD zones=2..4/breakouts=0 M1 long-only selective = NOT a cheap-buy signal
- never recommend bypassing signal-api ack/consume flow; never invent TP/SL/sizing
- IMPORTANT: signals with source=debug-test/poll-test are TEST artifacts — ignore them" 

ai_decision_agent "$WORKDIR" "$SYSTEM" "$DATA_CTX" "$MEMORY_DIR" "$DECISION_FILE"
agent_rc=$?

# Adjudicator critic (tradable days only; skipped/uncontested otherwise)
if [ $agent_rc -eq 0 ]; then ai_adjudicate "$SYSTEM" "$DECISION_FILE"; fi

ai_emit_decision "$SYSTEM" "$DECISION_FILE"
emit_rc=$?

ai_log "=== MT4 LLM decision end $(ai_ts) agent_rc=$agent_rc emit_rc=$emit_rc ==="
exit $emit_rc
