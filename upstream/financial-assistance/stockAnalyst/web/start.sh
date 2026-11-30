#!/bin/bash

# Get the project root directory (parent of web directory)
PROJECT_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WEB_DIR="$(dirname "$0")"

# Change to web directory
cd "$WEB_DIR" || exit 1

# Kill any existing process on port 3000
echo "Checking for existing process on port 3000..."
existing_pid=$(lsof -ti:3000)
if [ ! -z "$existing_pid" ]; then
  echo "Killing existing process on port 3000 (PID: $existing_pid)..."
  kill -9 $existing_pid 2>/dev/null
  sleep 1
fi

# Clean up lock files if they exist (in case of unclean shutdown)
if [ -f "data/scheduler.lock" ]; then
  echo "Cleaning up stale scheduler lock file..."
  rm -f data/scheduler.lock
fi

if [ -f ".next/dev/lock" ]; then
  echo "Cleaning up Next.js lock file..."
  rm -f .next/dev/lock
fi

# Set symbol file path to project root (use absolute path)
if [ -z "$SYMBOL_FILE" ]; then
  SYMBOL_FILE="$PROJECT_ROOT/StockAnalyzerUS-reference-only/StockAnalyzer/bin/Debug/stockslist"
fi

# Verify symbol file exists
if [ ! -f "$SYMBOL_FILE" ]; then
  echo "ERROR: Symbol file not found at: $SYMBOL_FILE"
  exit 1
fi

# Start the server with scheduler
echo "Starting server with scheduler..."
echo "  Project root: $PROJECT_ROOT"
echo "  Web directory: $WEB_DIR"
echo "  Symbol file: $SYMBOL_FILE"
SCHEDULER_TYPE=interval \
SCHEDULER_INTERVAL_HOURS=1 \
ENABLE_SCHEDULER=${ENABLE_SCHEDULER:-true} \
HOSTNAME=0.0.0.0 \
PORT=3000 \
SYMBOL_FILE="$SYMBOL_FILE" \
node --import tsx ./server.ts
