---
name: k8s-cluster
description: k3s clusters — PRODUCTION at 172.93.53.224 (kubeconfig ~/.kube/config_ssdnode), BACKUP/TEST single-node on desktop 192.168.50.232 (default kubectl context)
date_modified: 2026-10-04
tags: [k8s, k3s, cert-manager, kp-test, node-pressure, networking]
links: [[cron-jobs]]
---

# K8s clusters (CORRECTED 2026-10-04 — old "172.93.53.224 offline" note was wrong)

- **PRODUCTION**: `172.93.53.224:6443` — DEFAULT kubectl context since 2026-10-08
  (`~/.kube/config`, server `https://172.93.53.224:6443`, `insecure-skip-tls-verify=true`;
  `~/.kube/config-prod` kept as backup of same access).
  API is live (returns HTTP 401 unauthenticated = apiserver up). All public DNS
  (`*.nexvision.cc`) points here. User confirms: this is the real cluster.
- **BACKUP/TEST**: Node `desktop` (`192.168.50.232`), k3s v1.34.3+k3s3, 12 CPU / ~11Gi RAM
  (explicit `kubectl --kubeconfig /home/herbert/k3s/kubeconfig.yaml` only — NOT default since 2026-10-08). SSH works (`ssh 192.168.50.232`).
- **Scope rule (user, 2026-10-04): IGNORE the backup cluster (.232) in all future work
  unless explicitly asked. Default to PRODUCTION (.224) for every check/fix.**
- **Prod access (resolved 2026-10-04, defaulted 2026-10-08)**: `config_ssdnode` cert dead (rotated in upgrade).
  Working kubeconfig: `~/.kube/config` (client certs from `config-prod`,
  server `https://172.93.53.224:6443`, `insecure-skip-tls-verify=true`).
  Plain `kubectl` now hits prod; no `KUBECONFIG=` override needed.
- **REMOVED 2026-10-04 (prod, user-approved)**: duplicate cert
  `trading/polymarket-cert` (all certs True, site 200); full stacks
  `openclaw/ai-voice-receptionist` (voice.nexvision.cc) and `rdp/novnc-proxy`
  (rdp.nexvision.cc) — ingress+deploy+svc+cert+secret each. Leftovers kept:
  `rdp/rdp-tunnel` (backend, now frontend-less), secret
  `openclaw/ai-voice-receptionist-secrets` (may hold creds).
  Still pending user decision: `opencodedesk.nexvision.cc` stack on prod.
  (`x509: certificate signed by unknown authority`, likely rotated during k3s upgrade);
  SSH to 172.93.53.224 denied. BLOCKED until user supplies fresh kubeconfig
  (copy `/etc/rancher/k3s/k3s.yaml` from prod, rewrite `127.0.0.1` → `172.93.53.224`).
  All checks below are BACKUP cluster only — re-run against prod once access restored.

- 2026-09-18 baseline: requests ~1936m (96%), limits ~11700m (585%), actual use ~1747m CPU (87%) / ~6.4Gi mem (80%).
- All certs `True` (incl. `kp-test/app-cert`, `kp/app-cert`); ClusterIssuers `letsencrypt-*` True.
  Webhook CA secret `cert-manager-webhook-ca` (2026-02-11) healthy; webhook log shows
  normal rotation recovery ("Updated cert-manager TLS certificate"), NOT a stuck CA.
- High restart counts are **probe-timeout restarts** (1s timeout), all flapping at the same
  timestamp: webhook 776, metrics-server 768, coredns 573, keda-operator 1806,
  novnc-proxy 1009, mt4-safe-algo ~73, ai-voice 180. Do NOT reinstall cert-manager.
- Churn sources: `openclaw/github-runner-autoscaler` every minute (pulls 78MB bitnami/kubectl
  each run), `nexvision/debug-pull` CrashLoop (sleep 300 + restartPolicy Always, 18k restarts,
  imagePullPolicy Always), trading cronjobs (`dashboard-alerts */5`, `polymarket-watchdog */10`,
  `polymarket-fetch */15`). `trading/polymarket` bursty (spiked 590m CPU).
- Mongo symptom: even `hello:1`/`ping:1` take 400-1900ms, trivial counts 1-2.6s — proves
  node/CNI starvation, not query shape. kp-test app shows next-auth CLIENT_FETCH_ERROR
  to itself via ingress when starved.
- Fix direction: relieve pressure + relax 1s probe timeouts, NOT cert reinstall or 2nd node
  via kubectl (needs infra). Safe first steps: delete `debug-pull`, throttle autoscaler cron,
  bump webhook/metrics-server/coredns probe timeouts.

## Fix applied 2026-09-18 (scope: safe relief only)

- Deleted `nexvision/debug-pull` (18k-restart CrashLoop).
- `openclaw/github-runner-autoscaler`: `* * * * *` → `*/5 * * * *`, history 1/1.
- Probe timeouts 1s → 5s (+ readiness period 2/5s → 10s) on
  `cert-manager-webhook`, `kube-system/coredns`, `kube-system/metrics-server`; all rolled out clean.
- Result: test.apexfairings.com 5x consecutive 200s at 0.28–0.51s (was 0.75–12s + 500s).
  Node still hot (~89% CPU, 81% mem); top burner is `trading/polymarket` (~500m bursts).
- Follow-ups (out of scope): move/throttle `trading/polymarket`, mt4-safe-algo restarts,
  novnc-proxy probe timeouts, `trading/polymarket-tls` False (IncorrectCertificate —
  conflicts with `polymarket-cert`, secret valid till 2026-11-25), keda-operator restarts.

## Health check 2026-09-19

- Node Ready, 82% CPU / 82% mem. Patched pods (webhook/coredns/metrics-server) stable,
  old restart counts frozen (81/86), fresh pods 0 restarts.
- Still flapping (probe timeouts): keda-operator 1816, novnc-proxy 1068,
  metrics-apiserver 702, mt4-safe-algo ~77-81, av-proxy, polymarket, ai-voice.
- `kp` PVC `mongodb-kp-pvc`: was Pending 219d (storageclass "manual" not found),
  verified unused by any workload → deleted 2026-09-19.
- `asd/aac-board-testing`: ImagePullBackOff 21d (missing `:testing` image in registry).
- 2 old `node-debugger` pods in Error state (leftover debug, 90-206d).

## Fix round 2, 2026-09-19 (scope: all remaining issues)

- `trading/polymarket-tls` False fixed: intruder was manual `polymarket-cert` hijacking the
  ingress-shim-owned secret → deleted it, shim reissued, now True. All certs True.
- Found + fixed single-node rollout deadlock: new pods Pending (Insufficient cpu, 96%
  requested). Lowered CPU requests to match actual use: keda x3 100m→25m, mt4 100m→25m.
  Node requests 96%→86%. Rollouts completed: keda x3, av-proxy, polymarket (all 0 restarts).
- Probe timeouts 1s→5s: novnc-proxy, av-proxy, ai-voice. failureThreshold 3→5:
  polymarket + mt4 liveness (timeouts already 10s; genuine slowness, not strictness).
- KEDA lease crashes (`leader election lost`, apiserver starvation) untunable — this build
  has no --leader-elect-*-duration flags (reverted bad patch). Restart is the recovery.
- Deleted 2 `node-debugger` Error pods; scaled `asd/aac-board-testing` to 0 (reversible —
  restore with `--replicas=1` when image tag exists; tell asd owner).
- Left for owners (app-level, not probe/config fixable via kubectl):
  novnc-proxy crashloop (exit 137, image logs nothing), ai-voice never ready old+new,
  mt4 pods never ready (app dials host 172.93.53.224:27018 → ECONNREFUSED, trading-team config).

## Session 2026-10-04 (backup cluster post-upgrade check + cleanup)

- Core healthy post-upgrade: node Ready, scheduler/controller/etcd Healthy, no k3s
  journal errors 24h, node 5% CPU / 44% mem, server disk 81% (18G free, watch).
- **REMOVED `opencodedesk.nexvision.cc` stack** (user: canonical is `opencode.nexvision.cc`):
  deleted `nexvision` ingress `opencode-gateway-ingress`, deploy/svc `opencode-gateway`,
  certificate+secret `opencodedesk-gateway-cert`. Verified zero `desk` refs cluster-wide;
  `opencode.nexvision.cc` → 200. (Post-delete curl to desk host = nginx default 502,
  expected; remove DNS record to fully retire.)
- `ovpn/openvpn` IS the cluster VPN role (UDP 1194 LB) but its PVC data dir is EMPTY
  (never `ovpn_genconfig`'d, CrashLoop since Aug 29) — never served. User's working VPN
  is `ovpn.nexvision.cc` → 172.93.53.224 = PROD side, not this pod. Fix needs
  init-from-scratch + router UDP/1194 forward to .232; user deferred.
- Other backup-cluster issues (pre-existing, not upgrade): `mailserver` CrashLoop (no
  accounts → Dovecot exit), 6 certs False/expired (`roundcube-tls` expired Sep 10,
  challenges pending: qmlab.io NXDOMAIN, aac-testing 503), classless ingresses ignored
  (controller `--ingress-class=nginx`, no `--watch-ingress-without-class`:
  `kp/site-review`, 3x saas demos, `nexvision/email-system`, `nex-saas-eshop`,
  `nexvision-landing`, `voicecall`, `whatsapp-middle`), `mt4-safe-algo` 140+ restarts
  (MongoNetworkTimeout on /api/trades liveness), kubectl client skew 1.32 vs 1.34.

## Health check & connection restore 2026-10-04 (earlier same day, backup cluster)

- **Kubeconfig fix**: Local `~/.kube/config` was pointing to stale external IP `k3s-config.nexvision.cc:6443` (172.93.53.224, offline/timing out). Backed up and updated to direct LAN node `https://192.168.50.232:6443`. Local `kubectl` is fully restored and operational.
- **Node Status**: `desktop` (192.168.50.232), `Ready`, CPU 6% (834m), Memory 42% (5131Mi). No Disk/Memory/PID pressure.
- **Unhealthy Workloads**:
  - `email-system/mailserver`: CrashLoopBackOff (Dovecot shutdown: no mail accounts provisioned).
  - `ovpn/openvpn`: CrashLoopBackOff (missing `/etc/openvpn/ovpn_env.sh`).
  - `mt4/mt4-safe-algo` & `trading/polymarket`: ImagePullBackOff (trying to pull from `registry.nexvision.cc` which resolves to offline external IP 172.93.53.224 instead of cluster/LAN IP).
- **Workload Verification (2026-10-04)**:
  - **MongoDB (`mongodb/mongodb-0`)**: Healthy, responsive (`ping: 1` ok), `kp/app` connects via Mongoose cleanly.
  - **MinIO (`minio/minio-0`)**: Healthy, console (`cdn.apexfairings.com`) and S3 API (`cdn-be.apexfairings.com`) operational (`HTTP 200/403`).
  - **apexfairings.com Ingress**: Fixed 404 issue. Root cause was orphaned `cm-acme-http-solver-*` ingresses in namespace `kp` hijacking the host, plus missing `spec.ingressClassName: nginx` (and blocked `server-snippet` annotation). Deleted orphaned solver ingresses/services, enabled global gzip in `ingress-nginx-controller`, set `ingressClassName: nginx` on `kp/app` and `kp-test/app`. Both `apexfairings.com` and `test.apexfairings.com` now serve `HTTP/2 200` with full Next.js payloads.


