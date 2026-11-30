#!/usr/bin/env python3
"""FM MiroFish service heartbeat — pushes host-side stack status to the dashboard.

The k8s pod cannot probe host services (remote VPS), so this runs on the host
and pushes what it finds via the ingest API (the same host->dashboard pattern
as every other data source).

Checks: GLM gateway (:8488), zep_local (:8490), MiroFish sidecar (:5001),
plus the local snapshot state for today.

Env: DASHBOARD_URL / INGEST_API_KEY (FA .env is sourced by the cron wrapper).
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fm_snapshot  # noqa: E402  (NY tz + state paths)

def _load_env_file(path):
    """Best-effort .env loader so the standalone 5-min heartbeat cron needs no wrapper."""
    try:
        import shlex
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k, v = k.strip(), v.strip()
                try:
                    v = shlex.split(v)[0] if v else ""
                except ValueError:
                    pass
                os.environ.setdefault(k, v)
    except OSError:
        pass


DASH = os.environ.get("DASHBOARD_URL", "https://trading-dashboard.nexvision.cc")
KEY = os.environ.get("INGEST_API_KEY", "")
if not KEY:
    # standalone heartbeat (*/5 cron) has no wrapper to source FA .env
    _load_env_file("/home/herbert/financial-assistance/.env")
    DASH = os.environ.get("DASHBOARD_URL", DASH)
    KEY = os.environ.get("INGEST_API_KEY", "")
# Probe the docker-bridge bind addresses (the services bind 172.17.0.1, NOT
# 127.0.0.1 — LAN-safe); the sidecar publishes on 127.0.0.1 only.
GATEWAY = os.environ.get("GATEWAY_URL", "http://172.17.0.1:8488")
ZEP_LOCAL = os.environ.get("ZEP_LOCAL_URL", "http://172.17.0.1:8490")
SIDECAR = os.environ.get("MIROFISH_BASE_URL", "http://127.0.0.1:5001")
ENABLED = os.environ.get("FM_MIROFISH_ENABLED", "0") == "1"
AI_MANAGER_URL = os.environ.get("AI_MANAGER_URL", "http://127.0.0.1:4000").rstrip("/")


def _enabled_value(value):
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def guard_enabled_now() -> bool:
    """True when an env override or enabled ai-manager forecast job arms the run."""
    override = os.environ.get("FM_MIROFISH_ENABLED")
    if override is not None:
        return _enabled_value(override)
    try:
        jobs = get_json(f"{os.getenv('AI_MANAGER_URL', AI_MANAGER_URL).rstrip('/')}/api/cronjobs",
                        timeout=5)
    except Exception:
        return False
    if isinstance(jobs, dict):
        jobs = jobs.get("cronjobs", jobs.get("jobs", []))
    for job in jobs if isinstance(jobs, list) else []:
        if not isinstance(job, dict) or job.get("enabled") is not True:
            continue
        command = " ".join(str(job.get(k) or "") for k in
                           ("commandPreview", "command", "prompt", "promptFile"))
        if "fm-mirofish-cron.sh" in command or "fm_mirofish_forecast.py" in command:
            return True
    return False


def quota_auth_failure(detail) -> bool:
    """Recognize legacy 1113 and current opencode-go quota/auth hard stops."""
    low = str(detail or "").lower()
    markers = ("1113", "opencode-quota", "opencode-go quota/auth",
               "quota exceeded", "insufficient balance", "recharge",
               "unauthorized", "authentication failed", "auth failure",
               "forbidden")
    return any(marker in low for marker in markers)


def log(msg):
    print(msg, flush=True)


def probe(name, fn):
    try:
        detail = fn()
        if isinstance(detail, dict):
            return {"name": name, "up": True, **detail}
        return {"name": name, "up": True, "detail": detail}
    except Exception as e:  # noqa: BLE001 - the whole point is reporting failures
        return {"name": name, "up": False, "detail": str(e)[:160]}


def get_json(url, timeout=5):
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def check_gateway():
    h = get_json(f"{GATEWAY}/healthz")
    base = (f"caps {h['caps']['requests']}req/{h['caps']['input']}in/"
            f"{h['caps']['output']}out · used {h['requests']}req/"
            f"{h['input_tokens']}in/{h['output_tokens']}out"
            + (" · HARD-STOPPED" if h.get("stopped") else ""))
    # Reachability (HTTP 200) is not readiness: surface quota stops explicitly
    # so green badges never imply the gateway will accept work.
    if h.get("date"):
        base += f" · day {h['date']}"
    if h.get("ready") is False:
        base += f" · NOT READY ({h.get('ready_detail', 'blocked')})"
    ready = h.get("ready")
    stopped = h.get("stopped")
    stopped_detail = stopped.get("reason", "") if isinstance(stopped, dict) else stopped
    quota_blocked = bool(stopped or h.get("ready") is False) and quota_auth_failure(
        f"{h.get('ready_detail', '')} {stopped_detail or ''}")
    if quota_blocked:
        base += " · QUOTA/AUTH BLOCKED"
    if h.get("stopped"):
        ready = False
    if quota_blocked:
        ready = False
    return {"detail": base, "ready": ready,
            "quota_auth_blocked": quota_blocked}


def check_zep_local():
    h = get_json(f"{ZEP_LOCAL}/healthz")
    return f"{h['graphs']} graph(s) in local memory"


def check_sidecar():
    get_json(f"{SIDECAR}/api/simulation/list", timeout=8)
    return "API responding"


def check_snapshot():
    today = datetime.now(fm_snapshot.NY).strftime("%Y-%m-%d")
    path = os.path.join(fm_snapshot.SNAP_DIR, f"{today}.json")
    if os.path.exists(path):
        return f"today's snapshot frozen ({today})"
    return f"no snapshot yet for {today}"


def main():
    services = [
        probe("glm-gateway", check_gateway),
        probe("zep-local", check_zep_local),
        probe("mirofish-sidecar", check_sidecar),
        probe("snapshot-state", check_snapshot),
    ]
    payload = {"services": services, "guard_enabled": guard_enabled_now(),
               "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    for s in services:
        log(f" {'✓' if s['up'] else '✗'} {s['name']}: {s['detail']}")

    if not KEY:
        log(" ! no INGEST_API_KEY — status push skipped")
        return 0
    req = urllib.request.Request(
        f"{DASH}/api/ingest/fm-mirofish-status", data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "X-API-Key": KEY}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            resp.read()
        log(" ✓ pushed service status to dashboard")
    except Exception as e:  # noqa: BLE001
        log(f" ✗ status push failed: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
