# AGENTS.md — Droid Instructions for trading-dashboard

## Memory-first workflow (MANDATORY)

### Before any task
1. **Read `memory/INDEX.md` first.** This is the project's knowledge base. It tells you:
   - Architecture (Next.js 14, k8s, MongoDB, signal-api)
   - Gotchas (do not rediscover — there are 15+ documented footguns)
   - Data sources and their shapes
   - Deploy procedure and recent deploy history
   - Key gotchas at the bottom of the file

2. **Search for relevant memory docs.** Grep `memory/` for files tagged with the domain you're touching (e.g. `grep -l "mt4\|health\|deploy\|social" memory/*.md`). Read any that look relevant before proposing changes.

2b. **Read the subsystem's own memory.** Each overseen system keeps its memory in its canonical home — see `memory/INDEX.md` §"Subsystem canonical locations + memory entry points" (MT4 → `upstream/signal-algo-trade/memory/LATEST-SUMMARY.md`, FM → `upstream/financial-assistance/algo-trading/memory/`, HSI → `upstream/financial-assistance/hsi/memory/`, Polymarket → `upstream/prediction-market/memory/INDEX.md`). System internals live upstream; dashboard memory covers integration only. Subsystem trees live under `upstream/` (moved 2026-10-28, `~` compat symlinks kept) — edit them directly in their `upstream/<system>` working trees and commit in that repo, never vendor copies into this one.

3. **If you have doubt about how anything works**, search memory before asking. The answer is probably already documented.

### After any significant task
1. **Update `memory/INDEX.md`** if the change affects:
   - Architecture (new libs, new APIs, new sections)
   - Gotchas (new footguns discovered or old ones fixed)
   - Deploy procedure or deploy history
   - Data sources

2. **Create a new memory doc** (`memory/<slug>.md`) if the change is substantial enough to warrant its own record. Follow the existing format:
   ```
   ---
   title: ...
   date_modified: YYYY-MM-DD
   tags: [...]
   status: active
   related: [...]
   ---
   ```

3. **Update `memory/k8s-deploy-2026-07-22.md`** deploy history table after every deploy.

4. **Update `memory/build-2026-07-20.md`** if architectural fundamentals change.

### Using subagents for memory
- Use `Task` with `subagent_type: "explorer"` to search and read memory files in parallel with other exploration. This saves turns.
- When reading memory, fan out: read `INDEX.md` + grep for relevant tags in one batch.

## K8s deploy procedure

1. `npm run build` — verify TypeScript compiles
2. `docker build -t registry.nexvision.cc/8nite/trading-dashboard:<tag> .`
3. `docker push registry.nexvision.cc/8nite/trading-dashboard:<tag>`
4. Edit `k8s/deployment.yaml` image tag to `<tag>`
5. `kubectl apply -f k8s/deployment.yaml`
6. Verify: `curl -sf https://trading-dashboard.nexvision.cc/api/health`

## Always deploy after a fix (MANDATORY)

A fix is not done when the code is written or the local build passes — it is
done when it is **live and verified**. After every code fix or UI change:

1. Run the full deploy procedure above (same session, no handoff).
2. `docker build` takes ~10 min here and the shell times out at 10 min — run
   it in the **background** (`background: true`, log to `/tmp/opencode/`),
   then push + apply + verify when it completes.
3. Verify live (`/api/health` + the affected page/endpoint with real data),
   never claim a fix works from local build alone.
4. Append a row to the `memory/k8s-deploy-2026-07-22.md` history table
   (digest, tests, live verify, rollback tag).
5. Never leave a fix un-deployed at end of session unless the user explicitly
   says to hold it.

## Project conventions
- Next.js 14 App Router, TypeScript strict
- All server-side data fetching in `lib/` (cached via `lib/cache.ts`)
- Dark theme, 12px tables, monospace numbers
- `dynamic = "force-dynamic"` on all pages
- Never commit secrets (they live in k8s `dashboard-secret`)
- Always verify with real endpoints before claiming a fix works

## AWS IAM Configuration & Usage

### Account & User Details
- **Account ID**: `<aws-account-id>`
- **IAM User**: `opencode-provisioner`
- **IAM User ARN**: `arn:aws:iam::<aws-account-id>:user/opencode-provisioner`
- **Access Key ID**: `<redacted-aws-access-key-id>`
- **Secret Access Key**: Stored locally in `.opencode-provisioner-secret` (gitignored).
- **Console Sign-in URL**: `https://<aws-account-id>.signin.aws.amazon.com/console`
- **Console Password**: Stored locally in `.opencode-provisioner-password` (gitignored).
- **EC2 Key Pair (.pem)**: Stored locally in `.opencode-aws.pem` (gitignored).

### Strict Secret & Security Rules
- **NEVER expose or print secrets or passwords** under any circumstances in conversations, logs, tool outputs, terminal commands, or commits.
- **NEVER commit** `.opencode-provisioner-secret`, `.opencode-provisioner-password`, `.opencode-aws.pem`, or any AWS credentials to git (kept in `.gitignore`).
- Pass credentials via environment variables (`${VAR}`) or secure configuration files—never inline in commands or code.

### Connecting via API / CLI / SDK (No Browser Tools Needed)
- Use programmatic AWS API, CLI, or SDKs (`boto3`, `@aws-sdk/*`, AWS CLI) rather than browser automation.
- For API access, use `AWS_ACCESS_KEY_ID=<redacted-aws-access-key-id>` and the secret from `.opencode-provisioner-secret`.
- Load credentials using standard AWS configuration (`~/.aws/credentials`, `~/.aws/config`, or environment variables).
- For deployments or automated tasks, inject credentials via Kubernetes secrets (`dashboard-secret`) or local environment variables.

### Provisioned Resources: Hong Kong Egress Proxy
- **Region**: `ap-east-1` (Hong Kong)
- **Service**: AWS Lightsail (`nano_3_1` bundle, $5.00/mo, 1TB transfer)
- **Instance Name**: `polymarket-egress-hk`
- **Static IPv4**: `18.166.252.24` (Country: HK, City: Hong Kong)
- **SSH Access**: `ssh -i .opencode-aws.pem ubuntu@18.166.252.24`
- **Proxy Port**: TCP `8888` (Tinyproxy HTTP/CONNECT tunnel)
- **Firewall Restriction**: port 8888 allow-listed for k8s node `172.93.53.224/32` + current host `184.146.79.166/32` (Lightsail firewall + Tinyproxy `Allow`). Host IP rotated `74.12.32.136 → 184.146.79.166` on 2026-12-08; permanent fix applied 2026-12-13 (new provisioner key created via root console, creds in k8s Secret `trading/aws-provisioner/credentials` via vault wrapper, firewall + Tinyproxy updated, SSH-tunnel workaround removed). If the host IP rotates again, re-allow-list the new /32 the same way. See `memory/mirofish-polymarket-proxy-outage-2026-12-08.md` (Resolution section).
- **Egress Proxy URL**: `http://18.166.252.24:8888`

## Polymarket Egress Rule (MANDATORY & NON-NEGOTIABLE)

**All external network requests for the Polymarket system (CLOB, Gamma API, Polygon RPC, Binance feeds, WebSocket streams) MUST ALWAYS route through the Hong Kong egress proxy (`http://18.166.252.24:8888`). THIS IS STRICTLY NON-NEGOTIABLE.**

- **Why**: Direct requests from the US or non-whitelisted regions trigger geo-blocking (HTTP 451 / 401), account flags, and broken feeds.
- **Proxy Endpoint**: `http://18.166.252.24:8888` (AWS Lightsail `ap-east-1`, Hong Kong static IP: `18.166.252.24`).
- **Required Environment Variables**:
  ```bash
  export HTTP_PROXY="http://18.166.252.24:8888"
  export HTTPS_PROXY="http://18.166.252.24:8888"
  export NO_PROXY="localhost,127.0.0.1,.cluster.local,.trading.svc,10.0.0.0/8,polymarket"
  ```
- **CLI / Ad-hoc Commands**: ALWAYS pass `-x http://18.166.252.24:8888` when using `curl` or testing Polymarket endpoints from the host or cluster.
- **Python / SDKs**: Ensure `HTTP_PROXY` and `HTTPS_PROXY` are set in the environment or passed directly to HTTP/WebSocket client sessions (`requests`, `httpx`, `aiohttp`, `websockets`, `py-clob-client`).
- **Never bypass**: NEVER disable, bypass, or omit the proxy for Polymarket endpoints under any circumstances.



