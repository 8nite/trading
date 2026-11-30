---
name: email-system
description: k8s mailserver (docker-mailserver Postfix+Dovecot) — live state, secure account creation, vault
date_modified: 2026-11-08
tags: [email, k8s, postfix, dovecot, secrets]
links: [[k8s-cluster]], [[secrets-management]]
---

# Email system (ns `email-system`, PROD)

- **Pods (verified 2026-10-20)**: `mailserver-5bc968b4c4-n62jc` 1/1 Running (33d, 1 restart 15d ago),
  `mariadb`, `redis`, `roundcube` all Running.
- **Services**: `mailserver` (25/587/993/143/4190), `roundcube`, `mariadb`, `postfixadmin`, `rspamd`, `redis`.
- **PVCs**: `mail-config-pvc` (1Gi), `mail-mariadb-pvc` (5Gi), `mail-storage-pvc` (20Gi) — all Bound.
- **Live auth source**: `/tmp/docker-mailserver/postfix-accounts.cf` on `mail-config-pvc` (44 lines).
  ConfigMap `mailserver-accounts` is STALE — never edit.
- **Delivery**: Dovecot reads accounts file directly (immediate login); postfix `vmailbox`
  maps built at boot only by `user-patches.sh`, so `create-account.sh` rebuilds
  (`postmap /etc/postfix/vmailbox` + `postfix reload`) or inbound bounces.
- **State 2026-11-18**: 46 live accounts across 11 domains (added `borealcalm.com:hello`;
  others: `toeraskin.com, apexfairings.com, nexvision.cc, boredtech.xyz, qmlab.io, creato.life, koliner.club, carbonpoint.io, nexwares.com, pomx-asia.io`).
- **Secure create** (skill `k8s-email`): `.claude/skills/k8s-email/scripts/create-account.sh <email>`
  generates `openssl rand -base64 18` → `.secrets/<email>.pass` (600, gitignored),
  pipes via stdin to `kubectl exec -i ... setup email add` (never argv), rebuilds maps,
  verifies IMAP via `mail.py --user`. Agent refers by `--user` address only, never prints password.
- **Vault gap 2026-10-20**: `.secrets/` holds only 3 passfiles
  (`sales, skillcreate, skilltest @apexfairings.com`); other 41 server accounts have
  no local copy — reset-only, unrecoverable.
- **Rotation (scripted 2026-10-20, `rotate-account.sh`)**: `setup email update` rewrites
  `postfix-accounts.cf`, but Dovecot reads `/etc/dovecot/userdb`, synced ASYNC (~16s).
  A single-shot IMAP check in the window fails both old+new — poll-verify with retries,
  swap vault only on success. `kubectl exec` to PROD is flaky (TCP resets, empty output)
  — retry preflight/update calls. `sales` + `skilltest` rotated 2026-10-20, vault-verified.
  (Also: my awk quoting bug printed skilltest's hash to transcript mid-session — stale
  after rotation, never repeat: fingerprint via `sha256sum`, never print hash fields.)
- **Check hygiene**: list addresses + filenames only; never dump hashes or `cat` passfiles.
- **New-domain onboarding (verified 2026-11-08, `toeraskin.com`)**: account creation is
  all that's needed for the domain to exist (`/etc/postfix/vhost` auto-updated by
  `setup email add`; `postfix-accounts.cf` → vmailbox rebuilt by `create-account.sh`).
  Outbound signing for a NEW domain needs explicit DKIM:
  `kubectl -n email-system exec <pod> -- setup config dkim domain <domain>` writes the key +
  tables to PVC `/tmp/docker-mailserver/opendkim/`, but the RUNNING container keeps the old
  `/etc/opendkim` copies — sync with `cp -a /tmp/docker-mailserver/opendkim/* /etc/opendkim/`
  + `chown -R opendkim:opendkim /etc/opendkim/` + `chmod -R 0700 .../keys/` +
  `supervisorctl restart opendkim`. Verify by SASL-sending (`mail.py send`) and checking
  `DKIM-Signature ... d=<domain>` in the delivered copy; port-25 unauthenticated injection
  is NOT signed (OpenDKIM treats it not-internal / not-authenticated by design, `TrustedHosts`
  only 127.0.0.1+localhost).
  DNS still required for a new domain: `MX 10 mail.nexvision.cc`, SPF
  `v=spf1 ip4:172.93.53.224 -all`, `mail._domainkey` TXT (public key in
  `/etc/opendkim/keys/<domain>/mail.txt`), `_dmarc` TXT.
  2026-11-08: toeraskin.com DNS published via Cloudflare (MX/SPF/DKIM/DMARC + email A);
  `opendkim-testkey` returns `key OK`. Webmail `https://email.toeraskin.com` (+
  `webmail.toeraskin.com`, same pattern as other domains): added both to
  `roundcube-ingress` rules+TLS, cert-manager reissued `roundcube-tls` (now 6 SANs),
  both return 200. Note: cert order stays pending until the new hostname's DNS
  exists — create the A record BEFORE/WHEN patching the ingress.
  2026-11-18: borealcalm.com onboarded same pattern (11 Cloudflare records: apex+www+email+webmail
  A→172.93.53.224 DNS-only, MX 10 mail.nexvision.cc, SPF, DKIM, DMARC, 3x CAA letsencrypt;
  zone f72151c7). `hello@borealcalm.com` via create-account.sh (IMAP OK, vault synced).
  DKIM generated+synced+restarted; SASL send logged `DKIM-Signature field added (s=mail,
  d=borealcalm.com)`; `opendkim-testkey` `key OK` (needed retry — negative cache after TXT update).
  `roundcube-ingress` now 8 hosts, `roundcube-tls` reissued True 2027-02-16; email/webmail 200 valid-cert.
- **Leak-proof child scripts**: any script run via `vault_exec.py` must (a) `.strip()` the
  secret before use (k8s Secrets often carry a trailing newline), (b) wrap all work in
  try/except and print only `type(e).__name__` — never `repr(e)`/`{e}`, since urllib/
  httpx exceptions embed header values (which contain the token). The wrapper redacts
  stdout/stderr but only matches the exact secret string, so an escaped newline (`\n`
  in a repr) defeats it. See `memory/secrets-management.md`.
