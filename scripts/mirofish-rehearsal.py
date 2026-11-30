#!/usr/bin/env python3
"""MiroFish nightly rehearsal — HSI crowd-reaction simulation driver.

Pipeline: gather seed (HSI news sentiment + IV + state) -> MiroFish sidecar
(ontology -> graph -> simulation -> report) -> strictly validated verdict ->
paper decision gate + dashboard ingest (/api/ingest/mirofish + decision-trace
+ /api/ingest/mirofish-opportunity hook when the gate fires).

Never places orders. Only provenance-complete, completed, dashboard-delivered
runs are decision-grade; synthetic/dry-run, stale-seed, partial, malformed, and
failed-delivery runs are not. HSI options remains paper-only: valid risk-off or
high-volatility verdicts shrink larger sleeves and block sub-contract entries.
Top-layer hooks are review requests expiring at the target HK session close.

Env:
  MIROFISH_ENABLED=0|1          guard (cron runs no-op until keys are set)
  MIROFISH_DRYRUN=0|1           emit synthetic run without touching MiroFish
                                (dashboard wiring test)
  MIROFISH_BASE_URL=http://127.0.0.1:5001
  MIROFISH_MAX_ROUNDS=10        keep <=12 during pilot (token burn)
  MIROFISH_SEED_DAYS=3          news lookback
  MIROFISH_TIMEOUT_MIN=90       total pipeline budget
  MIROFISH_PANIC_THRESHOLD=0.6  gate: risk_off if panic >= this
  MIROFISH_NEG_SENTIMENT=-0.4   gate: risk_off if sentiment <= this
  MIROFISH_EVENTS=""            free-text econ calendar notes for the seed
  HSI_ROOT=~/financial-assistance/hsi

Usage: mirofish-rehearsal.py [dashboard-url] [ingest-key]
"""
import fcntl
import glob
import hashlib
import json
import math
import os
import re
import sys
import time
import urllib.request
import uuid
from datetime import date, datetime, time as dt_time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

DASH = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("DASHBOARD_URL", "https://trading-dashboard.nexvision.cc")
KEY = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("INGEST_API_KEY", "")
BASE = os.environ.get("MIROFISH_BASE_URL", "http://127.0.0.1:5001")
ENABLED = os.environ.get("MIROFISH_ENABLED", "0") == "1"
DRYRUN = os.environ.get("MIROFISH_DRYRUN", "0") == "1"
MAX_ROUNDS = int(os.environ.get("MIROFISH_MAX_ROUNDS", "10"))
SEED_DAYS = int(os.environ.get("MIROFISH_SEED_DAYS", "3"))
TIMEOUT_MIN = int(os.environ.get("MIROFISH_TIMEOUT_MIN", "90"))
PANIC_THRESHOLD = float(os.environ.get("MIROFISH_PANIC_THRESHOLD", "0.6"))
NEG_SENTIMENT = float(os.environ.get("MIROFISH_NEG_SENTIMENT", "-0.4"))
EVENTS = os.environ.get("MIROFISH_EVENTS", "").strip()
HSI_ROOT = os.path.expanduser(os.environ.get("HSI_ROOT", "~/financial-assistance/hsi"))
STATE_DIR = os.path.join(HSI_ROOT, "data", "state")
PROCESSED_DIR = os.path.join(HSI_ROOT, "data", "processed")
RUNS_DIR = os.path.expanduser("~/.mirofish/runs")
RUNS_PATH = os.path.expanduser("~/.mirofish/runs.jsonl")
SCHEMA_VERSION = "hsi-mirofish-rehearsal/v1"
HKT = ZoneInfo("Asia/Hong_Kong")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

# Keep aligned with hsi.economic_calendar.HK_PUBLIC_HOLIDAYS. The dashboard
# driver is intentionally stdlib-only, so it cannot import the HSI package.
HK_PUBLIC_HOLIDAYS: dict[int, set[date]] = {
    2025: {
        date(2025, 1, 1), date(2025, 1, 29), date(2025, 1, 30), date(2025, 1, 31),
        date(2025, 4, 4), date(2025, 4, 18), date(2025, 4, 21), date(2025, 5, 1),
        date(2025, 5, 5), date(2025, 5, 31), date(2025, 7, 1), date(2025, 10, 1),
        date(2025, 10, 7), date(2025, 10, 29), date(2025, 12, 25), date(2025, 12, 26),
    },
    2026: {
        date(2026, 1, 1), date(2026, 2, 17), date(2026, 2, 18), date(2026, 2, 19),
        date(2026, 4, 3), date(2026, 4, 6), date(2026, 5, 1), date(2026, 5, 25),
        date(2026, 6, 19), date(2026, 7, 1), date(2026, 9, 26), date(2026, 10, 1),
        date(2026, 10, 19), date(2026, 12, 25), date(2026, 12, 26),
    },
    2027: {
        date(2027, 1, 1), date(2027, 2, 6), date(2027, 2, 8), date(2027, 2, 9),
        date(2027, 3, 26), date(2027, 3, 29), date(2027, 4, 5), date(2027, 5, 1),
        date(2027, 5, 13), date(2027, 6, 9), date(2027, 7, 1), date(2027, 9, 16),
        date(2027, 10, 1), date(2027, 10, 8), date(2027, 12, 25), date(2027, 12, 27),
    },
}

DEADLINE = time.monotonic() + TIMEOUT_MIN * 60

REQUIREMENT = (
    "Simulate a population of Hong Kong stock-market participants (retail traders on "
    "forums like LIHKG, finfluencers, sell-side analysts, fund managers, financial media) "
    "reacting over the NEXT TRADING DAY to the seeded news, sentiment and market state. "
    "Population: keep SMALL (a few dozen agents). Focus on: crowd mood shift (bullish/bearish), "
    "panic or FOMO dynamics, expected HSI intraday volatility regime, and how consensus "
    "evolves through social interaction rounds. Output actionable signals for an options "
    "desk: direction bias, panic level, volatility regime."
)


def log(msg):
    print(msg, flush=True)


def remaining():
    return DEADLINE - time.monotonic()


def _as_hkt(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=HKT)
    return value.astimezone(HKT)


def is_hk_trading_day(day: date) -> bool:
    return day.weekday() < 5 and day not in HK_PUBLIC_HOLIDAYS.get(day.year, set())


def run_timing(now: datetime) -> tuple[date, date]:
    """HKT run date and first regular HK session not already under way."""
    local = _as_hkt(now)
    run_session = local.date()
    target = run_session if local.time() < dt_time(9, 15) else run_session + timedelta(days=1)
    while not is_hk_trading_day(target):
        target += timedelta(days=1)
    return run_session, target


def _parse_ts(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc) if parsed.tzinfo is not None else None


def _parse_date(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.isoformat() == value else None


def _positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _finite_number(value: object, low: float, high: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) and low <= number <= high else None


def validate_verdict(value: object) -> dict:
    """Strictly validate model output; malformed fields never become neutral."""
    if not isinstance(value, dict):
        raise ValueError("verdict must be a JSON object")
    out = {}
    for key, low, high in (
        ("sentiment", -1.0, 1.0), ("panic", 0.0, 1.0), ("confidence", 0.0, 1.0),
    ):
        number = _finite_number(value.get(key), low, high)
        if number is None:
            raise ValueError(f"verdict.{key} must be a finite number in [{low}, {high}]")
        out[key] = number
    if value.get("volatility") not in {"low", "normal", "high"}:
        raise ValueError("verdict.volatility must be low|normal|high")
    out["volatility"] = value["volatility"]
    summary = value.get("summary")
    if not isinstance(summary, str) or not summary or len(summary) > 200:
        raise ValueError("verdict.summary must be a non-empty string <=200 chars")
    out["summary"] = summary
    return out


def valid_decision_inputs(run: object) -> bool:
    """Provenance/completion gate used before a run can influence decisions."""
    if not isinstance(run, dict) or run.get("schema_version") != SCHEMA_VERSION:
        return False
    if run.get("status") != "ok" or not isinstance(run.get("errors"), list) or run["errors"]:
        return False
    if run.get("synthetic") is not False:
        return False
    if not isinstance(run.get("run_id"), str) or not run["run_id"]:
        return False
    for key in ("project_id", "simulation_id"):
        if not isinstance(run.get(key), str) or not run[key]:
            return False
    run_session = _parse_date(run.get("run_session"))
    target_session = _parse_date(run.get("target_session"))
    generated = _parse_ts(run.get("generated_at"))
    if run_session is None or target_session is None or generated is None:
        return False
    if generated.astimezone(HKT).date() != run_session:
        return False
    expected_run_session, expected_target = run_timing(generated)
    if run_session != expected_run_session or target_session != expected_target:
        return False
    if not is_hk_trading_day(target_session):
        return False
    if "date" in run and run["date"] != run_session.isoformat():
        return False

    seed = run.get("seed")
    if not isinstance(seed, dict):
        return False
    seed_hash = seed.get("sha256")
    if not isinstance(seed_hash, str) or not SHA256_RE.fullmatch(seed_hash):
        return False
    if not _positive_int(seed.get("bytes")) or seed.get("stale_seed") is not False:
        return False

    progress = run.get("run")
    if not isinstance(progress, dict) or progress.get("runner_status") != "completed":
        return False
    if not _positive_int(progress.get("rounds")) or not _positive_int(progress.get("actions")):
        return False
    try:
        validate_verdict(run.get("verdict"))
    except ValueError:
        return False
    return True


def is_decision_grade(run: object, *, require_dashboard: bool = True) -> bool:
    if not valid_decision_inputs(run) or run.get("decision_grade") is not True:
        return False
    return (not require_dashboard) or run.get("dashboard_delivered") is True


def http(url, payload=None, is_json=True, timeout=60, files=None, form=None):
    """POST (payload json / multipart files+form) or GET (payload=None). Returns parsed JSON."""
    if files is not None:
        boundary = "----mirofishpilot" + hex(int(time.time() * 1000))[2:]
        body = b""
        for name, (fname, content) in files.items():
            body += (
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; filename=\"{fname}\"\r\n"
                f"Content-Type: text/markdown\r\n\r\n"
            ).encode() + content + b"\r\n"
        for name, value in (form or {}).items():
            body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode()
        body += f"--{boundary}--\r\n".encode()
        headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
        data = body
    elif payload is not None:
        data = json.dumps(payload).encode()
        headers = {"Content-Type": "application/json"} if is_json else {}
    else:
        data, headers = None, {}
    req = urllib.request.Request(url, data=data, headers=headers, method="GET" if data is None else "POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def api(path, payload=None, timeout=60, files=None, form=None):
    return http(f"{BASE}{path}", payload, timeout=timeout, files=files, form=form)


def poll(path, payload, done_states, failed_states, what, interval=15, status_key="status"):
    """Poll a sidecar task endpoint until done/failed/deadline. Returns data dict.

    status_key: response-data field carrying terminal state ("status" for task
    endpoints, "runner_status" for /api/simulation/<id>/run-status — which has
    no "status" field; 2026-11-14: polling it on "status" never matched and
    burned the whole budget on a sim that finished in 18s).
    """
    while remaining() > 0:
        try:
            res = api(path, payload, timeout=30)
            data = res.get("data") or {}
            status = str(data.get(status_key, "")).lower()
            if status in done_states:
                log(f" ✓ {what}: {status}")
                return data
            if status in failed_states:
                raise RuntimeError(f"{what} failed: {data.get('message') or data.get('error') or status}")
            log(f" … {what}: {status} {data.get('progress', '')}".rstrip())
        except RuntimeError:
            raise
        except Exception as e:  # transient poll errors are tolerable
            log(f" ! {what} poll error (retrying): {e}")
        time.sleep(interval)
    raise TimeoutError(f"{what} exceeded {TIMEOUT_MIN}min budget")


# ─── Seed material ─────────────────────────────────────────────────────────

def jsonl_tail(name, n):
    path = os.path.join(PROCESSED_DIR, name)
    out = []
    if not os.path.exists(path):
        return out
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return out[-n:]


def build_seed(now: datetime | None = None):
    session = _as_hkt(now or datetime.now(HKT)).date()
    cutoff = (session - timedelta(days=SEED_DAYS)).isoformat()
    # news_sentiment.jsonl = aggregate per timestamp: {timestamp, sentiment,
    # article_count, hsi_relevant_count, bullish_count, bearish_count,
    # sources, top_headlines[{title,...}]}
    fresh = [r for r in jsonl_tail("news_sentiment.jsonl", 400)
             if str(r.get("timestamp") or "")[:10] >= cutoff]
    stale = False
    if fresh:
        news_rows = fresh[-12:]
    else:
        # Fallback (2026-11-14): outage/weekend gaps leave the window empty,
        # which starves entity extraction (0 nodes -> prepare fails). Seed
        # from the most recent rows and flag staleness instead of empty.
        news_rows = jsonl_tail("news_sentiment.jsonl", 12)
        stale = True
    iv = jsonl_tail("iv_history.jsonl", 10)
    state_bits = []
    for sf in glob.glob(os.path.join(STATE_DIR, "HK_HSI*.json")):
        try:
            with open(sf) as f:
                d = json.load(f)
            keep = {k: d[k] for k in ("spot", "atm_iv", "iv_pct", "last", "close", "as_of") if k in d}
            state_bits.append(f"- {os.path.basename(sf)}: {json.dumps(keep, ensure_ascii=False)}")
        except (json.JSONDecodeError, OSError):
            pass

    lines = [f"# HSI market snapshot — {session.isoformat()}", "", "## Market state"]
    lines += state_bits or ["- (no state files)"]
    lines += ["", "## Recent ATM IV (last readings)"]
    for r in iv:
        d = r.get("date") or r.get("ts") or "?"
        lines.append(f"- {d}: atm={r.get('atm_iv') or r.get('iv') or '?'} "
                     f"c25={r.get('c25_iv') or r.get('call_25d') or '?'} "
                     f"p25={r.get('p25_iv') or r.get('put_25d') or '?'}")
    lines += ["", f"## News sentiment aggregates (last {SEED_DAYS}d, VADER)"]
    if stale and news_rows:
        oldest = str(news_rows[0].get("timestamp") or "?")[:10]
        lines += [f"- STALE SEED (feed gap): newest available rows from {oldest}; "
                  f"treat sentiment as background, not fresh signal"]
    for r in news_rows:
        ts = str(r.get("timestamp") or "?")[:16].replace("T", " ")
        lines.append(
            f"- {ts}: sentiment={r.get('sentiment')} articles={r.get('article_count')} "
            f"relevant={r.get('hsi_relevant_count')} bull={r.get('bullish_count')} bear={r.get('bearish_count')}")
        for h in (r.get("top_headlines") or [])[:3]:
            t = h.get("title") if isinstance(h, dict) else str(h)
            if t:
                lines.append(f"    headline: {str(t)[:160]}")
    top_headlines = []
    for r in reversed(news_rows):
        for h in (r.get("top_headlines") or []):
            t = h.get("title") if isinstance(h, dict) else str(h)
            if t and t not in top_headlines:
                top_headlines.append(str(t))
    top_headlines = top_headlines[:5]
    if EVENTS:
        lines += ["", "## Known upcoming events (operator-injected)", EVENTS]
    digest = {
        "news_count": len(news_rows),
        "stale_seed": stale,
        "top_headlines": [t[:100] for t in top_headlines],
        "iv_tail": len(iv),
        "state_files": len(state_bits),
        "events": bool(EVENTS),
    }
    return "\n".join(lines).encode(), digest


# ─── Verdict + gate ────────────────────────────────────────────────────────

VERDICT_PROMPT = (
    "Based on the simulation and report, output ONLY a JSON object (no prose, no code fence) "
    "with this exact schema: "
    '{"sentiment": <float -1..1 net crowd mood for next HSI session>, '
    '"panic": <float 0..1 crowd panic/fear level>, '
    '"volatility": "<low|normal|high>", '
    '"confidence": <float 0..1>, '
    '"summary": "<one sentence, <=200 chars>"}'
)


def extract_verdict(sim_id):
    res = api("/api/report/chat", {"simulation_id": sim_id, "message": VERDICT_PROMPT}, timeout=180)
    text = str((res.get("data") or {}).get("response") or "")
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        raise ValueError(f"no JSON in chat response: {text[:200]}")
    verdict = validate_verdict(json.loads(m.group(0)))
    verdict["raw"] = text[:1500]
    return verdict


def gate_decision(verdict):
    triggered = verdict["panic"] >= PANIC_THRESHOLD or verdict["sentiment"] <= NEG_SENTIMENT
    action = "risk_off" if triggered else "normal"
    reasons = []
    if verdict["panic"] >= PANIC_THRESHOLD:
        reasons.append(f"panic {verdict['panic']:.2f} >= {PANIC_THRESHOLD}")
    if verdict["sentiment"] <= NEG_SENTIMENT:
        reasons.append(f"sentiment {verdict['sentiment']:.2f} <= {NEG_SENTIMENT}")
    return {"action": action, "triggered": triggered,
            "reason": "; ".join(reasons) or "below thresholds",
            "thresholds": {"panic": PANIC_THRESHOLD, "sentiment": NEG_SENTIMENT}}


# ─── Dashboard ingest ──────────────────────────────────────────────────────

def push(run):
    if not KEY:
        log(" ! no INGEST_API_KEY — dashboard push skipped")
        return False
    payload = json.dumps(run).encode()
    for kind in ("mirofish",):
        req = urllib.request.Request(
            f"{DASH}/api/ingest/{kind}", data=payload,
            headers={"Content-Type": "application/json", "X-API-Key": KEY}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                resp.read()
            log(f" ✓ pushed /api/ingest/{kind}")
            return True
        except Exception as e:
            log(f" ✗ push {kind} failed: {e}")
            return False
    return False


def push_trace(run):
    """Decision-trace so gate calls are auditable alongside every other system decision."""
    if not KEY:
        return False
    v, g = run.get("verdict") or {}, run.get("gate") or {}
    seed = run.get("seed") or {}
    trace = {
        "id": f"mirofish:{run['run_id']}",
        "ts": run["generated_at"], "system": "mirofish", "symbol": "HSI",
        "decision": g.get("action", "none"),
        "reason": str(g.get("reason") or run.get("status") or "")[:200],
        "inputs": {
            **{k: v.get(k) for k in ("sentiment", "panic", "volatility", "confidence")},
            "run_id": run["run_id"], "target_session": run.get("target_session"),
            "seed_sha256": seed.get("sha256"), "synthetic": run.get("synthetic"),
        },
        "config": {
            "thresholds": g.get("thresholds"), "max_rounds": MAX_ROUNDS,
            "dryrun": DRYRUN, "schema_version": SCHEMA_VERSION,
        },
        "outcome_ref": run.get("simulation_id"),
        "outcome": None,
    }
    req = urllib.request.Request(
        f"{DASH}/api/ingest/decision-trace", data=json.dumps({"traces": [trace]}).encode(),
        headers={"Content-Type": "application/json", "X-API-Key": KEY}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            resp.read()
        log(" ✓ pushed decision-trace")
        return True
    except Exception as e:
        log(f" ✗ trace push failed: {e}")
        return False


def build_opportunity(run):
    """Pure: map a decision-grade rehearsal to a top-layer hook, or None.

    Only risk_off (high) and high-volatility normal gates emit; calm runs emit
    nothing (HOLD is valid). Expiry is the target HK session close, not a
    fixed delay from whenever a delayed cron happened to run.
    """
    if not is_decision_grade(run, require_dashboard=False):
        return None
    verdict, gate = run.get("verdict") or {}, run.get("gate") or {}
    if not isinstance(gate, dict) or gate.get("action") not in {"normal", "risk_off"}:
        return None
    created = _parse_ts(run.get("generated_at"))
    target = _parse_date(run.get("target_session"))
    if created is None or target is None:
        return None
    expires_at = datetime.combine(target, dt_time(16, 0), HKT).astimezone(timezone.utc).isoformat(timespec="seconds")
    base = {
        "system": "hsi",
        "instrument": "HSI",
        "session": target.isoformat(),
        "expires_at": expires_at,
        "evidence": {
            "sources": ["mirofish_runs"],
            "run_id": run["run_id"],
            "simulation_id": run["simulation_id"],
            "seed_sha256": run["seed"]["sha256"],
            "schema_version": SCHEMA_VERSION,
        },
    }
    if gate.get("action") == "risk_off":
        return {
            **base,
            "kind": "risk.review_requested",
            "severity": "high",
            "title": f"HSI crowd risk-off rehearsal ({target.isoformat()})",
            "detail": (
                f"Panic={verdict.get('panic', 0):.2f}, sentiment={verdict.get('sentiment', 0):.2f} "
                f"({gate.get('reason', '')}). Recheck the native 9-signal model and the live "
                f"option chain; IV, spread, or conviction gates failing means no trade."
            )[:800],
            "invalidation_conditions": [
                "newer rehearsal run supersedes this verdict",
                "native model + chain checks pass with fresh data",
            ],
        }
    if verdict.get("volatility") == "high":
        return {
            **base,
            "kind": "review_requested",
            "severity": "watch",
            "title": f"Elevated HSI volatility regime rehearsed ({target.isoformat()})",
            "detail": (
                f"Crowd expects a high-volatility session (confidence {verdict.get('confidence', 0):.2f}). "
                f"Prefer defined-risk sizing and wider re-price patience per the close-execution policy."
            )[:800],
            "invalidation_conditions": ["newer rehearsal run supersedes this verdict"],
        }
    return None


def push_opportunity(run):
    """POST the gate hook to the top-layer opportunity queue (advisory only)."""
    hook = build_opportunity(run)
    if hook is None:
        return True
    if DRYRUN:
        log(f"DRYRUN — hook not posted ({hook['kind']} {hook['instrument']})")
        return True
    if datetime.now(timezone.utc) >= datetime.fromisoformat(hook["expires_at"]):
        log(" ! target session already closed — opportunity not posted")
        return True
    if not KEY:
        log(" ! no INGEST_API_KEY — hook push skipped")
        return False
    req = urllib.request.Request(
        f"{DASH}/api/ingest/mirofish-opportunity", data=json.dumps(hook).encode(),
        headers={"Content-Type": "application/json", "X-API-Key": KEY}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            resp.read()
        log(f" ✓ pushed mirofish-opportunity ({hook['kind']})")
        return True
    except Exception as e:
        log(f" ✗ hook push failed: {e}")
        return False


RUNS_INDEX_FIELDS = (
    "schema_version", "run_id", "date", "run_session", "target_session",
    "generated_at", "status", "synthetic", "decision_grade", "dashboard_delivered",
    "simulation_id", "project_id", "verdict", "gate", "run", "seed", "summary", "errors",
)


def persist(run):
    os.makedirs(RUNS_DIR, exist_ok=True)
    os.makedirs(os.path.dirname(RUNS_PATH), exist_ok=True)
    with open(os.path.join(RUNS_DIR, f"run-{run['run_id']}.json"), "w") as f:
        json.dump(run, f, indent=1, ensure_ascii=False)
    with open(RUNS_PATH, "a") as f:
        f.write(json.dumps({k: run.get(k) for k in RUNS_INDEX_FIELDS}, ensure_ascii=False) + "\n")


def base_run(status, now: datetime | None = None):
    now = now or datetime.now(timezone.utc)
    run_session, target_session = run_timing(now)
    synthetic = bool(DRYRUN or status == "dryrun")
    return {
        "schema_version": SCHEMA_VERSION,
        "run_id": str(uuid.uuid4()),
        "date": run_session.isoformat(),
        "run_session": run_session.isoformat(),
        "target_session": target_session.isoformat(),
        "generated_at": now.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "status": status,
        "synthetic": synthetic,
        "decision_grade": False,
        "dashboard_delivered": False,
        "simulation_id": None,
        "project_id": None,
        "verdict": None,
        "gate": None,
        "run": None,
        "seed": None,
        "summary": "",
        "report_md": None,
        "errors": [],
    }


def deliver_run(run) -> bool:
    """Push audit + canonical run, then a hook only for valid decision inputs.

    The canonical row is sent last so a successful delivery stores the final
    grade flags. Any failed push flips a valid run to error/non-decision-grade;
    a best-effort corrective canonical push keeps the dashboard honest.
    """
    valid = valid_decision_inputs(run)
    run["decision_grade"] = valid
    trace_ok = push_trace(run)
    hook_ok = push_opportunity(run) if valid and trace_ok else True
    run["dashboard_delivered"] = trace_ok and hook_ok
    canonical_ok = push(run)
    delivered = bool(trace_ok and hook_ok and canonical_ok)
    run["dashboard_delivered"] = delivered
    if valid and not delivered:
        run["status"] = "error"
        run["decision_grade"] = False
        run["errors"].append("dashboard delivery failed")
        if canonical_ok:
            push(run)  # best-effort correction; local run remains failed
    elif not valid:
        run["decision_grade"] = False
        if run.get("status") == "ok":
            run["status"] = "error"
            run["errors"].append("run failed decision-grade validation")
    return delivered


def acquire_session_lock(target_session: str):
    """Nonblocking per-target-session lock; returns an open handle or None."""
    lock_path = Path(RUNS_PATH).parent / f"hsi-rehearsal-{target_session}.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = lock_path.open("a+")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        return None
    return handle


def find_reusable_run(target_session: str) -> dict | None:
    """Newest complete same-session simulation, including a prior push failure."""
    if not os.path.exists(RUNS_PATH):
        return None
    latest = None
    try:
        with open(RUNS_PATH) as f:
            for line in f:
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if row.get("target_session") != target_session:
                    continue
                candidate = row
                if row.get("status") == "error" and row.get("errors") == ["dashboard delivery failed"]:
                    candidate = {**row, "status": "ok", "errors": []}
                if valid_decision_inputs(candidate):
                    latest = row
    except OSError:
        return None
    return latest


# ─── Main ──────────────────────────────────────────────────────────────────

def simulate(run):
    seed_md, digest = build_seed(_parse_ts(run["generated_at"]))
    digest.update(sha256=hashlib.sha256(seed_md).hexdigest(), bytes=len(seed_md))
    run["seed"] = digest
    run["status"] = "running"
    t0 = time.monotonic()

    log(f"→ ontology/generate (seed {len(seed_md)}B)")
    res = api("/api/graph/ontology/generate", files={"files": ("seed.md", seed_md)},
              form={"simulation_requirement": REQUIREMENT,
                    "project_name": f"hsi-rehearsal-{run['run_session']}"},
              timeout=300)
    if not res.get("success"):
        raise RuntimeError(f"ontology failed: {res.get('error')}")
    project_id = res["data"]["project_id"]
    run["project_id"] = project_id
    log(f" ✓ project {project_id}")

    res = api("/api/graph/build", {"project_id": project_id}, timeout=60)
    poll(f"/api/graph/task/{res['data']['task_id']}", None, {"completed"}, {"failed"}, "graph build", interval=20)

    res = api("/api/simulation/create", {"project_id": project_id}, timeout=60)
    sim_id = res["data"]["simulation_id"]
    run["simulation_id"] = sim_id
    log(f" ✓ simulation {sim_id}")

    res = api("/api/simulation/prepare", {"simulation_id": sim_id, "parallel_profile_count": 5}, timeout=60)
    poll("/api/simulation/prepare/status",
         {"task_id": res["data"].get("task_id"), "simulation_id": sim_id},
         {"completed", "ready"}, {"failed"}, "prepare", interval=20)

    log(f"→ start (max_rounds={MAX_ROUNDS})")
    # wait_for_commands=false: headless cron — the runner must NOT wait for
    # interactive frontend commands between rounds (2026-11-14: omitted flag
    # defaulted true and stalled 3 runs with zero progress; FM passes false).
    api("/api/simulation/start",
        {"simulation_id": sim_id, "platform": "parallel", "max_rounds": MAX_ROUNDS,
         "wait_for_commands": False}, timeout=120)
    try:
        poll(f"/api/simulation/{sim_id}/run-status", None,
             {"completed"}, {"failed", "stopped"}, "simulation run", interval=30,
             status_key="runner_status")
    except TimeoutError:
        log(" ! budget hit mid-run — stopping simulation; partial runs are not decision-grade")
        api("/api/simulation/stop", {"simulation_id": sim_id}, timeout=60)
        time.sleep(10)
        status = api(f"/api/simulation/{sim_id}/run-status", timeout=30)["data"]
        run["run"] = {"rounds": status.get("current_round"), "total_rounds": status.get("total_rounds"),
                      "actions": status.get("total_actions_count"),
                      "runner_status": str(status.get("runner_status") or "").lower(),
                      "completed": False}
        raise
    status = api(f"/api/simulation/{sim_id}/run-status", timeout=30)["data"]
    runner_status = str(status.get("runner_status") or "").lower()
    run["run"] = {"rounds": status.get("current_round"), "total_rounds": status.get("total_rounds"),
                  "actions": status.get("total_actions_count"),
                  "runner_status": runner_status,
                  "completed": runner_status == "completed"}
    if (run["run"]["runner_status"] != "completed"
            or not _positive_int(run["run"]["rounds"])
            or not _positive_int(run["run"]["actions"])):
        raise RuntimeError(f"simulation not completed with positive progress: {run['run']}")

    res = api("/api/report/generate", {"simulation_id": sim_id}, timeout=60)
    poll("/api/report/generate/status",
         {"task_id": res["data"].get("task_id"), "simulation_id": sim_id},
         {"completed"}, {"failed"}, "report", interval=20)

    rep = api(f"/api/report/by-simulation/{sim_id}", timeout=60).get("data") or {}
    content = rep.get("content") or rep.get("report") or rep.get("markdown") or json.dumps(rep, ensure_ascii=False)
    run["report_md"] = str(content)[:20000]
    run["summary"] = f"sim {sim_id}, {run['run'].get('rounds')} rounds, {run['run'].get('actions')} actions"

    run["verdict"] = extract_verdict(sim_id)
    run["gate"] = gate_decision(run["verdict"])
    run["run"]["duration_min"] = round((time.monotonic() - t0) / 60, 1)
    run["status"] = "ok"
    log(f" ✓ verdict: sentiment={run['verdict']['sentiment']:.2f} panic={run['verdict']['panic']:.2f} "
        f"vol={run['verdict']['volatility']} → gate {run['gate']['action']}")
    return run


def main(now: datetime | None = None):
    now = now or datetime.now(timezone.utc)
    if not ENABLED and not DRYRUN:
        log("mirofish disabled (MIROFISH_ENABLED=0) — nothing to do")
        return 0
    if not DRYRUN and not is_hk_trading_day(_as_hkt(now).date()):
        log("HKEX closed — clean skip")
        return 0

    if DRYRUN:
        log("DRYRUN — synthetic run for dashboard wiring test")
        run = base_run("dryrun", now)
        run["verdict"] = {"sentiment": 0.0, "panic": 0.0, "volatility": "normal",
                          "confidence": 0.0, "summary": "synthetic dry-run verdict", "raw": ""}
        run["gate"] = gate_decision(run["verdict"])
        run["seed"] = {
            "news_count": 0, "top_headlines": [], "iv_tail": 0, "state_files": 0,
            "events": False, "sha256": hashlib.sha256(b"").hexdigest(), "bytes": 0,
            "stale_seed": True, "synthetic": True,
        }
        run["run"] = {"rounds": 0, "actions": 0, "runner_status": "dryrun", "completed": False}
        run["summary"] = "dry-run (synthetic; no MiroFish call; never decision-grade)"
        persist(run)
        deliver_run(run)
        persist(run)
        return 0 if run["dashboard_delivered"] else 1

    _, target_session = run_timing(now)
    lock = acquire_session_lock(target_session.isoformat())
    if lock is None:
        log(f" ! another HSI rehearsal owns target session {target_session} — nonblocking skip")
        return 0
    try:
        reusable = find_reusable_run(target_session.isoformat())
        if reusable is not None:
            if reusable.get("status") == "error" and reusable.get("errors") == ["dashboard delivery failed"]:
                reusable["status"] = "ok"
                reusable["errors"] = []
            log(f" → reusing completed run {reusable['run_id']} for {target_session}; re-pushing")
            deliver_run(reusable)
            persist(reusable)
            return 0 if reusable["status"] == "ok" and reusable["decision_grade"] else 1

        try:
            api("/api/simulation/list", timeout=15)
        except Exception as e:
            log(f" ✗ MiroFish unreachable at {BASE}: {e}")
            run = base_run("error", now)
            run["errors"] = [f"unreachable: {e}"[:500]]
            persist(run)
            deliver_run(run)
            persist(run)
            return 1

        run = base_run("running", now)
        try:
            simulate(run)
        except Exception as e:
            log(f" ✗ rehearsal failed: {e}")
            run["status"] = "error"
            run["errors"].append(str(e)[:500])
        persist(run)
        deliver_run(run)
        persist(run)
        return 0 if run["status"] == "ok" and run["decision_grade"] else 1
    finally:
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        lock.close()


if __name__ == "__main__":
    sys.exit(main())
