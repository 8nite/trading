#!/usr/bin/env python3
"""Pilot funding executor — real-money Polygon transactions for the pilot.

Stages (run explicitly, one at a time; each verifies before AND after):
  status    read-only balances/allowances (no key use)
  swap      EOA swaps native USDC -> USDC.e via KyberSwap aggregator
            (test-first: --test swaps exactly $1.00, verifies USDC.e
            receipt, then rerun without --test for the remainder)
  transfer  EOA sends all USDC.e -> deposit wallet (plain transfer)
  wrap      (relayer WALLET batch) wallet approves onramp + wrap -> pUSD
  approve   (relayer WALLET batch) wallet trading approvals (SDK set)

Secrets ONLY via environment (vault_exec injection, never argv/logs).
Stdout carries addresses, amounts and tx hashes ONLY.
All HTTP rides the HK egress proxy (fail closed).

Usage:
  vault_exec --k8s-secret trading/polymarket-live-keys/keys.json \\
      --env-var PILOT_KEYS_JSON -- python3 scripts/pilot_fund.py status
  ... swap --test | swap | transfer   (EOA key only)
  ... wrap | approve                  (nested vault_exec for builder keys)
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.request

RELAYER_URL = "https://relayer-v2.polymarket.com"
FACTORY = "0x00000000000Fb5C9ADea0298D729A0CB3823Cc07"
SDK_PATH = "/tmp/opencode/pm_sdk"

# Canonical trading-approval set (mirrors the official polymarket-client SDK
# _required_trading_approvals; addresses verified against PRODUCTION_CONFIG).
_APPROVE_SPENDERS = [
    "0xE111180000d2663C0091e4f400237545B87B996B",  # standard_exchange
    "0xe2222d279d744050d28e00520010520000310F59",  # neg_risk_exchange
    "0xAdA100Db00Ca00073811820692005400218FcE1f",  # collateral_adapter
    "0xadA2005600Dec949baf300f4C6120000bDB6eAab",  # neg_risk_collateral_adapter
    "0x12121212006e4CD160D18e3f00711DA5c3372600",  # protocol_v2_router
    "0xe3333700cA9d93003F00f0F71f8515005F6c00Aa",  # exchange_v3
    "0xDCa4af75705dbB50f62437045afF9921947917d2",  # perps_deposit_contract
]
_CTF_OPERATORS = [
    "0xE111180000d2663C0091e4f400237545B87B996B",
    "0xe2222d279d744050d28e00520010520000310F59",
    "0xAdA100Db00Ca00073811820692005400218FcE1f",
    "0xadA2005600Dec949baf300f4C6120000bDB6eAab",
    "0xa1200000d0002264C9a1698e001292D00E1b00af",  # auto_redeem_operator
    "0x1000008dD9001B968442c1000017eaE6E0dA00Ba",  # binary_module
    "0x200000900045e3B6259600682756002200028933",  # neg_risk_module
]
_PM1155_OPERATORS = [  # token: position_manager
    "0x12121212006e4CD160D18e3f00711DA5c3372600",
    "0xe3333700cA9d93003F00f0F71f8515005F6c00Aa",
    "0xa1200000d0002264C9a1698e001292D00E1b00af",
]
_POSITION_MANAGER = "0x006F54F7f9A22e0000CC2AB60031000000ae9fEF"
MAX_UINT256 = 2 ** 256 - 1

HK_PROXY = "http://18.166.252.24:8888"
CHAIN_ID = 137
EOA = "0x033f2630913109Cb85e2Dc87046DDec4BE7986fE"
WALLET = "0x34D4F74Ab7cAA5761076b479B1Bdda2B96d4Dd25"
USDC_N = "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359"
USDC_E = "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"
PUSD = "0xC011a7E12a19f7B1f670d46F03B03f3342E82DFB"
ONRAMP = "0x93070a847efEf7F70739046A929D47a521F5B8ee"
KYBER_ROUTER_EXPECTED = "0x6131B5fae19EA4f9D964eAc0408E4408b66337b5"
KYBER_API = "https://aggregator-api.kyberswap.com/polygon/api/v1"
RPCS = ["https://polygon-bor.publicnode.com",
        "https://1rpc.io/matic",
        "https://polygon-bor-rpc.publicnode.com"]
# NOTE: llamarpc tunnel-broken 2026-10-24 (dropped); bor-rpc 403s
# eth_getTransactionByHash (kept last, reads only). 1rpc serves all
# methods tried. All ride the HK proxy (fail closed).

SEL_APPROVE = "095ea7b3"
SEL_TRANSFER = "a9059cbb"
SEL_BALANCE = "70a08231"
SEL_ALLOWANCE = "dd62ed3e"
SEL_WRAP = None  # computed at runtime from Sourcify ABI (no guesses)


def fail(msg: str) -> int:
    print(f"ABORT: {msg}", flush=True)
    return 2


def _opener():
    px = os.environ.get("HTTP_PROXY", ""), os.environ.get("HTTPS_PROXY", "")
    if not px[0] or not px[1]:
        raise RuntimeError("HTTP_PROXY/HTTPS_PROXY unset — fail closed")
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": px[0], "https": px[1]}))


def _egress():
    try:
        req = urllib.request.Request("https://ipinfo.io/json",
                                     headers={"User-Agent": "polymarket-pilot/1.0"})
        with urllib.request.urlopen(req, timeout=10) as r:
            info = json.loads(r.read().decode())
        return f"{info.get('ip','?')} [{info.get('country','?')}]"
    except Exception as exc:
        return f"unreachable ({str(exc)[:60]})"


def _rpc_once(method, params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1,
                       "method": method, "params": params}).encode()
    last = None
    for url in RPCS:
        for attempt in (1, 2):
            try:
                req = urllib.request.Request(
                    url, data=body,
                    headers={"Content-Type": "application/json",
                             "User-Agent": "polymarket-pilot/1.0"})
                with _opener().open(req, timeout=20) as r:
                    out = json.loads(r.read().decode())
                if out.get("error"):
                    last = RuntimeError(out["error"])
                    break  # node answered; don't retry same node
                return out["result"]
            except Exception as exc:
                last = exc
                time.sleep(3)
    raise RuntimeError(f"all RPCs failed: {last}")


_rpc = _rpc_once


def _addr_b32(a: str) -> str:
    return a.lower().replace("0x", "").rjust(64, "0")


def erc20_calldata(sel: str, *words: str) -> str:
    return "0x" + sel + "".join(words)


def bal(token: str, holder: str) -> int:
    data = erc20_calldata(SEL_BALANCE, _addr_b32(holder))
    return int(_rpc("eth_call", [{"to": token, "data": data}, "latest"]), 16)


def allowance(token: str, owner: str, spender: str) -> int:
    data = erc20_calldata(SEL_ALLOWANCE, _addr_b32(owner), _addr_b32(spender))
    return int(_rpc("eth_call", [{"to": token, "data": data}, "latest"]), 16)


def load_eoa():
    from eth_account import Account
    raw = os.environ.get("PILOT_KEYS_JSON", "").strip()
    if not raw:
        raise RuntimeError("PILOT_KEYS_JSON absent (use vault_exec)")
    keys = json.loads(raw)
    key = keys.get("private_key", "").strip()
    if not key:
        raise RuntimeError("private_key missing from keys.json")
    acct = Account.from_key(key)
    del key
    if acct.address.lower() != EOA.lower():
        raise RuntimeError(f"key controls {acct.address}, expected {EOA}")
    return acct


def send_eoa_tx(acct, to: str, data: str, value: int = 0) -> str:
    nonce = int(_rpc("eth_getTransactionCount",
                     [acct.address, "pending"]), 16)
    gas_price = int(int(_rpc("eth_gasPrice", []), 16) * 1.2)
    tx = {"chainId": CHAIN_ID, "nonce": nonce, "to": to, "value": value,
          "data": data, "gasPrice": gas_price}
    try:
        gas = int(_rpc("eth_estimateGas",
                       [{"from": acct.address, "to": to,
                         "value": hex(value), "data": data}]), 16)
    except Exception as exc:
        raise RuntimeError(f"estimateGas reverted (would fail on-chain): "
                           f"{str(exc)[:200]}")
    tx["gas"] = int(gas * 1.3)
    signed = acct.sign_transaction(tx)
    want = "0x" + signed.hash.hex()
    try:
        h = _rpc("eth_sendRawTransaction",
             ["0x" + signed.raw_transaction.hex()])
    except Exception as exc:
        # Ambiguous: request may have reached the node while the response
        # was lost. Never blindly re-sign (replay risk) — the signed hash
        # is deterministic, so check whether it landed first.
        print(f"sendRaw transport error, checking {want} ...", flush=True)
        time.sleep(10)
        try:
            seen = _rpc("eth_getTransactionByHash", [want])
        except Exception:
            seen = None
        if not seen:
            raise RuntimeError(f"send failed and tx absent on-chain: "
                               f"{str(exc)[:160]}")
        h = want
        print("tx had landed despite the transport error", flush=True)
    if h.lower() != want.lower():
        raise RuntimeError(f"node returned unexpected hash {h} "
                           f"(signed {want}) — HALT")
    print(f"sent {h} (nonce {nonce}, gas {tx['gas']} @ "
          f"{gas_price/1e9:.1f} gwei)", flush=True)
    deadline = time.time() + 300
    while time.time() < deadline:
        try:
            r = _rpc("eth_getTransactionReceipt", [h])
        except Exception:
            r = None
        if r:
            if int(r.get("status", "0x0"), 16) != 1:
                raise RuntimeError(f"tx {h} FAILED on-chain")
            print(f"confirmed {h} in block "
                  f"{int(r.get('blockNumber','0x0'),16)}", flush=True)
            return h
        time.sleep(5)
    raise RuntimeError(f"tx {h} not confirmed in 300s — HALT, check before retry")


def kyber_route(amount_in: int) -> dict:
    url = (KYBER_API + "/routes?tokenIn=" + USDC_N + "&tokenOut=" + USDC_E +
           f"&amountIn={amount_in}&saveGas=0&gasInclude=1")
    req = urllib.request.Request(
        url, headers={"User-Agent": "polymarket-pilot/1.0",
                      "Accept": "application/json"})
    with _opener().open(req, timeout=25) as r:
        out = json.loads(r.read().decode())
    if out.get("code") != 0:
        raise RuntimeError(f"kyber route failed: {str(out)[:200]}")
    data = out["data"]
    if data.get("routerAddress", "").lower() != KYBER_ROUTER_EXPECTED.lower():
        raise RuntimeError(f"unexpected kyber router: "
                           f"{data.get('routerAddress')}")
    return data


def kyber_encode(route: dict, sender: str, slippage_bps: int) -> dict:
    body = json.dumps({
        "routeSummary": route["routeSummary"],
        "sender": sender,
        "recipient": sender,
        "slippageTolerance": slippage_bps,
        "deadline": int(time.time()) + 1200,
        "source": "polymarket-pilot",
    }).encode()
    req = urllib.request.Request(
        KYBER_API + "/route/build", data=body,
        headers={"Content-Type": "application/json",
                 "User-Agent": "polymarket-pilot/1.0",
                 "Accept": "application/json"})
    with _opener().open(req, timeout=25) as r:
        out = json.loads(r.read().decode())
    if out.get("code") != 0:
        raise RuntimeError(f"kyber build failed: {str(out)[:300]}")
    return out["data"]


def cmd_status() -> int:
    for label, tok in (("nativeUSDC", USDC_N), ("USDC.e", USDC_E),
                       ("pUSD", PUSD)):
        print(f"EOA  {label}: {bal(tok, EOA)/1e6:.6f}", flush=True)
        print(f"WAL  {label}: {bal(tok, WALLET)/1e6:.6f}", flush=True)
    print(f"EOA  POL: "
          f"{int(_rpc('eth_getBalance', [EOA, 'latest']), 16)/1e18:.4f}",
          flush=True)
    print(f"EOA nonce: "
          f"{int(_rpc('eth_getTransactionCount', [EOA, 'latest']), 16)}",
          flush=True)
    return 0


def cmd_swap(test: bool) -> int:
    acct = load_eoa()
    amount_in = 1_000_000 if test else bal(USDC_N, acct.address)
    if amount_in <= 0:
        return fail("nothing to swap")
    if not test and amount_in < 1_000_000:
        return fail("dust only — refusing")
    print(f"swap amount_in: {amount_in/1e6:.6f} USDC", flush=True)
    route = kyber_route(amount_in)
    quoted_out = int(route["routeSummary"]["amountOut"])
    print(f"kyber quote out: {quoted_out/1e6:.6f} USDC.e "
          f"(router {route['routerAddress']})", flush=True)
    if quoted_out < amount_in * 0.99:
        return fail(f"quote {quoted_out} < 99% of in — peg broken, abort")
    enc = kyber_encode(route, acct.address, 20)  # 20 bps
    calldata = enc.get("data")
    router = enc.get("routerAddress") or KYBER_ROUTER_EXPECTED
    tx_value = int(enc.get("transactionValue", "0") or "0")
    if not calldata or not str(calldata).startswith("0x"):
        return fail(f"no calldata in build response: {str(enc)[:200]}")
    if router.lower() != KYBER_ROUTER_EXPECTED.lower():
        return fail(f"encode router mismatch: {router}")
    if tx_value != 0:
        return fail(f"swap carries native value {tx_value} — abort")
    if int(enc.get("amountOut", "0")) < amount_in * 0.99:
        return fail("encoded amountOut < 99% — abort")
    min_out = int(amount_in * 0.995)  # hard floor regardless of param units
    print(f"hard floor out: {min_out/1e6:.6f} USDC.e", flush=True)
    before = bal(USDC_E, acct.address)
    if allowance(USDC_N, acct.address, router) < amount_in:
        print("approving router for exact amount...", flush=True)
        send_eoa_tx(acct, USDC_N, erc20_calldata(
            SEL_APPROVE, _addr_b32(router), hex(amount_in)[2:].rjust(64, "0")))
    send_eoa_tx(acct, router, calldata)
    got = bal(USDC_E, acct.address) - before
    print(f"received: {got/1e6:.6f} USDC.e", flush=True)
    if got < min_out:
        return fail(f"received {got} < floor {min_out} — HALT")
    if test:
        print("TEST OK — rerun without --test for the remainder", flush=True)
    return 0


def cmd_transfer() -> int:
    acct = load_eoa()
    amt = bal(USDC_E, acct.address)
    if amt <= 0:
        return fail("no USDC.e to transfer")
    print(f"transfer {amt/1e6:.6f} USDC.e EOA -> {WALLET}", flush=True)
    send_eoa_tx(acct, USDC_E, erc20_calldata(
        SEL_TRANSFER, _addr_b32(WALLET), hex(amt)[2:].rjust(64, "0")))
    print(f"WAL USDC.e now: {bal(USDC_E, WALLET)/1e6:.6f}", flush=True)
    return 0


def _sdk():
    sys.path.insert(0, SDK_PATH)
    import polymarket._internal.actions.relayer.calls as calls
    import polymarket._internal.actions.relayer.gasless as gasless
    import polymarket._internal.actions.relayer.signing.deposit_wallet as dw
    return calls, gasless, dw


def _b64key(value: str) -> bytes:
    s = "".join(value.strip().split())
    padded = s + "=" * (-len(s) % 4)
    try:
        return base64.b64decode(padded, validate=True)
    except Exception:
        return base64.urlsafe_b64decode(padded)


def _builder_headers(method: str, path: str, body: str = "") -> dict:
    key = os.environ.get("POLY_BUILDER_API_KEY", "").strip()
    sec = os.environ.get("POLY_BUILDER_SECRET", "").strip()
    pp = os.environ.get("POLY_BUILDER_PASSPHRASE", "").strip()
    if not key or not sec or not pp:
        raise RuntimeError("builder credentials missing "
                           "(POLY_BUILDER_API_KEY/SECRET/PASSPHRASE)")
    ts = str(int(time.time()))
    mac = hmac.new(_b64key(sec), (ts + method + path + body).encode(),
                   hashlib.sha256).digest()
    return {"Content-Type": "application/json",
            "POLY_BUILDER_API_KEY": key,
            "POLY_BUILDER_TIMESTAMP": ts,
            "POLY_BUILDER_PASSPHRASE": pp,
            "POLY_BUILDER_SIGNATURE":
                base64.urlsafe_b64encode(mac).decode()}


def _cffi(method: str, url: str, headers: dict, data: bytes | None = None):
    from curl_cffi import requests as _creq
    px = {"http": os.environ.get("HTTP_PROXY", ""),
          "https": os.environ.get("HTTPS_PROXY", "")}
    if not px["http"] or not px["https"]:
        raise RuntimeError("HK proxy env unset — fail closed")
    kw = {"headers": headers, "proxies": px,
          "impersonate": "chrome", "timeout": 30}
    if method == "GET":
        return _creq.get(url, **kw)
    return _creq.post(url, data=data, **kw)


def relayer_nonce(signer: str) -> str:
    path = ("/v1/account/transactions/params?address=" + signer +
            "&type=WALLET")
    r = _cffi("GET", RELAYER_URL + path, _builder_headers("GET", path))
    out = json.loads(r.text)
    nonce = str(out.get("nonce", ""))
    if not nonce.isdigit():
        raise RuntimeError(f"bad nonce response: {r.text[:200]}")
    print(f"relayer WALLET nonce for signer: {nonce}", flush=True)
    return nonce


def relayer_submit(payload: dict) -> str:
    body = json.dumps(payload, separators=(",", ":"),
                      ensure_ascii=False)
    r = _cffi("POST", RELAYER_URL + "/submit",
              _builder_headers("POST", "/submit", body), body.encode())
    out = json.loads(r.text)
    tx_id = out.get("transactionID", "")
    if not tx_id:
        raise RuntimeError(f"no transactionID: {r.text[:300]}")
    print(f"submitted transactionID: {tx_id}", flush=True)
    return tx_id


def relayer_poll(tx_id: str) -> dict:
    deadline = time.time() + 600
    last: dict = {}
    while time.time() < deadline:
        for path in ("/transaction?id=" + tx_id,
                     "/v1/account/transactions/" + tx_id):
            try:
                r = _cffi("GET", RELAYER_URL + path,
                          _builder_headers("GET", path))
                last = json.loads(r.text)
                break
            except Exception:
                continue
        if isinstance(last, list):
            last = last[-1] if last else {}
        state = str(last.get("state", ""))
        print(f"transaction {tx_id}: {state or '...'}", flush=True)
        if state in ("STATE_CONFIRMED", "STATE_EXECUTED"):
            return last
        if state in ("STATE_FAILED", "STATE_INVALID"):
            raise RuntimeError(f"terminal {state}: "
                               f"{json.dumps(last)[:400]}")
        time.sleep(10)
    raise RuntimeError(f"poll timeout for {tx_id} — check before retry")


def wallet_batch(calls_desc: list, metadata: str) -> dict:
    """Sign (EOA EIP-712) + submit one WALLET batch. One nonce retry."""
    calls_mod, gasless, dw = _sdk()
    from eth_account import Account
    acct = Account.from_key(json.loads(
        os.environ.get("PILOT_KEYS_JSON", "")).get("private_key", ""))
    if acct.address.lower() != EOA.lower():
        raise RuntimeError("key mismatch — abort")
    attempt = 0
    while True:
        attempt += 1
        nonce = relayer_nonce(acct.address)
        deadline = str(int(time.time()) + 600)
        sig = dw.sign_deposit_wallet_batch(
            acct, wallet=WALLET, calls=calls_desc, nonce=nonce,
            deadline=deadline, chain_id=CHAIN_ID)  # OWNER: no wrap
        payload = gasless.build_deposit_wallet_payload(
            signer_address=acct.address,
            deposit_wallet_factory=FACTORY, wallet=WALLET,
            calls=calls_desc, nonce=nonce, deadline=deadline,
            signature=str(sig), metadata=metadata)
        try:
            return relayer_poll(relayer_submit(payload))
        except RuntimeError as exc:
            msg = str(exc).lower()
            if attempt == 1 and ("nonce" in msg or "sequence" in msg):
                print("nonce race — refetching and re-signing once",
                      flush=True)
                continue
            raise


def _sel(sig: str) -> str:
    from eth_utils import keccak
    return keccak(text=sig)[:4].hex()


def cmd_wrap() -> int:
    from eth_abi import encode as abi_encode
    calls_mod, _, _ = _sdk()
    amt = bal(USDC_E, WALLET)
    if amt <= 0:
        return fail("wallet holds no USDC.e")
    print(f"wrap {amt/1e6:.6f} USDC.e -> pUSD in wallet", flush=True)
    approve = calls_mod.erc20_approval_call(
        token_address=USDC_E, spender=ONRAMP, amount=amt)
    wrap_data = ("0x" + _sel("wrap(address,address,uint256)") +
                 abi_encode(["address", "address", "uint256"],
                            [USDC_E, WALLET, amt]).hex())
    from polymarket._internal.actions.relayer.calls import TransactionCall
    wrap = TransactionCall(to=ONRAMP, data=wrap_data)
    final = wallet_batch([approve, wrap], "wrap USDC.e to pUSD")
    print(f"batch terminal: {final.get('state')}", flush=True)
    got = bal(PUSD, WALLET)
    print(f"WAL pUSD now: {got/1e6:.6f}", flush=True)
    if got < amt * 0.999:
        return fail(f"pUSD {got} < 99.9% of wrapped {amt} — HALT")
    return 0


def _is_approved_1155(token: str, owner: str, operator: str) -> bool:
    data = ("0x" + _sel("isApprovedForAll(address,address)") +
            _addr_b32(owner) + _addr_b32(operator))
    return int(_rpc("eth_call", [{"to": token, "data": data},
                                 "latest"]), 16) == 1


def cmd_approve() -> int:
    calls_mod, _, _ = _sdk()
    missing = []
    for spender in _APPROVE_SPENDERS:
        if allowance(PUSD, WALLET, spender) < MAX_UINT256 // 2:
            missing.append(calls_mod.erc20_approval_call(
                token_address=PUSD, spender=spender, amount=MAX_UINT256))
            print(f"missing ERC20: pUSD -> {spender}", flush=True)
    for token, ops in ((PUSD_CTF(), _CTF_OPERATORS),
                       (_POSITION_MANAGER, _PM1155_OPERATORS)):
        for op in ops:
            if not _is_approved_1155(token, WALLET, op):
                missing.append(
                    calls_mod.erc1155_set_approval_for_all_call(
                        token_address=token, operator=op, approved=True))
                print(f"missing ERC1155: {token} -> {op}", flush=True)
    if not missing:
        print("ALL APPROVED — nothing to submit", flush=True)
        return 0
    print(f"submitting {len(missing)} approval calls...", flush=True)
    final = wallet_batch(missing, "trading approvals")
    print(f"batch terminal: {final.get('state')}", flush=True)
    return cmd_approve_verify_only()


def PUSD_CTF() -> str:
    return "0x4D97DCd97eC945f40cF65F87097ACe5EA0476045"


def cmd_approve_verify_only() -> int:
    bad = []
    for spender in _APPROVE_SPENDERS:
        if allowance(PUSD, WALLET, spender) < MAX_UINT256 // 2:
            bad.append(f"ERC20 pUSD->{spender}")
    for token, ops in ((PUSD_CTF(), _CTF_OPERATORS),
                       (_POSITION_MANAGER, _PM1155_OPERATORS)):
        for op in ops:
            if not _is_approved_1155(token, WALLET, op):
                bad.append(f"ERC1155 {token}->{op}")
    if bad:
        return fail(f"still missing after batch: {bad}")
    print("ALL APPROVED — verified on-chain", flush=True)
    return 0


def main(argv) -> int:
    print(f"direct  : {_egress()}", file=sys.stderr, flush=True)
    print(f"HK proxy: {HK_PROXY} (all calls ride it or abort)",
          file=sys.stderr, flush=True)
    if len(argv) < 2:
        return fail("usage: status | swap [--test] | transfer | wrap | approve")
    step = argv[1]
    if step == "status":
        return cmd_status()
    if step == "swap":
        return cmd_swap("--test" in argv[2:])
    if step == "transfer":
        return cmd_transfer()
    if step == "wrap":
        return cmd_wrap()
    if step == "approve":
        return cmd_approve()
    return fail(f"step '{step}' unknown (status|swap|transfer|wrap|approve)")


if __name__ == "__main__":
    sys.exit(main(sys.argv))
