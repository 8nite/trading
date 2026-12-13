#!/usr/bin/env python3
"""Shadow spread evidence runner — read-only (2026-12-13).

Replays the two defined-risk constructions from the routing matrix
([[hsi-construction-routing-2026-12-13]]) over the trailing window via
sim_replay (BS pricing, pessimistic slippage, journal decisions):

  s2_spread   directional DEBIT vertical (buy 30d / sell 20d, 30-45 DTE)
  s4_ivsell   SELL credit put spread at IV pct >= 0.75, M3-winning legs
              (buy -0.10d / sell -0.20d; live defaults -0.20/-0.30 flip by seed)

Writes a summary JSON (/tmp/opencode/hsi_shadow_spreads.json) and appends one
row per run to data/shadow/spread_shadow_log.jsonl, so forward evidence
accumulates run over run instead of living only in pasted chat output.

Verdicts use the M4 promotion bar: a sleeve is a PROMOTE-CANDIDATE only if
every seed has PF > 1.3, net > 0, and n >= 24. Insufficient n stays
SHADOW-CONTINUE no matter how good the PF looks (the S4 n=7 trap).

ponytail: thin wrapper over sim_replay.run_simulation — settlement pricing
and exit rules are not re-implemented here. Re-run monthly; promote to a
paper sleeve only on a PROMOTE-CANDIDATE verdict.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "src"))

from sim_replay import run_simulation  # noqa: E402

PF_BAR = 1.3
MIN_N = 24
S4_LONG_DELTA = -0.10   # M3 winner (all-seed PF 8.4-11.2 at n=7-8; too small to promote)
S4_SHORT_DELTA = -0.20


# ─── Pure core (tested) ─────────────────────────────────────────────────────

def verdict_for_sleeve(pfs: list[float], ns: list[int], nets: list[float]) -> tuple[str, list[str]]:
    """M4 bar over per-seed (PF, n, net) triples."""
    reasons = []
    if min(ns) < MIN_N:
        reasons.append(f"min_seed_n={min(ns)} < {MIN_N} (sample too small to promote)")
        return "shadow_continue", reasons
    if all(p > PF_BAR for p in pfs) and all(x > 0 for x in nets):
        reasons.append(f"all seeds PF>={PF_BAR}, net>0, min_n>={MIN_N}")
        return "promote_candidate", reasons
    if min(pfs) <= PF_BAR:
        reasons.append(f"min_seed_pf={min(pfs):.2f} <= {PF_BAR} at n>={MIN_N} (evidence-backed fail)")
    if any(x <= 0 for x in nets):
        reasons.append("net<=0 on at least one seed")
    return "reject", reasons


def summarize(rows: list[dict]) -> dict:
    """rows: [{seed, sleeve, pf, n, net}] -> per-sleeve verdict summary."""
    out: dict[str, dict] = {}
    for r in rows:
        s = out.setdefault(r["sleeve"], {"pf_by_seed": {}, "n_by_seed": {}, "net_by_seed": {}})
        s["pf_by_seed"][str(r["seed"])] = r["pf"]
        s["n_by_seed"][str(r["seed"])] = r["n"]
        s["net_by_seed"][str(r["seed"])] = r["net"]
    for sleeve, s in out.items():
        verdict, reasons = verdict_for_sleeve(
            list(s["pf_by_seed"].values()), list(s["n_by_seed"].values()), list(s["net_by_seed"].values()))
        s["verdict"] = verdict
        s["reasons"] = reasons
    return out


# ─── Runner ─────────────────────────────────────────────────────────────────

def load_iv_proxy(path: Path) -> list[tuple[date, float]] | None:
    if not path.exists():
        return None
    series = []
    for line in open(path):
        try:
            r = json.loads(line)
            d = r.get("date") or r.get("ts", "")[:10]
            series.append((date.fromisoformat(str(d)), float(r["iv"])))
        except Exception:
            continue
    return series or None


def main() -> int:
    ap = argparse.ArgumentParser(description="Shadow spread evidence (read-only)")
    ap.add_argument("--period", type=int, default=365, help="replay window days (default 365 = 1y, M2/M3 basis)")
    ap.add_argument("--seeds", default="42,43,44", help="comma seed list (default 42,43,44)")
    ap.add_argument("--out", default="/tmp/opencode/hsi_shadow_spreads.json")
    ap.add_argument("--log", default=str(ROOT / "data" / "shadow" / "spread_shadow_log.jsonl"))
    args = ap.parse_args()

    seeds = [int(x) for x in args.seeds.split(",") if x.strip()]
    iv_override = load_iv_proxy(ROOT / "data" / "processed" / "iv_proxy_history.jsonl")

    rows: list[dict] = []
    window = None
    for seed in seeds:
        results, _n, start, end = run_simulation(
            period=args.period,
            no_s1=True,
            seed=seed,
            pessimistic_slippage=True,
            iv_series_override=iv_override,
            s4_long_delta=S4_LONG_DELTA,
            s4_short_delta=S4_SHORT_DELTA,
        )
        window = (str(start), str(end))
        for r in results:
            rows.append({
                "seed": seed, "sleeve": r.sleeve,
                "pf": round(r.profit_factor, 4) if r.profit_factor != float("inf") else 999.0,
                "n": len(r.trades), "net": round(r.net_pnl, 1),
                "win_rate": round(r.win_rate, 3),
            })
            print(f"seed={seed} {r.sleeve:10s} n={len(r.trades):3d} PF={r.profit_factor:7.2f} "
                  f"net={r.net_pnl:+9.1f}pts WR={r.win_rate:.0%}")

    summary = summarize(rows)
    payload = {
        "ran_at": datetime.now(timezone.utc).isoformat(),
        "period_days": args.period,
        "window": window,
        "seeds": seeds,
        "s4_deltas": {"long": S4_LONG_DELTA, "short": S4_SHORT_DELTA},
        "iv_source": "iv_proxy_history.jsonl" if iv_override else "iv_history.jsonl/realized-vol fallback",
        "rows": rows,
        "verdicts": summary,
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=1))

    log_path = Path(args.log)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a") as f:
        f.write(json.dumps(payload) + "\n")

    print(f"\nwindow={window}  out={out_path}  log={log_path}")
    for sleeve, s in sorted(summary.items()):
        print(f"{sleeve:10s} verdict={s['verdict']:18s} {' | '.join(s['reasons'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
