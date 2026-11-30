#!/bin/bash
# Sync fundamentals for the top-500 watchlist.
set -euo pipefail
cd /home/herbert/trading-dashboard/upstream/financial-assistance/stockAnalyst
# File is comma-separated (single line); tr guards against stray newlines
# since config parsing splits on commas only.
FUNDAMENTALS_SYMBOLS=$(tr '\n' ',' < scripts/top-500-symbols.txt | sed 's/,,*/,/g; s/^,//; s/,$//')
export FUNDAMENTALS_SYMBOLS
npm run build
node dist/cli.js fundamentals
