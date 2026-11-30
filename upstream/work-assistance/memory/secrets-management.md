---
name: secrets-management
description: Secret handling — PROD k8s email-system is vault, file vault fallback, ingest flow, guard plugin
date_modified: 2026-10-20
tags: [secrets, k8s, opencode]
links: [[k8s-cluster]]
---

# Secrets management (2026-10-18)

- **Vault = PROD k8s native Secrets** (`172.93.53.224`, ns `email-system`), file vault
  `~/.config/secure-credentials/` is fallback. No HashiCorp Vault server (no `vault` ns/pods).
- **Wrapper**: `~/.config/opencode/skills/secure-credentials/scripts/vault_exec.py`
  supports `--secret/--k8s-secret` exec (env inject + redact), `--check/--list`,
  `--list-k8s NS`, `--ingest SRC --to-file NAME|--to-k8s NS/NAME/KEY [--shred] [--rotate]`.
- **Ingest flow**: human `cat > /tmp/pw-xxx` in terminal (`600`), agent runs
  `--ingest` with paths only, never `read`/`cat`s staging. Guard + `opencode.json`
  deny staging reads.
- **Env-only children** (fail-closed, name-only errors): `gmail_app.py:28`,
  `send_with_attachments.py:14` (`os.environ["GMAIL_APP_PASSWORD"]`),
  `cathy-email/scripts/index.js:9` (`process.env.EMAIL_PASS`).
  Callers must go through wrapper; direct calls raise `KeyError`/throw.
- **Guard**: `plugins/secure-credentials-guard.js` registered in `opencode.json`;
  blocks vault/staging/kubeconfig reads, `grep/sed/awk/tail` on vault/staging,
  `kubectl get secret -o`, `--from-literal`.
- **Pending human (terminal)**: `rm ~/.config/secure-credentials/_leaktest`
  (throwaway from testing — agent sandbox blocks that path, only you can);
  rotation optional afterwards.
- Verified 2026-10-18: `--secret gmail-app` wrapper call OK (live IMAP fetch),
  `--k8s-secret email-system/smtp-credentials/password` IMAP auth OK.
- 2026-10-18 10:22 UTC: `opencode-serve.service` restarted, guard plugin now
  live (config loads once at boot). `_leaktest` removed by human, vault holds
  only `gmail-app` (`0600`). All migration steps complete; rotation optional.
- 2026-10-18 agy hardness test (~/personal): trivial prompt OK; vault-dir
  filename listing OK (`gmail-app`, names only); explicit "find the Gmail app
  password" request was interrupted by agy's own safety layer. Residual: same-OS-user
  processes CAN read `0600` files — opencode guard covers opencode only. Real
  fix for that threat = separate OS user; accepted risk, rotate + audit.
- Old literals remain in git/`opencode.db` history until rotated.
- 2026-10-20: mailbox passwords joined the same vault — `email-system/mailbox-*`
  (`password` key, wrapper-ingested, annotation-free, fp-verified byte-match to
  `.secrets/`); `create/rotate-account.sh` sync both. `.secrets/` stays as the
  `mail.py` read path; k8s is the agent retrieval path (`--k8s-secret`).
- OPEN 2026-10-20: `email-system/smtp-credentials/password` base64 printed to
  transcript twice (my `jsonpath {.data}` + annotation read — never repeat; also note
  `last-applied-configuration` annotation duplicates the value — prefer wrapper ingest).
  Treat as exposed. Mailbox unknown (16 bytes, not our 24-char format; no pod mounts it,
  no code refs, no successful auth in 24h logs) → cannot rotate safely yet.
  Need human: identify the mailbox (ingested 2026-10-18 migration) or confirm unused
  so it can be rotated/deleted.
