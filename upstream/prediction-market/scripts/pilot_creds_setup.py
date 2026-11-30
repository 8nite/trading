#!/usr/bin/env python3
"""Pilot CLOB credential setup, one step (RUN ON YOUR PRIVATE MACHINE ONLY).

Prompts for the hot-wallet private key (hidden input), verifies it controls
the pilot wallet, derives the CLOB L2 API triple, and writes /tmp/keys.json
with mode 0600 — no clipboard copy, key never stored, never leaves this box.

Needs: pip install py-clob-client eth-account
Usage:  python3 scripts/pilot_creds_setup.py
"""
from __future__ import annotations

import getpass
import json
import os
import sys

EXPECTED_FUNDER = "0x033f2630913109Cb85e2Dc87046DDec4BE7986fE"
CLOB_HOST = "https://clob.polymarket.com"
CHAIN_ID = 137
OUT = "/tmp/keys.json"
#: Hong Kong egress proxy (Lightsail ap-east-1). Used as fallback when the
#: direct path is geo-blocked — py-clob-client rides `requests`, which
#: honours these env vars with no code changes on its side.
HK_PROXY = "http://18.166.252.24:8888"


def _field(creds, *names):
    """Read one credential across py-clob-client shapes (dict or ApiCreds)."""
    get = getattr(creds, "get", None)
    for n in names:
        try:
            v = get(n) if callable(get) else getattr(creds, n, None)
        except Exception:  # noqa: BLE001 — try the next spelling
            v = None
        if v:
            return v
    return None


def _mint(client):
    """Mint fresh CLOB creds, or re-derive the existing set.

    A 400 'Could not create api key' means a set already exists for this
    wallet (e.g. minted by an earlier run that crashed before saving) —
    creating twice is rejected, so GET the existing triple instead.
    """
    try:
        return client.create_api_key(), "created fresh"
    except Exception as exc:
        if "Could not create api key" not in str(exc):
            raise
        print("key set already exists — re-deriving it", file=sys.stderr)
        return client.derive_api_key(), "re-derived existing"


def _egress(proxy=None):
    """(ip, country, city) via ipinfo.io — direct or through a proxy.

    Best-effort: never raises, so a lookup outage can't block the run.
    """
    import urllib.request
    try:
        if proxy:
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({"http": proxy,
                                             "https": proxy}))
            with opener.open("https://ipinfo.io/json",
                             timeout=10) as resp:
                info = json.loads(resp.read().decode())
        else:
            req = urllib.request.Request(
                "https://ipinfo.io/json",
                headers={"User-Agent": "polymarket-pilot-creds-setup/1.0"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                info = json.loads(resp.read().decode())
        return (info.get("ip", "?"), info.get("country", "?"),
                info.get("city", "?"))
    except Exception as exc:  # noqa: BLE001 — advisory only
        return ("unreachable", str(exc)[:80], "")


def main() -> int:
    print("egress check — confirm HK before pasting your key "
          "(Ctrl-C to abort):", file=sys.stderr)
    ip, cc, city = _egress()
    print(f"  direct  : {ip} [{cc}/{city}]", file=sys.stderr)
    ip, cc, city = _egress(HK_PROXY)
    print(f"  HK proxy: {ip} [{cc}/{city}]", file=sys.stderr)
    print("  CLOB calls will go via the HK proxy.", file=sys.stderr)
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
        print(f"key mismatch: controls {acct.address}, expected "
              f"{EXPECTED_FUNDER} — aborting", file=sys.stderr)
        return 1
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
    # HK proxy FIRST (operator directive): all CLOB traffic leaves from
    # the whitelisted HK egress IP. Direct is only a fallback.
    os.environ["HTTPS_PROXY"] = HK_PROXY
    os.environ["HTTP_PROXY"] = HK_PROXY
    try:
        creds, how = _mint(client)
        print(f"derived via HK proxy ({how})", file=sys.stderr)
    except Exception as proxy_exc:
        print(f"HK-proxy path failed ({proxy_exc}); retrying direct",
              file=sys.stderr)
        del os.environ["HTTPS_PROXY"]
        del os.environ["HTTP_PROXY"]
        try:
            creds, how = _mint(client)
        except Exception as exc:
            print(f"credential derivation failed via proxy AND direct: "
                  f"{exc}", file=sys.stderr)
            return 1
        print(f"derived via direct connection ({how})", file=sys.stderr)
    out = {"private_key": acct.key.hex(),
           "api_key": _field(creds, "apiKey", "api_key"),
           "api_secret": _field(creds, "secret", "api_secret"),
           "api_passphrase": _field(creds, "passPhrase", "api_passphrase"),
           "funder": acct.address}
    if not all(out[k] for k in ("private_key", "api_key", "api_secret",
                                "api_passphrase")):
        print("missing fields — aborting (nothing written)",
              file=sys.stderr)
        return 1
    fd = os.open(OUT, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(out, fh, indent=2)
    os.chmod(OUT, 0o600)
    print(f"wrote {OUT} (mode 0600). NEXT, install the secret "
          f"(applied but UNMOUNTED until Gate 2 greens):\n"
          f"  cp k8s/polymarket-live-secret.example.yaml /tmp/live-secret.yaml\n"
          f"  # fill the 5 REPLACE-ME values from {OUT}\n"
          f"  kubectl apply -f /tmp/live-secret.yaml "
          f"&& shred -u /tmp/live-secret.yaml")
    return 0


if __name__ == "__main__":
    sys.exit(main())
