#!/bin/bash
# AI Team decision job — TEST HARNESS. Simulates a scheduled decision job run
# with fixture data (no live system access), runs the REAL ai_decision_agent
# (opencode muse-spark-1.3-contributor) + validator, and optionally emits to a dashboard.
#
# Usage:
#   run-case.sh <case-name>                 # run agent + validate (no emit)
#   run-case.sh <case-name> <dashboard-url> # also POST the decision (emit)
#
# Case layout: test/fixtures/<case>/
#   case.conf                    — system=..., expect=mixed|blocked|fm|noedge|call
#   precheck-<sys>-*.json        — simulated dashboard responses (copied verbatim)
#   data/                        — simulated system data (ledger, journal, logs...)
# Sandbox state: ~/.ai-team-test/<case>/ (never touches the real .ai-team/)
set -o pipefail

TEST_DIR="$(cd "$(dirname "$0")" && pwd)"
AI_TEAM_DIR="$(dirname "$TEST_DIR")"
COMMON="$AI_TEAM_DIR/ai-team-common.sh"
FIXTURES="$TEST_DIR/fixtures"
SANDY_BASE="/home/herbert/financial-assistance/.ai-team-test"

CASE_NAME="${1:?usage: run-case.sh <case> [dashboard-url]}"
DASH="${2:-}"
CASE_DIR="$FIXTURES/$CASE_NAME"
[ -f "$CASE_DIR/case.conf" ] || { echo "ERROR: no case.conf in $CASE_DIR"; exit 2; }

# shellcheck disable=SC1091
. "$CASE_DIR/case.conf"
SYSTEM="${system:?case.conf needs system=}"
EXPECT="${expect:?case.conf needs expect=}"
WORKDIR="${workdir:-/home/herbert/signal-algo-trade}"

SANDY="$SANDY_BASE/$CASE_NAME"
MEMORY_DIR="$SANDY/memory/ai-team/decisions"
DECISION_FILE="$SANDY/decision.json"
AI_LOG="$SANDY/run.log"
LOCK="$SANDY/lock"

export AI_TEAM_STATE_DIR="$SANDY"
mkdir -p "$SANDY" "$MEMORY_DIR" "$SANDY/data"
cp "$CASE_DIR"/precheck-*.json "$SANDY"/ 2>/dev/null
[ -d "$CASE_DIR/data" ] && cp -r "$CASE_DIR"/data/* "$SANDY/data/" 2>/dev/null

source "$COMMON"
ai_load_env

echo "=== [$CASE_NAME] system=$SYSTEM expect=$EXPECT $(ai_ts) ==="
echo "    sandbox: $SANDY"

# Data context pointing at the simulated fixtures (sandbox copies)
DATA_CTX="SIMULATED system data for this test run (all numbers are FIXTURES):
- $SANDY/data/ — system data files (list them; read what you need)
- $AI_STATE_DIR/precheck-$SYSTEM-*.json — simulated dashboard responses
Treat these as if they were live data. Make decisions exactly as in production
per decision-rules.md. Write long-form memory to $MEMORY_DIR then the decision
JSON to $DECISION_FILE."

ai_decision_agent "$WORKDIR" "$SYSTEM" "$DATA_CTX" "$MEMORY_DIR" "$DECISION_FILE"
agent_rc=$?

if [ $agent_rc -ne 0 ]; then
  echo "[$CASE_NAME] AGENT FAILED rc=$agent_rc — validating fallback path instead"
  rm -f "$DECISION_FILE"
fi

if [ -f "$DECISION_FILE" ]; then
  ai_adjudicate "$SYSTEM" "$DECISION_FILE"
  python3 "$TEST_DIR/validate-decision.py" --file "$DECISION_FILE" --system "$SYSTEM" --expect "$EXPECT"
  vrc=$?
else
  echo "[$CASE_NAME] no decision file — fallback will be exercised by emit"
  vrc=1
fi

if [ -n "$DASH" ]; then
  echo "[$CASE_NAME] emitting to $DASH ..."
  ai_emit_decision "$SYSTEM" "$DECISION_FILE"
  erc=$?
else
  erc=0
fi

echo "=== [$CASE_NAME] agent_rc=$agent_rc validate_rc=$vrc emit_rc=$erc $(ai_ts) ==="
exit $(( agent_rc != 0 || vrc != 0 || erc != 0 ? 1 : 0 ))
