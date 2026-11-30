# Cluster monitoring (ns `monitoring`) — incident-driven, Oct-16 2026

Why: Oct-15 09:48 UTC polymarket SIGKILL (exit 137) with no metrics / audit /
restart paging. This stack makes the next restart page Telegram ≤5m with
reason + probe status, and keeps k8s events 7d past the 1h TTL.

## Layout (lightweight, no helm — single node + slow disk)

| File | What |
|------|------|
| `00-namespace.yaml` | ns monitoring |
| `10-kube-state-metrics.yaml` | pod/node state (restarts, OOM reason, pressure) |
| `20-node-exporter.yaml` | host CPU/mem/disk |
| `30-engine-exporter.yaml` | polls polymarket `/api/engine/health`, exposes `engine_*` metrics |
| `40-prometheus-config.yaml` | scrape config + `trading.yml` alert rules |
| `41-prometheus.yaml` | Prometheus 7d / 4GB retention, 8Gi PVC |
| `50/51-alertmanager-*.yaml` | Alertmanager → Telegram (existing bot, chat 643890230) |
| `60-event-exporter.yaml` | snapshots `kubectl get events -A` every 60s → 3Gi PVC + stdout |
| `70-loki.yaml` | Loki 3.6 single binary, 5Gi PVC, 7d retention — dead-pod logs |
| `71-promtail.yaml` | REMOVED (inotify blocked on this node) — replaced by logshipper |
| `72-logshipper.yaml` | poll-based pod-log shipper → Loki (no inotify), positions on 1Gi PVC |
| `create-telegram-secret.sh` | HUMAN step: builds the bot-token secret locally |

## Install order

```bash
# 1. HUMAN in a terminal (agent must NOT run this — reads the bot token):
./monitoring/create-telegram-secret.sh
# 2. agent or human:
kubectl apply -f monitoring/
kubectl -n monitoring get pods -w   # all Running (alertmanager needs the secret from step 1)
```

## Verify (agent-safe)

```bash
kubectl -n monitoring get pods,svc,pvc
# targets up?
kubectl -n monitoring port-forward svc/prometheus 9090:9090 &
curl -s localhost:9090/api/v1/targets | python3 -c "import sys,json; [print(t['discoveredLabels']['__address__'], t['health']) for s in json.load(sys.stdin)['data']['activeTargets'] for t in [s]]"
# rules loaded?
curl -s localhost:9090/api/v1/rules | python3 -c "import sys,json; print([r['name'] for g in json.load(sys.stdin)['data']['groups'] for r in g['rules']])"
# engine metrics flowing?
curl -s http://engine-exporter.monitoring.svc.cluster.local:8080/ 2>/dev/null || \
  kubectl -n monitoring exec deploy/engine-exporter -- wget -qO- http://127.0.0.1:8080/ | head -n 12
# events durable?
kubectl -n monitoring exec deploy/event-exporter -- ls -la /data/ | tail -n 5
```

## Telegram test (paging check)

```bash
# fire a test alert through Alertmanager, expect Telegram within ~1m:
kubectl -n monitoring port-forward svc/alertmanager 9093:9093 &
curl -s -XPOST localhost:9093/api/v2/alerts -H 'Content-Type: application/json' -d \
  '[{"labels":{"alertname":"TestPage","severity":"critical","namespace":"trading","pod":"manual-test"},"annotations":{"summary":"TEST page from monitoring install","description":"If you see this, Telegram paging works."}}]'
```

## Alerts (all in `40-prometheus-config.yaml: trading.yml`)

- `TradingPodRestart` (crit): any restart in ns trading, 15m window, 2m for
- `TradingPodCrashLooping` (crit): CrashLoopBackOff in ns trading
- `TradingPodOOMKilled` (crit): OOM discriminator — restart WITHOUT this = SIGKILL/eviction
- `PolymarketProbeFailing` (crit): polymarket pod unready 2m (liveness `/api/engine/health`)
- `EngineDown` (crit): engine-exporter `engine_up==0` 2m
- `EngineLatencyMedianHigh` (warn): median >2000ms 5m — Gate-1 bar (baseline ~1300ms Oct-16)
- `EngineLatencyP95High` (warn): p95 >5000ms 5m (baseline ~3800ms Oct-16)
- `KubeNodePressure` (crit) / `NodeMemoryLow` / `NodeDiskLow` (warn)

## Next post-mortem runbook

1. Telegram gives restart time + probe status.
2. `kubectl -n monitoring exec deploy/event-exporter -- ls /data/` → pull the day file:
   `kubectl -n monitoring exec deploy/event-exporter -- cat /data/events-YYYY-MM-DD.jsonl | grep -i polymarket`
3. Prometheus: `increase(kube_pod_container_status_restarts_total{namespace="trading"}[1h])`,
   `kube_pod_container_status_last_terminated_reason{namespace="trading"}`, `engine_latency_*`.
4. **Dead-pod memory curve** (cadvisor, per-container, 7d):
   `container_memory_working_set_bytes{pod="<dead-pod-name>"}` over the hour
   before death (query_range). Also `container_cpu_usage_seconds_total`,
   `container_memory_rss`, `container_oom_events_total` (rises on OOM).
5. **Dead-pod logs** (Loki, 7d — works after kubelet GCs the container):
   ```bash
   kubectl -n monitoring port-forward svc/loki 3100:3100 &
   curl -G localhost:3100/loki/api/v1/query_range \
     --data-urlencode '{namespace="trading",pod="<dead-pod-name>"}' \
     --data-urlencode "start=<epoch-ns>" --data-urlencode "end=<epoch-ns>" \
     --data-urlencode 'limit=1000'
   ```
   (epoch-ns = unix seconds + `000000000`.)
4. Pair on thresholds: latency bars + resource headroom per the request — medians above are from Oct-16 baseline.

## Costs / limits

- RAM ~600Mi requests; Prometheus capped 2Gi; retention 7d/4GB on local-path (slow-disk safe).
- No egress change: all scrapes in-cluster. No Grafana (add later if needed).
