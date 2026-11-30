#!/bin/bash
# GLM gateway service helper — start/stop/status.
# The gateway is the only component holding the real Z.AI token; MiroFish and the
# FM shadow runner talk to it via an OpenAI-compatible base URL.
# See ~/trading-dashboard/MIROFISH-FM-PLAN.md §4–§5.
set -o pipefail
GATEWAY_HOST="${GLM_GATEWAY_HOST:-172.17.0.1}"   # docker bridge IP: sidecar-reachable, not LAN-exposed
GATEWAY_PORT="${GLM_GATEWAY_PORT:-8488}"
DIR="$(cd "$(dirname "$0")" && pwd)"
LOG="/home/herbert/trading-dashboard/logs/glm-gateway.log"

health() { curl -sf "http://${GATEWAY_HOST}:${GATEWAY_PORT}/healthz" 2>/dev/null; }

case "${1:-status}" in
  start)
    if health > /dev/null; then
      echo "gateway already up: $(health)"
      exit 0
    fi
    GLM_GATEWAY_HOST="$GATEWAY_HOST" GLM_GATEWAY_PORT="$GATEWAY_PORT" \
      nohup python3 "$DIR/glm_gateway.py" >> "$LOG" 2>&1 &
    for _ in $(seq 1 20); do sleep 0.5; health > /dev/null && break; done
    if health > /dev/null; then echo "gateway started on ${GATEWAY_HOST}:${GATEWAY_PORT}: $(health)"; else echo "gateway FAILED to start — see $LOG"; exit 1; fi
    ;;
  stop)
    pkill -f '[g]lm_gateway.py' && echo "gateway stopped" || echo "gateway not running"
    ;;
  status)
    if h=$(health); then echo "UP: $h"; else echo "DOWN"; exit 1; fi
    ;;
  *)
    echo "usage: $0 {start|stop|status}"; exit 2
    ;;
esac
