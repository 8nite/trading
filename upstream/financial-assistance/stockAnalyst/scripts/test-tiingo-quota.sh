#!/bin/bash

# Test Tiingo API rate limit status
# Logs whether the API is available or rate-limited

cd /home/herbert/.openclaw/workspace/stockAnalyst

TIMESTAMP=$(date +"%Y-%m-%d %H:%M:%S %Z")
LOGFILE="logs/tiingo-quota-check.log"

# Create log directory if it doesn't exist
mkdir -p logs

echo "[$TIMESTAMP] Testing Tiingo API availability..." | tee -a "$LOGFILE"

# Load environment variables
source .env

# Test with a simple symbol (AAPL)
RESPONSE=$(curl -s -w "\nHTTP_STATUS:%{http_code}" \
  "https://api.tiingo.com/tiingo/daily/AAPL/prices?startDate=2024-01-01&resampleFreq=monthly&token=${TIINGO_API_KEY}")

# Extract HTTP status
HTTP_STATUS=$(echo "$RESPONSE" | grep "HTTP_STATUS" | cut -d: -f2)
BODY=$(echo "$RESPONSE" | sed '/HTTP_STATUS/d')

if [ "$HTTP_STATUS" = "200" ]; then
  echo "[$TIMESTAMP] ✅ SUCCESS - Tiingo API is available (HTTP $HTTP_STATUS)" | tee -a "$LOGFILE"
  echo "[$TIMESTAMP] Response: $(echo $BODY | head -c 200)..." >> "$LOGFILE"
elif [ "$HTTP_STATUS" = "429" ]; then
  echo "[$TIMESTAMP] ❌ RATE LIMITED - Tiingo API quota exceeded (HTTP $HTTP_STATUS)" | tee -a "$LOGFILE"
else
  echo "[$TIMESTAMP] ⚠️  ERROR - Unexpected response (HTTP $HTTP_STATUS)" | tee -a "$LOGFILE"
  echo "[$TIMESTAMP] Response: $BODY" >> "$LOGFILE"
fi

echo "" >> "$LOGFILE"
