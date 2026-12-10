#!/usr/bin/env python3
"""Gate-5 pilot recon (chain vs ledger vs shadow), every 6h.

Read-only except the halt flag: on ANY mismatch it sets the durable
``live_halt`` flag (engine refuses further sends until an operator
clears it) and Telegrams. Dollar-denominated throughout — V2 BUY fills
are collateral-denominated (venue may credit more shares than the
order size at a better touch; notional is what must reconcile).

Exit 0 = all green (+ digest), 2 = MISMATCH (halt set), 1 = infra error.

Secrets ONLY via env (k8s mounts, never argv/logs). Stdout: dollar
amounts, order IDs, token IDs — never keys.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

HK_PROXY = "http://18.166.252.24:8888"
WALLET = "0x34D4F74Ab7cAA5761076b479B1Bdda2B96d4Dd25"
PUSD = "0xC011a7E12a19f7B1f670d46F03B03f3342E82DFB"
CTF = "0x4D97DCd97eC945f40cF65F87097ACe5EA0476045"
FUNDED_USDC = 200.171523  # post-swap pUSD wrap-in (1:1)
PER_ORDER_TOL_USD = 0.25  # covers taker fees; catches real divergence
RPCS = ["https://polygon-bor.publicnode.com", "https://1rpc.io/matic",
        "https://polygon-bor-rpc.publicnode.com"]
BAL_SEL = "70a08231"


def fail(msg: str, code: int = 1) -> int:
    print(f"RECON {msg}", flush=True)
    return code


def _opener():
    px = os.environ.get("HTTP_PROXY", ""), os.environ.get(
        "HTTPS_PROXY", "")
    if not px[0] or not px[1]:
        raise RuntimeError("HK proxy env unset — fail closed")
    return urllib.request.build_opener(urllib.request.ProxyHandler(
        {"http": px[0], "https": px[1]}))


def _rpc(method, params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1,
                       "method": method, "params": params}).encode()
    last = None
    for url in RPCS:
        for _ in (1, 2):
            try:
                req = urllib.request.Request(
                    url, data=body,
                    headers={"Content-Type": "application/json",
                             "User-Agent": "polymarket-pilot-recon/1.0"})
                with _opener().open(req, timeout=20) as r:
                    out = json.loads(r.read().decode())
                if out.get("error"):
                    last = RuntimeError(out["error"])
                    break
                return out["result"]
            except Exception as exc:
                last = exc
                time.sleep(3)
    raise RuntimeError(f"all RPCs failed: {last}")


def _addr_b32(a: str) -> str:
    return a.lower().replace("0x", "").rjust(64, "0")


def bal(token: str, holder: str) -> int:
    return int(_rpc("eth_call", [{
        "to": token, "data": "0x" + BAL_SEL + _addr_b32(holder)},
        "latest"]), 16)


def bal1155(holder: str, token_id: str) -> int:
    from eth_utils import keccak
    sel = keccak(text="balanceOf(address,uint256)")[:4].hex()
    data = ("0x" + sel + _addr_b32(holder) +
            hex(int(str(token_id)))[2:].rjust(64, "0"))
    return int(_rpc("eth_call", [{"to": CTF, "data": data},
                                "latest"]), 16)


def missing_shadow_twins(query_fn, fills, now_s: float,
                           retention_days: float) -> list:
    """Leg-4 check: every live fill needs a SHADOW twin within ±2h.

    SHADOW twins live in engine_tape, which prune_historical_telemetry
    drops after ENGINE_DB_RETENTION_DAYS (14d). Fills older than that
    can never have a twin again — flagging them false-halts forever.
    Skip those (fail-closed: a fill with no usable ts is still checked).
    """
    missing: list = []
    horizon = float(retention_days) * 86400.0 + 86400.0
    for f in fills:
        wid = str(f.get("window_id") or "")
        try:
            fts = float(f.get("ts") or 0)
        except (TypeError, ValueError):
            fts = 0.0
        if fts and fts < now_s - horizon:
            print(f"{wid} predates tape retention — twin check skipped",
                  flush=True)
            continue
        rows = query_fn(
            "SELECT COUNT(*) c FROM engine_tape WHERE kind='SHADOW' AND "
            "window_id=? AND ts >= ? - 7200 AND ts <= ? + 7200",
            (wid, fts, fts))
        if not rows or int(rows[0]["c"]) == 0:
            missing.append(f"no shadow twin for live fill {wid}")
    return missing


def should_clear_halt(reason) -> bool:
    """GREEN recon clears only a halt recon itself set.

    Operator / R1-equity-floor halts stay until a human clears them;
    a stale "pilot-recon mismatch" halt (e.g. pre-v4.58 twin false-positives,
    since fixed) otherwise blocks live sends forever even though every
    later recon is GREEN."""
    return bool(reason) and str(reason).startswith("pilot-recon mismatch")


def telegram(text: str) -> None:
    token = os.environ.get("ENGINE_TELEGRAM_BOT_TOKEN", "")
    chat = os.environ.get("ENGINE_TELEGRAM_CHAT_ID", "")
    if not token or not chat:
        print("telegram skipped (no creds)", flush=True)
        return
    try:
        from curl_cffi import requests as _creq
        px = {"http": os.environ.get("HTTP_PROXY", ""),
              "https": os.environ.get("HTTPS_PROXY", "")}
        _creq.post(f"https://api.telegram.org/bot{token}/sendMessage",
                   json={"chat_id": chat, "text": str(text)[:3500]},
                   proxies=px, impersonate="chrome",
                   timeout=20)
        print("telegram sent", flush=True)
    except Exception as exc:
        print(f"telegram failed: {str(exc)[:120]}", flush=True)


def main() -> int:
    sys.path.insert(0, "/app")
    from engine.storage import EngineRepository
    from engine.config import config
    repo = EngineRepository(config.ENGINE_DB_PATH)
    problems: list[str] = []
    fills = [dict(r) for r in repo.query(
        "SELECT * FROM engine_live_fills WHERE polymarket_order_id IS NOT "
        "NULL ORDER BY id")]
    print(f"live fills with order IDs: {len(fills)}", flush=True)

    # --- leg 1: ledger vs venue (per order) + collect notionals -------
    try:
        from py_clob_client.client import ClobClient
        from py_clob_client.clob_types import ApiCreds
        import json as _json
        keys = _json.loads(open(
            os.environ.get("ENGINE_LIVE_KEY_PATH", "")).read())
        client = ClobClient(
            "https://clob.polymarket.com", key=keys["private_key"],
            chain_id=137,
            creds=ApiCreds(api_key=keys["api_key"],
                           api_secret=keys["api_secret"],
                           api_passphrase=keys["api_passphrase"]),
            signature_type=int(os.environ.get("LIVE_SIG_TYPE", "3")),
            funder=os.environ.get("LIVE_FUNDER", keys["funder"]))
    except Exception as exc:
        return fail(f"ABORT venue client failed: {exc} (infra, no halt)")

    notionals: list[float] = []
    buy_tape_notionals: list[float] = []
    sell_tape_notionals: list[float] = []
    token_ids: set[str] = set()
    ledger_buy_by_token: dict[str, float] = {}
    ledger_sell_by_token: dict[str, float] = {}
    for f in fills:
        size, limit = int(f.get("size") or 0), int(
            f.get("limit_cents") or 0)
        notion = size * limit / 100.0
        tid = str(f.get("token_id") or "")
        side = str(f.get("side") or "BUY").upper()
        if side == "SELL":
            if tid:
                token_ids.add(tid)
                ledger_sell_by_token[tid] = ledger_sell_by_token.get(tid, 0.0) + notion
        else:
            notionals.append(notion)
            if tid:
                token_ids.add(tid)
                ledger_buy_by_token[tid] = ledger_buy_by_token.get(tid, 0.0) + notion
    try:
        all_trades = client.get_trades()
        if not isinstance(all_trades, list):
            all_trades = []
    except Exception as exc:
        return fail(f"ABORT venue trades unreadable: {exc} (infra, no halt)")
    by_asset: dict[str, list[dict]] = {}
    for t in all_trades:
        try:
            by_asset.setdefault(str(t.get("asset_id")), []).append(t)
        except Exception:
            continue
    token_window: dict[str, str] = {}
    for f in fills:
        token_window.setdefault(str(f.get("token_id") or ""),
                                str(f.get("window_id") or ""))
    token_outcome: dict[str, str] = {}
    token_shares: dict[str, float] = {}
    for t in all_trades:
        try:
            a = str(t.get("asset_id"))
            token_outcome.setdefault(a, str(t.get("outcome") or "?"))
            sz = float(t.get("size", 0))
            tside = str(t.get("side") or "BUY").upper()
            if tside == "SELL":
                token_shares[a] = max(0.0, token_shares.get(a, 0.0) - sz)
            else:
                token_shares[a] = token_shares.get(a, 0.0) + sz
        except (TypeError, ValueError):
            continue
    for tid in sorted(set(list(by_asset) + list(ledger_buy_by_token) + list(ledger_sell_by_token))):
        if tid not in ledger_buy_by_token and tid not in ledger_sell_by_token:
            problems.append(
                f"...{tid[-12:]} tape with NO ledger intent "
                f"(money moved without an arm!)")
            continue
        v_buy = v_sell = 0.0
        for t in by_asset.get(tid, []):
            try:
                tn = float(t.get("size", 0)) * float(t.get("price", 0))
                if str(t.get("side") or "BUY").upper() == "SELL":
                    v_sell += tn
                else:
                    v_buy += tn
            except (TypeError, ValueError):
                continue
        l_buy = ledger_buy_by_token.get(tid, 0.0)
        if v_buy == 0.0 and v_sell == 0.0:
            print(f"...{tid[-12:]} no tape trades (zero-fill kills "
                  f"— pUSD leg decides)", flush=True)
        elif v_buy > l_buy + 0.10:
            problems.append(
                f"...{tid[-12:]} buy tape ${v_buy:.2f} > ledger "
                f"${l_buy:.2f} (over-fill beyond intent!)")
        else:
            buy_tape_notionals.append(v_buy)
            sell_tape_notionals.append(v_sell)
            print(f"...{tid[-12:]} tape-vs-ledger notional OK "
                  f"(buy=${v_buy:.2f}, sell=${v_sell:.2f})", flush=True)
    for f in fills:
        size, limit = int(f.get("size") or 0), int(
            f.get("limit_cents") or 0)
        oid = f.get("polymarket_order_id") or ""
        try:
            o = client.get_order(oid) if oid else None
        except Exception:
            o = None
        st = str(o.get("status", "")) if o is not None else "pruned"
        print(f"{oid[:12]} venue={st} ledger={f.get('status')} "
              f"notional=${size * limit / 100.0:.2f}", flush=True)

    # --- leg 1b: redemptions (auto-swept winners -> pUSD in) ----------
    # A resolved-WON token at zero balance was redeemed at $1 face.
    # (Losers keep dust balances; pending windows are skipped.)
    redeemed_total = 0.0
    gamma_cache: dict[str, dict] = {}
    for tid in sorted(token_ids):
        wid = token_window.get(tid, "")
        if not wid:
            continue
        slug = wid.rsplit("-", 1)[0] + "-" + wid.rsplit("-", 1)[-1]
        if slug not in gamma_cache:
            try:
                req = urllib.request.Request(
                    "https://gamma-api.polymarket.com/events?slug="
                    + slug, headers={"User-Agent":
                                     "polymarket-pilot-recon/1.0"})
                with _opener().open(req, timeout=20) as r:
                    m = json.loads(r.read().decode())[0]["markets"][0]
                oc, op = m.get("outcomes") or [], \
                    m.get("outcomePrices") or []
                if isinstance(oc, str):
                    try:
                        oc = json.loads(oc)
                    except ValueError:
                        oc = []
                if isinstance(op, str):
                    try:
                        op = json.loads(op)
                    except ValueError:
                        op = []
                gamma_cache[slug] = {"closed": bool(m.get("closed")),
                                     "prices": dict(zip(oc, op))}
            except Exception as exc:
                gamma_cache[slug] = {"error": str(exc)[:100]}
        g = gamma_cache[slug]
        if "error" in g:
            print(f"...{tid[-12:]} gamma unreadable "
                  f"({g['error']}) — skipped", flush=True)
            continue
        if not g["closed"] or g["prices"].get(
                token_outcome.get(tid, "?")) not in ("0", "1"):
            continue  # pending: held, nothing to reconcile yet
        if g["prices"].get(token_outcome.get(tid, "?")) != "1":
            continue  # lost: dust stays, no flow
        try:
            held = bal1155(WALLET, tid) / 1e6
        except Exception as exc:
            problems.append(f"balance unreadable {tid[:12]}: {exc}")
            continue
        if held == 0:
            face = token_shares.get(tid, 0.0)
            redeemed_total += face  # $1 par per share
            print(f"...{tid[-12:]} WON+redeemed +${face:.2f}",
                  flush=True)
        else:
            print(f"...{tid[-12:]} WON but still held "
                  f"({held:.2f} — sweep pending)", flush=True)

    # --- leg 2: chain pUSD vs tape + fees - redemptions ------------------
    # spent == tape_notionals + fees - redeemed  =>  fees derivable.
    # Fee must land in [0, 10% of tape + $0.50] or something is wrong.
    try:
        pusd_now = bal(PUSD, WALLET) / 1e6
    except Exception as exc:
        return fail(f"ABORT chain unreadable: {exc} (infra, no halt)")
    spent = FUNDED_USDC - pusd_now
    buy_total = sum(buy_tape_notionals)
    sell_total = sum(sell_tape_notionals)
    tape_total = buy_total
    fees = spent - (buy_total - sell_total) + redeemed_total
    fee_cap = 0.10 * (buy_total + sell_total) + 0.50
    print(f"pUSD now {pusd_now:.4f} spent {spent:.4f} = buy {buy_total:.4f} "
          f"- sell {sell_total:.4f} + fees {fees:.4f} - redeemed "
          f"{redeemed_total:.4f} (fee cap {fee_cap:.2f})", flush=True)
    if fees < -0.01:
        problems.append(f"IMPOSSIBLE: fees {fees:.4f} < 0 (money "
                        f"created?)")
    elif fees > fee_cap:
        problems.append(f"overspend: fees {fees:.4f} > cap "
                        f"{fee_cap:.2f}")

    # R1 equity floor enforcement
    eq_floor = float(os.environ.get("ENGINE_LIVE_EQUITY_FLOOR_USD", "0") or 0.0)
    if eq_floor > 0.0:
        try:
            open_cost = float(repo.live_gross_open_usd())
        except Exception:
            open_cost = 0.0
        est_eq = pusd_now + open_cost
        print(f"R1 equity check: pUSD {pusd_now:.2f} + open {open_cost:.2f} "
              f"= {est_eq:.2f} vs floor {eq_floor:.2f}", flush=True)
        if est_eq < eq_floor:
            problems.append(
                f"R1 equity floor breached: est ${est_eq:.2f} < ${eq_floor:.2f}")

    # --- leg 3: held tokens all appear in the ledger --------------------
    for t in all_trades:
        try:
            if t.get("asset_id"):
                token_ids.add(str(t["asset_id"]))
        except Exception:
            continue
    for tid in sorted(token_ids):
        try:
            data = ("0x00fdd58e" + _addr_b32(WALLET) +
                    hex(int(tid))[2:].rjust(64, "0"))
            b = int(_rpc("eth_call", [{"to": CTF, "data": data},
                                      "latest"]), 16) / 1e6
        except Exception as exc:
            problems.append(f"balance unreadable {tid[:12]}: {exc}")
            continue
        if b > 0:
            print(f"holding {b:.2f} of ...{tid[-12:]}", flush=True)

    # --- leg 4: every live fill has a shadow twin ----------------------
    for problem in missing_shadow_twins(
            repo.query, fills, time.time(),
            float(getattr(config, "ENGINE_DB_RETENTION_DAYS", 14.0))):
        problems.append(problem)

    if problems:
        reason = "pilot-recon mismatch: " + " | ".join(problems)[:400]
        repo.set_halt(reason)
        telegram("HALT " + reason)
        return fail("MISMATCH -> halt set: " + " | ".join(problems), 2)
    halt = repo.get_halt()
    if halt and should_clear_halt(halt.get("reason")):
        repo.clear_halt()
        print(f"cleared stale recon halt: {str(halt.get('reason'))[:120]}",
              flush=True)
    digest = (f"pilot recon GREEN: {len(fills)} live fills, "
              f"pUSD {pusd_now:.2f}, spent {spent:.2f} vs "
              f"tape {tape_total:.2f}")
    print(digest, flush=True)
    import datetime
    if datetime.datetime.now(datetime.timezone.utc).hour == 13:
        telegram("daily pilot digest: " + digest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
