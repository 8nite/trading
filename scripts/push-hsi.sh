#!/usr/bin/env bash
# Push HSI trade + state data to the dashboard ingest API.
# Run after the HSI daily prediction run.
# Usage: push-hsi.sh [dashboard-url] [api-key]
set -euo pipefail

DASH="${1:-${DASHBOARD_URL:-http://127.0.0.1:3010}}"
KEY="${2:-${INGEST_API_KEY:-}}"
HSI_ROOT="${HSI_ROOT:-$HOME/financial-assistance/hsi}"
TRADES_DIR="$HSI_ROOT/memory/trades"
STATE_DIR="$HSI_ROOT/data/state"
TODAY=$(date +%Y-%m-%d)

if [[ -z "$KEY" ]]; then echo "ERROR: INGEST_API_KEY not set" >&2; exit 1; fi

# Build JSON payload for today's trades + current state files
TRADES_FILE="$TRADES_DIR/trades-$TODAY.jsonl"
TRADES_JSON="[]"
if [[ -f "$TRADES_FILE" ]]; then
  TRADES_JSON=$(python3 -c "
import json, sys
trades = []
for line in open('$TRADES_FILE'):
    line = line.strip()
    if not line: continue
    try: trades.append(json.loads(line))
    except: pass
print(json.dumps(trades))
" 2>/dev/null || echo "[]")
fi

# Collect state files
STATE_JSON="[]"
if [[ -d "$STATE_DIR" ]]; then
  STATE_JSON=$(python3 -c "
import json, os, glob
states = []
for f in glob.glob('$STATE_DIR/HK_HSI*.json'):
    try:
        data = json.load(open(f))
        states.append({'id': os.path.basename(f).replace('.json',''), 'data': data})
    except: pass
print(json.dumps(states))
" 2>/dev/null || echo "[]")
fi

PAYLOAD=$(python3 -c "
import json
print(json.dumps({'date': '$TODAY', 'trades': $TRADES_JSON, 'state': $STATE_JSON}))
")

curl -sf -X POST "$DASH/api/ingest/hsi" \
  -H "Content-Type: application/json" \
  -H "X-API-Key: $KEY" \
  -d "$PAYLOAD" && echo " ✓ HSI pushed ($TODAY)" || echo " ✗ HSI push failed" >&2
