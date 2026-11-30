# AGENTS.md — Droid Instructions for prediction-market

## Memory-first workflow (MANDATORY)
1. Read `memory/INDEX.md` first before any modifications or investigations.
2. Review `memory/real-money-pilot-checklist-2026-09-30.md` for gates and constraints.
3. Review `memory/egress-ip-lightsail-hk-2026-10-03.md` for egress proxy infrastructure.

## Polymarket Egress Rule (MANDATORY & NON-NEGOTIABLE)

**All external network requests from the Polymarket system (CLOB, Gamma API, Polygon RPC, Binance gas feeds, WebSocket streams) MUST ALWAYS route through the Hong Kong egress proxy (`http://18.166.252.24:8888`). THIS IS STRICTLY NON-NEGOTIABLE.**

- **Why**: Direct requests from US or non-whitelisted IP addresses trigger geo-blocking (HTTP 451 / 401), account flags, and broken feeds.
- **Proxy Endpoint**: `http://18.166.252.24:8888` (AWS Lightsail `ap-east-1`, Hong Kong static IP: `18.166.252.24`).
- **Required Environment Variables**:
  ```bash
  export HTTP_PROXY="http://18.166.252.24:8888"
  export HTTPS_PROXY="http://18.166.252.24:8888"
  export NO_PROXY="localhost,127.0.0.1,.cluster.local,.trading.svc,10.0.0.0/8,polymarket"
  ```
- **CLI / Ad-hoc Testing**: ALWAYS pass `-x http://18.166.252.24:8888` when using `curl` or testing Polymarket endpoints from the host/cluster.
- **Python / Scripts**: Ensure `HTTP_PROXY` and `HTTPS_PROXY` are set in the execution environment or passed to client sessions (`requests`, `httpx`, `aiohttp`, `websockets`, `py-clob-client`).
- **Never bypass**: NEVER disable, bypass, or omit the proxy for Polymarket endpoints under any circumstances.
- **Prove it at runtime**: every operator script that touches CLOB/Gamma/Polygon RPC MUST print its egress IP + geo at startup (direct AND via proxy) BEFORE any key prompt or credential use, so a wrong-route run is visible before secrets move. Canonical pattern (`scripts/pilot_creds_setup.py::_egress`):
  ```python
  import json, urllib.request
  def _egress(proxy=None):
      try:
          if proxy:
              opener = urllib.request.build_opener(urllib.request.ProxyHandler(
                  {"http": proxy, "https": proxy}))
              with opener.open("https://ipinfo.io/json", timeout=10) as r:
                  info = json.loads(r.read().decode())
          else:
              req = urllib.request.Request("https://ipinfo.io/json",
                  headers={"User-Agent": "polymarket-script/1.0"})
              with urllib.request.urlopen(req, timeout=10) as r:
                  info = json.loads(r.read().decode())
          return info.get("ip", "?"), info.get("country", "?"), info.get("city", "?")
      except Exception as exc:
          return ("unreachable", str(exc)[:80], "")
  print("direct  :", _egress(), file=sys.stderr)
  print("HK proxy:", _egress("http://18.166.252.24:8888"), file=sys.stderr)
  ```
  Expect `18.166.252.24 [HK/Hong Kong]` on the proxy line — abort (Ctrl-C) on anything else.

## Live Keys Rule (KEYS EXIST — SECRET APPLIED BUT UNMOUNTED)

- Live CLOB keys live ONLY in the k8s Secret `polymarket-live-keys`
  (mode-0600 file mount, `ENGINE_LIVE_KEY_PATH`; applied 2026-10-09,
  verified present-but-UNMOUNTED — no volume/env on the Deployment until
  Gate 2 greens). NEVER in git, NEVER in env-in-yaml, NEVER in the image,
  NEVER in logs (funder address only).
- Key creation/derivation is an operator act on a private machine — see
  `memory/gate0-live-key-runbook-2026-10-03.md`. Agents never generate,
  display, or persist real private keys. Operator scripts:
  `scripts/pilot_creds_setup.py` (derive triple → `/tmp/keys.json`),
  `scripts/pilot_auth_check.py` (read-only auth proof).
- `send()` refuses until phase 2 merges AND Gate 0/2 go green. Dry-run
  signing (`build_signed_order`, `posted: False`) is the only live-adjacent
  surface that may run without funds.
- OPERATOR DIRECTIVE 2026-10-24 (supersedes "operator act on a private
  machine" for pilot funding ONLY): the agent MAY execute the deposit-wallet
  funding (EOA→deposit-wallet deposit + trading approvals) and sign/send
  those transactions using the k8s secret — values ONLY via
  `scripts/vault_exec.py` env injection (never argv/logs/chat, output
  redacted), per the `secure-credentials` skill. Pre-send checklist stays
  mandatory: recipient == derived deposit wallet, token + amount verified
  against read-only `check_pilot_funds.py`, HK proxy on, tx hashes logged,
  abort on any mismatch. Cold-vault keys (if any ever exist) stay
  operator-only, always.

## Cluster Rule (USER DIRECTIVE 2026-10-05 — NON-NEGOTIABLE)

- **VPS (`~/.kube/config-prod`, 172.93.53.224) is the ONLY prod cluster.**
  All deploys, kubectl verification, and gate evidence come from VPS.
- **LAN (`desktop`, 192.168.50.232, default kubeconfig) is NEVER a target:**
  no applies, no scales, no debugging sessions, no port-forwards against
  it. It stays cold standby (engines 0, alerts suspended) since the
  2026-10-05 split-brain cleanup. Its frozen DB is discardable.
- Default kubeconfig points at LAN — every kubectl invocation for prod
  MUST set `KUBECONFIG=~/.kube/config-prod` (or `--context`) explicitly.
