#!/bin/bash
# AI Team — nightly healer. Day-end cross-check + auto-fix sweep per system.
# Runs AFTER all pipelines settle (push-stocks 19:00 ET is the last one).
# Usage: nightly-heal.sh <mt4|fund-manager|hsi>
# Cron (Mon-Fri, staggered 20 min to avoid precheck fan-out contention):
#   0 20 * * 1-5 ... nightly-heal.sh mt4
#   20 20 * * 1-5 ... nightly-heal.sh fund-manager
#   40 20 * * 1-5 ... nightly-heal.sh hsi
#
# Flow (reuses ai-team-common.sh — no new infra):
#   1. ai_precheck (dashboard quality/actions/health/market/exposure/approvals)
#   2. ai_brief_agent with nightly DATA_CTX (late-pipeline verification +
#      full-day log scan + approval-executor liveness + registry allowlist)
#   3. ai_emit phase=nightly → dashboard AI-team tab (free-form phase, no
#      dashboard change needed)
#
# Safety (from registry.md §global rules, restated — the agent MUST also read
# registry.md itself): safe fixes apply + log; risky max 3/run + retro
# pending_approvals + verify-or-rollback; manual_only → pending_approvals only.
# NEVER: strategy configs, thresholds, live orders, API keys, collection
# deletes/drops. Weekend/HKT-holiday: expect idle pipelines, not errors.
set -o pipefail

SYSTEM="${1:-}"
case "$SYSTEM" in
  mt4|fund-manager|hsi) ;;
  *) echo "usage: nightly-heal.sh <mt4|fund-manager|hsi>"; exit 2 ;;
esac
PHASE="nightly"

FM_ROOT="/home/herbert/financial-assistance"
MEMORY_DIR="$FM_ROOT/memory/ai-team"
BRIEF_FILE="$FM_ROOT/.ai-team/brief-$SYSTEM-$PHASE.json"
AI_LOG="$FM_ROOT/logs/ai-team-$SYSTEM-$PHASE.log"
LOCK="$FM_ROOT/.cron_locks/ai-team-$SYSTEM-$PHASE.lock"

case "$SYSTEM" in
  mt4)          WORKDIR="/home/herbert/signal-algo-trade" ;;
  fund-manager) WORKDIR="$FM_ROOT/algo-trading" ;;
  hsi)          WORKDIR="$FM_ROOT/hsi" ;;
esac

source "$FM_ROOT/scripts/ai-team/ai-team-common.sh"
ai_load_env
mkdir -p "$MEMORY_DIR"

if ! ai_lock "$LOCK"; then exit 0; fi
trap 'rm -f "$LOCK"' EXIT

ai_log "=== nightly-heal $SYSTEM start $(ai_ts) ==="

# 1. Pre-check (dashboard detectors + approvals, same as daily briefs)
ai_precheck "$SYSTEM"

# 1b. Settle past FM decisions vs SPY (PR3 pilot, deterministic — no LLM).
# Best-effort: never fails the heal (pre-deploy 404s and yf gaps exit 0).
if [ "$SYSTEM" = "fund-manager" ]; then
  VENV_PY="$FM_ROOT/algo-trading/.venv/bin/python3"
  if [ -x "$VENV_PY" ]; then SETTLE_PY="$VENV_PY"; else SETTLE_PY="python3"; fi
  "$SETTLE_PY" "$FM_ROOT/scripts/ai-team/settle-decisions.py" \
    --system fund-manager --dashboard "$AI_DASH" --api-key "$AI_KEY" \
    >> "$AI_LOG" 2>&1 || ai_log "[settle] fund-manager settle step non-zero (non-fatal)"
fi

# 2. Nightly context: late-pipeline verification + day's log fallout.
#    The agent reads registry.md (allowlist is binding), the precheck JSONs,
#    and the sources below. It fixes ONLY via the allowlist; everything else
#    becomes pending_approvals or errors.
DATA_CTX="Nightly heal: verify the full trading day settled cleanly, scan the
day's logs for new failures, and auto-fix ONLY via registry.md §fixes
(safe → apply+log; risky → max 3, apply+verify-or-rollback+retro approval;
manual_only → pending_approvals, 24h expiry). Re-check precheck executions
JSON: APPROVED-but-unexecuted items that are mechanically safe → execute now,
verify, report in fix_attempts; do NOT re-propose them.
Log scan (tail today, ERROR/FAIL/Traceback/unreachable — distinguish benign
knowns: Alpaca SIP warnings with IEX fallback, weekend/holiday idles):
- $FM_ROOT/logs/ai-team-cron.log — tail 100 (did today's briefs/decisions emit?)
- $FM_ROOT/logs/approval-executor.log — tail 60 (any 'dashboard unreachable'
  skip streak? executor alive today? if dead all day → error + propose fix)
- $FM_ROOT/logs/fundmanager-cron.log — tail 60; $FM_ROOT/logs/algo-trading.log — tail 100
- /home/herbert/signal-algo-trade/logs/daily-trade-monitor-cron.log — tail 40
- /home/herbert/trading-dashboard/logs/push-hsi.log, push-stocks.log,
  social-signals.log, pull-social.log, fm-mirofish.log — tail 40 each
Late-pipeline verification (all Mon-Fri ET; on weekends/holidays expect idle):
- fund-manager: eod snapshot flushed (risk_snapshots today)? regulatory-shadow
  17:35 ran? fm-research 18:05 ran? push-stocks 19:00 landed (marketQuotes fresh)?
- mt4: social-signals last runs healthy? EA consumers fresh (precheck consumers)?
  stuck-pending >24h? signal-api /healthz ok?
- hsi: push-hsi 03:35 landed? hsi-daily + hsi-decision briefs emitted today?
  fired-but-unfilled signals?
Memory: read $FM_ROOT/scripts/ai-team/registry.md FIRST (binding), today's
$MEMORY_DIR/<date>-*.md briefs (don't re-fix what's already applied/failed),
and the subsystem memory index for context. Never break a working pipeline to
fix a cosmetic issue — when in doubt, propose, don't apply."

ai_brief_agent "$WORKDIR" "$SYSTEM" "$PHASE" "$DATA_CTX" "$MEMORY_DIR" "$BRIEF_FILE"
agent_rc=$?

ai_emit "$SYSTEM" "$PHASE" "$BRIEF_FILE"
emit_rc=$?

ai_log "=== nightly-heal $SYSTEM end $(ai_ts) agent_rc=$agent_rc emit_rc=$emit_rc ==="
exit $emit_rc
