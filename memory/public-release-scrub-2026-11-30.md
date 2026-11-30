---
title: Public-release secret scrub + history reset
date_modified: 2026-11-30
tags: [security, git, secrets, public-release]
status: active
related: [monorepo-restructure-2026-09-10, aws-iam-and-polymarket-egress-hk-2026-10-03]
---

# Public-release secret scrub — 2026-11-30

Goal: make `8nite/trading` public without shipping credentials.

## What was found

Real credentials were committed in the monorepo squash (`a11b5b2`) and were still
present at HEAD `8243f4b`:

- prod MongoDB URIs with passwords: `systems/tradingchart/MONGODB.md`,
  `upstream/tradingchart/MONGODB.md`,
  `upstream/financial-assistance/memory/algo-trading-fixes-2026-05-16.md`
- signal-api publisher/consumer/admin keys, base64 in
  `systems/mt4-signal/signal-api/k8s/deployment.yaml` and
  `upstream/signal-algo-trade/signal-api/k8s/deployment.yaml`, plus hardcoded
  copies in MT4 EA / PowerShell / JS sources under `ea/`, `systems/mt4-signal/releases/`,
  `upstream/signal-algo-trade/releases/`, `upstream/mt4-safe-algo/mt4/`
- mt4-safe-algo `MONGODB_URI` + `API_SECRET` (base64) and a plaintext Telegram
  bot token in `upstream/mt4-safe-algo/k8s/deployment.yaml`
- AWS access-key ID + account ID in `AGENTS.md` and
  `memory/aws-iam-and-polymarket-egress-hk-2026-10-03.md` (the secret key itself
  was never committed)

## What was done

- Scrubbed every item above in the worktree: Mongo passwords → `<password>`,
  k8s secret values → `UkVQTEFDRV9NRQ==` (REPLACE_ME), EA/PS1 keys → `""`,
  JS key → `process.env.SIGNAL_API_KEY`, Telegram token → `REPLACE_ME`,
  AWS key/account IDs → placeholders.
- Hardened `.gitignore`: nested `k8s/secret.yaml`, `*secret*.yaml` (with
  `.example` exceptions), `keys.json`, `credentials.json`, service-account JSON,
  `auth.json`, kubeconfig, `.aws/`, `.docker/config.json`, `.npmrc`, `.pypirc`,
  `.envrc`, `*.jks`, `*.keystore`, `.opencode-*`.
- Later (2026-11-30): all `k8s/` dirs are ignored and untracked — deploy
  manifests stay on disk for `kubectl apply` but are no longer published.
- Rebuilt history as a single orphan commit.
- Force-push alone left the old commit fetchable by SHA, so `8nite/trading` was
  deleted and recreated, the single commit pushed, secret scanning + push
  protection enabled, and visibility flipped to public.
  Pre-rewrite bundle (contains the old secrets, do not publish):
  `/tmp/opencode/public-release/pre-rewrite.bundle` (mode 0600).
- Verified with a regex scan: 0 real findings in publishable files; remaining
  hits are Docker image digests, placeholders, and `+` string concatenations.

## Not done (operator decision)

- **Credentials were not rotated.** The repo was private with 0 forks, so there
  was no public exposure. Rotate anyway if the repo was ever shared or cloned.

## Gotcha

Force-push does not purge GitHub's object store — the old commit stayed
fetchable by SHA (`git fetch origin <old-sha>` worked) until the repo was deleted
and recreated. Delete + recreate is the only reliable purge.
