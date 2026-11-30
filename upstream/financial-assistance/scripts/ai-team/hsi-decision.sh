#!/bin/bash
# HSI Options — AI Team LLM decision job (Mon–Fri 05:00 ET = 17:00 HKT, after the
# post-close review at 04:35 and the host→dashboard push at 03:35, so all fills +
# decisions are settled). Uses Muse Spark 1.3 Contributor to turn current market + positions
# + trends into CALL/PUT/HOLD recommendations for the HSI model, constrained by
# decision-rules.md §hsi. ADVISORY ONLY — the LLM NEVER overrides the 9-signal model.
# Individual job: this system is never mixed with mt4 or fund-manager.
set -o pipefail

SYSTEM="hsi"
WORKDIR="/home/herbert/financial-assistance/hsi"
MEMORY_DIR="$WORKDIR/memory/ai-team/decisions"
DECISION_FILE="/home/herbert/financial-assistance/.ai-team/decision-hsi.json"
AI_LOG="/home/herbert/financial-assistance/logs/ai-team-hsi-decision.log"
LOCK="/home/herbert/financial-assistance/.cron_locks/ai-team-hsi-decision.lock"
TODAY=$(date +%F)

source /home/herbert/financial-assistance/scripts/ai-team/ai-team-common.sh
ai_load_env
mkdir -p "$MEMORY_DIR"

if ! ai_lock "$LOCK"; then exit 0; fi
trap 'rm -f "$LOCK"' EXIT

ai_log "=== HSI LLM decision start $(ai_ts) ==="

if [ -f "$AI_LOG" ]; then
  SIZE=$(stat -c%s "$AI_LOG" 2>/dev/null || echo 0)
  if [ "$SIZE" -gt 10000000 ]; then
    mv "$AI_LOG" "$AI_LOG.$(date '+%Y%m%d-%H%M%S')"
    ls -t "$AI_LOG".* 2>/dev/null | tail -n +4 | xargs rm -f 2>/dev/null
  fi
fi

ai_precheck "$SYSTEM"

# Market/positions/trends context for the decision agent
DATA_CTX="HSI data for date=$TODAY (read what exists; quote from it):
MARKET (current):
- $WORKDIR/data/processed/hsif_snapshots.jsonl — HSI futures + cash index; read the LAST row (last/bid/ask/cash_last/prev_close). THIS is the HSI quote.
- $AI_STATE_DIR/precheck-hsi-market.json — dashboard /api/market cross-asset quotes (crypto/fx/commodity/indices/stocks; contains NO HSI)
- $WORKDIR/data/state/ — state files (IV level, spread, positions; journal is source of truth)
POSITIONS:
- $AI_STATE_DIR/precheck-hsi-exposure.json — dashboard /api/exposure (hsi slice: option legs)
- $WORKDIR/memory/trades/trades-$TODAY.jsonl — today's journal rows (kind: decision/skip/monitor/trade)
TRENDS:
- $WORKDIR/memory/trades/ — recent days for trend context (band distances, direction mix)
- $WORKDIR/logs/ — tail recent logs
- $WORKDIR/memory/ — recent notes (v07u params, desync attributions)
- $AI_STATE_DIR/precheck-hsi-actions.json — action items (no-trade limbo, fired-unfilled, dq-hsi)
Decision focus (decision-rules.md §hsi):
- model-only: direction comes from final_prob vs band [0.47, 0.53]; NEVER override the model
- CALL/PUT needs |final_prob - band edge| >= conviction gate 0.03 AND spread <= 0.60
- fired-but-unfilled = risk flag, no fresh size; sizing only from model output, cap floor noted
- NO_EDGE stretches are EXPECTED and healthy — HOLD is the right call, do not invent trades
- use python3 to count band violations / fired-unfilled from the jsonl; read-only" 

ai_decision_agent "$WORKDIR" "$SYSTEM" "$DATA_CTX" "$MEMORY_DIR" "$DECISION_FILE"
agent_rc=$?

# Adjudicator critic (tradable days only; skipped/uncontested otherwise)
if [ $agent_rc -eq 0 ]; then ai_adjudicate "$SYSTEM" "$DECISION_FILE"; fi

ai_emit_decision "$SYSTEM" "$DECISION_FILE"
emit_rc=$?

ai_log "=== HSI LLM decision end $(ai_ts) agent_rc=$agent_rc emit_rc=$emit_rc ==="
exit $emit_rc
