#!/usr/bin/env python3
"""Fit LAYA_TEMP (single scalar) on backfilled (state, forward-return) pairs.

For each past weekday x symbol: reconstruct the laya-decide.py state as of
10:15 ET, score it with Laya now, label from forward 24h H1 return
(BUY/SELL/HOLD with a deadband). Grid-search T minimizing NLL where
scaled p_i = p_i^(1/T)/Z. Report only — applying is a separate step.

Caveat: labels treat the advisor as a predictor; the live mandate is
echo-flow. Use the fit ONLY as a sharpness correction, never as strategy.
"""
import datetime, json, sys, urllib.request

MT4_SYMBOLS = ["XAUUSD", "BTCUSD", "USDINDEX", "WTI", "SPX500"]
SIGNAL_API = "https://signal-api.nexvision.cc"
DEADBAND = 0.0025  # +-0.25% forward 24h -> HOLD
N_DAYS = 15
LAYA_PY = "/home/herbert/.venvs/laya/bin/python"


def api_get(url, key, timeout=30):
    req = urllib.request.Request(url, headers={"X-API-Key": key})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def main():
    skey = ""
    with open("/home/herbert/trading-dashboard/.env.local") as f:
        for line in f:
            if line.startswith("SIGNAL_API_KEY="):
                skey = line.strip().split("=", 1)[1].strip('"')
    sigs = api_get(f"{SIGNAL_API}/api/v1/signals/history?limit=500", skey)
    rows = [s for s in sigs.get("signals", [])
            if "test" not in str(s.get("source", ""))
            and "poll-test" not in str(s.get("source", ""))
            and "debug" not in str(s.get("source", ""))]
    closes = {}
    for sym in MT4_SYMBOLS:
        d = api_get(f"{SIGNAL_API}/api/v1/bars/history?symbol={sym}&timeframe=H1&limit=500", skey)
        closes[sym] = sorted(((b["open_time"], b["close"]) for b in d.get("bars", [])))

    def close_at(sym, when_iso, fwd_hours=0):
        target = when_iso
        best = None
        for ot, c in closes[sym]:
            if ot <= when_iso and (best is None or ot > best[0]):
                best = (ot, c)
        if fwd_hours:
            want = (datetime.datetime.fromisoformat(when_iso.replace("Z", "+00:00"))
                    + datetime.timedelta(hours=fwd_hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
            for ot, c in closes[sym]:
                if ot >= want:
                    return c, best[1] if best else None
            return None, best[1] if best else None
        return (best[1], None) if best else (None, None)

    # past N weekdays (ET), cutoff 14:15Z ~= 10:15 ET
    days, d = [], datetime.date.today() - datetime.timedelta(days=1)
    while len(days) < N_DAYS:
        if d.weekday() < 5:
            days.append(d.isoformat())
        d -= datetime.timedelta(days=1)

    samples = []
    for day in days:
        cutoff = f"{day}T14:15:00Z"
        for sym in MT4_SYMBOLS:
            c14 = a48 = 0
            latest_h = None
            for s in rows:
                if (s.get("symbol") or s.get("instrument")) != sym:
                    continue
                ts = str(s.get("signal_time", ""))
                if not ts or ts > cutoff:
                    continue
                age_h = (datetime.datetime.fromisoformat(cutoff.replace("Z", "+00:00"))
                         - datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))).total_seconds() / 3600
                if age_h <= 14 * 24:
                    c14 += 1
                    latest_h = age_h if latest_h is None or age_h < latest_h else latest_h
                if age_h <= 48:
                    a48 += 1
            c_now, _ = close_at(sym, cutoff)
            c_fwd, _ = close_at(sym, cutoff, 24)
            if c_now is None or c_fwd is None:
                continue
            ret = c_fwd / c_now - 1
            label = "BUY" if ret > DEADBAND else ("SELL" if ret < -DEADBAND else "HOLD")
            age_txt = f"latest {latest_h:.0f}h ago" if latest_h is not None else "no recent signal ts"
            state = (f"{sym}: {a48} active signals in 48h ({c14} in 14d, {age_txt}). Bars fresh. "
                     f"Open MT4 position: unknown. Circuit breaker: clear.")
            samples.append({"day": day, "sym": sym, "state": state, "label": label, "ret": round(ret, 4)})

    print(f"samples: {len(samples)} ({len(days)}d x {len(MT4_SYMBOLS)})", flush=True)
    with open("/tmp/laya-spike/refit_states.json", "w") as f:
        json.dump(samples, f)

    # score in one Router process
    import subprocess
    worker = ("import json,sys; from laya import Router; r=Router(); "
              "ss=json.load(open('/tmp/laya-spike/refit_states.json')); "
              "q={'type':'choice','instructions':'Which advisory action today?',"
              "'criteria':{'BUY':'strategy firing signals, no blocks','SELL':'avoid/flat bias','HOLD':'no signal flow, blocked, or below confidence'}}; "
              "out=[r.predict(s['state'],{'action':q})['answers']['action']['probabilities'] for s in ss]; "
              "print(json.dumps(out))")
    pr = subprocess.run([LAYA_PY, "-c", worker], capture_output=True, text=True, timeout=1500)
    if pr.returncode != 0:
        sys.exit(f"scoring failed: {pr.stderr[:500]}")
    for s, p in zip(samples, json.loads(pr.stdout)):
        s["probs"] = p

    # fit T on NLL
    import math
    def nll(T):
        tot = 0.0
        for s in samples:
            p = s["probs"]
            sc = {k: v ** (1 / T) for k, v in p.items()}
            z = sum(sc.values())
            tot += -math.log(max(sc[s["label"]] / z, 1e-12))
        return tot / len(samples)

    def ece(T, bins=10):
        tot, n = 0.0, len(samples)
        for s in samples:
            p = s["probs"]
            sc = {k: v ** (1 / T) for k, v in p.items()}
            z = sum(sc.values())
            pn = {k: v / z for k, v in sc.items()}
            top = max(pn, key=pn.get)
            tot += abs(pn[top] - (1.0 if top == s["label"] else 0.0))
        return tot / n

    grid = [round(0.3 + 0.05 * i, 2) for i in range(int((5.0 - 0.3) / 0.05) + 1)]
    best = min(grid, key=nll)
    base, lab = {}, {}
    for s in samples:
        t = max(s["probs"], key=s["probs"].get)
        base[t] = base.get(t, 0) + 1
        lab[s["label"]] = lab.get(s["label"], 0) + 1
    rep = {"n": len(samples), "days": days, "deadband": DEADBAND,
           "top1_dist": base, "label_dist": lab,
           "nll_T1": round(nll(1.0), 4), "ece_T1": round(ece(1.0), 4),
           "T_star": best, "nll_Tstar": round(nll(best), 4), "ece_Tstar": round(ece(best), 4),
           "samples": samples}
    out = "/home/herbert/financial-assistance/.ai-team/laya-refit.json"
    with open(out, "w") as f:
        json.dump(rep, f)
    print(json.dumps({k: v for k, v in rep.items() if k != "samples"}, indent=1))
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
