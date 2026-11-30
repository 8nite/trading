#!/usr/bin/env python3
"""Agent-executed L2 credential (re-)derivation (values via env, never argv).

Reads the EOA private key from PILOT_KEYS_JSON env (vault_exec injection of
the k8s secret), derives the CLOB L2 triple with LIVE_SIG_TYPE/LIVE_FUNDER
overrides, and writes the full keys.json (0600) to OUT path (default
/tmp/keys.json). Prints metadata ONLY (how, funder, completeness).

Flow: derive -> auth-check (pilot_auth_check.py) -> ingest to k8s
(vault_exec --ingest --to-k8s ... --rotate --shred).
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from pilot_creds_setup import _field, _mint, EXPECTED_FUNDER  # noqa: E402

CLOB_HOST = "https://clob.polymarket.com"
CHAIN_ID = 137
HK_PROXY = "http://18.166.252.24:8888"


def main(argv) -> int:
    out = argv[1] if len(argv) > 1 else "/tmp/keys.json"
    raw = os.environ.get("PILOT_KEYS_JSON", "").strip()
    if not raw:
        print("ABORT: PILOT_KEYS_JSON absent (use vault_exec)",
              file=sys.stderr)
        return 2
    try:
        eoa_key = json.loads(raw).get("private_key", "").strip()
    except Exception:
        print("ABORT: PILOT_KEYS_JSON unparseable", file=sys.stderr)
        return 2
    if not eoa_key:
        print("ABORT: private_key missing", file=sys.stderr)
        return 2
    from eth_account import Account
    acct = Account.from_key(eoa_key)
    if acct.address.lower() != EXPECTED_FUNDER.lower():
        print(f"ABORT: key controls {acct.address}, expected "
              f"{EXPECTED_FUNDER}", file=sys.stderr)
        return 2
    sig_type = int(os.environ.get("LIVE_SIG_TYPE", "0"))
    funder = os.environ.get("LIVE_FUNDER", acct.address)
    print(f"deriving: sig_type={sig_type} funder={funder}",
          file=sys.stderr)
    from py_clob_client.client import ClobClient
    client = ClobClient(CLOB_HOST, key=eoa_key, chain_id=CHAIN_ID,
                        signature_type=sig_type, funder=funder)
    eoa_key = "0" * 66
    del eoa_key
    os.environ["HTTPS_PROXY"] = HK_PROXY
    os.environ["HTTP_PROXY"] = HK_PROXY
    try:
        creds, how = _mint(client)
    except Exception as exc:
        print(f"ABORT: derivation failed: {str(exc)[:200]}",
              file=sys.stderr)
        return 1
    doc = {"private_key": acct.key.hex(),
           "api_key": _field(creds, "apiKey", "api_key"),
           "api_secret": _field(creds, "secret", "api_secret"),
           "api_passphrase": _field(creds, "passPhrase", "api_passphrase"),
           "funder": funder}
    if not all(doc[k] for k in ("private_key", "api_key", "api_secret",
                                "api_passphrase")):
        print("ABORT: incomplete triple (nothing written)",
              file=sys.stderr)
        return 1
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(doc, fh, indent=2)
    os.chmod(out, 0o600)
    print(f"wrote {out} (mode 0600, {how}); NEXT: auth-check, then "
          f"ingest to k8s with --rotate --shred", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
