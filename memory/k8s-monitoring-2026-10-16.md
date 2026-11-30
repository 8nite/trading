---
title: k8s lightweight monitoring stack (ns monitoring)
date_modified: 2026-10-16
tags: [k8s, monitoring, prometheus, alerting, polymarket, engine-exporter, event-exporter]
status: active
related: [aws-iam-and-polymarket-egress-hk-2026-10-03]
---

# k8s monitoring — ns `monitoring` (lightweight, no helm)

Installed 2026-10-16. Plain-manifest Prometheus stack, no helm chart.
Verified working same day: 4/4 targets up, 10/10 rules healthy.

## Components (all Running)

| Pod | Role |
|---|---|
| `prometheus` | TSDB, retention **7d / 4GiB** (`storage.tsdb.retention.time=1w`, `size=4GiB`), 8Gi PVC `prometheus-data` (local-path, Bound) |
| `kube-state-metrics` | pod/node/job state → restart + CrashLoop detection |
| `node-exporter` (daemonset-shaped, 1 pod) | node memory/disk/pressure |
| `engine-exporter` | Polymarket engine metrics — live confirmed (`engine_up=1`, median/p95 flowing). Baseline 2026-10-16: median ~1.4s / p95 ~4.6s |
| `event-exporter` | k8s events → PVC (`/data/events-2026-10-16.jsonl`, 3Gi PVC `events-data`, 77KB at install) **+ stdout** — survives the 1h event TTL. Verified writing (`+12 events`, `SuccessfulDelete` rows) |
| `alertmanager` | deployed (configmap `alertmanager-config`); routing state not yet verified — check before relying on pages |

## Alert rules (`monitoring/40-prometheus-config.yaml`, 10 rules, 4 groups)

- `TradingPodRestart` / `TradingPodCrashLooping` — any `trading`-ns restart, 2m window
- `TradingPodOOMKilled` — OOM vs SIGKILL discriminator (Oct-15 incident showed reason `Error`, **not** OOMKilled — discriminator matters)
- `PolymarketProbeFailing` + `EngineDown` — probe hypothesis watch
- `EngineLatencyMedianHigh` / `P95High` — warn at 2s/5s
- `KubeNodePressure` / `NodeMemoryLow` / `NodeDiskLow` — node-level. Note: `NodeMemoryLow` showed `pending` at install-verify but was `inactive` on re-check minutes later (16.2% used) — a transient blip, never fired. Rule expression verified sane (`>90% for 5m`). No action.

## OOM forensics (added 2026-10-16, team)

- **cadvisor**: `kubelet-cadvisor` target up, 183 `container_memory_working_set_bytes` series flowing → dead-container memory curve recoverable from Prometheus.
- **Log persistence**: Loki (`svc/loki:3100`, ready) + `logshipper` agent; all namespaces shipping (incl. `trading`). Pod stdout now survives the dead container + kubelet GC.
- Next restart drill: pull memory curve for the hour before death + last logs from Loki.
- AI-team coverage: registry `§infra` (host `scripts/ai-team/registry.md`) instructs every brief/decision job to run the kubectl restart check + `infra.restart-forensics` on any new restart — live since 2026-10-16, no cron changes needed.

## Gaps / follow-ups

- **Manifests not vendored**: `monitoring/` dir is NOT in `trading-dashboard` repo (checked 2026-10-16). Record where the source manifests live, or vendor them — otherwise the stack is unreproducible from git.
- Alertmanager routing (where do alerts go — Telegram?) unverified.
- No dashboard/Grafana — Prometheus UI/API only.
