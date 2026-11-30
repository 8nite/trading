#!/usr/bin/env bash
set -euo pipefail

# Batch runner that feeds subsets of symbols into the `all` job to avoid provider throttles.
# Configure via env:
#   BATCH_SIZE      Number of tickers per batch (default: 50)
#   SYMBOLS_FILE    Path to newline-delimited tickers (default: legacy stockslist)
#   FUNDAMENTALS    Set to "skip" to avoid fundamentals; otherwise uses the same batch list

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

BATCH_SIZE="${BATCH_SIZE:-5}"
SYMBOLS_FILE="${SYMBOLS_FILE:-$ROOT_DIR/StockAnalyzerUS-reference-only/StockAnalyzer/bin/Debug/stockslist}"

if [[ ! -f "$SYMBOLS_FILE" ]]; then
  echo "Symbols file not found: $SYMBOLS_FILE" >&2
  exit 1
fi

mapfile -t SYMBOLS < <(grep -E '^[A-Za-z0-9.-]+$' "$SYMBOLS_FILE" | tr '[:lower:]' '[:upper:]')
TOTAL="${#SYMBOLS[@]}"
if [[ "$TOTAL" -eq 0 ]]; then
  echo "No symbols found in $SYMBOLS_FILE" >&2
  exit 1
fi

echo "Running batches of $BATCH_SIZE over $TOTAL symbols from $SYMBOLS_FILE"
echo "PRICE_REQUEST_DELAY_MS=${PRICE_REQUEST_DELAY_MS:-60000} FUNDAMENTALS=${FUNDAMENTALS:-prices-only}"

start=0
batch=1
while [[ "$start" -lt "$TOTAL" ]]; do
  chunk=("${SYMBOLS[@]:start:BATCH_SIZE}")
  if [[ "${#chunk[@]}" -eq 0 ]]; then
    break
  fi
  PRICE_LIST=$(IFS=,; echo "${chunk[*]}")
  if [[ "${FUNDAMENTALS:-}" == "skip" ]]; then
    FUND_LIST=""
  else
    FUND_LIST="$PRICE_LIST"
  fi

  echo "Batch $batch: ${#chunk[@]} symbols"
  PRICE_REQUEST_DELAY_MS="${PRICE_REQUEST_DELAY_MS:-60000}" FUNDAMENTALS_REQUEST_DELAY_MS="${FUNDAMENTALS_REQUEST_DELAY_MS:-60000}" PRICE_SYMBOLS="$PRICE_LIST" FUNDAMENTALS_SYMBOLS="$FUND_LIST" node dist/cli.js all

  # Respect Polygon free-tier rate limits with a pause between batches.
  sleep 60

  start=$((start + BATCH_SIZE))
  batch=$((batch + 1))
done
