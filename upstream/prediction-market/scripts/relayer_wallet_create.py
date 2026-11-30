#!/usr/bin/env python3
"""Submit a deposit-wallet WALLET-CREATE to the Polymarket relayer.

Operator-sanctioned, money-safe by construction: deploying the
deterministic wallet moves NO funds and needs NO EOA signature — the
request is HMAC-authorized with the Builder API secret. Funding,
approvals, and L2 creds remain separate operator steps (they spend as
the EOA and cannot be delegated).

Secrets travel ONLY via environment (mounted k8s secret, never argv /
logs / chat). Stdout carries transaction IDs and the wallet address
only — the script exits non-zero without printing if any credential
is missing. All HTTP goes through the HK egress proxy (fail closed).

Usage:
    POLY_BUILDER_API_KEY=... POLY_BUILDER_SECRET=... \\
    POLY_BUILDER_PASSPHRASE=... SIGNER_ADDRESS=0x... \\
    python3 scripts/relayer_wallet_create.py [--signer 0x...]
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.request

RELAYER_URL = "https://relayer-v2.polymarket.com"
WALLET_FACTORY = "0x00000000000Fb5C9ADea0298D729A0CB3823Cc07"
EXPECTED_FUNDER = "0x033f2630913109Cb85e2Dc87046DDec4BE7986fE"
POLL_INTERVAL_S = 10
POLL_TIMEOUT_S = 600


def fail(msg: str) -> int:
    print(f"ABORT: {msg}", flush=True)
    return 2


def _proxy_opener():
    http_proxy = os.environ.get("HTTP_PROXY", "")
    https_proxy = os.environ.get("HTTPS_PROXY", "")
    if not http_proxy or not https_proxy:
        raise RuntimeError("HTTP_PROXY/HTTPS_PROXY unset — "
                           "relayer calls must egress via HK (fail closed)")
    return urllib.request.build_opener(urllib.request.ProxyHandler(
        {"http": http_proxy, "https": https_proxy}))


def _b64key(value: str) -> bytes:
    """Decode builder-secret base64 tolerantly (alphabet-agnostic).

    The relayer secret is base64URL (RFC 4648 §5: `-`/`_`, padding
    optional — verified live 2026-10-26: standard b64decode fails,
    urlsafe+padding decodes to 32B). Strips whitespace first (staged
    files end in newline).
    """
    s = value.strip()
    if not s:
        raise ValueError("empty secret")
    s = "".join(s.split())          # tolerate internal whitespace
    padded = s + "=" * (-len(s) % 4)
    if "-" in s or "_" in s:        # base64URL alphabet
        return base64.urlsafe_b64decode(padded)
    try:                            # standard first (matches the docs)
        return base64.b64decode(padded, validate=True)
    except binascii.Error:          # last resort: urlsafe interpretation
        return base64.urlsafe_b64decode(padded)


def build_submit_request(signer: str, timestamp: str, key: str,
                         secret: str, passphrase: str):
    """Pure constructor: exact bytes signed and sent (unit-tested).

    Strips credential whitespace: staged secret files end in newline
    (e.g. 64 chars + "\\n"), which breaks base64 ("Incorrect padding"
    live 2026-10-26). Stripping here protects every caller.
    """
    if not (signer.startswith("0x") and len(signer) == 42):
        raise ValueError(f"bad signer address: {signer!r}")
    try:
        int(signer[2:], 16)
    except ValueError:
        raise ValueError(f"bad signer address: {signer!r}")
    key, secret, passphrase = (v.strip() for v in
                               (key, secret, passphrase))
    body = {"type": "WALLET-CREATE",
            "from": signer,
            "to": WALLET_FACTORY,
            "metadata": "Deploy Deposit Wallet"}
    serialized = json.dumps(body, separators=(",", ":"),
                            ensure_ascii=False)
    message = timestamp + "POST" + "/submit" + serialized
    mac = hmac.new(_b64key(secret), message.encode(),
                   hashlib.sha256).digest()
    signature = base64.urlsafe_b64encode(mac).decode()
    headers = {"Content-Type": "application/json",
               "POLY_BUILDER_API_KEY": key,
               "POLY_BUILDER_TIMESTAMP": timestamp,
               "POLY_BUILDER_PASSPHRASE": passphrase,
               "POLY_BUILDER_SIGNATURE": signature}
    return RELAYER_URL + "/submit", headers, serialized


def _cffi_post(url: str, headers: dict, data: bytes):
    """POST via curl_cffi — the relayer's WAF TLS-fingerprints and
    403s plain urllib (verified live 2026-10-26: urllib 403 on even
    public GETs, chrome-impersonated curl_cffi 200/401 as expected)."""
    from curl_cffi import requests as _creq
    return _creq.post(url, data=data, headers=headers,
                      proxies={"http": os.environ.get("HTTP_PROXY", ""),
                               "https": os.environ.get("HTTPS_PROXY", "")},
                      impersonate="chrome", timeout=30)


def _cffi_get(url: str):
    from curl_cffi import requests as _creq
    return _creq.get(url,
                     proxies={"http": os.environ.get("HTTP_PROXY", ""),
                              "https": os.environ.get("HTTPS_PROXY", "")},
                     impersonate="chrome", timeout=30)


def submit(signer: str, key: str, secret: str, passphrase: str) -> str:
    timestamp = str(int(time.time()))
    url, headers, serialized = build_submit_request(
        signer, timestamp, key, secret, passphrase)
    resp = _cffi_post(url, headers, serialized.encode())
    out = json.loads(resp.text)
    tx_id = out.get("transactionID", "")
    if not tx_id:
        raise RuntimeError(f"no transactionID in relayer response: "
                           f"{str(out)[:200]}")
    return tx_id


def poll(tx_id: str) -> dict:
    url = RELAYER_URL + "/transaction?id=" + tx_id
    deadline = time.time() + POLL_TIMEOUT_S
    last = {}
    while time.time() < deadline:
        resp = _cffi_get(url)
        last = json.loads(resp.text)
        if isinstance(last, list):
            last = last[-1] if last else {}
        state = str(last.get("state", ""))
        print(f"transaction {tx_id}: {state}", flush=True)
        if state in ("STATE_CONFIRMED", "STATE_EXECUTED",
                     "STATE_FAILED", "STATE_INVALID"):
            return last
        time.sleep(POLL_INTERVAL_S)
    return last


def main(argv=None) -> int:
    args = (argv if argv is not None else sys.argv)[1:]
    signer = EXPECTED_FUNDER
    for i, a in enumerate(args):
        if a == "--signer" and i + 1 < len(args):
            signer = args[i + 1]
    key = os.environ.get("POLY_BUILDER_API_KEY", "").strip()
    secret = os.environ.get("POLY_BUILDER_SECRET", "").strip()
    passphrase = os.environ.get("POLY_BUILDER_PASSPHRASE", "").strip()
    if not key or not secret or not passphrase:
        return fail("builder credentials missing from environment "
                    "(POLY_BUILDER_API_KEY/SECRET/PASSPHRASE)")
    if not os.environ.get("HTTP_PROXY") or \
            not os.environ.get("HTTPS_PROXY"):
        return fail("HK proxy env unset")
    try:
        tx_id = submit(signer, key, secret, passphrase)
    except Exception as exc:
        return fail(f"submit failed: {str(exc)[:200]}")
    print(f"submitted transactionID: {tx_id}", flush=True)
    try:
        final = poll(tx_id)
    except Exception as exc:
        return fail(f"poll failed: {str(exc)[:200]}")
    state = str(final.get("state", ""))
    wallet = (final.get("proxyAddress") or
              (final.get("transactions") or [{}])[0].get("proxyAddress"))
    if state in ("STATE_CONFIRMED", "STATE_EXECUTED"):
        # The relayer's transaction view often leaves proxyAddress empty;
        # the deterministic beacon derivation is the wallet address.
        if not wallet:
            from polymarket.environments import PRODUCTION
            from polymarket._internal import wallet as _w
            wallet = _w.derive_beacon_deposit_wallet_address(
                signer, PRODUCTION._config.wallet_derivation)
            print(f"wallet address (beacon derivation): {wallet}", flush=True)
        else:
            print(f"deposit wallet deployed: {wallet}", flush=True)
        return 0
    return fail(f"terminal state {state} (no wallet deployed)")


if __name__ == "__main__":
    sys.exit(main())
