#!/usr/bin/env python3
"""HSI attribution analysis — the deep-analysis tool.

Answers "which lever is working?" by aggregating the journal across the axes
the attribution spine tags:

  * realized P&L by variant            (which config mix made/lost money)
  * skip counts by reason_code         (opportunity cost per gate/lever)
  * close counts + slippage by session (where fills go bad)
  * forced vs natural trade P&L        (does the [forced] path pay?)

Reads memory/trades/trades-*.jsonl. Run:
  uv run python scripts/analyze_attribution.py
  uv run python scripts/analyze_attribution.py --since 2026-07-01
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from datetime import date
from pathlib import Path

JOURNAL_DIR = Path(__file__).resolve().parents[1] / "memory" / "trades"


def _load(since: date | None = None) -> list[dict]:
    rows: list[dict] = []
    for path in sorted(JOURNAL_DIR.glob("trades-*.jsonl")):
        for line in path.read_text().splitlines():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if since:
                try:
                    if date.fromisoformat(str(r.get("date"))[:10]) < since:
                        continue
                except ValueError:
                    pass
            rows.append(r)
    return rows


def _variant_of(v) -> str:
    return str(v) if v else "pre_v07a"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", type=str, default=None,
                    help="ISO date; only include rows on/after this date")
    args = ap.parse_args()
    since = date.fromisoformat(args.since) if args.since else None

    rows = _load(since)

    opens: dict[str, dict] = {}        # code -> latest open row
    closes: list[dict] = []
    skips: list[dict] = []
    for r in rows:
        kind = r.get("kind", "trade")
        if kind == "skip":
            skips.append(r)
            continue
        if kind == "monitor":
            # Only broker-confirmed closes (status CLOSED). Provisional CLOSING
            # rows (order placed, fill unconfirmed) are excluded so realized
            # P&L isn't double-counted.
            if (r.get("action", "").startswith("CLOSE_")
                    and r.get("order_id") and r.get("status") == "CLOSED"):
                closes.append(r)
            continue
        # opening trade (kind == trade / default)
        if r.get("order_id") and r.get("status") == "SUBMITTED":
            opens[r["code"]] = r

    # ── Realized P&L by variant (attribute to the OPENING config) ─────────
    pnl_by_variant: dict[str, float] = defaultdict(float)
    count_by_variant: dict[str, list[int, int]] = defaultdict(lambda: [0, 0])  # [wins, losses]
    forced_pnl = {"forced": 0.0, "natural": 0.0}
    forced_cnt = {"forced": 0, "natural": 0}
    for c in closes:
        o = opens.get(c["code"])
        if not o:
            continue
        pnl = c.get("realized_pnl_hkd") or 0.0
        variant = _variant_of(o.get("variant"))
        pnl_by_variant[variant] += pnl
        if pnl > 0:
            count_by_variant[variant][0] += 1
        elif pnl < 0:
            count_by_variant[variant][1] += 1
        rat = str(o.get("rationale") or "")
        key = "forced" if "[forced]" in rat else "natural"
        forced_pnl[key] += pnl
        forced_cnt[key] += 1

    # ── Skips by reason (opportunity cost) ───────────────────────────────
    skip_by_reason: dict[str, int] = defaultdict(int)
    skip_conf: dict[str, list[float]] = defaultdict(list)
    skip_prob: dict[str, list[float]] = defaultdict(list)
    for s in skips:
        rc = str(s.get("reason_code") or "UNKNOWN")
        skip_by_reason[rc] += 1
        if s.get("confidence") is not None:
            skip_conf[rc].append(float(s["confidence"]))
        if s.get("final_prob") is not None:
            skip_prob[rc].append(float(s["final_prob"]))

    # ── Closes by session + slippage ─────────────────────────────────────
    session_cnt: dict[str, int] = defaultdict(int)
    session_slip: dict[str, list[float]] = defaultdict(list)
    action_cnt: dict[str, int] = defaultdict(int)
    for c in closes:
        session_cnt[str(c.get("close_session") or "unknown")] += 1
        action_cnt[str(c.get("action"))] += 1
        if c.get("slippage_vs_trigger") is not None:
            session_slip[str(c.get("close_session") or "unknown")].append(
                float(c["slippage_vs_trigger"])
            )

    # ── Report ───────────────────────────────────────────────────────────
    print("=" * 64)
    print("HSI Attribution Report")
    print(f"  rows: {len(rows)}  opens: {len(opens)}  closes: {len(closes)}  "
          f"skips: {len(skips)}" + (f"  since {since}" if since else "  all-time"))
    print("=" * 64)

    print("\n— Realized P&L by variant —")
    if not pnl_by_variant:
        print("  (no closed trades)")
    for v in sorted(pnl_by_variant, key=lambda k: pnl_by_variant[k], reverse=True):
        w, l = count_by_variant[v]
        tot = w + l
        wr = (w / tot * 100) if tot else 0
        print(f"  {v:14s} {pnl_by_variant[v]:+8.0f} HKD   "
              f"{tot} trades  (W{w} L{l}, win-rate {wr:.0f}%)")
    tot_pnl = sum(pnl_by_variant.values())
    print(f"  {'TOTAL':14s} {tot_pnl:+8.0f} HKD")

    print("\n— Forced vs natural entries —")
    for k in ("natural", "forced"):
        n = forced_cnt[k]
        if n:
            print(f"  {k:8s} {n} trades  {forced_pnl[k]:+8.0f} HKD  "
                  f"({forced_pnl[k]/n:+.0f} HKD/trade)")
        else:
            print(f"  {k:8s} {n} trades")

    print("\n— Skip reasons (opportunity cost) —")
    if not skip_by_reason:
        print("  (no skips recorded — spine not yet active in this range)")
    for rc, n in sorted(skip_by_reason.items(), key=lambda kv: -kv[1]):
        confs = skip_conf[rc]
        probs = skip_prob[rc]
        cavg = f"conf~{sum(confs)/len(confs):.2f}" if confs else ""
        pavg = f"prob~{sum(probs)/len(probs):.2f}" if probs else ""
        extra = "  ".join(x for x in (cavg, pavg) if x)
        print(f"  {rc:18s} {n:4d}  {extra}")

    print("\n— Closes by session —")
    for sess in ("pre_open", "morning", "lunch", "afternoon", "closing_auction",
                 "post_close", "aht", "weekend", "unknown"):
        n = session_cnt.get(sess, 0)
        if not n:
            continue
        slips = session_slip.get(sess, [])
        savg = f"avg slip {sum(slips)/len(slips):+.1%}" if slips else ""
        print(f"  {sess:16s} {n:3d}  {savg}")

    print("\n— Close actions —")
    for a, n in sorted(action_cnt.items(), key=lambda kv: -kv[1]):
        print(f"  {a:18s} {n}")

    print("\n" + "=" * 64)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
