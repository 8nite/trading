#!/usr/bin/env python3
"""Derive Polymarket CLOB API credentials (RUN ON YOUR PRIVATE MACHINE ONLY).

Reads your hot-wallet private key via a hidden prompt (never from argv,
never written to disk, never leaves this box) and derives the L2 API
credentials the executor needs. Prints the keys.json content for YOU to
save with chmod 600 and install as the k8s Secret (runbook step 5-6).

Needs: pip install py-clob-client eth-account
Usage:  python3 scripts/derive_live_creds.py [--create|--derive]

  --create  mint fresh API creds (default; invalidates any previous set)
  --derive  re-derive the existing set (no rotation)

EXPECTED_FUNDER is a sanity tripwire: the script refuses to continue if
the key you paste does not match the pilot hot wallet.
"""

from __future__ import annotations

import getpass
import json
import os
import sys

#: Hong Kong egress proxy (Lightsail ap-east-1). CLOB traffic must leave
#: from the whitelisted HK IP — set before any client is built so
#: `requests` picks it up. (Prefer pilot_creds_setup.py; this script is
#: kept for the --derive path.)
os.environ.setdefault("HTTPS_PROXY", "http://18.166.252.24:8888")
os.environ.setdefault("HTTP_PROXY", "http://18.166.252.24:8888")

EXPECTED_FUNDER = "0x033f2630913109Cb85e2Dc87046DDec4BE7986fE"
CLOB_HOST = "https://clob.polymarket.com"
CHAIN_ID = 137


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "--create"
    if mode not in ("--create", "--derive"):
        print(f"usage: {sys.argv[0]} [--create|--derive]", file=sys.stderr)
        return 2
    raw = getpass.getpass("hot-wallet private key (hidden, never stored): ")
    raw = raw.strip()
    if not raw:
        print("empty key — aborting", file=sys.stderr)
        return 1
    key = raw if raw.startswith("0x") else "0x" + raw
    del raw
    try:
        from eth_account import Account
        acct = Account.from_key(key)
    except Exception:
        print("key rejected: not a valid 32-byte hex private key",
              file=sys.stderr)
        return 1
    if acct.address.lower() != EXPECTED_FUNDER.lower():
        print(f"key mismatch: this key controls {acct.address}, "
              f"expected the pilot wallet {EXPECTED_FUNDER} — aborting",
              file=sys.stderr)
        return 1
    print(f"funder confirmed: {acct.address}", file=sys.stderr)
    try:
        from py_clob_client.client import ClobClient
    except ImportError:
        print("missing dep: pip install py-clob-client eth-account",
              file=sys.stderr)
        return 1
    # Deposit-wallet migration (2026-10): override via env for the sig-3
    # re-derivation — LIVE_SIG_TYPE=3 + LIVE_FUNDER=<deposit wallet>.
    # Defaults preserve the original EOA flow; nothing changes unless set.
    sig_type = int(os.environ.get("LIVE_SIG_TYPE", "0"))
    funder = os.environ.get("LIVE_FUNDER", acct.address)
    client = ClobClient(CLOB_HOST, key=key, chain_id=CHAIN_ID,
                        signature_type=sig_type, funder=funder)
    key = "0" * 66  # noqa: F841 — drop the secret from this frame ASAP
    del key
    try:
        creds = (client.create_api_key()
                 if mode == "--create" else client.derive_api_key())
    except Exception as exc:
        print(f"credential derivation failed: {exc}", file=sys.stderr)
        return 1
    out = {"private_key": "PASTE-FROM-YOUR-SECURE-STORE (never re-displayed)",
           "api_key": creds.get("apiKey", creds.get("api_key")),
           "api_secret": creds.get("secret", creds.get("api_secret")),
           "api_passphrase": creds.get("passPhrase",
                                       creds.get("api_passphrase")),
           "funder": acct.address}
    if not all(out[k] for k in ("api_key", "api_secret", "api_passphrase")):
        print(f"unexpected credential shape: {sorted(creds)}",
              file=sys.stderr)
        return 1
    print(json.dumps(out, indent=2))
    print("NEXT: replace the private_key placeholder from your secure store, "
          "save as keys.json, chmod 600, install per the runbook.",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
