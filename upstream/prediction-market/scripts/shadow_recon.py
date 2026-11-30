#!/usr/bin/env python3
"""Nightly Gate-2 shadow reconciliation (read-only).

Compares shadow intents (durable SHADOW tape events = what a live pilot
WOULD have sent) against paper outcomes (engine_orders + engine_fills):

* count / size of shadow intents by kind (TAKER / TRIM / HEDGE)
* paper outcome per intent: FILLED / OPEN / CANCELLED, fill price
* limit-vs-fill drift for filled takers (submitted limit vs executed level)
* paper REJECT rate in the same window (would-be live rejects under the
  depth gate are a subset of these — historical books aren't persisted,
  so the depth gate cannot be re-evaluated; this is reported as a limit)

Green bar (checklist Gate 2): shadow fill-rate >=90% of paper at pilot
sizes AND shadow P&L within 20% of paper over >=500 windows.

Pilot-size model (--pilot-size, default 1): stored touch sizes (written by
PaperBroker._mirror_shadow since the touch-capture fix; older rows lack
them) re-evaluate the depth gate at pilot size — pilot_size <= touch on
the traded side means the pilot order would have filled. Fee+gas drag is
projected per share: fees scale with notional, gas is per fill (constant),
so gas/share at pilot size = paper gas/share x (paper avg shares/fill).
A 1-share pilot pays ~7x the paper gas/share — the report flags it when
the projected drag exceeds the ~3.7c/share paper edge (equity audit).

Usage:
    python scripts/shadow_recon.py [--db polymarket.db] [--days 1]
        [--pilot-size 1]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time


def _rows(db: str, days: float):
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    since = time.time() - days * 86400.0
    tape = con.execute(
        "SELECT ts, window_id, text, meta_json FROM engine_tape "
        "WHERE kind='SHADOW' AND ts >= ? ORDER BY ts", (since,)).fetchall()
    orders = {r["id"]: dict(r) for r in con.execute(
        "SELECT id, window_id, token_id, side, price_cents, size, kind, "
        "status FROM engine_orders WHERE created_at >= ?", (since,))}
    fills = {}
    for r in con.execute(
            "SELECT order_id, price_cents, size, fee_usd, gas_usd, ts "
            "FROM engine_fills WHERE ts >= ?", (since,)):
        fills.setdefault(r["order_id"], []).append(dict(r))
    rejects = con.execute(
        "SELECT COUNT(*) FROM engine_tape "
        "WHERE kind='REJECT' AND ts >= ?", (since,)).fetchone()[0]
    con.close()
    return tape, orders, fills, rejects


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default="polymarket.db")
    ap.add_argument("--days", type=float, default=1.0)
    ap.add_argument("--pilot-size", type=float, default=5.0,
                    help="pilot order size in shares for depth re-evaluation")
    args = ap.parse_args(argv)

    tape, orders, fills, rejects = _rows(args.db, args.days)
    windows = {ev["window_id"] for ev in tape}
    print(f"shadow intents (last {args.days:g}d): {len(tape)} "
          f"over {len(windows)} windows  "
          f"paper REJECTs same window: {rejects}")
    if not tape:
        print("no SHADOW rows yet — engine has not submitted TAKER/TRIM/HEDGE "
              "since the shadow wire went live, or the tape mirror is lagging.")
        return 0

    by_kind: dict = {}
    for ev in tape:
        try:
            meta = json.loads(ev["meta_json"] or "{}")
        except (TypeError, ValueError):
            meta = {}
        oid = meta.get("order_id")
        order = orders.get(oid, {})
        kind = meta.get("kind") or order.get("kind") or "?"
        size = int(meta.get("size") or order.get("size") or 0)
        limit = meta.get("limit_cents", order.get("price_cents"))
        side = str(meta.get("side") or order.get("side") or "").upper()
        st = by_kind.setdefault(kind, {"n": 0, "size": 0, "filled": 0,
                                       "paper_reject": 0,
                                       "drift_sum": 0.0, "drift_n": 0,
                                       "pilot_ok": 0, "pilot_n": 0,
                                       "stale_n": 0,
                                       "fee_sum": 0.0, "gas_sum": 0.0,
                                       "fill_shares": 0})
        st["n"] += 1
        st["size"] += size
        # Pilot depth re-evaluation from stored touch (missing = pre-fix
        # row: fall back to the paper outcome, counted separately). Stale
        # books never count as fillable.
        is_stale = bool(meta.get("stale") is True)
        touch = meta.get("executable_shares")
        if touch is None:
            touch = (meta.get("touch_ask_size") if side == "BUY"
                     else meta.get("touch_bid_size"))
        if is_stale or touch is not None:
            try:
                st["pilot_n"] += 1
                if is_stale:
                    st["stale_n"] += 1
                elif touch is not None and float(touch) >= float(args.pilot_size):
                    st["pilot_ok"] += 1
            except (TypeError, ValueError):
                pass
        fl = fills.get(oid, [])
        if kind == "TAKER" and not order and not fl:
            st["paper_reject"] += 1
        if fl:
            st["filled"] += 1
            for f in fl:
                try:
                    st["fee_sum"] += float(f.get("fee_usd") or 0)
                    st["gas_sum"] += float(f.get("gas_usd") or 0)
                    st["fill_shares"] += int(f.get("size") or 0)
                except (TypeError, ValueError):
                    pass
            if limit is not None:
                try:
                    st["drift_sum"] += abs(float(fl[0]["price_cents"])
                                          - float(limit))
                    st["drift_n"] += 1
                except (TypeError, ValueError):
                    pass
    print(f"{'kind':<8}{'intents':>9}{'shares':>9}{'filled':>9}"
          f"{'fill%':>8}{'avg|drift|':>12}")
    for kind in sorted(by_kind):
        st = by_kind[kind]
        fill_pct = 100.0 * st["filled"] / st["n"] if st["n"] else 0.0
        drift = (st["drift_sum"] / st["drift_n"]) if st["drift_n"] else float("nan")
        print(f"{kind:<8}{st['n']:>9}{st['size']:>9}{st['filled']:>9}"
              f"{fill_pct:>7.1f}%{drift:>12.2f}")
    for kind in sorted(by_kind):
        st = by_kind[kind]
        if st["paper_reject"]:
            print(f"paper rejects {kind}: {st['paper_reject']} valid intents "
                  "with no order/fill")
    # Pilot-size verdict per kind.
    for kind in sorted(by_kind):
        st = by_kind[kind]
        if not st["pilot_n"]:
            print(f"pilot@{args.pilot_size:g} {kind}: no touch rows yet "
                  f"(pre-fix intents) — depth re-evaluation pending.")
            continue
        rate = 100.0 * st["pilot_ok"] / st["pilot_n"]
        print(f"pilot@{args.pilot_size:g} {kind}: {st['pilot_ok']}/"
              f"{st['pilot_n']} would fill ({rate:.1f}%) at "
              f"{args.pilot_size:g}sh vs touch")
    # Fee+gas drag projection: gas is per fill, so shrinking to pilot
    # size multiplies gas/share by (paper shares/fill).
    for kind in sorted(by_kind):
        st = by_kind[kind]
        if not st["fill_shares"] or not st["filled"]:
            continue
        fee_c = 100.0 * st["fee_sum"] / st["fill_shares"]
        gas_c = 100.0 * st["gas_sum"] / st["fill_shares"]
        avg_fill = st["fill_shares"] / st["filled"]
        pilot_gas_c = gas_c * avg_fill / float(args.pilot_size)
        flag = "  <-- EXCEEDS ~3.7c paper edge" \
            if pilot_gas_c > 3.7 else ""
        print(f"cost/share {kind}: paper fee {fee_c:.2f}c + gas {gas_c:.2f}c "
              f"(avg {avg_fill:.1f}sh/fill) -> pilot@{args.pilot_size:g} "
              f"gas ~{pilot_gas_c:.2f}c/share{flag}")
    print("note: cumulative-depth rows re-evaluate the FOK gate exactly at "
          "pilot size; legacy rows fall back to touch depth.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
