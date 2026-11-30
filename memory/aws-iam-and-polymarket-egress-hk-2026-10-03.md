---
title: AWS IAM Configuration & Polymarket Hong Kong Egress Proxy
date_modified: 2026-10-03
tags: [aws, iam, polymarket, egress, proxy, lightsail, hong-kong, security, prediction-market]
status: active
related: [INDEX, polymarket-dashboard-2026-09-19]
---

# AWS IAM Configuration & Polymarket Hong Kong Egress Proxy — 2026-10-03

## Context
Polymarket (CLOB, Gamma API, Polygon RPC, Binance gas feeds) geo-blocks requests originating from US IP addresses. The primary Kubernetes cluster node (`mail.nexvision.cc`, egress `172.93.53.224`) is located in Dallas, Texas (US).
An AWS IAM user was created to provision cloud infrastructure, and an egress proxy was set up in Hong Kong (`ap-east-1`) to route all Polymarket cluster traffic through a verified HK static IP.

## 1. AWS IAM Configuration & Secrets

### Account & Credentials
- **Account ID**: `<aws-account-id>`
- **IAM User**: `opencode-provisioner`
- **IAM User ARN**: `arn:aws:iam::<aws-account-id>:user/opencode-provisioner`
- **Access Key ID**: `<redacted-aws-access-key-id>`
- **Secret Access Key**: Stored locally in `.opencode-provisioner-secret` (chmod 600, gitignored).
- **EC2 Key Pair (.pem)**: Stored locally in `.opencode-aws.pem` (chmod 600, gitignored).
- **Console Password**: Stored locally in `.opencode-provisioner-password` (gitignored).

### Security Protocol
- Never commit credentials to git. Enforced in `.gitignore`: `.*password*`, `.opencode-provisioner-password`, `.*secret*`, `.opencode-provisioner-secret`, `*.pem`, `.opencode-aws.pem`.
- All operations automated via AWS API / SigV4 scripts; no browser automation required.

## 2. Hong Kong Egress Proxy (AWS Lightsail)

### Why Lightsail over EC2
- AWS Lightsail `nano_3_1` bundle in `ap-east-1` costs **$5.00/month**.
- Includes static public IPv4 without AWS's $0.005/hr IPv4 surcharge.
- Includes **1,000 GB (1 TB) / month data transfer** (EC2 charges $0.09/GB with 0 free GB, making EC2 ~$7.50–$9+/mo minimum).

### Provisioned Instance
- **Instance Name**: `polymarket-egress-hk`
- **Region & AZ**: `ap-east-1` (Hong Kong), `ap-east-1a`
- **Blueprint**: Ubuntu 24.04 (`ubuntu_24_04`)
- **Bundle**: `nano_3_1` ($5.00/mo)
- **Static IPv4**: `18.166.252.24` (AS16509 Amazon.com, Inc., Country: `HK`, City: `Hong Kong`)
- **SSH Access**: `ssh -i .opencode-aws.pem ubuntu@18.166.252.24`

### Proxy Software & Hardening
- **Service**: `tinyproxy` listening on port `8888` (HTTP/HTTPS CONNECT tunnel).
- **Firewall Filtering**:
  - AWS Lightsail firewall (`PutInstancePublicPorts`) allows port `8888` only from:
    - Kubernetes cluster node egress: `172.93.53.224/32`
    - Developer host: `74.12.32.136/32`
  - `/etc/tinyproxy/tinyproxy.conf` restricts `Allow` to `127.0.0.1`, `172.93.53.224`, and `74.12.32.136`.

## 3. Polymarket Kubernetes Integration

### Manifest Updates
Updated `~/prediction-market/k8s/polymarket.yaml` and `~/prediction-market/k8s/polymarket-fetch.yaml` with environment variables:
```yaml
- name: HTTP_PROXY
  value: "http://18.166.252.24:8888"
- name: HTTPS_PROXY
  value: "http://18.166.252.24:8888"
- name: NO_PROXY
  value: "localhost,127.0.0.1,.cluster.local,.trading.svc,10.0.0.0/8,polymarket"
```
`NO_PROXY` ensures intra-cluster DNS and service traffic (`http://polymarket`) stays inside the local cluster network, while external calls exit through Hong Kong.

### Verification
Live pod `polymarket-cc4b7dc9-2vqsm` verified:
- Default `curl -s https://ipinfo.io/json` reports IP `18.166.252.24`, Country `HK`.
- Polymarket CLOB `/time` and Gamma API `/markets` return HTTP 200 OK.
- Engine threads (`spot-poller`, `book-poller`, `strategy-loop`) active and ticking normally.
