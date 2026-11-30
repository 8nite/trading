#!/usr/bin/env python3
"""Laya-backed AI-team decision job (SHADOW, mt4 first).

Split: code builds deterministic per-symbol state + enforces block rules,
Laya scores one `choice` question per non-blocked symbol, code maps probs to
the §output schema from decision-rules.md. LLM contributes narrative only
(via the existing muse-spark job) — never numbers.

Default is dry-run: writes the decision JSON + memory file, posts nothing.
Pass --post to ingest as a shadow row (model tag keeps it out of the live path).

Usage:
  laya-decide.py --system mt4 --state-dir ~/.ai-team --out /tmp/decision-mt4-laya.json
"""
import argparse, datetime, json, os, sys, urllib.request

MT4_SYMBOLS = ["XAUUSD", "BTCUSD", "USDINDEX", "WTI", "SPX500"]
MT4_CONF_FLOOR = 0.60
SIGNAL_API = "https://signal-api.nexvision.cc"
LAYA_PY = os.environ.get("LAYA_PY", "/home/herbert/.venvs/laya/bin/python")  # stable venv (torch via system site-packages)


def load(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default if default is not None else {"error": "unreachable"}


def api_get(url, key, timeout=15):
    req = urllib.request.Request(url, headers={"X-API-Key": key})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def recent_signals(skey):
    """Non-test published signals: 14d counts, latest age, 48h-active counts,
    unacked-expired counts (ack-discipline). (None, reason) on failure."""
    if not skey:
        return None, "no SIGNAL_API_KEY"
    try:
        d = api_get(f"{SIGNAL_API}/api/v1/signals/history?limit=500", skey)
    except Exception as e:
        return None, f"signals/history unreachable: {e}"
    rows = d.get("signals", d if isinstance(d, list) else [])
    counts, latest, active, unacked = {}, {}, {}, {}
    now = datetime.datetime.now(datetime.timezone.utc)
    for s in rows:
        src = str(s.get("source", ""))
        if "test" in src or "poll-test" in src or "debug" in src:
            continue
        sym = s.get("symbol") or s.get("instrument")
        if sym not in MT4_SYMBOLS:
            continue
        ts = str(s.get("signal_time") or s.get("created_at") or s.get("ts") or "")
        try:
            t = datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))
        except ValueError:
            continue
        age_h = (now - t).total_seconds() / 3600
        if age_h <= 14 * 24:
            counts[sym] = counts.get(sym, 0) + 1
            if sym not in latest or age_h < latest[sym][1]:
                latest[sym] = (ts, age_h)
        if age_h <= 48:
            active[sym] = active.get(sym, 0) + 1
        if (s.get("status") == "EXPIRED" and not s.get("acknowledged_by")
                and (now - datetime.datetime.fromisoformat(
                    str(s.get("expires_at", ts)).replace("Z", "+00:00"))).total_seconds() / 3600 > 2):
            unacked[sym] = unacked.get(sym, 0) + 1
    return {"counts": counts, "latest": latest, "active": active, "unacked": unacked}, ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--system", default="mt4", choices=["mt4"])
    ap.add_argument("--state-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--post", action="store_true")
    ap.add_argument("--dashboard", default=os.environ.get("DASHBOARD_URL", "https://trading-dashboard.nexvision.cc"))
    ap.add_argument("--api-key", default=os.environ.get("INGEST_API_KEY", ""))
    ap.add_argument("--model-tag", default="laya-shadow")
    a = ap.parse_args()
    sd = a.state_dir
    today = datetime.date.today().isoformat()
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    health = load(f"{sd}/precheck-mt4-health.json")
    exposure = load(f"{sd}/precheck-mt4-exposure.json")
    actions = load(f"{sd}/precheck-mt4-actions.json", {"items": []})
    skey = ""
    try:
        with open("/home/herbert/trading-dashboard/.env.local") as f:
            for line in f:
                if line.startswith("SIGNAL_API_KEY="):
                    skey = line.strip().split("=", 1)[1].strip('"')
    except OSError:
        pass

    # ── Rule gate (deterministic; mirrors decision-rules.md §mt4) ──
    rules, blocked, notes = [], {}, []
    mt4src = next((s for s in health.get("sources", []) if s.get("id") == "mt4"), {})
    det = mt4src.get("detail") or {}
    raw_stale = det.get("stale_symbols", [])
    stale = raw_stale if isinstance(raw_stale, list) else []
    breaker = any(i.get("id", "").startswith("mt4-breaker") or "circuit breaker" in str(i.get("title", "")).lower()
                  for i in actions.get("items", []))
    sig_data, sig_err = recent_signals(skey)
    sig_ok = sig_data is not None
    sig = sig_data if sig_ok else {"counts": {}, "latest": {}, "active": {}, "unacked": {}}
    sig_counts, sig_latest, sig_active, sig_unacked = (
        sig["counts"], sig["latest"], sig["active"], sig["unacked"])
    if sig_err:
        notes.append(sig_err)

    for sym in MT4_SYMBOLS:
        if breaker:
            blocked[sym] = ("mt4.breaker", "block", "breaker tripped -> HOLD")
        elif sym in stale:
            blocked[sym] = ("mt4.stale-bars", "block", f"{sym} in stale_symbols -> HOLD")
        elif not sig_ok:
            blocked[sym] = ("mt4.signal-backed", "block",
                            "signal feed unreachable (missing data = HOLD)")
        elif sig_active.get(sym, 0) == 0:
            blocked[sym] = ("mt4.signal-backed", "block",
                            f"0 active signals in 48h for {sym} (14d={sig_counts.get(sym, 0)}) -> HOLD")
        if sym in blocked:
            r, st, d = blocked[sym]
            rules.append({"rule": r, "status": st, "detail": d[:200]})
    if sig_ok:
        rules.append({"rule": "mt4.signal-backed", "status": "pass" if not blocked else "warn",
                      "detail": f"48h active: {sig_active}; 14d: {sig_counts}"[:200]})
        for sym, u in sig_unacked.items():
            rules.append({"rule": "mt4.ack-discipline", "status": "warn",
                          "detail": f"{sym}: {u} expired-unacked >2h"[:200]})
    rules.append({"rule": "mt4.stale-bars", "status": "pass" if not stale else "block",
                  "detail": f"stale_symbols={stale or 0}"[:200]})

    # ── Deterministic state per non-blocked symbol (numbers by code only) ──
    open_syms = set()
    for leg in exposure.get("legs", []) or exposure.get("openLegs", []) or []:
        if str(leg.get("system", "")).startswith("MT4") and leg.get("symbol"):
            open_syms.add(leg["symbol"])
    questions, order = {}, []
    for sym in MT4_SYMBOLS:
        if sym in blocked:
            continue
        n = (sig_counts or {}).get(sym, "?")
        a48 = (sig_active or {}).get(sym, "?")
        age = sig_latest.get(sym)
        age_txt = f"latest {age[1]:.0f}h ago" if age else "no recent signal ts"
        state = (f"{sym}: {a48} active signals in 48h ({n} in 14d, {age_txt}). Bars fresh. "
                 f"Open MT4 position: {'yes' if sym in open_syms else 'none'}. "
                 f"Circuit breaker: {'TRIPPED' if breaker else 'clear'}.")
        questions[sym] = {"type": "choice", "instructions": f"Which advisory action for {sym} today?",
                          "criteria": {"BUY": "strategy firing signals, no blocks",
                                       "SELL": "long-only system; SELL means avoid/flat bias",
                                       "HOLD": "no signal flow, blocked, or below confidence"}}
        order.append((sym, state))
    probs = {}
    if questions:
        import subprocess
        payload = {"states": [s for _, s in order], "questions": [questions[s] for s, _ in order]}
        code = ("import json,sys; from laya import Router; r=Router(); "
                "p=json.load(sys.stdin); "
                "out=[r.predict(st,{'action':q}) for st,q in zip(p['states'],p['questions'])]; "
                "print(json.dumps(out,default=str))")
        t0 = datetime.datetime.now()
        pr = subprocess.run([LAYA_PY, "-c", code], input=json.dumps(payload),
                            capture_output=True, text=True, timeout=1200)
        dt = (datetime.datetime.now() - t0).total_seconds()
        if pr.returncode != 0:
            print(f"laya failed: {pr.stderr[:800]}", file=sys.stderr)
            notes.append("laya scoring failed")
        else:
            for (sym, _), ans in zip(order, json.loads(pr.stdout)):
                probs[sym] = ans["answers"]["action"]["probabilities"]
            notes.append(f"laya {len(order)}q in {dt:.0f}s (CPU, warm incl load)")

    # ── Map probs -> schema ──
    decisions = []
    for sym in MT4_SYMBOLS:
        if sym in blocked:
            r, _, d = blocked[sym]
            decisions.append({"symbol": sym, "action": "HOLD", "confidence": None,
                              "size_hint": None, "rationale": d[:200],
                              "risk_flags": ["rule-blocked"]})
            continue
        p = probs.get(sym)
        if not p:
            decisions.append({"symbol": sym, "action": "HOLD", "confidence": None,
                              "size_hint": None, "rationale": "no laya score (missing data = HOLD)",
                              "risk_flags": ["no-score"]})
            continue
        top = max(p, key=p.get)
        conf = round(float(p[top]), 2)
        if top == "SELL":  # long-only: never recommend short
            decisions.append({"symbol": sym, "action": "HOLD", "confidence": None, "size_hint": None,
                              "rationale": f"laya P(SELL)={conf} but MT4 long-only -> HOLD",
                              "risk_flags": ["laya-sell-suppressed"]})
        elif top == "BUY" and conf >= MT4_CONF_FLOOR:
            decisions.append({"symbol": sym, "action": "BUY", "confidence": conf, "size_hint": None,
                              "rationale": f"laya P(BUY)={conf} on {sig_counts.get(sym,'?')} signals/14d",
                              "risk_flags": ["laya-unvalidated"]})
        else:
            decisions.append({"symbol": sym, "action": "HOLD", "confidence": None, "size_hint": None,
                              "rationale": f"laya top={top} P={conf} below floor {MT4_CONF_FLOOR} -> HOLD",
                              "risk_flags": ["below-floor"]})
        rules.append({"rule": "mt4.calibration", "status": "pass",
                      "detail": f"{sym}: P={p} (uncalibrated, shadow)"[:200]})
    overall = "BUY" if any(d["action"] == "BUY" for d in decisions) else "HOLD"
    for d in decisions:
        if d["symbol"] in sig_unacked and "ack-gap" not in d["risk_flags"]:
            d["risk_flags"].append("ack-gap")
    mem_path = f"/home/herbert/signal-algo-trade/memory/ai-team/decisions/{today}-laya-shadow.md"
    doc = {"system": "mt4", "date": today, "generated_at": now, "model": a.model_tag,
           "memory_path": mem_path,
           "market_context": "laya shadow: narrative by live muse-spark job; numbers below are code-quoted.",
           "rules_checked": rules, "decisions": decisions, "overall": overall,
           "summary": f"laya shadow: {overall} ({sum(d['action']=='BUY' for d in decisions)} BUY).",
           "errors": notes}
    with open(a.out, "w") as f:
        json.dump(doc, f, indent=2)
    mem = (f"---\ndate_modified: {today}\ntags: [ai-team, laya-shadow]\nstatus: active\n---\n\n"
           f"# Laya shadow {today}\n\nBlock-gate: {blocked or 'none'}\n\n"
           + "".join(f"- {s}: HOLD ({blocked[s][2]})\n" for s in blocked)
           + "".join(f"- {s}: P={probs.get(s)} -> {[d for d in decisions if d['symbol']==s][0]['action']}\n"
                     for s in MT4_SYMBOLS if s not in blocked)
           + f"\nNotes: {notes}\n")
    os.makedirs(os.path.dirname(mem_path), exist_ok=True)
    with open(mem_path, "w") as f:
        f.write(mem)
    print(f"wrote {a.out} overall={overall}")

    if a.post:
        # BLOCKED: dashboard saveDecision() upserts by {system}|{date} — any POST
        # here would CLOBBER the live muse-spark row for today. Shadow stays
        # file-only until the ingest path carries a model-suffixed id.
        sys.exit("refusing --post: shadow rows would overwrite live ai_decisions "
                 "(same {system}|{date} id). File-only mode only.")


if __name__ == "__main__":
    main()
