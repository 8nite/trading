#!/bin/bash

# Analyze Tiingo quota check logs to find when rate limit resets

LOGFILE="/home/herbert/.openclaw/workspace/stockAnalyst/logs/tiingo-quota-check.log"

echo "=== Tiingo Rate Limit Reset Analysis ==="
echo ""

if [ ! -f "$LOGFILE" ]; then
  echo "❌ Log file not found: $LOGFILE"
  echo "The hourly quota check hasn't run yet."
  exit 1
fi

echo "📊 Recent quota checks:"
echo ""
tail -20 "$LOGFILE"
echo ""

echo "=== Summary ==="
SUCCESS_COUNT=$(grep "✅ SUCCESS" "$LOGFILE" | wc -l)
RATE_LIMITED_COUNT=$(grep "❌ RATE LIMITED" "$LOGFILE" | wc -l)
TOTAL_CHECKS=$((SUCCESS_COUNT + RATE_LIMITED_COUNT))

echo "Total checks: $TOTAL_CHECKS"
echo "✅ Available: $SUCCESS_COUNT"
echo "❌ Rate limited: $RATE_LIMITED_COUNT"
echo ""

if [ $SUCCESS_COUNT -gt 0 ]; then
  echo "🎯 Times when API was available:"
  grep "✅ SUCCESS" "$LOGFILE" | sed 's/\[//' | sed 's/\].*//' | tail -5
  echo ""
  echo "💡 Recommendation: Schedule the daily cron job shortly after one of these times."
else
  echo "⚠️  API has been rate-limited for all checks so far."
  echo "   Check again tomorrow to find when the quota resets."
fi
