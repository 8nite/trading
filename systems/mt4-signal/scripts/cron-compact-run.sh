#!/bin/sh
# Runner invoked by the signals-compactor CronJob.
# Orchestrates: scale signal-api to 0 → compact → scale back to 1.
# Guarantees signal-api is scaled back up even if compaction fails (trap).
#
# Runs inside the job pod (image: bitnami/kubectl or kubectl image).
# Env: K8S_DEPLOYMENT=signal-api, K8S_NAMESPACE=algotrade
set -eu

NS="${K8S_NAMESPACE:-algotrade}"
DEPLOY="${K8S_DEPLOYMENT:-signal-api}"
SCRIPT="${COMPACT_SCRIPT:-/scripts/cron-compact-signals.sh}"

log() { printf '[%s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }

# ── Always scale back up on exit (success OR failure OR kill) ──────────────
restore() {
  rc=$?
  log "restore: scaling $DEPLOY back to 1 (exit rc=$rc)"
  kubectl scale deployment -n "$NS" "$DEPLOY" --replicas=1 || \
    log "ERROR: failed to scale $DEPLOY back up — MANUAL INTERVENTION REQUIRED"
  # Wait for readiness so the next cron doesn't race.
  kubectl wait --for=condition=ready pod -n "$NS" -l app="$DEPLOY" --timeout=120s || \
    log "WARN: pods not ready after 120s"
  log "restore done"
}
trap restore EXIT

# ── Scale down ─────────────────────────────────────────────────────────────
log "scaling $DEPLOY to 0"
kubectl scale deployment -n "$NS" "$DEPLOY" --replicas=0
kubectl wait --for=delete pod -n "$NS" -l app="$DEPLOY" --timeout=60s || \
  log "WARN: pods not fully deleted after 60s, proceeding anyway"

# ── Run compaction ─────────────────────────────────────────────────────────
log "running compaction"
if "$SCRIPT"; then
  log "compaction succeeded"
else
  rc=$?
  log "ERROR: compaction failed (rc=$rc) — signal-api will be restored on exit"
  exit "$rc"
fi

# trap fires on normal exit too → restores replicas=1
log "done"
