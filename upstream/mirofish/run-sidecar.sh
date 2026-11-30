#!/bin/bash
# MiroFish sidecar control — plain docker run.
# Replaces docker-compose.pilot.yml: classic compose 1.29 is incompatible with the
# current Docker Engine (KeyError 'ContainerConfig'). Same parameters as the old
# compose file: localhost-only binds, pinned local image, uploads volume.
# Pinned image (based on the 2026-09-04 patched build): reddit-runner
# MIROFISH_SEED/MIROFISH_CONCURRENCY + 3–6 active-agent clamp + ZEP_API_URL opt-in.
# 2026-09-08: instrumented Reddit runner and explicit headless completion.
set -o pipefail
IMAGE="mirofish-fm-live:20260908-r6"
NAME="mirofish"
ENVFILE="/home/herbert/mirofish/.env"
UPLOADS="/home/herbert/mirofish/backend/uploads"

health() { curl -sf http://127.0.0.1:5001/api/simulation/list 2>/dev/null; }

case "${1:-status}" in
  start)
    if health > /dev/null; then
      echo "sidecar already up: $(health)"
      exit 0
    fi
    docker rm -f "$NAME" 2>/dev/null || true
    docker run -d --name "$NAME" --restart unless-stopped \
      --env-file "$ENVFILE" \
      -p 127.0.0.1:3900:3000 -p 127.0.0.1:5001:5001 \
      -v "$UPLOADS:/app/backend/uploads" "$IMAGE" || exit 1
    for _ in $(seq 1 40); do sleep 1; health > /dev/null && break; done
    if health > /dev/null; then echo "sidecar started ($IMAGE)"; else echo "sidecar FAILED to become healthy — see: docker logs $NAME"; exit 1; fi
    ;;
  stop)
    docker rm -f "$NAME" && echo "sidecar removed" || echo "sidecar not running"
    ;;
  status)
    if h=$(health); then echo "UP: $h"; else echo "DOWN"; exit 1; fi
    ;;
  *)
    echo "usage: $0 {start|stop|status}"; exit 2
    ;;
esac
