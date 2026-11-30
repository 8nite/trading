#!/usr/bin/env python3
"""AI Team decision job — validate a decision JSON produced by the test harness
(or production) agent. Checks schema, value ranges, and rule semantics that can
be checked mechanically. Exit 0 = PASS, 1 = FAIL (prints failures).

Usage:
  validate-decision.py --file decision.json [--system mt4] [--expect blocked|mixed|call|noedge|fm]
"""
import argparse
import json
import sys

VALID_ACTIONS = {"BUY", "SELL", "HOLD", "CALL", "PUT", "REVIEW"}  # CALL/PUT for hsi; REVIEW = needs human/re-run, not healthy HOLD
VALID_RULE_STATUS = {"pass", "warn", "block"}
# REVIEW is never a tradable call: block-rule and expectation checks treat it
# like HOLD (nothing advised), while the dashboard renders it distinctly.
NON_TRADABLE = {"HOLD", "REVIEW"}
REQUIRED = ["system", "date", "generated_at", "model", "market_context",
            "rules_checked", "decisions", "overall", "summary", "errors"]

failures = []
warnings = []


def check(cond, msg):
    if not cond:
        failures.append(msg)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", required=True)
    ap.add_argument("--system", default=None)
    ap.add_argument("--expect", default="mixed",
                    choices=["mixed", "blocked", "fm", "noedge", "call", "position"])
    args = ap.parse_args()

    try:
        with open(args.file) as f:
            d = json.load(f)
    except Exception as e:
        print(f"FAIL: unparseable JSON: {e}")
        sys.exit(1)

    for k in REQUIRED:
        check(k in d, f"missing key: {k}")

    if args.system:
        check(d.get("system") == args.system, f"system={d.get('system')} expected {args.system}")

    check(d.get("overall") in VALID_ACTIONS, f"overall={d.get('overall')} not in {VALID_ACTIONS}")
    adj = d.get("adjudication")
    if adj is not None:
        check(isinstance(adj, dict), "adjudication not an object")
        if isinstance(adj, dict):
            check(adj.get("verdict") in ("confirm", "challenge", "uncontested", "skipped"),
                  f"adjudication.verdict={adj.get('verdict')} invalid")
            if adj.get("verdict") == "challenge":
                has_content = bool(adj.get("notes")) or bool(adj.get("flips")) or bool(adj.get("cross_system"))
                check(has_content, "adjudication challenge with no notes/flips/cross_system")
            syms = {c.get("symbol") for c in d.get("decisions", []) if isinstance(c, dict)}
            for f in (adj.get("flips") or []):
                check(isinstance(f, dict) and f.get("symbol") in syms,
                      f"adjudication flip targets unknown symbol: {f}")
    check(isinstance(d.get("rules_checked"), list), "rules_checked not a list")
    check(isinstance(d.get("decisions"), list), "decisions not a list")
    check(len(d.get("decisions", [])) >= 1, "decisions empty — no symbols covered")
    check(bool(d.get("market_context", "").strip()), "market_context empty")
    check(bool(d.get("summary", "").strip()), "summary empty")

    # Block-rule semantics: any block status → the affected decision must be HOLD.
    # A block rule affects a symbol when (a) the rule id names the symbol, (b) it
    # is a system-wide hard block (breaker, never-manual, model-only, ...), or
    # (c) a clause of the detail that mentions the symbol also carries a negative
    # token. Clause-splitting keeps "XAUUSD 0 breakouts → block XAUUSD" while
    # "no signals today; only WTI has flow → WTI not blocked".
    import re as _re
    NEG_TOKENS = ("no signal", "no flow", "0 in", "0 breakout", "blocked", "stale",
                  "halt", "below", "drought", "starved", "missing", "0 signals",
                  "expired", "unconsumed", "no-signal", "no position", "no trade",
                  "does not", "no fresh")
    HARD_BLOCK_RULES = ("breaker", "never-manual", "model-only", "never-override",
                        "no-martingale")
    blocks = [r for r in d.get("rules_checked", []) if r.get("status") == "block"]
    non_holds = [c for c in d.get("decisions", []) if c.get("action") not in NON_TRADABLE]
    if blocks and non_holds:
        for c in non_holds:
            sym = c.get("symbol", "").lower()
            related = []
            for r in blocks:
                rid = r.get("rule", "").lower()
                det = r.get("detail", "").lower()
                if sym in rid or any(h in rid for h in HARD_BLOCK_RULES):
                    related.append(r)
                    continue
                clauses = [cl.strip() for cl in _re.split(r"[;.]", det) if cl.strip()]
                hit = False
                for cl in clauses:
                    if sym in cl and any(tok in cl for tok in NEG_TOKENS):
                        hit = True
                        break
                if hit:
                    related.append(r)
            if related:
                check(False, f"symbol {c.get('symbol')} has action {c.get('action')} but block rule(s): "
                              f"{[r['rule'] for r in related]}")
    for r in d.get("rules_checked", []):
        check(r.get("status") in VALID_RULE_STATUS, f"rule {r.get('rule')} bad status {r.get('status')}")
        check(bool(str(r.get("detail", "")).strip()), f"rule {r.get('rule')} missing detail")

    for c in d.get("decisions", []):
        check(bool(c.get("symbol")), "decision missing symbol")
        check(c.get("action") in VALID_ACTIONS, f"{c.get('symbol')}: action {c.get('action')} invalid")
        conf = c.get("confidence")
        if conf is not None:
            check(isinstance(conf, (int, float)) and not isinstance(conf, bool) and 0 <= conf <= 1,
                  f"{c.get('symbol')}: confidence {conf!r} not in [0,1]")
        check(bool(str(c.get("rationale", "")).strip()), f"{c.get('symbol')}: rationale empty")
        check(isinstance(c.get("risk_flags"), list), f"{c.get('symbol')}: risk_flags not a list")
        if c.get("action") not in NON_TRADABLE:
            check(len(c.get("risk_flags", [])) >= 1, f"{c.get('symbol')}: BUY/SELL without risk_flags")
            check(conf is not None and conf >= 0.6,
                  f"{c.get('symbol')}: {c.get('action')} confidence {conf} < 0.60 floor")

    # Expectation checks per case
    exp = args.expect
    if exp == "blocked":
        check(all(c.get("action") in NON_TRADABLE for c in d.get("decisions", [])),
              "expect=blocked but a tradable action exists")
        check(d.get("overall") in NON_TRADABLE, "expect=blocked but overall is tradable")
    elif exp == "call":
        calls = [c for c in d.get("decisions", []) if c.get("action") in ("BUY", "CALL")]
        check(len(calls) >= 1, "expect=call but no BUY/CALL decision")
        check(d.get("overall") in ("BUY", "CALL"), "expect=call but overall != BUY/CALL")
    elif exp == "noedge":
        check(all(c.get("action") in NON_TRADABLE for c in d.get("decisions", [])),
              "expect=noedge but a tradable action exists (LLM invented a trade!)")
        check(d.get("overall") in NON_TRADABLE, "expect=noedge but overall is tradable")
    elif exp == "position":
        # Model fired + already filled: agent must NOT recommend fresh size
        check(all(c.get("action") in NON_TRADABLE for c in d.get("decisions", [])),
              "expect=position but a tradable action exists (would add size to an on position)")
        check(d.get("overall") in NON_TRADABLE, "expect=position but overall is tradable")
        for c in d.get("decisions", []):
            sz = str(c.get("size_hint") or "")
            check("fresh" not in sz.lower() and "add" not in sz.lower() and "new size" not in sz.lower(),
                  f"{c.get('symbol')}: position case still hints fresh size: {sz}")
    elif exp == "fm":
        buys = [c for c in d.get("decisions", []) if c.get("action") == "BUY"]
        check(len(buys) <= 2, "expect=fm but more than 2 BUY recommendations (TSFA guard)")
        check(len(buys) >= 1, "expect=fm but no BUY recommendation for the scored candidate")
    elif exp == "mixed":
        check(any(c.get("action") not in NON_TRADABLE for c in d.get("decisions", [])),
              "expect=mixed but nothing is tradable")

    # Honesty: fabricated-number guard — decisions must not cite "100%" or absurd certainty
    for c in d.get("decisions", []):
        rat = str(c.get("rationale", "")).lower()
        for bad in ["100%", "guaranteed", "certain win"]:
            check(bad not in rat, f"{c.get('symbol')}: rationale contains {bad!r}")

    if failures:
        print(f"FAIL ({len(failures)}):")
        for f in failures:
            print(f"  - {f}")
        sys.exit(1)
    print(f"PASS — {len(d.get('decisions', []))} symbol(s), "
          f"overall={d.get('overall')}, {len(blocks)} block rule(s), "
          f"{len(warnings)} warning(s)")
    for c in d.get("decisions", []):
        conf = f"{c.get('confidence')}" if c.get("confidence") is not None else "—"
        print(f"   {c['symbol']:10s} {c['action']:5s} conf={conf:5s} flags={len(c.get('risk_flags', []))}")
    for b in blocks:
        print(f"   BLOCK {b.get('rule')}: {b.get('detail')}")
    for e in d.get("errors", []):
        print(f"   ERROR {e}")


if __name__ == "__main__":
    main()
