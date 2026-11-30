#!/usr/bin/env bash
# Ingest Polymarket Builder API credentials into k8s WITHOUT exposing them.
#
# The three files (.polymarket_api / .polymarket_secret /
# .polymarket_passphrase) are read ONLY by kubectl --from-file straight
# into etcd. Nothing is echoed, no values reach stdout/logs/chat.
# Output is metadata only: secret name, key names, DATA count.
#
# Search order (first complete set wins): $1 if given, then $HOME,
# the repo root, /tmp/opencode.
#
# Usage:
#   scripts/polymarket_builder_ingest.sh [DIR]            # create/refresh
#   scripts/polymarket_builder_ingest.sh --check-only     # locate only
#   scripts/polymarket_builder_ingest.sh --dry-run [DIR]  # show, don't touch
set -u

SECRET_NS="trading"
SECRET_NAME="polymarket-builder-keys"
FILES=(.polymarket_api .polymarket_secret .polymarket_passphrase)
KEYS=(api_key api_secret api_passphrase)

have_set() {  # have_set DIR -> 0 if all three files exist non-empty there
    local d="$1" f
    for f in "${FILES[@]}"; do
        [[ -s "$d/$f" ]] || return 1
    done
    return 0
}

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MODE="apply"
DIRS=()
for arg in "$@"; do
    case "$arg" in
        --check-only) MODE="check" ;;
        --dry-run) MODE="dry" ;;
        *) DIRS+=("$arg") ;;
    esac
done
if [[ ${#DIRS[@]} -eq 0 ]]; then
    DIRS=("$HOME" "$REPO_ROOT" "/tmp/opencode")
fi

if [[ "$MODE" == "check" ]]; then
    for d in "${DIRS[@]}" "${HOME}" "$REPO_ROOT" /tmp/opencode; do
        if have_set "$d" 2>/dev/null; then
            echo "complete set: $d"
        else
            echo "incomplete/absent: $d"
        fi
    done | sort -u
    exit 0
fi

FOUND=""
for d in "${DIRS[@]}"; do
    if have_set "$d" 2>/dev/null; then FOUND="$d"; break; fi
done
if [[ -z "$FOUND" ]]; then
    echo "ABORT: no directory holds all three files (.polymarket_api / .polymarket_secret / .polymarket_passphrase)" >&2
    echo "searched: ${DIRS[*]}" >&2
    exit 2
fi
echo "source dir: $FOUND"

ARGS=()
for i in "${!FILES[@]}"; do
    ARGS+=(--from-file="${KEYS[$i]}=$FOUND/${FILES[$i]}")
done
if [[ "$MODE" == "dry" ]]; then
    echo "would run: kubectl -n $SECRET_NS create secret generic $SECRET_NAME ${ARGS[*]} --dry-run=client -o yaml | kubectl apply -f -"
    exit 0
fi
kubectl -n "$SECRET_NS" create secret generic "$SECRET_NAME" \
    "${ARGS[@]}" --dry-run=client -o yaml | kubectl apply -f -
echo "--- verify (metadata only) ---"
kubectl -n "$SECRET_NS" get secret "$SECRET_NAME"
echo "keys: ${KEYS[*]} (names only — values never printed)"
