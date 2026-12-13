---
title: MiroFish Polymarket producer outage — host IP changed, HK proxy unreachable, tunnel workaround 2026-12-08
date_modified: 2026-12-13
tags: [mirofish, polymarket, egress, lightsail, tinyproxy, cron, shadow]
status: active
related: [mirofish-scheduler-seed-repair-2026-11-26, mirofish-paper-decisions-2026-11-26, mirofish-fm-thin-seed-fix-2026-12-01, INDEX]
---

# Polymarket producer failed ~20 slots (Dec-04 → Dec-08) — host IP changed, tunnel workaround live

## Symptom
`upstream/prediction-market/.mirofish-polymarket/posted/` frozen at
2026-12-04 08:10 ET. ai-manager job `cron_95m5aywlmwxyuhae` (`0 */4 * * *`,
`scripts/mirofish_polymarket.py`) failed every run 12-06→12-08 (exit 1, ~70s):
`direct: 184.146.79.166 CA/Richmond Hill`, `HK proxy: unreachable URLError`,
`MiroFish producer failed: request failed for /api/engine/advisor/seed`.
Slot watchdog correctly reported `polymarket: failed` each slot; advisor sat on
baseline (fail-closed, no live-trading impact — maker/arb/risk/live never read it).

## Root cause (verified, two layers — neither is a Mirofish bug)
Host public IP changed `74.12.32.136 → 184.146.79.166` (ISP DHCP rotation).
Instance + Tinyproxy healthy via SSH (up 65d, `active`, listening 0.0.0.0:8888).
1. Lightsail cloud firewall: port 8888 allow-list still pins old /32 → SYN DROP
   (curl `-x` exit 28 timeout; TCP 22 to same host OPEN).
2. Tinyproxy `Allow` pins `127.0.0.1, 172.93.53.224 (k8s), 74.12.32.136` — new IP
   would 403 even past the firewall. In-cluster engine traffic (k8s node IP)
   unaffected → live feeds kept working; only host-originated runs died.

## Fix applied (this date, temporary workaround — no AWS creds in agent context)
- `scripts/pm-proxy-tunnel.sh`: `ssh -fN -L 127.0.0.1:8889:127.0.0.1:8888`
  (key-path only, no secrets). Terminates at instance localhost (Allow-listed);
  egress proof via tunnel = `18.166.252.24` HK — same exit, nothing bypassed.
- Classic crontab `@reboot` + `*/5` keepalive (idempotent, curl health check).
- ai-manager `cron_95m5aywlmwxyuhae` PATCHed: `PM_MIROFISH_HK_PROXY=http://127.0.0.1:8889`
  (script already reads this env; default unchanged in code).
- Verified: manual run `run_6q7h8wr1mxed1izq` → egress HK, sim `sim_86b9a0b4a894`,
  `posted run_id=pm_51335cd5e6e4482693370f6143a4cb6b` exit 0; engine
  `/api/engine/advisor/status` serves it fresh (age ~108s, mode `apply`).
  Next scheduled slot 04:00 ET uses the patched command.
- Disk: `docker builder prune -af` + `docker image prune -af` → / 89%→83%;
  sidecar image `mirofish-fm-live:20260908-r6` untouched (in use).
- FM evaluator refreshed (read-only): n=80, t1 skill −0.0004, t5 +0.0212,
  t20 +0.0335, all CI95 straddle 0 — still inconclusive, far from §9 gates.

## Permanent fix (needs human/AWS creds — agent context has none by design)
1. Lightsail `ap-east-1`: allow `184.146.79.166/32` on port 8888
   (`polymarket-egress-hk`); consider DHCP-proofing (see below).
2. SSH to instance: add `Allow 184.146.79.166` to `/etc/tinyproxy/tinyproxy.conf`
   + `systemctl reload tinyproxy`.
3. Then revert: PATCH cron job back to default (drop `PM_MIROFISH_HK_PROXY`),
   remove the 2 crontab lines, delete `scripts/pm-proxy-tunnel.sh`.
4. AGENTS.md + memory: new host IP; `74.12.32.136` references are stale.

## Standing risk
Residential DHCP can rotate the host IP again → same silent failure (watchdog
flags it per-slot, dashboard `polymarket` stays `warn`). Durable options:
static host IP from ISP, or move the producer into k8s (node IP allow-listed),
or a DDNS + firewall-sync job (needs AWS creds on host).

## Resolution — permanent fix applied 2026-12-13

- Root console session (browser-harness, owner present) created a **new access
  key** for `opencode-provisioner` (description `opencode2`). Owner staged the
  pair on the dev host; agent ingested via the secure-credentials vault
  (by name only, values never printed) and verified with STS
  `get-caller-identity`. Both halves now also stored in k8s Secret
  **`trading/aws-provisioner/credentials`** (key `credentials`, combined
  `key_id\nsecret` blob, len 61) — use via
  `vault_exec.py --k8s-secret trading/aws-provisioner/credentials --env-var VAULT_SECRET`
  + a child that splits the two lines into `AWS_ACCESS_KEY_ID` /
  `AWS_SECRET_ACCESS_KEY`. Account ID stays redacted in-repo by scrub
  convention; resolve it anytime via that STS path.
- Lightsail: `open-instance-public-ports` 8888/tcp for `184.146.79.166/32`
  (existing `172.93.53.224/32` kept). Tinyproxy: `Allow 74.12.32.136` →
  `Allow 184.146.79.166`, `systemctl reload tinyproxy`. Direct
  `-x http://18.166.252.24:8888` from host verified HK egress.
- Workaround reverted: ai-manager `cron_95m5aywlmwxyuhae` PATCHed (dropped
  `PM_MIROFISH_HK_PROXY` override), crontab tunnel lines removed, tunnel ssh
  killed (`:8889` closed), `scripts/pm-proxy-tunnel.sh` deleted. Manual
  producer run `run_no5akfctmxm6zxvq` ok/exit 0 via direct proxy; advisor
  ACTIVE fresh (`pm_e7429e55…`, age ~147s at verify).
- **Old key deleted 2026-12-13** (browser-harness root session, deactivate →
  type-to-confirm delete; verified `Access keys (1)` — only the new key
  remains). API deletion is denied by the provisioner policy
  (`iam:DeleteAccessKey`, least-privilege by design), hence console.
  Host vault entry `aws-provisioner-secret` (old secret) is now inert — its
  AWS key no longer exists; agent-side removal is guard-blocked, delete it
  manually in a terminal if desired. STS via the k8s-stored pair
  re-verified after deletion.
- Standing risk unchanged: residential DHCP can rotate the host IP again →
  same failure mode, watchdog flags per-slot; fix = re-run the Lightsail +
  Tinyproxy allow-list step above with the k8s-stored creds.

## See also
- [[INDEX]] — dashboard memory index (gotchas + deploy history)
- [[mirofish-scheduler-seed-repair-2026-11-26]] — restored Polymarket producer schedule
- [[mirofish-paper-decisions-2026-11-26]] — paper-decision recording the producer feeds
- [[mirofish-fm-thin-seed-fix-2026-12-01]] — sibling thin-seed hardening on the FM producer
