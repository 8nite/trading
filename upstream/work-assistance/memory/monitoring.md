---
name: monitoring
description: Lightweight cluster monitoring (ns monitoring) — Prometheus + Alertmanager + ksm + node-exporter + engine-exporter + event-exporter, Telegram paging
date_modified: 2026-10-16
tags: [k8s, monitoring, prometheus, alertmanager, telegram, trading]
links: [[k8s-cluster]]
---

# Cluster monitoring (installed 2026-10-16, incident-driven)

Reason: Oct-15 09:48 UTC polymarket SIGKILL (exit 137, reason `Error`) with no
metrics/audit/paging. Stack pages Telegram ≤5m on next restart with reason +
probe status; events kept 7d past the 1h TTL.

- Manifests: `monitoring/` (plain kubectl, no helm — single node + slow disk).
- Node: 8 CPU / 32Gi; usage at install ~24% CPU / 16% mem. Prometheus capped
  1 CPU / 2Gi, retention 7d / 4GB, 8Gi local-path PVC. Total requests ~600Mi.
- Prometheus targets (verified all `up`): kube-state-metrics, node-exporter,
  engine-exporter, self. 10 rules healthy (`trading.yml`).
- Engine baseline Oct-16: median ~1300-1400ms, p95 ~3800-4600ms. Warn bars:
  median >2000ms / p95 >5000ms (5m for).
- OOM discriminator: `TradingPodOOMKilled` on reason=OOMKilled; restart WITHOUT
  it = SIGKILL/eviction (Oct-15 showed reason `Error`, not OOMKilled).
- `PolymarketProbeFailing` regex is fully anchored (`=~` full-string match) so
  it matches ONLY deploy pods `polymarket-<rs>-<suffix>`, not CronJob pods.
- Event durability: `event-exporter` (python stdlib, in-cluster API) snapshots
  `GET /api/v1/events` every 60s → 3Gi PVC `/data/events-YYYY-MM-DD.jsonl`
  (7d rotation) + stdout one-liners (`kubectl logs`).

## Image lessons (node pull path = Docker Hub only)

- `registry.k8s.io/*` → 403 (egress proxy). `bitnami/*` new scheme has NO plain
  version tags (repo emptied 2025). Working: `bitnamilegacy/kube-state-metrics:2.16.0-debian-12-r5`,
  `prom/prometheus:v3.7.0`, `prom/alertmanager:v0.28.1`, `prom/node-exporter:v1.9.1`,
  `python:3.12-slim`. `bitnami/kubectl:1.34` does NOT exist (rewrote exporter in python).
- ksm 2.16 needs RBAC: `leases.coordination.k8s.io` + `endpointslices.discovery.k8s.io`;
  readiness probe must be `/` (`/readyz` 404s on this build).

## Rules template gotcha

- Prometheus rule annotations are Go templates: `printf '%.0f'` with single
  quotes fails (`malformed character constant`). Use `{{ $value }}` plain.

## Telegram wiring (existing bot, chat 643890230)

- Bot token NEVER in repo/agent logs. HUMAN step: `./monitoring/create-telegram-secret.sh`
  (reads `~/.config/telegram-channel/telegram-channel.env` locally, creates
  `alertmanager-telegram` secret). Alertmanager reads it via `bot_token_file`.
- GOTCHA 2026-10-16: user's terminal had `KUBECONFIG=/home/herbert/k3s/kubeconfig.yaml`
  (BACKUP cluster) so the first secret landed on the wrong cluster. Fix:
  `env -u KUBECONFIG ./monitoring/create-telegram-secret.sh` for prod.
- After secret exists, delete the stale alertmanager pod once (kubelet had backed
  off the FailedMount): `kubectl -n monitoring delete pod -l app=alertmanager`.
- Verified 2026-10-16: alertmanager 1/1, config loaded clean; test alert
  `TestPage` routed to `telegram-trading` receiver and resolved after.

## OOM post-mortem layer (added 2026-10-16)

- **cadvisor**: `kubelet-cadvisor` job in `40-prometheus-config.yaml` scrapes
  kubelet `/metrics/cadvisor` via apiserver proxy (needs `42-prometheus-rbac.yaml`:
  SA prometheus + nodes/proxy; Deployment must set `serviceAccountName`).
  Gives `container_memory_working_set_bytes` etc. per pod, retained 7d after death.
  Gotchas: job needs `scheme: https` (else `http://...:443` → 400); config churn
  needs `rollout restart` (/-/reload flaky across pod restarts).
- **Logs**: Loki (`70-loki.yaml`, 5Gi, retention 168h) + `logshipper`
  (`72-logshipper.yaml`, python stdlib DaemonSet, 10s poll → Loki push API,
  CRI parsing, positions on 1Gi PVC). Verified: dead cronjob pods'
  (`polymarket-fetch-*`, `polymarket-watchdog-*`) full tails queryable by pod name.
- **Promtail does NOT work on this node**: `inotify_init1` fails with EMFILE
  inside pods despite 1M fd limits and ~1 instance used node-wide (proven via
  ctypes probe) — likely VPS-kernel/seccomp restriction. Anything fsnotify-based
  (promtail, alloy file tailing) is out; polling shippers only. `71-promtail.yaml`
  removed from the repo set.
- **logshipper lessons**: first-pass backfill guard (skip files >2MB, record EOF)
  to avoid Loki floods; push in ≤1000-line / ≤800KB chunks with 4× retry —
  one giant POST got HTTP 500 and those lines were lost (offsets already advanced).
  Pre-shipper logs are NOT backfilled (by design); coverage starts at deploy.

## Post-mortem runbook

1. Telegram msg → restart time + probe status.
2. `kubectl -n monitoring exec deploy/event-exporter -- cat /data/events-YYYY-MM-DD.jsonl | grep -i polymarket`
3. Prometheus: `increase(kube_pod_container_status_restarts_total{namespace="trading"}[1h])`,
   `kube_pod_container_status_last_terminated_reason{namespace="trading"}`, `engine_latency_*`.
