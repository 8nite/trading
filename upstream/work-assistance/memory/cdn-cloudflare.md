---
name: cdn-cloudflare
description: Cloudflare proxy status for CDN hostnames + API token location
date_modified: 2026-10-23
tags: [cdn, cloudflare, dns, k8s]
links: [[k8s-cluster]]
---

# CDN Cloudflare proxy (set 2026-10-23)

- `cdn.apexfairings.com` and `cdn.nexvision.cc` A records: **proxied**
  (orange cloud, enabled 2026-10-23 via API). Edge `172.64.80.1`,
  `server: cloudflare` + `cf-ray` verified, image `cf-cache-status: HIT`
  ~0.1s. Origin `172.93.53.224` (MinIO S3, ns `minio`).
- `cdn-be.apexfairings.com` (MinIO S3 API / console): stays **DNS-only** —
  never proxy API traffic.
- API token: k8s secret `cert-manager/cloudflare-api-token` (key `api-token`);
  source file `~/.cloudflare_key` (0600). No Cloudflare credential existed in
  k8s before this (cluster-wide key-name scan 2026-10-23); cert-manager uses
  HTTP-01, no DNS-01 solver.
- Context: proxy enabled right after the kp 502 failover fix (single stalled
  Node pod + no second upstream); edge caching now shields origin from slow
  MinIO fetches. Incident record: kp-fairings-shop
  `memory/test-502-cdn-stall-failover-fix-2026-10-23.md`.
