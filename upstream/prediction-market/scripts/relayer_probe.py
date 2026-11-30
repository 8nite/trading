#!/usr/bin/env python3
"""Metadata-only relayer probes v2: decode status + per-layer statuses.

Prints lengths/statuses ONLY — no values, no bodies. Decode diagnostics
are separated from transport so a crypto failure can't mask routing.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import sys
import time

sys.path.insert(0, "/app")
sys.path.insert(0, "/app/scripts")
try:
    from relayer_wallet_create import (  # noqa: E402
        RELAYER_URL, WALLET_FACTORY, _b64key, EXPECTED_FUNDER)
except Exception as e:  # import failure is a finding, not a crash
    print("IMPORT-FAIL:", type(e).__name__, str(e)[:120], file=sys.stderr)
    RELAYER_URL = "https://relayer-v2.polymarket.com"
    WALLET_FACTORY = "0x00000000000Fb5C9ADea0298D729A0CB3823Cc07"
    EXPECTED_FUNDER = "0x033f2630913109Cb85e2Dc87046DDec4BE7986fE"
    _b64key = None

PROBE_BODY = {"type": "WALLET-CREATE",
              "from": EXPECTED_FUNDER,
              "to": WALLET_FACTORY,
              "metadata": "Deploy Deposit Wallet"}


def _env_state(name: str) -> str:
    v = os.environ.get(name)
    if v is None:
        return "ABSENT"
    return f"len={len(v.strip())} raw_len={len(v)}"


def _decode_state() -> str:
    if _b64key is None:
        return "skipped (import failed)"
    try:
        out = _b64key(os.environ.get("POLY_BUILDER_SECRET", ""))
        return f"OK bytes={len(out)}"
    except Exception as e:
        return f"FAIL {type(e).__name__}"


def _transport():
    """curl_cffi with chrome impersonation — the relayer WAF
    TLS-fingerprints and 403s plain urllib on every route (even public
    GETs), so urllib probes always read 403 regardless of auth state."""
    from curl_cffi import requests as _creq
    return _creq


def _proxies() -> dict:
    return {"http": os.environ.get("HTTP_PROXY", ""),
            "https": os.environ.get("HTTPS_PROXY", "")}


def _status_post(url: str, headers: dict, data: bytes) -> int:
    try:
        resp = _transport().post(url, data=data, headers=headers,
                                 proxies=_proxies(),
                                 impersonate="chrome", timeout=30)
        return resp.status_code
    except Exception as e:
        print("transport:", type(e).__name__, str(e)[:100], file=sys.stderr)
        return -1


def _status_get(url: str, headers: dict) -> int:
    try:
        resp = _transport().get(url, headers=headers,
                                proxies=_proxies(),
                                impersonate="chrome", timeout=30)
        return resp.status_code
    except Exception as e:
        print("transport:", type(e).__name__, str(e)[:100], file=sys.stderr)
        return -1


def main() -> int:
    print("env api_key     :", _env_state("POLY_BUILDER_API_KEY"))
    print("env secret      :", _env_state("POLY_BUILDER_SECRET"))
    print("env passphrase  :", _env_state("POLY_BUILDER_PASSPHRASE"))
    print("secret decode   :", _decode_state())
    ts = str(int(time.time()))
    body = json.dumps(PROBE_BODY, separators=(",", ":"))
    r1 = _status_post(RELAYER_URL + "/submit",
                      {"Content-Type": "application/json"},
                      body.encode())
    sig = ""
    if _b64key is not None and os.environ.get("POLY_BUILDER_SECRET"):
        try:
            mac = hmac.new(_b64key(os.environ["POLY_BUILDER_SECRET"]),
                           (ts + "POST" + "/submit" + body).encode(),
                           hashlib.sha256).digest()
            sig = base64.urlsafe_b64encode(mac).decode()
        except Exception as e:
            print("sig-build:", type(e).__name__, file=sys.stderr)
    r2 = _status_post(RELAYER_URL + "/submit",
                      {"Content-Type": "application/json",
                       "POLY_BUILDER_API_KEY": os.environ.get(
                           "POLY_BUILDER_API_KEY", "").strip(),
                       "POLY_BUILDER_TIMESTAMP": ts,
                       "POLY_BUILDER_PASSPHRASE": os.environ.get(
                           "POLY_BUILDER_PASSPHRASE", "").strip(),
                       "POLY_BUILDER_SIGNATURE": sig},
                      body.encode())
    r3 = _status_get(RELAYER_URL + "/transaction?id=probe-nonexistent",
                     {"POLY_BUILDER_API_KEY": os.environ.get(
                         "POLY_BUILDER_API_KEY", "").strip(),
                      "POLY_BUILDER_TIMESTAMP": ts,
                      "POLY_BUILDER_PASSPHRASE": os.environ.get(
                          "POLY_BUILDER_PASSPHRASE", "").strip(),
                      "POLY_BUILDER_SIGNATURE": sig})
    print(f"probe1 POST /submit no-auth        -> {r1}")
    print(f"probe2 POST /submit builder-auth   -> {r2}")
    print(f"probe3 GET  /transaction public    -> {r3}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
