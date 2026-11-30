---
title: OpenVPN HK on polymarket-egress-hk (2026-10-03)
date_modified: 2026-10-03
tags: [aws, lightsail, openvpn, vpn, egress, hk]
status: active
related: [aws-iam-and-polymarket-egress-hk-2026-10-03]
---

# OpenVPN HK — `polymarket-egress-hk` (18.166.252.24)

Full-tunnel HK VPN on the existing Lightsail nano (`ap-east-1`, Ubuntu 24.04).
Reuses the proxy host — same HK static IP, no extra instance cost. Tinyproxy
`:8888` untouched (separate port/proto).

## Server

- Installed via `Nyr/openvpn-install` (`~/openvpn-install.sh` on server).
  `server.conf`: `proto udp`, `port 1194`, `server 10.8.0.0/24`,
  `push redirect-gateway def1`, DNS overridden to `1.1.1.1, 8.8.8.8`
  (installer default was Lightsail resolver `172.26.0.2` — replaced + restarted).
- `openvpn-server@server` active, `172.26.7.167:1194/udp` listening.
- Lightsail firewall: `1194/udp` open to `0.0.0.0/0` (client IPs roam);
  `8888/tcp` stays restricted, `22/tcp` open. Set via
  `aws lightsail put-instance-public-ports` (all three rules in one call —
  the call REPLACES the port list, so always resend 22 + 8888 + 1194).
- Clients on server: `/home/ubuntu/client.ovpn` (spare, name `client`),
  `/home/ubuntu/hk-client.ovpn` (issued). Local copy: `./hk-client.ovpn`
  (gitignored via `*.ovpn`, mode 600 — NEVER commit, it embeds a private key).

## Verified 2026-10-03

Local `openvpn --route-nopull` test: `tun0` got `10.8.0.2`, ping `10.8.0.1`
ok (~210ms); host-route through tunnel to an IP-echo service returned
`18.166.252.24` vs direct `74.12.32.136`. Full egress via HK confirmed.
Test tunnel torn down, local routes clean.

## Manage

- Add client: `ssh ubuntu@18.166.252.24 "(sleep 2; printf '1\n<name>\n') | sudo bash ~/openvpn-install.sh"`
  (the `sleep` is load-bearing — see gotcha). File lands at `/home/ubuntu/<name>.ovpn`.
- Revoke/list/remove: `sudo bash ~/openvpn-install.sh` interactively (menu).
- CRL expiry 2036; server cert same. Restart: `sudo systemctl restart openvpn-server@server`.

## Gotchas

- **openvpn-install discards piped stdin**: the script starts with
  `read -N 999999 -t 0.001` (one-liner guard), so `printf ... | sudo bash`
  input arriving instantly is eaten and every prompt silently takes the
  default (first install yielded client name `client`, DNS `172.26.0.2`).
  Delay input with `(sleep 2; printf ...) | sudo bash` so answers arrive
  after the discard window.
- `put-instance-public-ports` is a full replace, not an append.
- Server is behind NAT (private `172.26.7.167`) — client configs must embed
  the PUBLIC IP `18.166.252.24`; auto-detect got it right, but pass it
  explicitly on reinstalls.
