#!/bin/bash
# HUMAN-RUN ONLY — do NOT run via agent (reads the local Telegram bot token).
# Creates/updates the alertmanager-telegram secret from the existing bridge env
# file without ever printing the token.
# Usage: ./create-telegram-secret.sh [path-to-env]
set -euo pipefail
ENV_FILE="${1:-$HOME/.config/telegram-channel/telegram-channel.env}"
[ -f "$ENV_FILE" ] || { echo "env file not found: $ENV_FILE"; exit 1; }
export TELEGRAM_ENV_FILE="$ENV_FILE"
export BOT_TOKEN_FROM_ENV="$(
  grep -E '^TELEGRAM_BOT_TOKEN=' "$ENV_FILE" | cut -d= -f2- | tr -d "'\""
)"
[ -n "${BOT_TOKEN_FROM_ENV:-}" ] || { echo "TELEGRAM_BOT_TOKEN not found in $ENV_FILE"; exit 1; }
kubectl create ns monitoring --dry-run=client -o yaml | kubectl apply -f - >/dev/null
BOT_TOKEN_FROM_ENV="$BOT_TOKEN_FROM_ENV" python3 - <<'EOF' | kubectl apply -f -
import base64, os
bot = os.environ["BOT_TOKEN_FROM_ENV"].strip()
assert len(bot) > 10, "token looks empty"
print("apiVersion: v1\nkind: Secret\nmetadata:\n  name: alertmanager-telegram\n"
      "  namespace: monitoring\ntype: Opaque\ndata:\n  bot-token: %s"
      % base64.b64encode(bot.encode()).decode())
EOF
echo "secret alertmanager-telegram applied to ns monitoring (value not shown)"
