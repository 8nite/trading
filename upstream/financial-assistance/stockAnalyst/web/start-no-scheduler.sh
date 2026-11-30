#!/bin/bash

# Kill any existing process on port 3000
echo "Checking for existing process on port 3000..."
existing_pid=$(lsof -ti:3000)
if [ ! -z "$existing_pid" ]; then
  echo "Killing existing process on port 3000 (PID: $existing_pid)..."
  kill -9 $existing_pid 2>/dev/null
  sleep 1
fi

# Clean up lock file if it exists
if [ -f "data/scheduler.lock" ]; then
  echo "Cleaning up stale lock file..."
  rm -f data/scheduler.lock
fi

# Start the server without scheduler
echo "Starting server without scheduler..."
DATA_PATH=/home/herbert/.openclaw/workspace/stockAnalyst/data/stock-analyst.sqlite \
HOSTNAME=0.0.0.0 \
PORT=3000 \
mkdir -p .next/standalone/web/.next .next/standalone/data && \
cp -r .next/static .next/standalone/web/.next/ && \
cp /home/herbert/.openclaw/workspace/stockAnalyst/data/stock-analyst.sqlite .next/standalone/data/stock-analyst.sqlite && \
node .next/standalone/web/server.js
