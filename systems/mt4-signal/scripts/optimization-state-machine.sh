#!/usr/bin/env bash

# Shell module for optimization-state lifecycle helpers.
# Intended to be sourced by scripts/run-optimization.sh.

osm_read_state() {
  local state_file="$1"

  OSM_INSTRUMENT="$(jq -r '.current_instrument' "$state_file")"
  OSM_PHASE="$(jq -r '.phase' "$state_file")"
  OSM_NEXT_ACTION="$(jq -r '.next_action' "$state_file")"
  OSM_LAST_RUN="$(jq -r '.last_run_id' "$state_file")"
  OSM_CYCLE="$(jq -r '.cycle_count' "$state_file")"
  OSM_STATE_JSON="$(jq -c '.' "$state_file")"

  OSM_COMPLETED="$(jq -r '[.completed_instruments[],.skipped_instruments|keys[]] | join(",")' "$state_file" 2>/dev/null || echo "")"
  OSM_TOTAL="$(jq -r '.sequence | length' "$state_file")"
}

osm_is_all_done() {
  [ "${OSM_INSTRUMENT}" = "null" ] || [ "${OSM_PHASE}" = "all_done" ]
}

osm_patch_cycle_if_unchanged() {
  local state_file="$1"
  local previous_cycle="$2"

  local updated_cycle
  updated_cycle="$(jq -r '.cycle_count' "$state_file" 2>/dev/null || echo "0")"
  if [ "$updated_cycle" -le "$previous_cycle" ]; then
    return 1
  fi
  return 0
}

osm_force_cycle_increment() {
  local state_file="$1"
  local previous_cycle="$2"
  local ts="$3"

  jq --arg ts "$ts" \
     ".cycle_count = $((previous_cycle + 1)) | .last_updated = \$ts" \
     "$state_file" > "${state_file}.tmp" && mv "${state_file}.tmp" "$state_file"
}

osm_read_final_state() {
  local state_file="$1"
  OSM_NEW_INSTRUMENT="$(jq -r '.current_instrument' "$state_file")"
  OSM_NEW_PHASE="$(jq -r '.phase' "$state_file")"
  OSM_NEW_LAST_RUN="$(jq -r '.last_run_id' "$state_file")"
}
