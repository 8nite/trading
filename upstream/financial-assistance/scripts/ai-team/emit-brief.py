#!/usr/bin/env python3
"""AI Team — validate a brief OR decision JSON produced by the AI agents and POST
it to the dashboard ingest API (/api/ingest/brief or /api/ingest/decision). If
the agent's JSON is missing or invalid, build a deterministic fallback so the
dashboard always shows an entry for the day.

Usage:
  emit-brief.py --system mt4 --phase "" --brief-file /path/brief.json \
      --dashboard https://trading-dashboard.nexvision.cc --api-key KEY
  emit-brief.py --system mt4 --kind decision --brief-file /path/decision.json \
      --dashboard https://trading-dashboard.nexvision.cc --api-key KEY
"""
import argparse
import datetime
import json
import os
import sys
import urllib.request

# Add algo-trading root to path for llm_io imports (structured-output ladder)
_ALGO_TRADING_ROOT = "/home/herbert/financial-assistance/algo-trading"
if _ALGO_TRADING_ROOT not in sys.path:
    sys.path.insert(0, _ALGO_TRADING_ROOT)

VALID_SYSTEMS = {"mt4", "fund-manager", "hsi"}
VALID_STATUS = {"ok", "warning", "error"}
VALID_BEHAVIOR = {"ok", "degraded", "broken"}
# REVIEW = model could not make a rule-grounded call (missing/conflicting data);
# needs human look or re-run. Distinct from healthy HOLD and from the infra
# fallback below (agent crash → HOLD with explicit block + errors, by design so
# the dashboard always shows an entry for the day).
VALID_ACTIONS = {"BUY", "SELL", "HOLD", "CALL", "PUT", "REVIEW"}  # CALL/PUT native to hsi
VALID_RULE_STATUS = {"pass", "warn", "block"}
_SENSITIVE_KEY_PARTS = ("url", "key", "token", "secret", "password", "auth")


def now_iso() -> str:
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def today() -> str:
    return now_iso()[:10]


def business_today() -> str:
    """Trading business date (America/New_York). The nightly heal runs
    20:00-20:59 ET, i.e. 00:00-00:59 UTC the next day — the agent correctly
    stamps the ET date, which a strict UTC comparison would reject as stale.
    Falls back to UTC date when zoneinfo is unavailable."""
    try:
        from zoneinfo import ZoneInfo
        import datetime
        return datetime.datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m-%d")
    except Exception:
        return today()


def is_fresh_date(file_date: str) -> bool:
    return file_date in (today(), business_today())


def normalize(raw: dict, system: str, phase: str) -> dict:
    def slist(v, n):
        return [str(x)[:500] for x in (v or [])][:n]

    checks = []
    for c in (raw.get("health_checks") or [])[:30]:
        if not isinstance(c, dict) or not c.get("id"):
            continue
        checks.append({
            "id": str(c["id"])[:100],
            "name": str(c.get("name") or c["id"])[:120],
            "expected": str(c.get("expected") or "")[:300],
            "actual": str(c.get("actual") or "")[:300],
            "status": c.get("status") if c.get("status") in ("pass", "warn", "fail") else "warn",
            "severity": c.get("severity") if c.get("severity") in ("info", "warning", "critical") else "warning",
            "source": c.get("source") if c.get("source") in ("dashboard-detector", "ai-audit", "mechanical") else "ai-audit",
        })

    fixes = []
    for f in (raw.get("fix_attempts") or [])[:20]:
        if not isinstance(f, dict) or not f.get("id"):
            continue
        fixes.append({
            "id": str(f["id"])[:100],
            "trigger": str(f.get("trigger") or "")[:300],
            "risk_level": f.get("risk_level") if f.get("risk_level") in ("safe", "risky", "manual_only") else "manual_only",
            "action": str(f.get("action") or "")[:300],
            "status": f.get("status") if f.get("status") in ("applied", "failed", "proposed", "skipped") else "proposed",
            "before_state": str(f.get("before_state") or "")[:500],
            "rollback_cmd": str(f.get("rollback_cmd") or "")[:300],
            "verification": str(f.get("verification") or "")[:300],
            "applied_at": str(f.get("applied_at") or "")[:40],
            "error": str(f.get("error") or "")[:300],
        })

    approvals = []
    for a in (raw.get("pending_approvals") or [])[:10]:
        if not isinstance(a, dict) or not a.get("id"):
            continue
        approvals.append({
            "id": str(a["id"])[:100],
            "system": system,
            "reason": str(a.get("reason") or "")[:400],
            "proposed_action": str(a.get("proposed_action") or "")[:300],
            "impact": str(a.get("impact") or "")[:400],
            "risk_level": a.get("risk_level") if a.get("risk_level") in ("risky", "manual_only") else "manual_only",
            "expires_at": str(a.get("expires_at") or "")[:40] or None,
        })

    return {
        "system": system,
        "phase": phase or None,
        "date": str(raw.get("date") or today())[:10],
        "generated_at": str(raw.get("generated_at") or now_iso())[:40],
        "status": raw.get("status") if raw.get("status") in VALID_STATUS else "ok",
        "behavior_status": raw.get("behavior_status") if raw.get("behavior_status") in VALID_BEHAVIOR else "ok",
        "headline": str(raw.get("headline") or "")[:200],
        "summary": slist(raw.get("summary"), 5),
        "metrics": {str(k)[:40]: (v if isinstance(v, (int, float, str)) and not isinstance(v, bool) else str(v))[:80] if isinstance(v, str) else v
                    for k, v in (raw.get("metrics") or {}).items() if v is not None} if isinstance(raw.get("metrics"), dict) else {},
        "decisions": slist(raw.get("decisions"), 10),
        "memory_path": str(raw.get("memory_path") or "")[:500],
        "errors": slist(raw.get("errors"), 10),
        "health_checks": checks,
        "anomalies": slist(raw.get("anomalies"), 8),
        "fix_attempts": fixes,
        "pending_approvals": approvals,
    }


def fallback(system: str, phase: str, reason: str) -> dict:
    return {
        "system": system,
        "phase": phase or None,
        "date": today(),
        "generated_at": now_iso(),
        "status": "error",
        "behavior_status": "degraded",
        "headline": f"{system}: brief generation failed — {reason}",
        "summary": [f"AI brief agent could not produce a valid brief ({reason}).",
                    "Data sources were still checked; see errors."],
        "metrics": {},
        "decisions": [],
        "memory_path": "",
        "errors": [f"brief-agent failed: {reason}", "manual check of system logs advised"],
        "health_checks": [{
            "id": f"{system}.brief-agent",
            "name": "Brief agent produced valid output",
            "expected": "valid brief JSON emitted",
            "actual": f"failed: {reason}",
            "status": "fail",
            "severity": "warning",
            "source": "mechanical",
        }],
        "anomalies": [],
        "fix_attempts": [],
        "pending_approvals": [],
    }


# ── Decision mode (LLM buy/sell/hold job) ──────────────────────────────


def _rules_hash():
    """sha256-12 of decision-rules.md — binds a decision to the rules it ran under."""
    try:
        import hashlib
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "decision-rules.md")
        with open(p, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()[:12]
    except Exception:
        return None


def _sanitize_run_settings(raw):
    """Allowlist passthrough for agent-supplied run settings (no URLs/keys)."""
    if not isinstance(raw, dict):
        return {}
    out = {}
    for k, v in list(raw.items())[:12]:
        if not isinstance(k, str) or not isinstance(v, str):
            continue
        if any(t in k.lower() for t in _SENSITIVE_KEY_PARTS):
            continue
        out[k[:40]] = v[:120]
    return out


def _valid_as_of(v):
    """YYYY-MM-DD replay clamp (PR4) or None."""
    import re
    if not isinstance(v, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v.strip()):
        return None
    try:
        datetime.date.fromisoformat(v.strip())
        return v.strip()
    except ValueError:
        return None


def normalize_decision(raw: dict, system: str) -> dict:
    def s(v, n):
        return str(v or "")[:n]

    rules = []
    for r in (raw.get("rules_checked") or [])[:30]:
        if not isinstance(r, dict) or not r.get("rule"):
            continue
        rules.append({
            "rule": s(r["rule"], 120),
            "status": r.get("status") if r.get("status") in VALID_RULE_STATUS else "warn",
            "detail": s(r.get("detail"), 300),
        })

    decisions = []
    for d in (raw.get("decisions") or [])[:30]:
        if not isinstance(d, dict) or not d.get("symbol"):
            continue
        action = str(d.get("action") or "HOLD").upper()
        if action not in VALID_ACTIONS:
            action = "HOLD"
        decisions.append({
            "symbol": s(d["symbol"], 30),
            "action": action,
            "confidence": (d.get("confidence") if isinstance(d.get("confidence"), (int, float))
                           and not isinstance(d.get("confidence"), bool) else None),
            "size_hint": s(d.get("size_hint"), 80) or None,
            "rationale": s(d.get("rationale"), 500),
            "risk_flags": [s(x, 120) for x in (d.get("risk_flags") or [])][:5],
        })

    adj = raw.get("adjudication") if isinstance(raw.get("adjudication"), dict) else None
    adjudication = None
    if adj is not None:
        verdict = str(adj.get("verdict") or "").lower()
        adjudication = {
            "verdict": verdict if verdict in ("confirm", "challenge", "uncontested", "skipped") else "skipped",
            "model": s(adj.get("model"), 120) or None,
            "generated_at": s(adj.get("generated_at"), 40) or None,
            "notes": [s(x, 200) for x in (adj.get("notes") or [])][:3],
            "cross_system": [s(x, 200) for x in (adj.get("cross_system") or [])][:3],
            "flips": [{"symbol": s(f.get("symbol"), 30), "rule": s(f.get("rule"), 120)}
                      for f in (adj.get("flips") or [])[:5] if isinstance(f, dict)],
        }

    return {
        "system": system,
        "date": s(raw.get("date"), 10) or today(),
        "generated_at": s(raw.get("generated_at"), 40) or now_iso(),
        "model": s(raw.get("model"), 100) or "opencode-go/muse-spark-1.3-contributor",
        "variant": s(raw.get("variant") or os.environ.get("AI_VARIANT"), 40) or None,
        "rules_hash": s(raw.get("rules_hash"), 40) or _rules_hash(),
        "run_settings": _sanitize_run_settings(raw.get("run_settings")) or None,
        "as_of": _valid_as_of(raw.get("as_of")),
        "memory_path": s(raw.get("memory_path"), 500),
        "market_context": s(raw.get("market_context"), 600),
        "rules_checked": rules,
        "decisions": decisions,
        "overall": (str(raw.get("overall") or "HOLD").upper()
                    if str(raw.get("overall") or "HOLD").upper() in VALID_ACTIONS else "HOLD"),
        "adjudication": adjudication,
        "summary": s(raw.get("summary"), 800),
        "errors": [s(x, 300) for x in (raw.get("errors") or [])][:10],
    }


def fallback_decision(system: str, reason: str) -> dict:
    # Infra fallback stays HOLD (not REVIEW) by design: the dashboard must show
    # an entry for the day, and the explicit block + errors below distinguish
    # "agent crashed" from a model-emitted REVIEW ("I could not decide").
    return {
        "system": system,
        "date": today(),
        "generated_at": now_iso(),
        "model": "opencode-go/muse-spark-1.3-contributor",
        "variant": os.environ.get("AI_VARIANT") or None,
        "rules_hash": _rules_hash(),
        "run_settings": None,
        "memory_path": "",
        "market_context": "decision agent failed — no market context captured",
        "rules_checked": [{
            "rule": "global.agent-output",
            "status": "block",
            "detail": f"decision agent produced no valid output: {reason}",
        }],
        "decisions": [{
            "symbol": system,
            "action": "HOLD",
            "confidence": None,
            "size_hint": None,
            "rationale": "No LLM decision available — HOLD by default (missing agent output).",
            "risk_flags": [f"decision-agent failed: {reason}"],
        }],
        "overall": "HOLD",
        "summary": f"LLM decision job failed ({reason}). Defaulted to HOLD — no trades advised.",
        "errors": [f"decision-agent failed: {reason}", "manual check of system logs advised"],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--system", required=True)
    ap.add_argument("--phase", default="")
    ap.add_argument("--kind", default="brief", choices=["brief", "decision"])
    ap.add_argument("--brief-file", required=True)
    ap.add_argument("--dashboard", default="https://trading-dashboard.nexvision.cc")
    ap.add_argument("--api-key", default=os.environ.get("INGEST_API_KEY", ""))
    args = ap.parse_args()

    system = args.system
    if system not in VALID_SYSTEMS:
        print(f"[emit] ERROR: unknown system {system}", file=sys.stderr)
        sys.exit(2)

    raw = None
    reason = ""
    if os.path.isfile(args.brief_file):
        try:
            with open(args.brief_file) as f:
                content = f.read()
            # Use the structured-output ladder's defensive parser
            # (invisible-rune removal, punctuation normalization, fenced-JSON strip)
            try:
                from ai.llm_io import defensive_parse, coerce_object, DECISION_SCHEMA
                cleaned = defensive_parse(content)
                if cleaned:
                    raw = json.loads(cleaned)
                    # Apply nullish coercion to decision fields
                    if args.kind == "decision" and isinstance(raw, dict):
                        raw = coerce_object(raw, DECISION_SCHEMA)
                else:
                    reason = "defensive parse failed (no valid JSON found)"
            except ImportError:
                # Fallback to basic fence stripping if llm_io not available
                content = content.strip()
                if content.startswith("```"):
                    content = content.split("\n", 1)[1]
                    if content.rstrip().endswith("```"):
                        content = content.rstrip()[:-3]
                raw = json.loads(content)
        except json.JSONDecodeError as e:
            reason = f"unparseable JSON: {e}"
        except Exception as e:
            reason = f"parse error: {e}"
        else:
            # Guard against re-emitting a stale file from a previous day when
            # the agent timed out without writing a fresh file. Accepts the
            # ET business date too (nightly heal runs 20:xx ET = 00:xx UTC).
            file_date = str(raw.get("date") or "")[:10]
            if file_date and not is_fresh_date(file_date):
                reason = f"stale file (date {file_date}, today is {today()})"
                raw = None
    else:
        reason = f"file missing: {args.brief_file}"

    if args.kind == "decision":
        if raw is None or not isinstance(raw, dict):
            payload = fallback_decision(system, reason or "no output")
            print(f"[emit] fallback decision used ({reason})")
        else:
            payload = normalize_decision(raw, system)
        url = f"{args.dashboard.rstrip('/')}/api/ingest/decision"
    else:
        if raw is None or not isinstance(raw, dict):
            payload = fallback(system, args.phase, reason or "no output")
            print(f"[emit] fallback brief used ({reason})")
        else:
            payload = normalize(raw, system, args.phase)
            if not payload["headline"]:
                payload["headline"] = f"{system}: no headline"
        url = f"{args.dashboard.rstrip('/')}/api/ingest/brief"

    body = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("X-API-Key", args.api_key)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            resp_body = resp.read().decode()
            print(f"[emit] POST {url} -> {resp.status}: {resp_body}")
    except Exception as e:
        print(f"[emit] ERROR posting: {e}", file=sys.stderr)
        # Keep the payload on disk for manual recovery
        os.makedirs("/home/herbert/financial-assistance/.ai-team", exist_ok=True)
        suffix = args.phase or ("decision" if args.kind == "decision" else "main")
        with open(f"/home/herbert/financial-assistance/.ai-team/unsent-{system}-{suffix}-{today()}.json", "w") as f:
            json.dump(payload, f, indent=2)
        sys.exit(1)


if __name__ == "__main__":
    main()
