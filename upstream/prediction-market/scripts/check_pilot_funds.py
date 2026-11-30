#!/usr/bin/env python3
"""Check pilot hot-wallet funding on Polygon (read-only, no keys).

Reports MATIC + native USDC + bridged USDC.e for the pilot funder (or any
address) via public RPC. Run after the Step-3 test withdrawal and again
after the full funding.

Usage: python3 scripts/check_pilot_funds.py [address]
"""
from __future__ import annotations

import json
import sys
import urllib.request

RPCS = ["https://polygon-bor-rpc.publicnode.com",
        "https://polygon.llamarpc.com"]
#: Hong Kong egress proxy (Lightsail ap-east-1). Polygon RPC is on the
#: mandatory-proxy list — every call below rides it (fail-closed: no
#: direct fallback, matching the live executor's guard).
HK_PROXY = "http://18.166.252.24:8888"
EXPECTED_FUNDER = "0x033f2630913109Cb85e2Dc87046DDec4BE7986fE"
USDC_NATIVE = "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359"
USDC_BRIDGED = "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"
# balanceOf(address) selector + ABI-encoded holder
_BAL_OF = "70a08231" + "000000000000000000000000"


def _rpc(url: str, method: str, params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1,
                       "method": method, "params": params}).encode()
    req = urllib.request.Request(url, data=body, headers={
        "Content-Type": "application/json",
        # public RPCs 403 Python's default UA; identify plainly instead
        "User-Agent": "polymarket-pilot-funds-check/1.0"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler(
        {"http": HK_PROXY, "https": HK_PROXY}))
    with opener.open(req, timeout=15) as resp:
        out = json.loads(resp.read().decode())
    if out.get("error"):
        raise RuntimeError(out["error"])
    return out["result"]


def _call(rpc: str, to: str, data: str) -> int:
    try:
        res = _rpc(rpc, "eth_call",
                   [{"to": to, "data": "0x" + data}, "latest"])
        return int(res, 16)
    except Exception:
        return -1


def main() -> int:
    addr = sys.argv[1] if len(sys.argv) > 1 else EXPECTED_FUNDER
    holder = addr.lower().replace("0x", "")
    rpc = None
    for url in RPCS:
        try:
            _rpc(url, "eth_blockNumber", [])
            rpc = url
            break
        except Exception:
            continue
    if rpc is None:
        print("no Polygon RPC reachable", file=sys.stderr)
        return 1
    matic = _rpc(rpc, "eth_getBalance", [addr, "latest"])
    usdc = _call(rpc, USDC_NATIVE, _BAL_OF + holder)
    usdce = _call(rpc, USDC_BRIDGED, _BAL_OF + holder)
    print(f"address : {addr}")
    print(f"MATIC   : {int(matic, 16) / 1e18:.4f}")
    print(f"USDC    : {usdc / 1e6:.2f}" if usdc >= 0 else "USDC    : rpc error")
    print(f"USDC.e  : {usdce / 1e6:.2f}" if usdce >= 0
          else "USDC.e  : rpc error")
    print(f"rpc     : {rpc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
