#!/usr/bin/env python3
"""Pilot CLOB auth check, read-only (RUN ON YOUR PRIVATE MACHINE ONLY).

Proves the derived triple works WITHOUT moving money: reads /tmp/keys.json
(written by pilot_creds_setup.py), then performs two read-only calls —
public server-time plus authenticated get_api_keys. Prints key COUNT and
masked prefixes only, never secret values. No orders, no approvals.

Usage: python3 scripts/pilot_auth_check.py
  (use the repo venv interpreter with py-clob-client installed)
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

CLOB_HOST = "https://clob.polymarket.com"
CHAIN_ID = 137
KEYS = "/tmp/keys.json"
HK_PROXY = "http://18.166.252.24:8888"


def _keys_from_file():
    keys = json.load(open(KEYS))
    if not all(keys.get(k) for k in ("private_key", "api_key", "api_secret",
                                     "api_passphrase", "funder")):
        raise ValueError("incomplete")
    return keys, "keys.json"


def _keys_from_prompt():
    """No keys.json (e.g. fresh machine): hidden key prompt, derive the
    triple in memory, use it for the checks, never write it anywhere."""
    import getpass
    from pilot_creds_setup import (_field, _mint, EXPECTED_FUNDER)
    from eth_account import Account
    raw = getpass.getpass("hot-wallet private key (hidden, never stored): ")
    raw = raw.strip()
    if not raw:
        raise ValueError("empty key")
    key = raw if raw.startswith("0x") else "0x" + raw
    del raw
    acct = Account.from_key(key)
    if acct.address.lower() != EXPECTED_FUNDER.lower():
        raise ValueError(f"key controls {acct.address} — wrong wallet")
    from py_clob_client.client import ClobClient
    client = ClobClient(CLOB_HOST, key=key, chain_id=CHAIN_ID,
                        signature_type=int(os.environ.get(
                            "LIVE_SIG_TYPE", "0")),
                        funder=os.environ.get("LIVE_FUNDER",
                                              acct.address))
    key = "0" * 66
    del key
    creds, how = _mint(client)
    print(f"triple {how} (in memory only, not saved)", file=sys.stderr)
    return {"private_key": acct.key.hex(),
            "api_key": _field(creds, "apiKey", "api_key"),
            "api_secret": _field(creds, "secret", "api_secret"),
            "api_passphrase": _field(creds, "passPhrase", "api_passphrase"),
            "funder": acct.address}, "prompt"


def main() -> int:
    try:
        from pilot_creds_setup import _egress
    except Exception:
        _egress = None
    # True-direct measurement BEFORE the proxy env is set (urllib honours
    # HTTP(S)_PROXY, so measuring after would just re-read the proxy).
    direct = _egress() if _egress is not None else None
    # HK proxy before any key use (operator directive): every CLOB call
    # below — including the _mint() inside _keys_from_prompt() — must
    # leave via HK egress.
    os.environ["HTTPS_PROXY"] = HK_PROXY
    os.environ["HTTP_PROXY"] = HK_PROXY
    if _egress is not None:
        print("egress check — abort unless the HK-proxy line shows HK:",
              file=sys.stderr)
        print(f"  direct  : {direct[0]} [{direct[1]}/{direct[2]}]",
              file=sys.stderr)
        ip, cc, city = _egress(HK_PROXY)
        print(f"  HK proxy: {ip} [{cc}/{city}]", file=sys.stderr)
        print("  CLOB calls will go via the HK proxy.", file=sys.stderr)
    try:
        keys, src = _keys_from_file()
    except Exception:
        try:
            keys, src = _keys_from_prompt()
        except Exception as exc:
            print(f"no usable credentials ({exc})", file=sys.stderr)
            return 1
    print(f"credentials source: {src}", file=sys.stderr)
    try:
        from py_clob_client.client import ClobClient
        from py_clob_client.clob_types import ApiCreds
    except ImportError:
        print("missing dep: pip install py-clob-client eth-account",
              file=sys.stderr)
        return 1
    client = ClobClient(
        CLOB_HOST, key=keys["private_key"], chain_id=CHAIN_ID,
        creds=ApiCreds(api_key=keys["api_key"],
                       api_secret=keys["api_secret"],
                       api_passphrase=keys["api_passphrase"]),
        signature_type=int(os.environ.get(
            "LIVE_SIG_TYPE", "0")),
        funder=os.environ.get("LIVE_FUNDER",
                              keys["funder"]))
    try:
        print("server time:", client.get_server_time(), file=sys.stderr)
    except Exception as exc:
        print(f"public CLOB unreachable (even via HK proxy): {exc}",
              file=sys.stderr)
        return 1
    try:
        found = client.get_api_keys()
    except Exception as exc:
        print(f"AUTH FAILED — triple rejected: {exc}", file=sys.stderr)
        return 1
    n = len(found) if isinstance(found, list) else 1
    print(f"AUTH OK — {n} API key(s) on file; no orders placed, "
          f"nothing moved.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
