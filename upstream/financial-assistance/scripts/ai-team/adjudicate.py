#!/usr/bin/env python3
"""AI Team — adjudicator merge (TradingAgents research-manager/risk-triad pattern).

Second opinion on a freshly written decision.json. Runs ONLY when the decision
has ≥1 tradable call; otherwise stamps `uncontested` deterministically (no LLM).

The critic (one cheap LLM call built by ai_adjudicate in ai-team-common.sh)
reads the decision + verified snapshot + today's other-system calls and may ONLY:
  (a) add risk flags,
  (b) cite MISSED binding block rules (flipped to HOLD here — rules beat opinion),
  (c) note cross-system conflicts (conflict alone NEVER forces HOLD).
It can never create or upgrade a tradable call. A failed/missing critic degrades
to `skipped`, never blocks emit.

Usage:
  adjudicate.py --system SYS --decision-file PATH [--state-dir DIR]
                [--dashboard URL] [--api-key KEY] [--critic-file PATH | --fetch-only]
"""
import argparse
import datetime
import json
import os
import sys
import urllib.request

TRADABLE = {"BUY", "SELL", "CALL", "PUT"}
VALID_VERDICTS = {"confirm", "challenge", "uncontested", "skipped"}


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_decision(path):
    with open(path) as f:
        d = json.load(f)
    if not isinstance(d, dict) or not isinstance(d.get("decisions"), list):
        raise ValueError("not a decision object")
    return d


def tradable_calls(d):
    return [c for c in d.get("decisions", [])
            if isinstance(c, dict) and str(c.get("action") or "").upper() in TRADABLE]


def stamp(d, verdict, notes=None, cross=None, flips=None, model=None):
    d["adjudication"] = {
        "verdict": verdict if verdict in VALID_VERDICTS else "skipped",
        "model": (model or os.environ.get("AI_MODEL") or
                  "opencode-go/muse-spark-1.3-contributor")[:120],
        "generated_at": now_iso(),
        "notes": [str(x)[:200] for x in (notes or [])][:3],
        "cross_system": [str(x)[:200] for x in (cross or [])][:3],
        "flips": flips or [],
    }
    return d


def atomic_write(path, d):
    tmp = path + ".adj-tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, indent=2)
    os.replace(tmp, path)


def fetch_cross_system(dashboard, api_key, system, date, state_dir):
    """Today's other-system tradable calls → also saved for the critic prompt."""
    out_path = os.path.join(state_dir, f"cross-{system}.json")
    calls = []
    try:
        url = f"{dashboard.rstrip('/')}/api/ai-team/decisions?days=2"
        req = urllib.request.Request(url, method="GET")
        req.add_header("X-API-Key", api_key or "")
        with urllib.request.urlopen(req, timeout=30) as resp:
            rows = json.load(resp).get("decisions") or []
        for r in rows:
            if not isinstance(r, dict) or r.get("system") == system:
                continue
            if str(r.get("date") or "")[:10] != date:
                continue
            for c in (r.get("decisions") or []):
                if not isinstance(c, dict):
                    continue
                if str(c.get("action") or "").upper() in TRADABLE:
                    calls.append({"system": r.get("system"), "symbol": c.get("symbol"),
                                  "action": str(c.get("action")).upper(),
                                  "confidence": c.get("confidence")})
        calls = calls[:10]
    except Exception as e:
        calls = [{"note": f"cross-system fetch failed: {e}"}]
    try:
        os.makedirs(state_dir, exist_ok=True)
        with open(out_path, "w") as f:
            json.dump({"date": date, "system": system, "calls": calls}, f, indent=2)
    except Exception:
        pass
    return calls


def merge_critic(d, critic):
    notes, cross, flips = [], [], []
    if not isinstance(critic, dict):
        return stamp(d, "skipped", notes=["critic output unparseable — merge skipped"])
    verdict = str(critic.get("verdict") or "").lower()
    if verdict not in ("confirm", "challenge"):
        return stamp(d, "skipped", notes=["critic verdict not confirm/challenge — merge skipped"])
    notes = [str(x)[:200] for x in (critic.get("notes") or [])][:3]
    cross = [str(x)[:200] for x in (critic.get("cross_system") or [])][:3]
    by_sym = {str(c.get("symbol") or "").upper(): c for c in d.get("decisions", [])
              if isinstance(c, dict)}
    for fb in (critic.get("missed_blocks") or [])[:5]:
        if not isinstance(fb, dict) or not fb.get("rule") or not fb.get("detail"):
            continue
        target = str(fb.get("symbol") or "overall").upper()
        rule = str(fb["rule"])[:120]
        detail = f"adjudicator: {str(fb['detail'])[:200]}"
        if target in ("OVERALL", "*", "ALL"):
            for c in tradable_calls(d):
                c["action"] = "HOLD"
                c.setdefault("risk_flags", []).insert(0, f"adjudicator missed-block: {rule}"[:120])
            d.setdefault("rules_checked", []).append(
                {"rule": rule, "status": "block", "detail": detail})
            flips.append({"symbol": "overall", "rule": rule})
        elif target in by_sym and str(by_sym[target].get("action") or "").upper() in TRADABLE:
            by_sym[target]["action"] = "HOLD"
            by_sym[target].setdefault("risk_flags", []).insert(
                0, f"adjudicator missed-block: {rule}"[:120])
            d.setdefault("rules_checked", []).append(
                {"rule": rule, "status": "block", "detail": f"{target}: {detail}"[:300]})
            flips.append({"symbol": by_sym[target].get("symbol"), "rule": rule})
    for sym, flags in ((critic.get("extra_risk_flags") or {}).items()
                       if isinstance(critic.get("extra_risk_flags"), dict) else []):
        c = by_sym.get(str(sym).upper())
        if c is None or not isinstance(flags, list):
            continue
        for fl in flags[:2]:
            c.setdefault("risk_flags", []).append(str(fl)[:120])
    # Consistency: overall tradable but nothing tradable left → HOLD.
    if (str(d.get("overall") or "").upper() in TRADABLE and not tradable_calls(d)):
        d["overall"] = "HOLD"
        notes.append("overall auto-HOLD: no tradable calls remain after adjudication")
    if verdict == "challenge" and not notes and not flips:
        notes.append("challenge with no actionable content — calls unchanged")
    return stamp(d, verdict, notes, cross, flips)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--system", required=True)
    ap.add_argument("--decision-file", required=True)
    ap.add_argument("--state-dir", default=os.environ.get(
        "AI_TEAM_STATE_DIR", "/home/herbert/financial-assistance/.ai-team"))
    ap.add_argument("--dashboard", default="https://trading-dashboard.nexvision.cc")
    ap.add_argument("--api-key", default=os.environ.get("INGEST_API_KEY", ""))
    ap.add_argument("--critic-file", default=None)
    ap.add_argument("--fetch-only", action="store_true")
    args = ap.parse_args()

    try:
        d = load_decision(args.decision_file)
    except Exception as e:
        print(f"[adjudicate] no valid decision ({e}) — emit will fall back")
        return 1
    date = str(d.get("date") or "")[:10]

    if args.fetch_only:
        fetch_cross_system(args.dashboard, args.api_key, args.system, date, args.state_dir)
        return 0

    if not tradable_calls(d):
        stamp(d, "uncontested", notes=["no tradable calls — nothing to challenge"])
        atomic_write(args.decision_file, d)
        print("[adjudicate] uncontested (no tradable calls)")
        return 0

    critic = None
    if args.critic_file and os.path.isfile(args.critic_file):
        try:
            with open(args.critic_file) as f:
                content = f.read().strip()
            if content.startswith("```"):
                content = content.split("\n", 1)[1]
                if content.rstrip().endswith("```"):
                    content = content.rstrip()[:-3]
            critic = json.loads(content)
        except Exception as e:
            print(f"[adjudicate] critic file unparseable ({e})")
    else:
        print("[adjudicate] no critic file")
    cross = fetch_cross_system(args.dashboard, args.api_key, args.system, date, args.state_dir)
    d = merge_critic(d, critic)
    if cross and isinstance(cross[0], dict) and "note" not in cross[0]:
        d["adjudication"]["cross_system"] = [
            f"{c.get('system')}:{c.get('symbol')} {c.get('action')}"[:200] for c in cross[:3]]
    atomic_write(args.decision_file, d)
    print(f"[adjudicate] verdict={d['adjudication']['verdict']} "
          f"flips={len(d['adjudication']['flips'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
