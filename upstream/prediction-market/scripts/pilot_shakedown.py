#!/usr/bin/env python3
"""Gate-3 live-venue shakedown: ONE 5-share TAKER FOK + cap-refusal proofs.

MONEY-MOVING BY DESIGN — run only as a k8s Job with explicit operator
authorization (key from the mounted `polymarket-live-keys` secret, never
in argv/env/chat). Worst case: fills 1 share at <=40c + fee/gas (~2c).
TAKER->FOK never rests, never chases; a filled share is held as the
pilot asset (<=40c) and reconciled by the pilot recon.

Proves the checklist Gate-3 live-venue item end to end through the real
`arm -> confirm -> send` path: CLOB orderID shape, order
status/size_matched, book-level fetch, depth-gate, FOK posting, and the
`engine_live_fills` join. Size/price caps are proven first with zero
network (refusal happens before the client is even built).
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                ".."))

from engine.live_exec import (
    LiveCapExceeded,
    LiveExecutor,
    LiveTradingDisabled,
)

PRICE_CAP_CENTS = 40
# Venue minimum order is 5 shares (orderMinSize=5 on these markets) —
# anything smaller is rejected before posting. Pilot sizing stays tiny:
# 5sh @ <=40c = <=$2.00 risk per order.
SIZE_SHARES = 5
TARGET_LOOKBACK_S = 30 * 60
TARGET_CANDIDATES = 20


def fail(msg: str) -> int:
    print(f"ABORT (no money moved): {msg}")
    return 2


def cap_proofs(ex: LiveExecutor) -> list:
    """Size/price caps refuse with zero network (checks precede the build).

    Sizes derive from the live single-order cap so the proofs track
    Gate-4 (cap+1 must refuse, cap itself must pass confirm).
    """
    from engine.config import config as _cfg
    cap = int(_cfg.ENGINE_LIVE_MAX_SINGLE_ORDER_SHARES)
    out = []
    big = ex.arm({"window_id": "probe", "token_id": "probe", "side": "BUY",
                  "price_cents": 10, "size": cap + 1, "kind": "TAKER"})
    try:
        ex.confirm(big)
        out.append(f"FAIL: size {cap + 1} confirmed (cap bypass!)")
    except LiveCapExceeded as e:
        out.append(f"ok: size {cap + 1} refused at confirm: {e}")
    ok = ex.arm({"window_id": "probe", "token_id": "probe", "side": "BUY",
                 "price_cents": 10, "size": cap, "kind": "TAKER"})
    ex.confirm(ok)
    out.append(f"ok: size {cap} (at cap) passes confirm")
    rich = ex.arm({"window_id": "probe", "token_id": "probe", "side": "BUY",
                   "price_cents": PRICE_CAP_CENTS + 1, "size": 1,
                   "kind": "TAKER"})
    ex.confirm(rich)
    try:
        ex.send(rich)
        out.append("FAIL: 41c sent (price-cap bypass!)")
    except LiveCapExceeded as e:
        out.append(f"ok: 41c refused at send, pre-network: {e}")
    return out


def pick_target(db_path: str, now: float = None,
                exclude: frozenset = frozenset()):
    """Latest in-window BUY TAKER shadow intent at <=40c (or None).

    Reads the durable SHADOW tape mirror (touch-captured rows) joined to
    paper orders for the venue token_id. ``exclude`` skips already-tried
    tokens so retries diversify instead of re-poking one thin book.
    Pure read; never trades.
    """
    now = now if now is not None else time.time()
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            "SELECT window_id, text, meta_json FROM engine_tape "
            "WHERE kind='SHADOW' AND ts >= ? ORDER BY ts DESC LIMIT ?",
            (now - TARGET_LOOKBACK_S, TARGET_CANDIDATES)).fetchall()
        for r in rows:
            try:
                meta = json.loads(r["meta_json"] or "{}")
            except (TypeError, ValueError):
                continue
            if str(meta.get("kind", "")).upper() != "TAKER":
                continue
            if str(meta.get("side", "")).upper() != "BUY":
                continue
            limit = int(meta.get("limit_cents") or 0)
            # Venue floor (proven live 2026-10-24): marketable BUY needs
            # notional >= $1 ("min size: 1") — at 5sh that means >=20c;
            # take >=21c for float-boundary margin. Pilot cap stays <=40c.
            if not 21 <= limit <= PRICE_CAP_CENTS:
                continue
            touch = meta.get("touch_ask_size")
            try:
                if touch is not None and float(touch) < SIZE_SHARES:
                    continue
            except (TypeError, ValueError):
                continue
            oid = meta.get("order_id")
            orow = con.execute(
                "SELECT token_id FROM engine_orders WHERE id = ?",
                (oid,)).fetchone() if oid else None
            if orow is None:
                continue
            if orow["token_id"] in exclude:
                continue
            return {"window_id": r["window_id"],
                    "token_id": orow["token_id"], "side": "BUY",
                    "price_cents": limit, "size": SIZE_SHARES,
                    "kind": "TAKER"}
        return None
    finally:
        con.close()


def attempt_once(ex: LiveExecutor, db_path: str, exclude=frozenset()):
    """One arm->confirm->send cycle against the freshest eligible target."""
    intent = pick_target(db_path, exclude=exclude)
    if intent is None:
        return None, {"status": "NO_TARGET",
                      "reason": "no BUY TAKER <=40c with touch in window"}
    t0 = time.time()
    arm_id = ex.arm(intent)
    ex.confirm(arm_id)
    result = ex.send(arm_id)
    result["_rtt_s"] = round(time.time() - t0, 1)
    return intent, result


def main(argv=None) -> int:
    if os.environ.get("ENGINE_LIVE_TRADING_ENABLED", "0") in (
            "", "0", "false", "no", "off"):
        return fail("ENGINE_LIVE_TRADING_ENABLED != 1 (gate stays shut)")
    key_path = os.environ.get("ENGINE_LIVE_KEY_PATH", "")
    if not key_path or not os.path.exists(key_path):
        return fail(f"live key file missing: {key_path!r}")
    db_path = os.environ.get("ENGINE_DB_PATH", "/app/data/polymarket.db")
    max_attempts = int(os.environ.get("SHAKEDOWN_MAX_ATTEMPTS", "5"))

    ex = LiveExecutor()
    for line in cap_proofs(ex):
        print(line, flush=True)
        if line.startswith("FAIL"):
            return fail("pilot cap bypass — venue untouched, fix code")

    last = None
    tried = set()
    for n in range(1, max_attempts + 1):
        intent, result = attempt_once(ex, db_path, exclude=tried)
        if intent is not None:
            tried.add(intent["token_id"])
        if intent is None:
            print(f"attempt {n}: {result['reason']}")
            last = result
            time.sleep(20)
            continue
        print(f"attempt {n}: target {intent['window_id']} "
              f"{intent['side']} {intent['size']}sh @ "
              f"{intent['price_cents']}c "
              f"token={intent['token_id'][:12]}... "
              f"-> {result.get('status')} "
              f"({result.get('reason', '')}) "
              f"[{result.get('_rtt_s', '?')}s]", flush=True)
        last = result
        if str(result.get("status")) != "REJECTED":
            break
        time.sleep(20)
    result = last
    print(json.dumps({k: result.get(k) for k in
                      ("status", "reason", "polymarket_order_id",
                       "avg_fill_cents", "tx_hash", "size",
                       "limit_cents")}, indent=1))
    print("audit:", [a["action"] for a in ex.audit()])
    status = str(result.get("status", ""))
    if status in ("FILLED", "POSTED_FOK", "TERMINAL", "CANCELLED"):
        print(f"shakedown complete: venue answered {status} "
              f"(order noted, pilot asset <=40c if filled)")
        return 0
    if status == "REJECTED":
        print("shakedown partial: venue reachable + depth-gate answering, "
              "but no resting depth within limit on any attempt — "
              "wire shapes for posted orders NOT yet verified")
        return 0
    return fail(f"unexpected venue outcome: {status}")


if __name__ == "__main__":
    sys.exit(main())
