---
title: Polymarket Hong Kong Egress Proxy Setup — 2026-10-03
date_modified: 2026-10-03
tags: [polymarket, infra, egress, proxy, lightsail, hong-kong, geo-blocking]
status: active
related: [INDEX, real-money-pilot-checklist-2026-09-30, fixes-2026-09-19]
---

# Polymarket Hong Kong Egress Proxy Setup — 2026-10-03

## Context & Motivation
Polymarket (CLOB, Gamma APIs, Polygon RPC, Binance gas feeds) geo-blocks requests originating from US IP addresses (e.g. HTTP 451 / 401). The main Kubernetes node (`mail.nexvision.cc`, egress `172.93.53.224`) is located in Dallas, Texas (US).
To satisfy Gate 0 compliance and avoid IP blocks, an egress proxy in Hong Kong (`ap-east-1`) was provisioned on AWS Lightsail.

## Provisioned Infrastructure
- **Provider**: AWS Lightsail (`ap-east-1` Hong Kong)
- **Instance**: `polymarket-egress-hk` (Ubuntu 24.04, `nano_3_1` bundle)
- **Cost**: $5.00/month (includes static IPv4 and 1,000 GB monthly outbound transfer)
- **Static IPv4**: `18.166.252.24` (AS16509 Amazon.com, Inc., Country: `HK`, City: `Hong Kong`)
- **SSH Key**: Key pair `opencode-aws` (private key: `~/trading-dashboard/.opencode-aws.pem`)
- **Proxy Engine**: `tinyproxy` listening on port `8888`
- **Security & Firewall**:
  - AWS Lightsail firewall allows port `8888` only from:
    - Kubernetes cluster egress: `172.93.53.224/32`
    - Dev workstation: `74.12.32.136/32`
  - `tinyproxy.conf` has matching `Allow` directives.

## Integration & Usage
Set the standard proxy environment variables in the Polymarket service or pods:
```bash
export HTTP_PROXY="http://18.166.252.24:8888"
export HTTPS_PROXY="http://18.166.252.24:8888"
export NO_PROXY="localhost,127.0.0.1,.cluster.local,.trading.svc,10.0.0.0/8"
```

## Verification
Tested from inside the live `polymarket` pod (`polymarket-6866bd4bf9-9g95m`):
- `curl -s -x http://18.166.252.24:8888 https://ipinfo.io/json` -> Geolocation `HK`
- `curl -s -x http://18.166.252.24:8888 https://clob.polymarket.com/time` -> `200 OK`
- `curl -s -x http://18.166.252.24:8888 "https://gamma-api.polymarket.com/markets?limit=1"` -> `200 OK`
