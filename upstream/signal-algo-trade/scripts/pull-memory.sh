#!/usr/bin/env bash
# pull-memory.sh — emit a single context-ready digest of ./memory/ for the orchestrator
#
# Modes:
#   full            — every .md file, stripped of YAML frontmatter, dedup'd
#   core            — architecture, EA, troubleshooting, strategy, deployment notes (default)
#   topic <kw>      — files whose content matches <kw> (case-insensitive)
#   paths           — print file paths only (for selective reads)
#   graph           — graphify community summaries only
#
# Output goes to stdout. Pipe to a file or directly into the orchestrator context.
#
# Usage:
#   scripts/pull-memory.sh                 # core digest
#   scripts/pull-memory.sh full            # everything
#   scripts/pull-memory.sh topic "risk cap"
#   scripts/pull-memory.sh graph > /tmp/mem.md

set -euo pipefail

ROOT="${ROOT:-/home/herbert/signal-algo-trade/memory}"
MODE="${1:-core}"
KWD="${2:-}"

if [[ ! -d "$ROOT" ]]; then
  echo "ERR: memory dir not found: $ROOT" >&2
  exit 1
fi

# Strip YAML frontmatter (--- ... ---) from each .md body
strip_frontmatter() {
  awk 'BEGIN{fm=0; seen=0} /^---$/{if(++seen==1)next; else next} seen>=2{print}' "$1"
}

# Always-on core files (the ones the orchestrator must always see)
CORE_FILES=(
  "Algo-Trading-Architecture.md"
  "MT4-Executor-EA.md"
  "SignalExecutor-Workflow.md"
  "Troubleshooting-and-Known-Issues.md"
  "Strategy-Optimization-Process.md"
  "Spread-and-Fee-Integration.md"
  "Knowledge-Source-of-Truth.md"
)

# Community / graphify summaries (great for context-overview)
GRAPH_FILES=()
if [[ -d "$ROOT/graphify-out/obsidian" ]]; then
  while IFS= read -r f; do
    GRAPH_FILES+=("$f")
  done < <(find "$ROOT/graphify-out/obsidian" -maxdepth 1 -name "_COMMUNITY_*.md" -type f | sort)
fi

emit() {
  local f="$1" label="$2"
  if [[ -f "$f" ]]; then
    echo "===== FILE: $(basename "$f") [$label] ====="
    strip_frontmatter "$f"
    echo
  fi
}

print_header() {
  echo "# MEMORY DIGEST — mode=$MODE"
  echo "# source: $ROOT"
  echo "# generated: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo
}

case "$MODE" in
  full)
    print_header
    while IFS= read -r f; do
      emit "$f" "full"
    done < <(find "$ROOT" -maxdepth 1 -name "*.md" -type f | sort)
    for f in "${GRAPH_FILES[@]}"; do
      emit "$f" "graph"
    done
    ;;

  core)
    print_header
    echo "## Core Architecture & Operations"
    echo
    for f in "${CORE_FILES[@]}"; do
      emit "$ROOT/$f" "core"
    done
    if [[ -d "$ROOT/backtest" ]]; then
      echo "===== SECTION: backtest notes ====="
      while IFS= read -r f; do
        emit "$f" "backtest"
      done < <(find "$ROOT/backtest" -maxdepth 2 -name "*.md" -type f | sort)
      echo
    fi
    # Most recent daily monitor + deployment notes
    if [[ -d "$ROOT" ]]; then
      echo "===== SECTION: recent daily-monitor + deployment ====="
      while IFS= read -r f; do
        emit "$f" "recent"
      done < <(find "$ROOT" -maxdepth 1 \( -name "daily-monitor-*.md" -o -name "deployment-*.md" -o -name "signal-api-hardening-*.md" \) -type f | sort)
      echo
    fi
    ;;

  topic)
    if [[ -z "$KWD" ]]; then
      echo "ERR: topic mode requires a keyword arg" >&2
      exit 2
    fi
    print_header
    echo "## Topic filter: '$KWD'"
    echo
    # -l: filenames with match; -i: case-insensitive; -I: skip binary
    # shellcheck disable=SC2086
    matches=$(grep -ril "$KWD" "$ROOT" --include="*.md" 2>/dev/null | sort -u)
    if [[ -z "$matches" ]]; then
      echo "(no matches)"
      exit 0
    fi
    while IFS= read -r f; do
      echo "===== FILE: ${f#$ROOT/} [topic:$KWD] ====="
      strip_frontmatter "$f"
      echo
    done <<< "$matches"
    ;;

  paths)
    print_header
    echo "## File paths"
    find "$ROOT" -maxdepth 2 -name "*.md" -type f | sort | sed "s|$ROOT/||"
    ;;

  graph)
    print_header
    echo "## Graph communities"
    for f in "${GRAPH_FILES[@]}"; do
      emit "$f" "graph"
    done
    ;;

  *)
    echo "ERR: unknown mode '$MODE' (use: full|core|topic|paths|graph)" >&2
    exit 2
    ;;
esac
