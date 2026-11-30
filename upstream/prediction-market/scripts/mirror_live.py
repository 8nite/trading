#!/usr/bin/env python3
"""Mirror-live replay: what would the Gate-5 pilot have made on paper fills?

Read-only. Replays paper TAKER fills through the live auto-pilot gates
(engine/live_exec.py::_auto_pilot) with simulated slot/cooldown state,
a calibrated FOK-kill model, and Gamma settlement. Paper ledger untouched.

  python3 scripts/mirror_live.py --fills /tmp/paper_mirror.json \
      --gamma-cache /tmp/mirror_gamma.json [--draws 500] [--kill-rate 0.183]

Outputs mirror P&L (mean +- sd over kill draws) per day + total, and the
gate-funnel (how many paper fills each live gate removes).
"""
import argparse
import datetime
import json
import os
import random
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine.config import config  # noqa: E402
from engine.live_exec import et_hour as _et_hour  # noqa: E402
from engine.live_exec import window_end_ts  # noqa: E402

HK_PROXY = "http://18.166.252.24:8888"
GAMMA = "https://gamma-api.polymarket.com"

# Live gates come from the same config object as the engine.
LIVE_SIZE = int(config.ENGINE_LIVE_MAX_SINGLE_ORDER_SHARES)
LIVE_MIN_NOTIONAL = float(config.ENGINE_LIVE_MIN_NOTIONAL_USD)
LIVE_MAX_PRICE = int(config.ENGINE_LIVE_TAKER_MAX_PRICE_CENTS)
LIVE_START_ET = int(config.ENGINE_LIVE_PILOT_START_ET)
LIVE_END_ET = int(config.ENGINE_LIVE_PILOT_END_ET)
LIVE_MAX_TAKER_PER_WINDOW = int(config.ENGINE_LIVE_MAX_TAKER_PER_WINDOW)
LIVE_CUTOFF_S = float(config.ENGINE_LIVE_TAKER_CUTOFF_S)
LIVE_SLOT_HOLD_MIN = int(config.ENGINE_LIVE_SLOT_HOLD_MIN)
LIVE_COOLDOWN_S = 900
LIVE_DAILY_CAP = float(config.ENGINE_LIVE_DAILY_NOTIONAL_CAP_USD)
LIVE_MAX_GROSS = float(config.ENGINE_LIVE_MAX_GROSS_USD)


def window_end(window_id):
    return window_end_ts(window_id)


def et_hour(ts):
    return _et_hour(ts)


def utc_day(ts):
    return datetime.datetime.fromtimestamp(
        ts, datetime.timezone.utc).strftime("%Y-%m-%d")


def _opener():
    px = os.environ.get("HTTP_PROXY", ""), os.environ.get("HTTPS_PROXY", "")
    if not px[0] or not px[1]:
        raise RuntimeError("HK proxy env unset — fail closed")
    return urllib.request.build_opener(urllib.request.ProxyHandler(
        {"http": px[0], "https": px[1]}))


def fetch_winner(wid, opener):
    import time as _time
    req = urllib.request.Request(
        f"{GAMMA}/events?slug={wid}",
        headers={"User-Agent": "mirror-live/1.0"})
    last_exc = None
    for attempt in range(4):
        try:
            with opener.open(req, timeout=25) as r:
                ev = json.loads(r.read().decode())
            break
        except Exception as exc:
            last_exc = exc
            if attempt < 3:
                _time.sleep(0.5 * (attempt + 1))
    else:
        print(f"gamma fetch failed for {wid}: {last_exc}", flush=True)
        return None
    m = (ev[0].get("markets") or [None])[0] if ev else None
    if not m or not m.get("closed"):
        return None
    oc, op = m["outcomes"], m["outcomePrices"]
    if isinstance(oc, str):
        oc = json.loads(oc)
    if isinstance(op, str):
        op = json.loads(op)
    ids = json.loads(m.get("clobTokenIds") or "[]")
    for i, o in enumerate(oc):
        if i < len(ids) and str(op[i]) == "1":
            return ids[i]
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fills", required=True)
    ap.add_argument("--gamma-cache", required=True)
    ap.add_argument("--draws", type=int, default=500)
    ap.add_argument("--kill-rate", type=float, default=13 / 71)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--save-accepted", default=None)
    ap.add_argument("--price-cap", type=int, default=LIVE_MAX_PRICE,
                    help="override taker price ceiling in cents (live: 40)")
    ap.add_argument("--with-exits", action="store_true",
                    help="mirror paper TRIM exits on held tokens "
                         "(sell at paper price, pro-rated fee; sells bypass "
                         "slot/hours/cap like live de-risking)")
    ap.add_argument("--tape", default=None,
                    help="optional tape dump JSON (array from "
                         "/api/engine/tape?limit=500 or engine_tape rows) "
                         "to bound confirm-step failures, which leave no "
                         "ledger row (open work 2026-10-25)")
    ap.add_argument("--debug-draws", type=int, default=0,
                    help="print per-draw components for the first N draws")
    ap.add_argument("--strict-size", action="store_true",
                    help="reject paper fills != pilot size instead of downsizing >= pilot to pilot")
    ap.add_argument("--parity", action="store_true",
                    help="unified parity mode: 5..15sh <=60c 24/7, 4 slots, "
                         "$25/window, $100 gross, $150/d, TRIM SELL exits, "
                         "exact Polymarket V2 fee 0.07*p*(1-p)*sh")
    a = ap.parse_args()
    cap = 60 if a.parity and a.price_cap == LIVE_MAX_PRICE else int(a.price_cap)
    max_shares = 15 if a.parity else LIVE_SIZE
    max_slots = 4 if a.parity else 1
    slot_hold_min = 1 if a.parity else LIVE_SLOT_HOLD_MIN
    window_usd_cap = 25.0 if a.parity else 200.0
    gross_cap = 100.0 if a.parity else LIVE_MAX_GROSS
    daily_cap = 150.0 if a.parity else LIVE_DAILY_CAP
    cutoff_s = 30.0 if a.parity else LIVE_CUTOFF_S
    start_et = 0 if a.parity else LIVE_START_ET
    end_et = 24 if a.parity else LIVE_END_ET
    with_exits = bool(a.with_exits or a.parity)
    print(f"price cap: {cap}c (parity={a.parity}, slots={max_slots}, "
          f"max_sh={max_shares}, gross=${gross_cap:.0f}, "
          f"daily=${daily_cap:.0f}, exits={with_exits})", flush=True)

    all_fills = json.load(open(a.fills))
    fills = [f for f in all_fills
             if f.get("kind") == "TAKER" and f.get("side") == "BUY"]
    fills.sort(key=lambda f: f["ts"])
    print(f"taker buys: {len(fills)}", flush=True)

    try:
        gamma = json.load(open(a.gamma_cache))
    except FileNotFoundError:
        gamma = {}

    def v2_fee(px_cents, shares):
        p = min(99.0, max(1.0, float(px_cents))) / 100.0
        return 0.07 * p * (1.0 - p) * float(shares)

    funnel = {"paper_taker_buys": len(fills)}
    cands = []
    per_window = {}
    for f in fills:
        wid = str(f["window_id"])
        price = float(f["price_cents"] or 0.0)
        size = int(f["size"] or 0)
        if a.parity:
            if size < 5:
                funnel["skip_size"] = funnel.get("skip_size", 0) + 1
                continue
            eff_size = min(size, max_shares)
        elif a.strict_size:
            if size != LIVE_SIZE:
                funnel["skip_size"] = funnel.get("skip_size", 0) + 1
                continue
            eff_size = LIVE_SIZE
        elif size < LIVE_SIZE:
            funnel["skip_size"] = funnel.get("skip_size", 0) + 1
            continue
        else:
            eff_size = LIVE_SIZE
        if price * eff_size / 100.0 < LIVE_MIN_NOTIONAL:
            funnel["skip_min_notional"] = funnel.get("skip_min_notional", 0) + 1
            continue
        if not (start_et <= et_hour(f["ts"]) < end_et):
            funnel["skip_off_hours"] = funnel.get("skip_off_hours", 0) + 1
            continue
        if price > cap:
            funnel["skip_over_cap"] = funnel.get("skip_over_cap", 0) + 1
            continue
        end = window_end(wid)
        if end is None or end - float(f["ts"]) < cutoff_s:
            funnel["skip_cutoff"] = funnel.get("skip_cutoff", 0) + 1
            continue
        n = per_window.get(wid, 0)
        if n >= LIVE_MAX_TAKER_PER_WINDOW:
            funnel["skip_per_window_cap"] = funnel.get("skip_per_window_cap", 0) + 1
            continue
        per_window[wid] = n + 1
        fc = dict(f)
        fc["_eff_size"] = eff_size
        cands.append(fc)
    funnel["pass_static_gates"] = len(cands)
    print(json.dumps(funnel, indent=1), flush=True)

    # Tape-bound confirm failures (read-only): confirm-step failures leave
    # no ledger row (tape auto_skip notes only). Bound their rate so MC
    # tails are not trusted blindly. ponytail: report-only, never adjusts
    # kill_rate automatically; re-tune kill_rate explicitly when bound moves.
    if a.tape:
        try:
            tape = json.load(open(a.tape))
            if isinstance(tape, dict):
                tape = tape.get("events", tape.get("tape", []))
            skips = [e for e in tape
                     if str(e.get("kind") or "") == "auto_skip"]
            by_reason = {}
            confirm = 0
            for e in tape:
                if str(e.get("kind") or "") != "auto_skip":
                    continue
                reason = (e.get("reason") or e.get("text") or "")
                if not reason and e.get("meta_json"):
                    try:
                        reason = str(json.loads(e["meta_json"]).get("reason", ""))
                    except (ValueError, TypeError, AttributeError):
                        reason = ""
                key = str(reason)[:60]
                by_reason[key] = by_reason.get(key, 0) + 1
                if "confirm:" in str(reason):
                    confirm += 1
            base = max(len(fills), 1)
            print(json.dumps({
                "tape_events": len(tape),
                "tape_auto_skip": len(skips),
                "tape_confirm_fail": confirm,
                "tape_confirm_rate_vs_takers": round(confirm / base, 4),
                "tape_top_reasons": dict(sorted(
                    by_reason.items(), key=lambda kv: -kv[1])[:10]),
            }, indent=1), flush=True)
            if confirm / base > 0.01:
                print("WARN: confirm-fail rate >1% of takers — "
                      "kill-rate MC may understate venue friction",
                      flush=True)
        except FileNotFoundError:
            print(f"tape file not found: {a.tape}", flush=True)
        except (ValueError, OSError) as exc:
            print(f"tape read failed: {exc}", flush=True)

    # Paper TRIM exits (SELL kind=TRIM with token_id). Mirror piggybacks
    # paper's exit decisions exactly like live piggybacks its entries, so
    # value-based trim bans are inherited automatically.
    sell_events = sorted(
        (f for f in all_fills if f.get("side") == "SELL"
         and str(f.get("kind") or "").upper() == "TRIM" and f.get("token_id")),
        key=lambda f: float(f["ts"]))
    print(f"paper trim sells: {len(sell_events)}", flush=True)

    # Dynamic gates: slot (one window until end+hold) + cooldown + daily cap.
    # Kills are drawn INLINE (seeded): a kill frees the slot + cools the
    # window down, exactly like the venue path in _auto_pilot — post-hoc
    # kill application would overstate slot blocking. Exits bypass slot /
    # hours / cap (de-risking must always be able to leave — fail-closed on
    # exits is backwards); exits take the same kill roll as entries.
    def run_pass(kill_rate, rng, use_exits):
        slots = {}  # wid -> free_at
        cooldown_until = {}
        day_spend = {}
        accepted = []
        pos = {}  # token -> [shares, cost_usd, wid]
        buy_cost = buy_fees = exit_pnl = 0.0
        dyn = {}
        events = [("b", f) for f in cands]
        if use_exits:
            events += [("s", f) for f in sell_events]
        events.sort(key=lambda e: float(e[1]["ts"]))
        for kind, f in events:
            ts = float(f["ts"])
            tok = str(f.get("token_id") or "")
            wid = str(f["window_id"])
            for k_w in [w_k for w_k, free_t in slots.items() if free_t <= ts]:
                del slots[k_w]
            if kind == "s":
                h = pos.get(tok)
                if not h or h[0] <= 0:
                    dyn["exit_no_position"] = dyn.get("exit_no_position", 0) + 1
                    continue
                n = min(h[0], int(f.get("size") or 0))
                if n < 5:
                    continue
                if rng.random() < kill_rate:
                    dyn["exit_kills"] = dyn.get("exit_kills", 0) + 1
                    continue
                px = float(f["price_cents"] or 0.0)
                basis = h[1] * (n / h[0])
                if a.parity:
                    fee = v2_fee(px, n)
                    gas = 0.0
                else:
                    fee = float(f.get("fee_usd") or 0) * (n / max(int(f.get("size") or 1), 1))
                    gas = float(f.get("gas_usd") or 0)
                exit_pnl += n * px / 100.0 - basis - fee - gas
                h[0] -= n
                h[1] -= basis
                if not any(v[2] == wid and v[0] > 0 for v in pos.values()):
                    slots.pop(wid, None)
                dyn["exits"] = dyn.get("exits", 0) + 1
                dyn["exit_shares"] = dyn.get("exit_shares", 0) + n
                continue
            end = window_end(wid)
            if ts < cooldown_until.get(wid, 0):
                dyn["skip_cooldown"] = dyn.get("skip_cooldown", 0) + 1
                continue
            if wid not in slots and len(slots) >= max_slots:
                dyn["skip_slot_busy"] = dyn.get("skip_slot_busy", 0) + 1
                continue
            eff_sh = int(f.get("_eff_size") or LIVE_SIZE)
            notion = float(f["price_cents"]) * eff_sh / 100.0
            day = utc_day(ts)
            if day_spend.get(day, 0.0) + notion > daily_cap:
                dyn["skip_daily_cap"] = dyn.get("skip_daily_cap", 0) + 1
                continue
            win_open = sum(v[1] for v in pos.values() if v[2] == wid and v[0] > 0 and v[2] in slots)
            if win_open + notion > window_usd_cap + 1e-9:
                dyn["skip_window_cap"] = dyn.get("skip_window_cap", 0) + 1
                continue
            open_gross = sum(v[1] for v in pos.values() if v[0] > 0 and v[2] in slots)
            if open_gross + notion > gross_cap + 1e-9:
                dyn["skip_gross_cap"] = dyn.get("skip_gross_cap", 0) + 1
                continue
            killed = rng.random() < kill_rate
            if killed:
                dyn["kills"] = dyn.get("kills", 0) + 1
                if not any(v[2] == wid and v[0] > 0 for v in pos.values()):
                    slots.pop(wid, None)
                cooldown_until[wid] = ts + LIVE_COOLDOWN_S
                continue
            day_spend[day] = day_spend.get(day, 0.0) + notion
            slots[wid] = max(slots.get(wid, 0.0), end + slot_hold_min * 60)
            accepted.append(f)
            buy_cost += notion
            if a.parity:
                buy_fees += v2_fee(f["price_cents"], eff_sh)
            else:
                buy_fees += float(f.get("fee_usd") or 0) + float(f.get("gas_usd") or 0)
            h = pos.get(tok)
            if h is None:
                pos[tok] = [eff_sh, notion, wid]
            else:
                h[0] += eff_sh
                h[1] += notion
        dyn["mirror_accepted"] = len(accepted)
        return accepted, dyn, exit_pnl, pos, buy_cost, buy_fees

    rng0 = random.Random(a.seed)
    accepted, dyn, exit0, pos0, bc0, bf0 = run_pass(0.0, rng0, with_exits)
    print(json.dumps(dyn, indent=1), flush=True)

    need = sorted({str(f["window_id"]) for f in accepted
                   if str(f["window_id"]) not in gamma})
    print(f"gamma fetch: {len(need)} windows", flush=True)
    opener = _opener()
    with ThreadPoolExecutor(4) as ex:
        for wid, tok in ex.map(lambda w: (w, fetch_winner(w, opener)), need):
            if tok:
                gamma[wid] = tok
    json.dump(gamma, open(a.gamma_cache, "w"), indent=1)

    def _wid_of(token, buys):
        for f in buys:
            if str(f.get("token_id") or "") == str(token):
                return str(f["window_id"])
        return None

    settled = [f for f in accepted if str(f["window_id"]) in gamma]
    print(f"settled: {len(settled)}/{len(accepted)}", flush=True)
    if not with_exits:
        cost = bc0
        fees = bf0
        won_shares = sum(int(f.get("_eff_size") or LIVE_SIZE) for f in settled
                         if str(f.get("token_id") or "") == gamma[str(f["window_id"])])
        print(f"mirror cost=${cost:.2f} fees+gas=${fees:.2f} "
              f"won_shares={won_shares} redemption=${won_shares * 1.0:.2f}",
              flush=True)
        nokill = won_shares * 1.0 - cost - fees
        print(f"mirror no-kill realized=${nokill:.2f}", flush=True)
    else:
        rem = {t: h for t, h in pos0.items() if h[0] > 0}
        rem_cost = sum(h[1] for h in rem.values())
        rw = sum(h[0] for t, h in rem.items()
                 if gamma.get(h[2]) is not None
                 and str(t) == gamma[h[2]])
        print(f"mirror buys cost=${bc0:.2f} fees+gas=${bf0:.2f} "
              f"exits realized=${exit0:.2f} "
              f"remaining won_shares={rw} redemption=${rw * 1.0:.2f} "
              f"remaining cost=${rem_cost:.2f}",
              flush=True)
        print(f"mirror no-kill realized=${exit0 + rw * 1.0 - rem_cost - bf0:.2f}",
              flush=True)

    # FOK-kill Monte Carlo: full pass per draw (acceptance varies with kills).
    # Two phases: draws first (kill paths admit different windows per draw),
    # then one Gamma fetch over the union, then settle. Settling against an
    # incomplete Gamma would count costs without redemptions.
    draws = []
    union_windows = set()
    for d in range(a.draws):
        rng = random.Random(a.seed * 100003 + d)
        acc, dd, xpnl, ppos, bcc, bff = run_pass(a.kill_rate, rng, with_exits)
        draws.append((acc, dd, xpnl, ppos, bcc, bff))
        union_windows.update(str(f["window_id"]) for f in acc)
    need = sorted(w for w in union_windows if w not in gamma)
    print(f"gamma fetch over draw union: {len(need)} windows", flush=True)
    with ThreadPoolExecutor(4) as ex:
        for wid, tok in ex.map(lambda w: (w, fetch_winner(w, opener)), need):
            if tok:
                gamma[wid] = tok
    json.dump(gamma, open(a.gamma_cache, "w"), indent=1)
    res = []
    evps = []  # per-draw EV per share (all-in pnl / bought shares)
    acc_n = []
    for i, (acc, dd, xpnl, ppos, bcc, bff) in enumerate(draws):
        sh = sum(int(f.get("_eff_size") or LIVE_SIZE) for f in acc)
        rem_won = rem_cost = 0.0  # exits branch overwrites
        if not with_exits:
            sc = [f for f in acc if str(f["window_id"]) in gamma]
            pnl = 0.0
            for f in sc:
                eff_sh = int(f.get("_eff_size") or LIVE_SIZE)
                c = float(f["price_cents"]) * eff_sh / 100.0
                fe = (v2_fee(f["price_cents"], eff_sh) if a.parity
                      else float(f.get("fee_usd") or 0) + float(f.get("gas_usd") or 0))
                w = eff_sh * 1.0 if (
                    str(f.get("token_id") or "") == gamma[str(f["window_id"])]) else 0.0
                pnl += w - c - fe
        else:
            rem_won = 0.0
            rem_cost = 0.0
            for t, h in ppos.items():
                if h[0] <= 0:
                    continue
                w = h[2]
                if w not in gamma:
                    continue
                rem_cost += h[1]
                if str(t) == gamma[w]:
                    rem_won += h[0]
            pnl = xpnl + rem_won * 1.0 - rem_cost - bff
        if a.debug_draws and i < a.debug_draws:
            ex = dd.get("exits", 0)
            print(f"  draw {i}: acc={len(acc)} buys=${bcc:.2f} "
                  f"exit_pnl=${xpnl:.2f} exits={ex} rem_won={rem_won:.0f} "
                  f"rem_cost=${rem_cost:.2f} pnl=${pnl:.2f}", flush=True)
        res.append(pnl)
        evps.append(pnl / sh if sh else 0.0)
        acc_n.append(len(acc))
    res.sort()
    import statistics
    print(f"mirror with {a.kill_rate * 100:.1f}% FOK-kill x{a.draws}: "
          f"mean=${statistics.mean(res):.2f} "
          f"sd=${statistics.stdev(res) if len(res) > 1 else 0:.2f} "
          f"p5=${res[int(len(res) * 0.05)]:.2f} "
          f"p95=${res[int(len(res) * 0.95)]:.2f}", flush=True)
    import statistics as _st
    print(f"accepted/draw: mean={_st.mean(acc_n):.0f} "
          f"min={min(acc_n)} max={max(acc_n)}", flush=True)
    evps.sort()
    print(f"EV/share: mean={_st.mean(evps) * 100:.2f}c "
          f"p2.5 (lower 95% CI)={evps[int(len(evps) * 0.025)] * 100:.2f}c "
          f"median={evps[int(len(evps) * 0.5)] * 100:.2f}c", flush=True)
    accepted_nokill = accepted  # gate-faithful set for overlap checks

    by_day = {}
    for f in settled:
        by_day.setdefault(utc_day(float(f["ts"])), [0, 0])[0] += 1
    for f in settled:
        if str(f.get("token_id") or "") == gamma[str(f["window_id"])]:
            by_day[utc_day(float(f["ts"]))][1] += 1
    print("mirror bets won/total by day (UTC):", flush=True)
    day_pnl = {}
    for d in sorted(by_day):
        day_rows = [f for f in settled if utc_day(float(f["ts"])) == d]
        c = sum(float(f["price_cents"]) * int(f.get("_eff_size") or LIVE_SIZE) / 100.0
                for f in day_rows)
        fe = sum(
            (v2_fee(f["price_cents"], int(f.get("_eff_size") or LIVE_SIZE))
             if a.parity else float(f.get("fee_usd") or 0) + float(f.get("gas_usd") or 0))
            for f in day_rows)
        w = sum(int(f.get("_eff_size") or LIVE_SIZE) for f in day_rows
                if str(f.get("token_id") or "") == gamma[str(f["window_id"])])
        day_pnl[d] = round(w * 1.0 - c - fe, 2)
        print(f"  {d}: {by_day[d][1]}W/{by_day[d][0]} "
              f"no-kill pnl=${day_pnl[d]:.2f}", flush=True)
    if a.save_accepted:
        json.dump({"accepted": accepted_nokill, "day_pnl_no_kill": day_pnl,
                   "kill_rate": a.kill_rate, "seed": a.seed,
                   "gamma_cache": a.gamma_cache},
                  open(a.save_accepted, "w"), indent=1)
        print(f"saved accepted set -> {a.save_accepted}", flush=True)


if __name__ == "__main__":
    sys.exit(main())
