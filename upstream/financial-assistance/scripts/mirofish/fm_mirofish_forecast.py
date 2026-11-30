#!/usr/bin/env python3
"""FM MiroFish shadow runner — after-close crowd-simulation forecast for SPY.

Pipeline: frozen snapshot (fm_snapshot.py) -> MiroFish sidecar (ontology -> graph
-> reddit simulation -> report) -> runner-side final forecast via the GLM gateway
(glm-5.3-max, strict JSON) -> local validation -> persist + dashboard ingest.

Never places orders. Only validated, delivered live forecasts are eligible for
the separate paper-only reduce-only score tilt and capped BUY-size reduction.
Every run is trace-logged. See ~/trading-dashboard/MIROFISH-FM-PLAN.md §1–§6.

Env:
  FM_MIROFISH_ENABLED=0|1       guard (cron no-ops until activation)
  FM_MIROFISH_DRYRUN=0|1        synthetic run for wiring tests (no MiroFish/LLM)
  MIROFISH_BASE_URL=http://127.0.0.1:5001
  GATEWAY_URL=http://172.17.0.1:8488   (docker-bridge bind; NOT 127.0.0.1)
  GATEWAY_TOKEN=                optional inbound gateway bearer
  FM_MIROFISH_MAX_ROUNDS=12
  FM_MIROFISH_TIMEOUT_MIN=60
  DASHBOARD_URL / INGEST_API_KEY

Usage: fm_mirofish_forecast.py [--session-date YYYY-MM-DD] [--allow-stale]
  --allow-stale is for wiring tests ONLY (builds into the test snapshot dir and
  skips the one-valid-forecast-per-session dedupe).
"""
from __future__ import annotations

import argparse
import fcntl
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fm_snapshot  # noqa: E402

DASH = os.environ.get("DASHBOARD_URL", "https://trading-dashboard.nexvision.cc")
KEY = os.environ.get("INGEST_API_KEY", "")
BASE = os.environ.get("MIROFISH_BASE_URL", "http://127.0.0.1:5001")
GATEWAY = os.environ.get("GATEWAY_URL", "http://172.17.0.1:8488").rstrip("/")
GATEWAY_TOKEN = os.environ.get("GATEWAY_TOKEN", "")
ENABLED = os.environ.get("FM_MIROFISH_ENABLED", "0") == "1"
DRYRUN = os.environ.get("FM_MIROFISH_DRYRUN", "0") == "1"
MAX_ROUNDS = int(os.environ.get("FM_MIROFISH_MAX_ROUNDS", "12"))
TIMEOUT_MIN = int(os.environ.get("FM_MIROFISH_TIMEOUT_MIN", "60"))
FINAL_MODEL = os.environ.get("FM_MIROFISH_FINAL_MODEL", "glm-5.3-max")
FM_STATE = os.path.expanduser("~/.mirofish/fm")

DEADLINE = time.monotonic() + TIMEOUT_MIN * 60
SCHEMA_VERSION = "fm-mirofish-forecast/v1"
BOUNDS_BPS = {"t1": 1000, "t5": 1500, "t20": 2500}  # pre-registered return bounds
# 2026-09-08: glm-5.3-max spent 4,094 of a 4,096-token completion allowance on
# reasoning and returned empty content. 16k leaves room for reasoning plus the
# JSON answer while staying trivially inside the gateway's daily output cap.
FINAL_MAX_TOKENS = 16384
HORIZONS = ("t1", "t5", "t20")
DRIVER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_:\-\.]{2,63}$")

REQUIREMENT = (
    "Simulate a population of ~24 US equity market participants (retail traders on "
    "forums and social media, swing traders, macro-focused funds, market makers, "
    "financial media) reacting over the NEXT TRADING SESSION to the seeded market "
    "state. Population: keep SMALL (~24 agents). Focus on: net directional bias for "
    "SPY next session, crowd tail-risk behavior (panic/FOMO), expected volatility "
    "regime, and how consensus evolves across interaction rounds. Drivers must map "
    "to seeded market series, recent headlines, and scheduled macro events."
)

FINAL_PROMPT_TMPL = (
    "You are the forecasting synthesizer for a shadow trading desk. Below are (1) the "
    "frozen market snapshot digest and (2) the crowd-simulation report. Produce a "
    "calibrated probabilistic forecast for SPY official-close-to-close returns over "
    "the next 1, 5, and 20 NYSE sessions. Be honest about uncertainty; probabilities "
    "near 0.5 mean no edge. Do not hedge into vagueness — pick numbers.\n\n"
    "## Snapshot digest\n{snapshot_digest}\n\n"
    "## Simulation report\n{report}\n\n"
    "## Output (ONLY this JSON object, no prose, no code fence)\n"
    '{{"schema_version": "{schema}", "horizons": {{'
    '"t1": {{"expected_return_bps": <num>, "prob_up": <0..1>, "p10_return_bps": <num>, '
    '"p50_return_bps": <num>, "p90_return_bps": <num>, "driver_ids": ["..."], '
    '"invalidation_conditions": ["..."]}}, '
    '"t5": {{...}}, "t20": {{...}}}}}}\n'
    "Constraints: expected_return_bps within ±{b1} (t1) / ±{b5} (t5) / ±{b20} (t20); "
    "p10 <= p50 <= p90; driver_ids are short snake_case ids referencing snapshot "
    "facts (e.g. momentum_20d, vix_level, event_cpi, trend_5d); at most 12 drivers "
    "and 5 invalidation conditions per horizon."
)


def log(msg):
    print(msg, flush=True)


def remaining():
    return DEADLINE - time.monotonic()


def http(url, payload=None, timeout=60, headers=None, method=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def api(path, payload=None, timeout=60):
    return http(f"{BASE}{path}", payload, timeout=timeout)


def poll(path, payload, done_states, failed_states, what, interval=15, status_key="status"):
    """Poll a sidecar task endpoint until terminal.

    status_key: the response-data field carrying terminal state ("status" for
    task endpoints, "runner_status" for /api/simulation/<id>/run-status).
    """
    while remaining() > 0:
        try:
            data = api(path, payload, timeout=30).get("data") or {}
            status = str(data.get(status_key, "")).lower()
            if status in done_states:
                log(f" ✓ {what}: {status}")
                return data
            if status in failed_states:
                raise RuntimeError(f"{what} failed: "
                                   f"{data.get('error') or data.get('message') or status}")
            log(f" … {what}: {status} {data.get('progress', '')}".rstrip())
        except RuntimeError:
            raise
        except Exception as e:
            log(f" ! {what} poll error (retrying): {e}")
        time.sleep(interval)
    raise TimeoutError(f"{what} exceeded {TIMEOUT_MIN}min budget")


def api_multipart(path, files, form, timeout=300):
    """Multipart POST (the ontology endpoint's real shape, same as the HSI driver)."""
    boundary = "----fmmirofish" + hex(int(time.time() * 1000))[2:]
    body = b""
    for name, (fname, content) in files.items():
        body += (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; "
            f"filename=\"{fname}\"\r\nContent-Type: text/markdown\r\n\r\n"
        ).encode() + content + b"\r\n"
    for name, value in form.items():
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n"
                 f"{value}\r\n").encode()
    body += f"--{boundary}--\r\n".encode()
    req = urllib.request.Request(
        f"{BASE}{path}", data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def sim_evidence_or_raise(run_status):
    """Terminal status plus positive round/action evidence — required before any report use."""
    if (run_status.get("runner_status") not in {"completed", "stopped"}
            or any(type(run_status.get(key)) is not int or run_status[key] <= 0
                   for key in ("current_round", "total_actions_count"))):
        raise RuntimeError("missing or incomplete simulation evidence: no report generated")


def run_mirofish(seed_md, session_date, record=None):
    """Run ontology → graph → reddit sim → report. Fills record IDs progressively."""
    log(f"→ ontology/generate (seed {len(seed_md)}B)")
    res = api_multipart("/api/graph/ontology/generate",
                        {"files": ("seed.md", seed_md)},
                        {"simulation_requirement": REQUIREMENT,
                         "project_name": f"fm-mirofish-{session_date}"})
    if not res.get("success"):
        raise RuntimeError(f"ontology failed: {res.get('error')}")
    project_id = res["data"]["project_id"]
    if record is not None:
        record["project_id"] = project_id

    res = api("/api/graph/build", {"project_id": project_id}, timeout=60)
    poll(f"/api/graph/task/{res['data']['task_id']}", None, {"completed"}, {"failed"},
         "graph build", interval=20)

    res = api("/api/simulation/create",
              {"project_id": project_id, "enable_twitter": False, "enable_reddit": True},
              timeout=60)
    sim_id = res["data"]["simulation_id"]
    if record is not None:
        record["simulation_id"] = sim_id

    res = api("/api/simulation/prepare",
              {"simulation_id": sim_id, "parallel_profile_count": 3}, timeout=60)
    poll("/api/simulation/prepare/status",
         {"task_id": res["data"].get("task_id"), "simulation_id": sim_id},
         {"completed", "ready"}, {"failed"}, "prepare", interval=20)

    log(f"→ start (max_rounds={MAX_ROUNDS}, reddit only)")
    api("/api/simulation/start",
        {"simulation_id": sim_id, "platform": "reddit", "max_rounds": MAX_ROUNDS,
         "wait_for_commands": False},
        timeout=120)
    try:
        # run-status carries terminal state in `runner_status`, not `status`.
        poll(f"/api/simulation/{sim_id}/run-status", None,
             {"completed", "stopped"}, {"failed"}, "simulation run", interval=30,
             status_key="runner_status")
    except TimeoutError:
        log(" ! budget hit mid-run — stopping simulation, report will use partial run")
        api("/api/simulation/stop", {"simulation_id": sim_id}, timeout=60)
        time.sleep(10)
    run_status = api(f"/api/simulation/{sim_id}/run-status", timeout=30)["data"]
    sim_evidence_or_raise(run_status)

    res = api("/api/report/generate", {"simulation_id": sim_id}, timeout=60)
    poll("/api/report/generate/status",
         {"task_id": res["data"].get("task_id"), "simulation_id": sim_id},
         {"completed"}, {"failed"}, "report", interval=20)
    rep = api(f"/api/report/by-simulation/{sim_id}", timeout=60).get("data") or {}
    # Report.to_dict() exposes the generated report as `markdown_content`.
    report_md = str(rep.get("markdown_content") or rep.get("content") or rep.get("report")
                    or json.dumps(rep)[:5000])
    return {"project_id": project_id, "simulation_id": sim_id,
            "rounds": run_status.get("current_round"),
            "actions": run_status.get("total_actions_count"),
            "runner_status": run_status.get("runner_status"),
            "report_md": report_md[:20000]}


def resume_simulation(sim_id, record=None):
    """Synthesis-only recovery: reuse a completed simulation + report.

    GETs only — never touches ontology/graph/simulation-start/report-generate,
    so recovery spends exactly one final synthesis call, no rebuild.
    """
    log(f"→ resume synthesis from simulation {sim_id} (no graph/sim/report rebuild)")
    sim_info = api(f"/api/simulation/{sim_id}", timeout=30).get("data") or {}
    if sim_info.get("simulation_id") != sim_id or sim_info.get("status") != "completed":
        raise RuntimeError(f"simulation {sim_id} not completed: {sim_info.get('status')!r}")
    run_status = api(f"/api/simulation/{sim_id}/run-status", timeout=30)["data"]
    sim_evidence_or_raise(run_status)
    rep = api(f"/api/report/by-simulation/{sim_id}", timeout=60).get("data") or {}
    report_md = str(rep.get("markdown_content") or rep.get("content") or "")
    if rep.get("status") != "completed" or not report_md.strip():
        raise RuntimeError(f"report for {sim_id} not completed: {rep.get('status')!r}")
    if sim_info.get("graph_id") and rep.get("graph_id") \
            and sim_info["graph_id"] != rep["graph_id"]:
        raise RuntimeError(f"simulation/report graph mismatch: {sim_info['graph_id']} "
                           f"vs {rep['graph_id']}")
    if record is not None:
        record["project_id"] = sim_info.get("project_id")
    log(f" ✓ resumed sim ({run_status.get('current_round')} rounds, "
        f"{run_status.get('total_actions_count')} actions) + report {rep.get('report_id')}")
    return {"project_id": sim_info.get("project_id"), "simulation_id": sim_id,
            "rounds": run_status.get("current_round"),
            "actions": run_status.get("total_actions_count"),
            "runner_status": run_status.get("runner_status"),
            "report_md": report_md[:20000], "resumed_from": sim_id}


def gateway_usage():
    return http(f"{GATEWAY}/usage", timeout=15)


REPAIR_PROMPT_TMPL = (
    "Your previous forecast JSON failed validation. Fix ONLY the listed errors; "
    "keep every valid number byte-identical. Return ONLY the corrected JSON object, "
    "no prose, no code fence.\n\n"
    "## Failed JSON (horizons only)\n{bad_json}\n\n"
    "## Validation errors (every one must be resolved)\n{errors}\n\n"
    "## Schema reminder\n"
    "horizons t1/t5/t20, each with expected_return_bps, prob_up in [0,1], "
    "p10_return_bps <= p50_return_bps <= p90_return_bps, driver_ids (list, <=12, "
    "snake_case ids matching [a-z0-9][a-z0-9_:\\-.]{{2,63}}), invalidation_conditions "
    "(list, <=10). Bounds: expected_return_bps within ±{b1} (t1) / ±{b5} (t5) / "
    "±{b20} (t20); percentile tails within ±2x. input_snapshot_sha256 and "
    "session_date are FIXED — echo them exactly, never invent values."
)


def _post_synthesis(prompt, timeout):
    """One gateway synthesis call. Returns (parsed_horizons_dict, model_meta)."""
    body = {"model": FINAL_MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": FINAL_MAX_TOKENS, "temperature": 0.2,
            "response_format": {"type": "json_object"}}
    headers = {"Authorization": f"Bearer {GATEWAY_TOKEN}"} if GATEWAY_TOKEN else {}
    try:
        resp = http(f"{GATEWAY}/v1/chat/completions", body,
                    timeout=timeout, headers=headers)
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode()[:300]
        except Exception:
            detail = ""
        raise RuntimeError(f"gateway synthesis HTTP {e.code}: {detail}")
    choice = (resp.get("choices") or [{}])[0]
    finish = choice.get("finish_reason")
    content = str((choice.get("message") or {}).get("content") or "")
    if finish == "length":
        # Truncated output may cut the JSON mid-token and (observed 2026-09-08)
        # can be entirely empty when reasoning consumed the whole allowance.
        raise RuntimeError(f"synthesis truncated at max_tokens={FINAL_MAX_TOKENS} "
                           f"(finish_reason=length, content_chars={len(content)})")
    m = re.search(r"\{.*\}", content, re.DOTALL)
    if not m:
        raise ValueError(f"no JSON in synthesis response (finish_reason={finish}): "
                         f"{content[:200]}")
    return json.loads(m.group(0)), {
        "name": "glm-5.3", "final_reasoning_effort": FINAL_MODEL.split("-")[-1],
        "usage": resp.get("usage", {})}


def final_forecast(snap, snap_digest, report_md):
    """Runner-side glm-5.3-max call through the gateway. Returns (forecast_dict, model_meta)."""
    d = snap["derived"]
    digest = json.dumps({
        "session_date": snap["session_date"], "target": snap["target"],
        "spy_close": d["spy_close"], "returns_bps": d["returns_bps"],
        "realized_vol_20d_ann_pct": d["realized_vol_20d_ann_pct"],
        "vix_level": d["vix_level"], "vix_change_5d": d["vix_change_5d"],
        "dxy_level": d["dxy_level"], "us10y_level": d["us10y_level"],
        "dist_52w_high_pct": d["dist_52w_high_pct"], "dist_52w_low_pct": d["dist_52w_low_pct"],
        "avg_volume_20d": d["avg_volume_20d"],
        "headlines": snap.get("headlines", [])[:10],
        "scheduled_events": snap["scheduled_events"][:10],
    }, ensure_ascii=False)
    prompt = FINAL_PROMPT_TMPL.format(
        snapshot_digest=digest, report=report_md[:24000], schema=SCHEMA_VERSION,
        b1=BOUNDS_BPS["t1"], b5=BOUNDS_BPS["t5"], b20=BOUNDS_BPS["t20"])
    # Respect the overall run budget: the final synthesis must not overrun it.
    budget = int(remaining())
    if budget <= 30:
        raise TimeoutError(f"insufficient budget for final forecast ({budget:.0f}s left)")
    # _post_synthesis raises HTTPError-derived RuntimeError / truncation /
    # no-JSON as before; http() returns the parsed JSON dict.
    return _post_synthesis(prompt, min(600, budget))


def repair_forecast(bad_fc, errs, snap_digest, session_date, timeout):
    """One bounded correction call. Returns (forecast_dict, model_meta).

    Same immutable identity (forecast_id/run_id are wrapped by the caller —
    this repairs the same forecast, never a new one, per plan §6/§7).
    Raises on gateway/parse failure so the caller can quarantine with both
    error sets recorded.
    """
    prompt = REPAIR_PROMPT_TMPL.format(
        bad_json=json.dumps({"schema_version": SCHEMA_VERSION,
                             "input_snapshot_sha256": snap_digest,
                             "session_date": session_date,
                             "horizons": bad_fc.get("horizons", {})},
                            ensure_ascii=False)[:6000],
        errors="\n".join(f"- {e}" for e in errs[:20]),
        b1=BOUNDS_BPS["t1"], b5=BOUNDS_BPS["t5"], b20=BOUNDS_BPS["t20"])
    return _post_synthesis(prompt, timeout)


def validate_forecast(forecast, snap_digest, session_date):
    """Strict plan §6 validation. Returns list of error strings (empty = valid)."""
    errs = []
    if forecast.get("input_snapshot_sha256") != snap_digest:
        errs.append(f"input_snapshot_sha256 mismatch: "
                    f"{forecast.get('input_snapshot_sha256')!r} != {snap_digest!r}")
    if forecast.get("session_date") != session_date:
        errs.append(f"session_date mismatch: "
                    f"{forecast.get('session_date')!r} != {session_date!r}")
    h = forecast.get("horizons")
    if not isinstance(h, dict) or set(h.keys()) != set(HORIZONS):
        return errs + [f"horizons must have exactly {list(HORIZONS)}"]
    for k in HORIZONS:
        hv = h.get(k)
        if not isinstance(hv, dict):
            errs.append(f"{k}: not an object")
            continue
        need = ("expected_return_bps", "prob_up", "p10_return_bps", "p50_return_bps",
                "p90_return_bps", "driver_ids", "invalidation_conditions")
        for f in need:
            if f not in hv:
                errs.append(f"{k}.{f}: missing")
        if any(f not in hv for f in need):
            continue
        nums = {f: hv.get(f) for f in ("expected_return_bps", "prob_up",
                                       "p10_return_bps", "p50_return_bps", "p90_return_bps")}
        for f, v in nums.items():
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
                errs.append(f"{k}.{f}: not finite number ({v!r})")
        if errs:
            continue
        if not 0.0 <= nums["prob_up"] <= 1.0:
            errs.append(f"{k}.prob_up out of [0,1]: {nums['prob_up']}")
        if not nums["p10_return_bps"] <= nums["p50_return_bps"] <= nums["p90_return_bps"]:
            errs.append(f"{k}: percentile order violated")
        b = BOUNDS_BPS[k]
        if abs(nums["expected_return_bps"]) > b:
            errs.append(f"{k}.expected_return_bps beyond ±{b}")
        if abs(nums["p10_return_bps"]) > 2 * b or abs(nums["p90_return_bps"]) > 2 * b:
            errs.append(f"{k}: percentile tails beyond ±{2 * b}")
        drivers = hv.get("driver_ids")
        if not isinstance(drivers, list) or len(drivers) > 12:
            errs.append(f"{k}.driver_ids: must be a list of <=12")
        else:
            for d in drivers:
                if not (isinstance(d, str) and DRIVER_ID_RE.match(d)):
                    errs.append(f"{k}.driver_ids: bad id {d!r}")
        if not isinstance(hv.get("invalidation_conditions"), list) or \
                len(hv.get("invalidation_conditions")) > 10:
            errs.append(f"{k}.invalidation_conditions: must be a list of <=10")
    return errs


def persist(record):
    os.makedirs(FM_STATE, exist_ok=True)
    with open(os.path.join(FM_STATE, "forecasts.jsonl"), "a") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def usage_delta_since(before):
    """Date-aware gateway usage delta. Clamps negatives (NY-day rollover) to 0."""
    if not before:
        return None
    try:
        after = gateway_usage()
    except Exception as e:
        log(f" ! gateway usage unavailable for delta: {e}")
        return None
    if after.get("date") != before.get("date"):
        # New NY day: report the fresh day's counters rather than a negative diff.
        return {
            "requests": max(0, int(after.get("requests", 0) or 0)),
            "input_tokens": max(0, int(after.get("input_tokens", 0) or 0)),
            "output_tokens": max(0, int(after.get("output_tokens", 0) or 0)),
            "gateway_stopped": after.get("stopped"),
        }
    return {
        "requests": max(0, int(after.get("requests", 0) or 0) - int(before.get("requests", 0) or 0)),
        "input_tokens": max(0, int(after.get("input_tokens", 0) or 0) - int(before.get("input_tokens", 0) or 0)),
        "output_tokens": max(0, int(after.get("output_tokens", 0) or 0) - int(before.get("output_tokens", 0) or 0)),
        "gateway_stopped": after.get("stopped"),
    }


def load_latest_valid_local_record(forecast_id, session_date):
    """Return the latest ok-status local record for this forecast id, if any."""
    path = os.path.join(FM_STATE, "forecasts.jsonl")
    if not os.path.exists(path):
        return None
    latest = None
    with open(path) as f:
        for line in f:
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            fc = r.get("forecast") or {}
            if (r.get("status") == "ok" and fc.get("forecast_id") == forecast_id
                    and fc.get("session_date") == session_date):
                latest = r
    return latest


def push_dashboard(record):
    if not KEY:
        log(" ! no INGEST_API_KEY — dashboard push skipped")
        return False
    doc = {k: record.get(k) for k in
           ("date", "generated_at", "status", "run_id", "simulation_id", "project_id",
            "forecast", "validation_errors", "snapshot", "sim", "usage_delta",
            "summary", "errors")}
    req = urllib.request.Request(
        f"{DASH}/api/ingest/fm-mirofish", data=json.dumps(doc).encode(),
        headers={"Content-Type": "application/json", "X-API-Key": KEY}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            resp.read()
        log(" ✓ pushed /api/ingest/fm-mirofish")
        return True
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8", "replace")[:300]
        except Exception:
            detail = ""
        log(f" ✗ push failed: HTTP {e.code}: {detail}")
        return False
    except Exception as e:
        log(f" ✗ push failed: {e}")
        return False


def push_trace(record):
    if not KEY:
        return False
    fc = record.get("forecast") or {}
    h1 = ((fc.get("horizons") or {}).get("t1") or {})
    trace = {"id": f"mirofish-fm:{record['date']}:{record.get('run_id')}",
             "ts": record["generated_at"], "system": "mirofish-fm", "symbol": "SPY",
             "decision": "forecast_issued" if record["status"] == "ok" else record["status"],
             "reason": (record.get("summary") or "")[:200],
             "inputs": {"prob_up_t1": h1.get("prob_up"),
                        "expected_bps_t1": h1.get("expected_return_bps"),
                        "prob_up_t5": ((fc.get("horizons") or {}).get("t5") or {}).get("prob_up"),
                        "prob_up_t20": ((fc.get("horizons") or {}).get("t20") or {}).get("prob_up")},
             "config": {"schema": SCHEMA_VERSION, "max_rounds": MAX_ROUNDS,
                        "final_model": FINAL_MODEL, "shadow": True,
                        "snapshot_sha256": (record.get("snapshot") or {}).get("sha256")},
             "outcome_ref": record.get("run_id"), "outcome": None}
    req = urllib.request.Request(
        f"{DASH}/api/ingest/decision-trace", data=json.dumps({"traces": [trace]}).encode(),
        headers={"Content-Type": "application/json", "X-API-Key": KEY}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            resp.read()
        log(" ✓ pushed decision-trace")
        return True
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8", "replace")[:300]
        except Exception:
            detail = ""
        log(f" ✗ trace push failed: HTTP {e.code}: {detail}")
        return False
    except Exception as e:
        log(f" ✗ trace push failed: {e}")
        return False


def forecast_id_for(target, session_date):
    """Deterministic per (schema, target, session) — one immutable forecast per session."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL,
                          f"fm-mirofish:{SCHEMA_VERSION}:{target}:{session_date}"))


def existing_valid_forecast(forecast_id, session_date):
    """True if an ok-status forecast with this id already exists locally."""
    path = os.path.join(FM_STATE, "forecasts.jsonl")
    if not os.path.exists(path):
        return False
    with open(path) as f:
        for line in f:
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            fc = r.get("forecast") or {}
            if (r.get("status") == "ok" and fc.get("forecast_id") == forecast_id
                    and fc.get("session_date") == session_date):
                return True
    return False


def acquire_session_lock(session_date):
    """Non-blocking per-session lock so cron overlap can't double-run a session."""
    os.makedirs(FM_STATE, exist_ok=True)
    fd = open(os.path.join(FM_STATE, f".lock-{session_date}"), "w")
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fd.close()
        return None
    return fd


def base_record(status, session_date, now_iso):
    return {"date": session_date, "generated_at": now_iso, "status": status,
            "run_id": None, "simulation_id": None, "project_id": None, "forecast": None,
            "validation_errors": [], "snapshot": None, "sim": None,
            "usage_delta": None, "summary": "", "errors": []}


def main():
    ap = argparse.ArgumentParser(description="FM MiroFish shadow forecast runner")
    ap.add_argument("--session-date", default=None,
                    help="NYSE session date YYYY-MM-DD (default: today, America/New_York)")
    ap.add_argument("--allow-stale", action="store_true",
                    help="wiring tests ONLY: build without cutoff checks into the "
                         "test snapshot dir; never used by cron")
    ap.add_argument("--resume-synthesis", default=None, metavar="SIM_ID",
                    help="synthesis-only recovery: reuse SIM_ID's completed simulation "
                         "+ report via GETs; never rebuilds ontology/graph/simulation")
    args = ap.parse_args()
    allow_stale = args.allow_stale
    session_date = args.session_date or \
        datetime.now(fm_snapshot.NY).strftime("%Y-%m-%d")
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")

    if not ENABLED and not DRYRUN:
        log("fm-mirofish disabled (FM_MIROFISH_ENABLED=0) — nothing to do")
        return 0

    usage_before = None
    try:
        usage_before = gateway_usage()
    except Exception as e:
        log(f" ! gateway usage unavailable: {e}")

    if DRYRUN:
        log("DRYRUN — synthetic snapshot + forecast for wiring test")
        record = base_record("dryrun", session_date, now_iso)
        record["run_id"] = str(uuid.uuid4())
        record["forecast"] = {
            "schema_version": SCHEMA_VERSION, "forecast_id": str(uuid.uuid4()),
            "target": "SPY", "session_date": session_date,
            "input_snapshot_sha256": "dryrun", "horizons": {
                k: {"expected_return_bps": 0, "prob_up": 0.5, "p10_return_bps": 0,
                    "p50_return_bps": 0, "p90_return_bps": 0, "driver_ids": ["dryrun"],
                    "invalidation_conditions": []} for k in HORIZONS}}
        record["snapshot"] = {"sha256": "dryrun", "session_date": session_date,
                              "dryrun": True}
        record["summary"] = "dry-run (no MiroFish/gateway call)"
        persist(record); push_dashboard(record); push_trace(record)
        return 0

    lock_fd = acquire_session_lock(session_date)
    if lock_fd is None:
        log(f" ✗ another fm-mirofish run holds the lock for {session_date} — refusing")
        return 1
    try:
        fc_id = forecast_id_for("SPY", session_date)
        if not allow_stale and existing_valid_forecast(fc_id, session_date):
            log(f" ✓ valid forecast already exists for {session_date} "
                f"({fc_id[:12]}…) — skipping expensive rerun")
            # Re-push the existing valid forecast without spending GLM tokens:
            # a prior run may have succeeded locally while dashboard delivery failed.
            existing = load_latest_valid_local_record(fc_id, session_date)
            if existing is not None:
                delivered = push_dashboard(existing)
                push_trace(existing)
                if delivered and existing.get("dashboard_delivered") is not True:
                    existing["dashboard_delivered"] = True
                    persist(existing)
                if not delivered:
                    log(" ✗ existing valid forecast re-push failed — dashboard missing")
                    return 1
            return 0

        record = base_record("error", session_date, now_iso)
        try:
            snap, snap_digest, snap_path = fm_snapshot.load_or_build(session_date, allow_stale)
            record["snapshot"] = {"sha256": snap_digest, "session_date": session_date,
                                  "path": snap_path}
            log(f" ✓ snapshot {snap_path} sha256={snap_digest[:12]}…")
        except fm_snapshot.SnapshotError as e:
            record["errors"] = [f"snapshot rejected: {e}"]
            record["summary"] = "snapshot rejected"
            record["usage_delta"] = usage_delta_since(usage_before)
            log(f" ✗ {e}")
            persist(record)
            push_dashboard(record)
            # Holidays are a clean skip, not a pipeline failure. A calendar
            # outage is not a holiday: fail closed so the next run retries.
            if "market closed" in str(e) and "calendar unavailable" not in str(e):
                log(f" ○ skipped: {e}")
                return 0
            return 1

        try:
            record["run_id"] = str(uuid.uuid4())
            if args.resume_synthesis:
                sim = resume_simulation(args.resume_synthesis, record)
            else:
                sim = run_mirofish(canonical_seed(snap), session_date, record)
            record["simulation_id"] = sim["simulation_id"]
            record["sim"] = {k: sim[k] for k in ("rounds", "actions", "runner_status")}
            if sim.get("resumed_from"):
                record["sim"]["resumed_from"] = sim["resumed_from"]

            forecast_raw, model_meta = final_forecast(snap, snap_digest, sim["report_md"])
            fc = {
                "schema_version": SCHEMA_VERSION,
                "forecast_id": fc_id,
                "run_id": record["run_id"], "target": "SPY", "session_date": session_date,
                "as_of": now_iso, "input_snapshot_sha256": snap_digest, "model": model_meta,
                "horizons": forecast_raw.get("horizons", forecast_raw),
            }
            errs = validate_forecast(fc, snap_digest, session_date)
            # One bounded repair attempt (2026-11-07): a quarantined forecast
            # wastes a full 12-round sim. Feed the error list back for a single
            # correction call (same immutable forecast_id/run_id — a repair of
            # the same forecast, never a new one). Costs 1 extra gateway call.
            repair = {"attempted": False, "repaired": False,
                      "first_errors": list(errs)}
            if errs and remaining() > 90:
                try:
                    log(f" ! validation failed ({len(errs)} errors) — one repair attempt")
                    raw2, meta2 = repair_forecast(
                        fc, errs, snap_digest, session_date,
                        min(600, int(remaining())))
                    fc2 = {
                        "schema_version": SCHEMA_VERSION,
                        "forecast_id": fc_id,
                        "run_id": record["run_id"], "target": "SPY",
                        "session_date": session_date,
                        "as_of": now_iso, "input_snapshot_sha256": snap_digest,
                        "model": meta2,
                        "horizons": raw2.get("horizons", raw2),
                    }
                    errs2 = validate_forecast(fc2, snap_digest, session_date)
                    repair.update(attempted=True, repair_errors=list(errs2))
                    if not errs2:
                        fc, errs = fc2, errs2
                        repair["repaired"] = True
                        log(" ✓ repair succeeded — forecast valid")
                    else:
                        log(f" ! repair still invalid ({len(errs2)} errors) — quarantining")
                except Exception as e:
                    repair.update(attempted=True,
                                  repair_error=str(e)[:200])
                    log(f" ! repair call failed: {e}")
            record["repair"] = repair
            if allow_stale:
                errs.append("test snapshot (--allow-stale): not a live forecast")
            record["forecast"] = fc
            record["validation_errors"] = errs
            record["status"] = "ok" if not errs else "quarantined"
            record["usage_delta"] = usage_delta_since(usage_before)
            h1 = fc["horizons"].get("t1", {})
            record["summary"] = (f"sim {sim['simulation_id']}, {sim['rounds']} rounds, "
                                 f"t1 prob_up={h1.get('prob_up')} "
                                 f"exp={h1.get('expected_return_bps')}bps")
            log(f" ✓ {record['summary']} status={record['status']}")
        except Exception as e:
            record["status"] = "error"
            record["errors"] = [str(e)[:500]]
            record["usage_delta"] = usage_delta_since(usage_before)
            log(f" ✗ forecast run failed: {e}")
        # Preserve the forecast before attempting delivery, but do not let the
        # sizing consumer use it until the immutable canonical ingest succeeds.
        record["dashboard_delivered"] = False
        persist(record)
        delivered = push_dashboard(record)
        push_trace(record)
        if record["status"] == "ok" and delivered:
            record["dashboard_delivered"] = True
            persist(record)
        if record["status"] == "ok" and not delivered:
            log(" ✗ valid forecast saved locally but dashboard delivery failed")
            return 1
        return 0 if record["status"] == "ok" else 1
    finally:
        try:
            lock_fd.close()
        except Exception:
            pass


def canonical_seed(snap) -> bytes:
    """Compact human-readable seed document for the ontology stage."""
    d = snap["derived"]
    lines = [
        f"# US equity market snapshot — {snap['session_date']}",
        f"target: {snap['target']}  (official close-to-close horizons T+1/T+5/T+20)",
        "",
        "## Market state (as of close)",
        f"- SPY close: {d['spy_close']} ({d['spy_last_bar_date']})",
        f"- returns bps: {d['returns_bps']}",
        f"- realized vol 20d annualized: {d['realized_vol_20d_ann_pct']}%",
        f"- avg volume 20d: {d['avg_volume_20d']}",
        f"- distance from 52w high/low: {d['dist_52w_high_pct']}% / {d['dist_52w_low_pct']}%",
        f"- VIX: {d['vix_level']} (5d change {d['vix_change_5d']})",
        f"- DXY: {d['dxy_level']}  US10Y: {d['us10y_level']}",
        "",
        "## Scheduled macro events (next 7 days)",
    ]
    for e in snap["scheduled_events"][:12]:
        lines.append(f"- {json.dumps(e, ensure_ascii=False)[:200]}")
    lines += ["", "## Recent FM headlines (published and first seen by 16:30 ET)"]
    for h in snap.get("headlines", [])[:12]:
        lines.append(
            f"- [{h.get('published_at', '?')}; first_seen={h.get('first_seen_at', '?')}; "
            f"source={h.get('source', 'unknown')}; provenance={h.get('provenance', '?')}] "
            f"{h.get('title', '')} — {h.get('summary', '')} ({h.get('url', '')})"
        )
    if not snap.get("headlines"):
        lines += ["", "(no fresh structured headline source in this snapshot)"]
    if not snap.get("headlines") and not snap["scheduled_events"]:
        # Thin-seed fallback (holiday-week macro gap, e.g. 2026-11-19/20):
        # fresh headlines may be unavailable and the macro calendar can be empty, so
        # the seed collapses to bare stats and ontology extraction finds zero
        # eligible entities (prepare fails with 0 nodes). Restate the
        # snapshot's own instruments/participants as entity-bearing facts —
        # no news is invented, the block is labelled snapshot-derived.
        d = snap["derived"]
        lines += ["",
                  "## Seeded instrument and participant universe (snapshot-derived, no news source)",
                  "- Instruments under simulation: SPY (S&P 500 ETF), the S&P 500 "
                  "index, the CBOE VIX volatility index, the US Dollar Index (DXY), "
                  "the US 10-year Treasury yield.",
                  "- Participant universe: retail traders on forums and social media, "
                  "swing traders, macro-focused funds, market makers, financial media.",
                  f"- Session facts: SPY {d['spy_close']} as of {d['spy_last_bar_date']}, "
                  f"VIX {d['vix_level']} (5d change {d['vix_change_5d']}), "
                  f"DXY {d['dxy_level']}, US10Y {d['us10y_level']}."]
    lines += ["", "## Recent SPY closes (oldest → newest, last 20 sessions)"]
    lines.append(" ".join(str(c) for c in snap["series"]["SPY"]["closes"][-20:]))
    return "\n".join(lines).encode()


if __name__ == "__main__":
    sys.exit(main())
