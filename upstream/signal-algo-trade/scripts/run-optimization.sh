#!/usr/bin/env bash
# ============================================================================
# Automated Strategy Optimization Runner
# Runs from cron. Invokes opencode with DeepSeek V4.1 Flash to continue the
# backtesting pipeline for the current instrument.
# FIXED 2026-05-21: Switched from claude to opencode with Qwen3.6 Plus Free
#
# State file:   /home/herbert/signal-algo-trade/optimization-state.json
# Log file:     /home/herbert/signal-algo-trade/optimization-cron.log
# Last run:     /home/herbert/signal-algo-trade/optimization-last-run.md
# ============================================================================
set -euo pipefail

# --- Environment (needed for cron which has no user profile) ----------------
export HOME="/home/herbert"
export NVM_DIR="$HOME/.nvm"
# Load nvm so `node` is available
[ -s "$NVM_DIR/nvm.sh" ] && source "$NVM_DIR/nvm.sh" --no-use
# Prefer the nvm-managed node; fall back to system node
NODE_BIN="$HOME/.nvm/versions/node/v22.22.0/bin/node"
[ -f "$NODE_BIN" ] || NODE_BIN="$(command -v node || true)"
export PATH="$(dirname "$NODE_BIN"):/usr/local/bin:/usr/bin:/bin"

# --- Paths ------------------------------------------------------------------
REPO="$HOME/signal-algo-trade"
STATE_FILE="$REPO/optimization-state.json"
LOG_FILE="$REPO/optimization-cron.log"
LAST_RUN_FILE="$REPO/optimization-last-run.md"
OPENCODE_BIN="/home/herbert/.opencode/bin/opencode"
MODEL="opencode-go/muse-spark-1.3-contributor"
VARIANT="max"
STATE_MACHINE_LIB="$REPO/scripts/optimization-state-machine.sh"
BAR_SYNC_SCRIPT="$REPO/scripts/sync-signal-api-bars-to-csv.mjs"
BAR_SYNC_SYMBOLS="${BAR_SYNC_SYMBOLS:-XAUUSD,BTCUSD,USDINDEX,US50,WTI}"
OPENCODE_TIMEOUT_SECONDS="${OPENCODE_TIMEOUT_SECONDS:-2400}"
OPENCODE_KILL_AFTER_SECONDS="${OPENCODE_KILL_AFTER_SECONDS:-30}"
MAX_LOOP_ITERATIONS="${MAX_LOOP_ITERATIONS:-4}"

# --- Signal API (instrument discovery) --------------------------------------
SIGNAL_API_URL="https://signal-api.nexvision.cc"
SIGNAL_API_KEY="9f2929c537ac15dae200eeb22feb5e2737657963df280f27"

# Catalog: maps symbol → local CSV path and runner path.
# Add a row here whenever a new instrument gets CSV data + a backtest runner.
# US50 and USA500 share the same CSV and runner (broker name aliases).
declare -A INSTR_CSV=(
  [XAUUSD]="$REPO/XAUUSD_GMT+0_NO-DST_M1.csv"
  [BTCUSD]="$REPO/Bitcoin_vs_US_Dollar_GMT+0_NO-DST_M1.csv"
  [USDINDEX]="$REPO/US_Dollar_Index_GMT+0_NO-DST_M1.csv"
  [WTI]="$REPO/US_Light_Crude_Oil_GMT+0_NO-DST_M1.csv"
  [USA500]="$REPO/USA_500_Index_GMT+0_NO-DST_M1.csv"
  [US50]="$REPO/USA_500_Index_GMT+0_NO-DST_M1.csv"
)
declare -A INSTR_RUNNER=(
  [XAUUSD]="$HOME/tradingchart/scripts/backtests/run-xauusd-backtest.mjs"
  [BTCUSD]="$HOME/tradingchart/scripts/backtests/run-btc-backtest.mjs"
  [USDINDEX]="$HOME/tradingchart/scripts/backtests/run-dx-backtest.mjs"
  [WTI]="$HOME/tradingchart/scripts/backtests/run-wti-backtest.mjs"
  [USA500]="$HOME/tradingchart/scripts/backtests/run-usa500-backtest.mjs"
  [US50]="$HOME/tradingchart/scripts/backtests/run-usa500-backtest.mjs"
)

# --- Helpers ----------------------------------------------------------------
setup_logging() {
    # If stdout is not a TTY, assume cron/systemd is already redirecting output.
    # Do not set up tee to avoid duplicate log lines.
    if [ ! -t 1 ]; then
        return 0
    fi
    exec > >(tee -a "$LOG_FILE") 2>&1
}
setup_logging

log() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*"; }
die() { log "FATAL: $*"; exit 1; }
on_error() {
    local rc=$?
    log "FATAL: unexpected error near line ${BASH_LINENO[0]} (exit=$rc)."
    exit "$rc"
}
trap on_error ERR

canonical_symbol() {
    case "${1^^}" in
        SPX500|SPX500USD|USA500|US500) printf '%s\n' "US50" ;;
        *) printf '%s\n' "${1^^}" ;;
    esac
}

# Query the signal-api for collector instrument list, then cross-reference with
# the local catalog (CSV + runner). Any symbol that is collected AND has both
# a CSV and a runner gets added to the state.json sequence if not already there.
# Symbols removed from the collector list (or whose CSV/runner disappears) are
# NOT removed mid-cycle — they stay in the sequence and stall naturally.
discover_and_sync_instruments() {
    log "Discovering instruments from signal-api..."
    local response
    response=$(curl -s --max-time 10 \
        -H "X-API-Key: $SIGNAL_API_KEY" \
        "$SIGNAL_API_URL/api/v1/instruments?scope=collector" 2>/dev/null || true)

    if [ -z "$response" ]; then
        log "Warning: Could not reach signal-api. Using existing state sequence."
        return 0
    fi

    local live_symbols
    live_symbols=$(echo "$response" | jq -r '.symbols[]? // empty' 2>/dev/null || true)
    if [ -z "$live_symbols" ]; then
        log "Warning: No symbols in API response. Using existing state sequence."
        return 0
    fi

    log "Collector symbols from API: $(echo "$live_symbols" | tr '\n' ' ')"

    local api_sym sym csv runner seen_symbols
    seen_symbols=""
    for api_sym in $live_symbols; do
        sym="$(canonical_symbol "$api_sym")"
        if [ "$api_sym" != "$sym" ]; then
            log "  $api_sym: alias -> $sym"
        fi
        case " $seen_symbols " in
            *" $sym "*) log "  $api_sym: duplicate alias for $sym — skip"; continue ;;
        esac
        seen_symbols="$seen_symbols $sym"

        csv="${INSTR_CSV[$sym]:-}"
        runner="${INSTR_RUNNER[$sym]:-}"

        if [ -z "$csv" ] || [ -z "$runner" ]; then
            log "  $sym: not in catalog — skip"
            continue
        fi
        if [ ! -f "$csv" ]; then
            log "  $sym: CSV missing ($csv) — skip"
            continue
        fi
        if [ ! -f "$runner" ]; then
            log "  $sym: runner missing ($runner) — skip"
            continue
        fi

        # Add to sequence if not already present
        local in_seq
        in_seq=$(jq -r --arg s "$sym" '.sequence | index($s)' "$STATE_FILE" 2>/dev/null || echo "null")
        if [ "$in_seq" = "null" ]; then
            log "  $sym: NEW — adding to sequence"
            jq --arg s "$sym" '.sequence += [$s]' \
                "$STATE_FILE" > "${STATE_FILE}.tmp" && mv "${STATE_FILE}.tmp" "$STATE_FILE"
        else
            log "  $sym: already in sequence (pos $in_seq)"
        fi

        # Remove from skipped_instruments if it was previously skipped
        local was_skipped
        was_skipped=$(jq -r --arg s "$sym" '.skipped_instruments[$s] // "null"' "$STATE_FILE" 2>/dev/null || echo "null")
        if [ "$was_skipped" != "null" ]; then
            case "${was_skipped,,}" in
                *missing*csv*|*csv*missing*|*missing*runner*|*runner*missing*)
                    log "  $sym: was skipped for missing local files — removing skip (CSV/runner now present)"
                    jq --arg s "$sym" 'del(.skipped_instruments[$s])' \
                        "$STATE_FILE" > "${STATE_FILE}.tmp" && mv "${STATE_FILE}.tmp" "$STATE_FILE"
                    ;;
                *)
                    log "  $sym: remains skipped — $was_skipped"
                    continue
                    ;;
            esac
        fi

        # Add instrument_config entry if missing
        local has_config
        has_config=$(jq -r --arg s "$sym" '.instrument_config[$s] // "null"' "$STATE_FILE" 2>/dev/null || echo "null")
        if [ "$has_config" = "null" ]; then
            log "  $sym: adding instrument_config entry"
            jq --arg s "$sym" --arg csv "$csv" --arg runner "$runner" \
               '.instrument_config[$s] = {"runner": $runner, "csv": $csv, "status": "pending"}' \
               "$STATE_FILE" > "${STATE_FILE}.tmp" && mv "${STATE_FILE}.tmp" "$STATE_FILE"
        fi
    done

    log "Sequence after discovery: $(jq -c '.sequence' "$STATE_FILE")"
}
write_last_run_status() {
    local outcome="$1"
    local detail="$2"
    cat > "$LAST_RUN_FILE" << EOF
# Optimization Run Status — $(date -u)

- Outcome: $outcome
- Instrument: $INSTRUMENT
- Phase: $PHASE
- Cycle attempted: $((CYCLE + 1))
- Previous run id: $LAST_RUN
- Timeout budget: ${OPENCODE_TIMEOUT_SECONDS}s (kill-after ${OPENCODE_KILL_AFTER_SECONDS}s)
- Detail: $detail
- Next action: $NEXT_ACTION
EOF
}

log "=========================================================="
log "Optimization cycle starting"

[ -n "$NODE_BIN" ] && [ -x "$NODE_BIN" ] || die "node binary not found. Checked nvm path and PATH."

# --- Best-effort data sync --------------------------------------------------
if [ -f "$BAR_SYNC_SCRIPT" ]; then
    log "Syncing signal-api bars into local CSVs (symbols: $BAR_SYNC_SYMBOLS)"
    set +e
    "$NODE_BIN" "$BAR_SYNC_SCRIPT" --symbols "$BAR_SYNC_SYMBOLS" --api-key "$SIGNAL_API_KEY"
    BAR_SYNC_EXIT=${PIPESTATUS[0]}
    set -e
    if [ "$BAR_SYNC_EXIT" -ne 0 ]; then
        log "Warning: bar sync step exited non-zero (exit=$BAR_SYNC_EXIT). Continuing optimization cycle."
    fi
else
    log "Warning: bar sync script not found: $BAR_SYNC_SCRIPT"
fi

# --- Sanity checks ----------------------------------------------------------
[ -f "$STATE_FILE" ]  || die "State file not found: $STATE_FILE"
[ -x "$OPENCODE_BIN" ] || die "opencode binary not found: $OPENCODE_BIN"
[ -f "$STATE_MACHINE_LIB" ] || die "State machine module not found: $STATE_MACHINE_LIB"
command -v jq >/dev/null || die "jq not found in PATH"

# shellcheck source=/home/herbert/signal-algo-trade/scripts/optimization-state-machine.sh
source "$STATE_MACHINE_LIB"

# --- Discover live instruments and sync into state --------------------------
discover_and_sync_instruments

# --- Read current state -----------------------------------------------------
osm_read_state "$STATE_FILE"
INSTRUMENT="$OSM_INSTRUMENT"
PHASE="$OSM_PHASE"
NEXT_ACTION="$OSM_NEXT_ACTION"
LAST_RUN="$OSM_LAST_RUN"
CYCLE="$OSM_CYCLE"
STATE_JSON="$OSM_STATE_JSON"

# If current instrument is dormant and not overridden, advance to next active one.
if [ "$INSTRUMENT" != "null" ] && [ -n "$INSTRUMENT" ] && is_dormant "$INSTRUMENT" && [ "${DORMANT_OVERRIDE:-}" != "$INSTRUMENT" ]; then
    log "Instrument $INSTRUMENT is dormant. Skipping..."
    # Find next active instrument after current one in sequence
    next_active="null"
    found_current=false
    for sym in $(jq -r '.sequence[]' "$STATE_FILE" 2>/dev/null || true); do
        if [ "$sym" = "$INSTRUMENT" ]; then
            found_current=true
            continue
        fi
        if [ "$found_current" = false ]; then
            continue
        fi
        _skipped=$(jq -r --arg s "$sym" '.skipped_instruments[$s] // "null"' "$STATE_FILE" 2>/dev/null || echo "null")
        if [ "$_skipped" != "null" ]; then
            continue
        fi
        if is_dormant "$sym" && [ "${DORMANT_OVERRIDE:-}" != "$sym" ]; then
            log "  $sym: dormant — skipping"
            continue
        fi
        next_active="$sym"
        break
    done

    if [ "$next_active" = "null" ]; then
        log "No active instruments remain after $INSTRUMENT. Marking all_done."
        PHASE="all_done"
        INSTRUMENT="null"
    else
        log "Advancing to next active instrument: $next_active"
        INSTRUMENT="$next_active"
        PHASE="exploratory"
    fi

    jq --arg instr "$INSTRUMENT" \
       --arg phase "$PHASE" \
       --arg ts "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
       '.current_instrument = $instr | .phase = $phase | .last_updated = $ts' \
       "$STATE_FILE" > "${STATE_FILE}.tmp" && mv "${STATE_FILE}.tmp" "$STATE_FILE"

    osm_read_state "$STATE_FILE"
    INSTRUMENT="$OSM_INSTRUMENT"
    PHASE="$OSM_PHASE"
    NEXT_ACTION="$OSM_NEXT_ACTION"
    STATE_JSON="$OSM_STATE_JSON"
fi

log "Instrument : $INSTRUMENT"
log "Phase      : $PHASE"
log "Cycle      : $CYCLE"
log "Last run   : $LAST_RUN"
log "Next action: $NEXT_ACTION"

# Maximum number of optimization loops. When the current state reaches or
# exceeds this cap, cron exits instead of starting another fitting pass.
# Restart intentionally by lowering loop_iteration or exporting a higher cap
# after new multi-regime data or a new research objective exists.
LOOP_ITERATION=$(jq -r '.loop_iteration // 1' "$STATE_FILE")
if [ "$LOOP_ITERATION" -gt "$MAX_LOOP_ITERATIONS" ]; then
    log "Loop iteration $LOOP_ITERATION exceeds MAX_LOOP_ITERATIONS=$MAX_LOOP_ITERATIONS. Exiting without invoking opencode."
    log "To restart: add new validated data/objectives, then update optimization-state.json or MAX_LOOP_ITERATIONS deliberately."
    write_last_run_status "blocked" "State loop_iteration=${LOOP_ITERATION} exceeds MAX_LOOP_ITERATIONS=${MAX_LOOP_ITERATIONS}; no optimization prompt was sent."
    exit 0
fi

# --- Dormant instrument helpers ---------------------------------------------
is_dormant() {
    local sym="$1"
    local dormant_keys
    dormant_keys=$(jq -r '(.dormant_instruments // {}) | keys | join(",")' "$STATE_FILE" 2>/dev/null || echo "")
    case ",$dormant_keys," in
        *,"$sym",*) return 0 ;;
        *) return 1 ;;
    esac
}

# DORMANT_OVERRIDE allows manually re-enabling a dormant instrument for one cycle.
# Usage: DORMANT_OVERRIDE=BTCUSD ./scripts/run-optimization.sh
if [ -n "${DORMANT_OVERRIDE:-}" ]; then
    log "DORMANT_OVERRIDE=${DORMANT_OVERRIDE} — temporarily re-enabling this dormant instrument."
fi

# Find the first non-skipped, non-dormant instrument in the sequence.
# If DORMANT_OVERRIDE is set, that instrument is treated as active.
first_active_instrument() {
    local seq
    seq=$(jq -r '.sequence[]' "$STATE_FILE" 2>/dev/null || true)
    local sym
    for sym in $seq; do
        local skipped
        skipped=$(jq -r --arg s "$sym" '.skipped_instruments[$s] // "null"' "$STATE_FILE" 2>/dev/null || echo "null")
        if [ "$skipped" != "null" ]; then
            continue
        fi
        if is_dormant "$sym" && [ "${DORMANT_OVERRIDE:-}" != "$sym" ]; then
            log "  $sym: dormant — skipping (override with DORMANT_OVERRIDE=$sym)"
            continue
        fi
        printf '%s\n' "$sym"
        return 0
    done
    printf '%s\n' "null"
    return 1
}

# If all instruments done, reset for next loop iteration instead of exiting
if osm_is_all_done; then
    NEXT_LOOP=$((LOOP_ITERATION + 1))
    PREV_LAST_RUN=$(jq -r '.last_run_id' "$STATE_FILE")

    if [ "$NEXT_LOOP" -gt "$MAX_LOOP_ITERATIONS" ]; then
        log "All instruments complete. Loop $NEXT_LOOP would exceed MAX_LOOP_ITERATIONS=$MAX_LOOP_ITERATIONS. Exiting."
        log "To restart: obtain longer WTI/BTCUSD/USDINDEX historical data, then manually reset loop_iteration in optimization-state.json."
        write_last_run_status "all_done" "All instruments are complete or skipped, and next loop would exceed MAX_LOOP_ITERATIONS=${MAX_LOOP_ITERATIONS}."
        exit 0
    fi

    log "All instruments completed. Resetting for loop iteration $NEXT_LOOP (prev last_run=$PREV_LAST_RUN)."

    next_instr=""
    next_instr=$(first_active_instrument)
    if [ "$next_instr" = "null" ]; then
        log "All instruments are completed, skipped, or dormant. No active instrument to optimize."
        write_last_run_status "all_done" "All instruments are dormant/skipped/completed; no active instrument available for loop $NEXT_LOOP."
        exit 0
    fi

    jq --argjson next_loop "$NEXT_LOOP" \
       --arg ts "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
       --arg next_instr "$next_instr" \
       --arg notes "Loop $NEXT_LOOP starting. Active instruments: XAUUSD, US50. Dormant: BTCUSD, USDINDEX (manual reactivation only). Skipped: WTI. Target: maintain XAUUSD and US50 configs; no auto-optimization for dormant instruments." \
       --arg next_action "Loop $NEXT_LOOP — start with $next_instr. Continue backtesting pipeline. Dormant instruments (BTCUSD, USDINDEX) are skipped unless DORMANT_OVERRIDE is set." \
       '.loop_iteration = $next_loop
       | .phase = "exploratory"
       | .current_instrument = $next_instr
       | .completed_instruments = []
       | .stalled_instruments = []
       | .consecutive_failures = 0
       | .current_candidate_id = null
       | .parent_candidate_id = null
       | .last_updated = $ts
       | .notes = $notes
       | .next_action = $next_action' \
       "$STATE_FILE" > "${STATE_FILE}.tmp" && mv "${STATE_FILE}.tmp" "$STATE_FILE"

    # Clear last-run log so the new loop starts clean
    rm -f "$LAST_RUN_FILE"

    # Re-read the reset state so the opencode prompt below uses it
    osm_read_state "$STATE_FILE"
    INSTRUMENT="$OSM_INSTRUMENT"
    PHASE="$OSM_PHASE"
    NEXT_ACTION="$OSM_NEXT_ACTION"
    LAST_RUN="$OSM_LAST_RUN"
    CYCLE="$OSM_CYCLE"
    STATE_JSON="$OSM_STATE_JSON"

    log "Reset complete. Loop: $NEXT_LOOP | Instrument: $INSTRUMENT | Phase: $PHASE"
fi

# --- Build opencode prompt ----------------------------------------------------
PROMPT=$(cat << PROMPT_EOF
You are running automated strategy optimization cycle $((CYCLE + 1)) for the algo-trading project at /home/herbert/signal-algo-trade.

## Current State (from optimization-state.json)
${STATE_JSON}

## Your Mission This Cycle
Continue the backtesting pipeline for **${INSTRUMENT}** at phase **${PHASE}**.
Specifically: ${NEXT_ACTION}

## Reference Files (read these at the start)
- /home/herbert/signal-algo-trade/memory/Strategy-Optimization-Process.md — durable strategy rules
- /home/herbert/signal-algo-trade/memory/Troubleshooting-and-Known-Issues.md — known cron/backtest failures
- /home/herbert/signal-algo-trade/stretagy-optimize.md   — full SOP (§2 calibration, §3 gates, §13 instrument lessons)
- /home/herbert/signal-algo-trade/strategy-progress.md   — candidate history
- /home/herbert/signal-algo-trade/backtest-ledger.csv    — run history (last 10 rows for context)
- /home/herbert/signal-algo-trade/optimization-state.json — state (shown above)

## Strategy Rules You Must Follow
- Search/read relevant files under /home/herbert/signal-algo-trade/memory before changing strategy rules or architecture.
- Query the existing graphify graph when available:
  python3 -m graphify query "strategy optimization rules for ${INSTRUMENT}" --graph graphify-out/graph.json --budget 1200
- Use only the local Pine/backtest runner under /home/herbert/tradingchart. Do not use TradingView.
- Keep the strategy pure price action/S&R breakout logic. Do not add MACD, RSI, SMA, or other indicators.
- Change one parameter/filter at a time, record every attempt, and stop after 3 failed repairs on the same gate.
- For every backtest, report: Phase/Filter, Window, Trades, WR(L/S), PF, Net Profit, Max DD, Avg Trade.
- Write durable accepted or failed findings to memory/backtest/<INSTRUMENT>/ with Obsidian frontmatter and wikilinks.

## How To Run Backtests
Use the TradingChart backtest API (always running at http://localhost:3000). Example:

  curl -s -X POST http://localhost:3000/api/backtest \
    -H "Content-Type: application/json" \
    -d '{
      "symbol": "XAUUSD",
      "from": "2025-04-07",
      "to": "2025-04-13",
      "scriptPath": "/abs/path/to/script.pine",
      "warmupBars": 2000
    }' | jq '{bars, executionTime, performance: {totalTrades, profitFactor, winRate, netProfit, maxDrawdown}}'

To pass Pine input overrides, add "inputs": {"Min Consolidation Bars Before Breakout": 2, "Confirmation Bars": 3}.
To pass raw Pine code instead of a file, use "code": "<pine source>" instead of "scriptPath".

Available symbols: curl -s http://localhost:3000/api/backtest/symbols

Each response includes performance.totalTrades, profitFactor, winRate (%), netProfit, maxDrawdown.
Parse from the JSON. No need to parse text tables.

## Gate Pass/Fail Rules
| Phase      | Window               | Min PF | Min N | Action if pass         | Action if fail              |
|------------|----------------------|--------|-------|------------------------|-----------------------------|
| exploratory| 1wk-shock Apr 7-13 2025 | 1.0 | 3  | advance to confirmation| try 1 param change; max 3 tries |
| confirmation| 2wk Apr 1-14 2025  | 1.0    | 5     | advance to expansion1  | try 1 param change; max 3 tries |
| expansion1 | 1mo Apr 1-30 2025   | 1.0    | 8     | advance to expansion3  | try 1 param change; max 3 tries |
| expansion3 | 6mo Apr 1 - Sep 30 2025 | 1.0 | 10  | advance to expansion4  | try 1 param change; max 3 tries |
| expansion4 | 1yr full dataset (to Mar 2026) | 1.0 | 10 | advance to expansion5 | stall if no fix found |
| expansion5 | 2026 regime Jan-Apr 2026 (\$4800+) | 1.0 | 5 | PROMOTE + next instrument | stall if no fix found |

**Note for Loop 5**: expansion5 is the new 2026 regime gate. A candidate must pass ALL gates including expansion5. The 2026 regime (gold \$4,800+, strong trend) is a stricter environment — if a candidate cannot pass expansion5, document whether the 2025 config (PF=2.21) is still the best available and mark as stalled with "regime mismatch: no params satisfy both 2025 shock and 2026 trend".

After 3 consecutive failures at the same gate: set phase="stalled", move to next instrument in sequence.

## Instrument Sequence
XAUUSD → BTCUSD → USDINDEX → US50 → WTI

When an instrument reaches "completed" or "stalled", advance current_instrument to the next.
When WTI is done, set phase="all_done".

## What To Write This Cycle
1. Run the backtest(s) described in next_action.
2. Record each run in /home/herbert/signal-algo-trade/backtest-ledger.csv (append CSV rows, next run_id after ${LAST_RUN}).
3. Update /home/herbert/signal-algo-trade/strategy-progress.md Progress Board (add/update candidate row).
4. Overwrite /home/herbert/signal-algo-trade/optimization-state.json with updated state.
5. Write 5-10 line summary to /home/herbert/signal-algo-trade/optimization-last-run.md.

## Promotion Steps (only when all active gates pass)
- Copy best Pine script to /home/herbert/signal-algo-trade/signal-api/strategy/<INSTRUMENT>_vDATE-label.pine
- Update the k8s ConfigMap:
    kubectl create configmap signal-api-strategy \\
      --from-file=<INSTRUMENT>_vDATE.pine=/path/to/pine \\
      -n algotrade --dry-run=client -o yaml | kubectl apply -f -
    kubectl rollout restart deployment/signal-api -n algotrade
- Document in releases/pine/<INSTRUMENT>/

## State File Format (valid JSON — overwrite entire file)
{
  "version": 1,
  "sequence": ["XAUUSD", "BTCUSD", "USDINDEX", "US50", "WTI"],
  "skipped_instruments": { "WTI": "reason" },
  "completed_instruments": [...],
  "current_instrument": "...",
  "phase": "exploratory|confirmation|expansion1|expansion3|expansion4|completed|stalled|all_done",
  "current_candidate_id": "instr-YYYY-MM-DD-x",
  "parent_candidate_id": "...",
  "last_run_id": "run-NNN",
  "consecutive_failures": 0,
  "best_params": { "paramName": value },
  "instrument_config": { ... },
  "gate_thresholds": { ... },
  "notes": "brief human-readable summary of what happened",
  "next_action": "precise description of what to do next cycle — be specific about window, params, command",
  "last_updated": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
  "cycle_count": $((CYCLE + 1))
}

## Hard Constraints
- Do NOT modify /home/herbert/signal-algo-trade/optimization-cron.log (the script writes it).
- Do NOT push to git or docker build unless explicitly promoting.
- Do NOT modify Pine files in signal-api/strategy/ unless promoting a candidate.
- Keep total bash execution under 20 minutes (the cron slot is 12h but be efficient).
- If a backtest hangs or errors, record the error in notes and move on.
PROMPT_EOF
)

# --- Invoke opencode -----------------------------------------------------------
log "Invoking opencode (cycle $((CYCLE + 1)))..."
log "opencode timeout: ${OPENCODE_TIMEOUT_SECONDS}s (kill-after ${OPENCODE_KILL_AFTER_SECONDS}s)"
log "Model: $MODEL"

cd "$REPO"
set +e
if command -v timeout >/dev/null 2>&1; then
    timeout --signal=TERM --kill-after="${OPENCODE_KILL_AFTER_SECONDS}s" "${OPENCODE_TIMEOUT_SECONDS}s" \
      "$OPENCODE_BIN" run \
      --model "$MODEL" --variant "$VARIANT" \
      --dangerously-skip-permissions \
      --dir "$REPO" \
      < <(printf '%s\n' "$PROMPT") \
      2>&1
    OPENCODE_EXIT=${PIPESTATUS[0]}
else
    log "Warning: timeout command not found. Running opencode without hard timeout."
    "$OPENCODE_BIN" run \
      --model "$MODEL" --variant "$VARIANT" \
      --dangerously-skip-permissions \
      --dir "$REPO" \
      < <(printf '%s\n' "$PROMPT") \
      2>&1
    OPENCODE_EXIT=${PIPESTATUS[0]}
fi
set -e

if [ "$OPENCODE_EXIT" -eq 124 ]; then
    log "Warning: opencode timed out after ${OPENCODE_TIMEOUT_SECONDS}s."
    write_last_run_status "timeout" "opencode exceeded timeout budget and was terminated by timeout(1)."
elif [ "$OPENCODE_EXIT" -ne 0 ]; then
    log "Warning: opencode exited non-zero (exit=$OPENCODE_EXIT)."
    write_last_run_status "error" "opencode exited non-zero with exit code ${OPENCODE_EXIT}."
fi

# --- Safety net: increment cycle_count if Claude forgot ---------------------
if ! osm_patch_cycle_if_unchanged "$STATE_FILE" "$CYCLE"; then
    UPDATED_CYCLE=$(jq -r '.cycle_count' "$STATE_FILE" 2>/dev/null || echo "0")
    log "Warning: Claude did not increment cycle_count ($CYCLE → $UPDATED_CYCLE). Patching."
    osm_force_cycle_increment "$STATE_FILE" "$CYCLE" "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
fi

# --- Log final state --------------------------------------------------------
osm_read_final_state "$STATE_FILE"
NEW_INSTRUMENT="$OSM_NEW_INSTRUMENT"
NEW_PHASE="$OSM_NEW_PHASE"
NEW_LAST_RUN="$OSM_NEW_LAST_RUN"
log "Cycle complete | Instrument: $NEW_INSTRUMENT | Phase: $NEW_PHASE | Last run: $NEW_LAST_RUN | opencode exit: $OPENCODE_EXIT"
log "=========================================================="

exit 0
