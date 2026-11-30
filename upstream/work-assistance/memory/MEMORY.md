# MEMORY.md

Index of all memory files for the work-assistance project.

| File | Type | Description |
|------|------|-------------|
| [cron-jobs.md](cron-jobs.md) | project | Cron jobs — Freehunter search + lead-reply checker both STOPPED 2026-04-15 (scripts retained) |
| [k8s-cluster.md](k8s-cluster.md) | project | PROD k3s 172.93.53.224 + BACKUP single-node 192.168.50.232; baselines, health checks, opencodedesk removal |
| [monitoring.md](monitoring.md) | project | Cluster monitoring (ns monitoring): Prometheus + Alertmanager→Telegram, engine latency, 7d events; install notes, image/RBAC gotchas, post-mortem runbook |
| [secrets-management.md](secrets-management.md) | project | Secret handling — PROD k8s vault, ingest flow, guard plugin, env-only children; pending human ingest + restart |
| [email-system.md](email-system.md) | project | k8s mailserver (email-system ns): live state 45 accounts/10 domains, secure create flow, new-domain DKIM/DNS onboarding, .secrets vault gap |
| [graphify.md](graphify.md) | project | graphify on this host: subagent runbook, opencode-go direct failure, memory graph state + trace verdict |
| [mongodb.md](mongodb.md) | project | PROD MongoDB admin access, rotation script, connection method |
| [cdn-cloudflare.md](cdn-cloudflare.md) | project | Cloudflare proxy for cdn.apexfairings.com + cdn.nexvision.cc (proxied 2026-10-23); token in k8s cert-manager/cloudflare-api-token |
