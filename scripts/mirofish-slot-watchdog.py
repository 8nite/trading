#!/usr/bin/env python3
"""Expected-slot watchdog for MiroFish paper decision artifacts.

No LLM calls. Checks the FM, HSI, and Polymarket producer slots, retries one
missed start per session through ai-manager, and posts a compact status to the
dashboard. Weekends/exchange holidays are clean skips, never guessed runs.
"""
from __future__ import annotations

import fcntl
import importlib.util
import json
import os
import sys
import time as time_module
import urllib.request
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
AI_MANAGER = os.environ.get("AI_MANAGER_URL", "http://127.0.0.1:4000").rstrip("/")
DASH = os.environ.get("DASHBOARD_URL", "https://trading-dashboard.nexvision.cc").rstrip("/")
KEY = os.environ.get("INGEST_API_KEY", "")
STATE_PATH = Path(os.environ.get("MIROFISH_WATCHDOG_STATE", "~/.mirofish/watchdog-state.json")).expanduser()
FM_JOB_ID = os.environ.get("MIROFISH_FM_JOB_ID", "cron_z7i97ahrmwwhc9bv")
HSI_JOB_ID = os.environ.get("MIROFISH_HSI_JOB_ID", "cron_hj78mmg5mwx7nns2")
PM_JOB_ID = os.environ.get("MIROFISH_PM_JOB_ID", "cron_95m5aywlmwxyuhae")
RETRY_MISSED = os.environ.get("MIROFISH_WATCHDOG_RETRY", "1").lower() not in ("0", "false", "off", "no")
ET = ZoneInfo("America/New_York")
HKT = ZoneInfo("Asia/Hong_Kong")
UTC = timezone.utc

EXPECTED = {
    "fund-manager": {"cron": "45 16 * * 1-5", "dir": str(ROOT / "upstream/financial-assistance")},
    "hsi": {"cron": "0 6 * * 1-5", "dir": str(ROOT)},
    "polymarket": {"cron": "0 */4 * * *", "dir": str(ROOT)},
}


def log(message: str) -> None:
    print(message, flush=True)


def get_json(url: str, *, payload=None, timeout=15) -> dict:
    data = None if payload is None else json.dumps(payload).encode()
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="GET" if data is None else "POST")
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode())


def load_state() -> dict:
    try:
        value = json.loads(STATE_PATH.read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = STATE_PATH.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, indent=2, sort_keys=True))
    os.replace(temporary, STATE_PATH)


def load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot import {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fm_calendar():
    module = load_module(ROOT / "upstream/financial-assistance/scripts/mirofish/fm_snapshot.py",
                         "mirofish_fm_snapshot")
    return module.exchange_open_dates()


def hsi_calendar():
    module = load_module(ROOT / "scripts/mirofish-rehearsal.py", "mirofish_hsi_rehearsal")
    return module.is_hk_trading_day


def jsonl_rows(path: Path) -> list[dict]:
    rows = []
    try:
        with path.open() as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    rows.append(row)
    except OSError:
        pass
    return rows


def fm_artifact(session: str) -> bool:
    for row in reversed(jsonl_rows(Path("~/.mirofish/fm/forecasts.jsonl").expanduser())):
        forecast = row.get("forecast") or {}
        if forecast.get("session_date") != session:
            continue
        return (row.get("status") == "ok" and row.get("dashboard_delivered") is True
                and forecast.get("schema_version") == "fm-mirofish-forecast/v1"
                and bool(forecast.get("forecast_id")))
    return False


def hsi_artifact(target_session: str) -> bool:
    for row in reversed(jsonl_rows(Path("~/.mirofish/runs.jsonl").expanduser())):
        if row.get("target_session") != target_session:
            continue
        return (row.get("schema_version") == "hsi-mirofish-rehearsal/v1"
                and row.get("status") == "ok" and row.get("decision_grade") is True
                and row.get("dashboard_delivered") is True
                and (row.get("seed") or {}).get("stale_seed") is False)
    return False


def pm_artifact(slot_start: datetime, now: datetime) -> bool:
    state_dir = Path(os.environ.get(
        "PM_MIROFISH_STATE_DIR", str(ROOT / "upstream/prediction-market/.mirofish-polymarket")))
    for path in sorted((state_dir / "posted").glob("*.json"), reverse=True):
        try:
            row = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        try:
            as_of = datetime.fromisoformat(row["as_of"].replace("Z", "+00:00"))
            expires = datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00"))
        except (KeyError, TypeError, ValueError):
            continue
        if (row.get("schema_version") == "polymarket-mirofish/v1"
                and as_of >= slot_start - timedelta(minutes=5)
                and expires > now):
            return True
    return False


def polymarket_slot(now: datetime) -> datetime:
    local = now.astimezone(ET)
    slot = local.replace(minute=0, second=0, microsecond=0)
    return slot.replace(hour=(slot.hour // 4) * 4).astimezone(UTC)


def jobs() -> dict[str, dict]:
    payload = get_json(f"{AI_MANAGER}/api/cronjobs")
    rows = payload.get("cronjobs", payload) if isinstance(payload, dict) else payload
    return {str(row.get("id")): row for row in rows or [] if isinstance(row, dict)}


def find_pm_job(all_jobs: dict[str, dict]) -> str | None:
    if PM_JOB_ID:
        return PM_JOB_ID if PM_JOB_ID in all_jobs else None
    matches = []
    for job_id, row in all_jobs.items():
        full = get_json(f"{AI_MANAGER}/api/cronjobs/{job_id}")
        if "mirofish_polymarket.py" in str(full.get("command", "")):
            matches.append(job_id)
    return matches[0] if len(matches) == 1 else None


def job_status(system: str, job_id: str | None, all_jobs: dict[str, dict],
               slot: datetime, deadline: datetime, now: datetime) -> tuple[str, str]:
    expected = EXPECTED[system]
    if not job_id or job_id not in all_jobs:
        return "scheduler_missing", "ai-manager job not found"
    job = all_jobs[job_id]
    if not job.get("enabled"):
        return "scheduler_missing", "ai-manager job disabled"
    if job.get("cron") != expected["cron"] or job.get("dir") != expected["dir"]:
        return "scheduler_missing", f"job contract mismatch: cron={job.get('cron')} dir={job.get('dir')}"
    runs = [run for run in job.get("runs") or []
            if datetime.fromtimestamp(float(run.get("at", 0)) / 1000, UTC) >= slot - timedelta(minutes=1)]
    if not runs:
        if now < slot + timedelta(minutes=10):
            return ("not_due", "before slot") if now < slot else ("pending", "inside start grace")
        return "missed_start", "no ai-manager run started after the slot"
    latest = max(runs, key=lambda run: float(run.get("at", 0)))
    status = str(latest.get("status", "")).lower()
    if status in ("running", "pending"):
        started = datetime.fromtimestamp(float(latest.get("at", 0)) / 1000, UTC)
        run_deadline = started + (deadline - slot)
        return ("overdue", "producer still running past deadline") if now > run_deadline else ("running", "producer running")
    if status not in ("ok", "success", "completed") or latest.get("exitCode", 0) != 0:
        return "failed", f"producer run status={status} exit={latest.get('exitCode')}"
    return "ran_ok", f"run {latest.get('id')} completed"


def retry(system: str, session: str, job_id: str | None, state: dict, retries: list[dict]) -> None:
    key = f"{system}:{session}"
    if not RETRY_MISSED or not job_id or state.get("retries", {}).get(key):
        return
    try:
        result = get_json(f"{AI_MANAGER}/api/cronjobs/{job_id}/run", payload={}, timeout=30)
        state.setdefault("retries", {})[key] = datetime.now(UTC).isoformat()
        retries.append({"system": system, "session": session, "job_id": job_id,
                        "result": result.get("id") or result.get("runId") or "triggered"})
        log(f"retry triggered: {system} {session} -> {job_id}")
    except Exception as exc:  # noqa: BLE001 - watchdog reports, never hides scheduler failure
        retries.append({"system": system, "session": session, "job_id": job_id,
                        "result": f"failed:{type(exc).__name__}"})


def push_status(payload: dict) -> bool:
    """Post slot status with bounded retries; the dashboard can blink (2026-11-29)."""
    req = urllib.request.Request(
        f"{DASH}/api/ingest/mirofish-watchdog", data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "X-API-Key": KEY}, method="POST")
    for attempt in range(1, 4):
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                response.read()
            log("watchdog status pushed")
            return True
        except Exception as exc:  # noqa: BLE001 - transient dashboard hiccup
            log(f"watchdog status push failed ({attempt}/3): {type(exc).__name__}")
            if attempt < 3:
                time_module.sleep(2 * attempt)
    return False


def main() -> int:
    now = datetime.now(UTC)
    state = load_state()
    retries: list[dict] = []
    all_jobs = jobs()
    pm_job = find_pm_job(all_jobs)
    slots: dict[str, dict] = {}

    # FM: NYSE calendar, 16:45 ET, 10m start grace, 120m completion deadline.
    now_et = now.astimezone(ET)
    fm_session = now_et.date().isoformat()
    fm_slot = datetime.combine(now_et.date(), time(16, 45), ET).astimezone(UTC)
    try:
        open_dates = fm_calendar()
        fm_open = open_dates is not None and fm_session in open_dates
    except Exception:
        open_dates = None
        fm_open = False
    if open_dates is None:
        slots["fund-manager"] = {"state": "calendar_unknown", "session": fm_session,
                                 "detail": "NYSE calendar unavailable; no guessed run"}
    elif not fm_open:
        slots["fund-manager"] = {"state": "clean_skip", "session": fm_session,
                                 "detail": "NYSE closed"}
    else:
        status, detail = job_status("fund-manager", FM_JOB_ID, all_jobs, fm_slot,
                                    fm_slot + timedelta(minutes=120), now)
        if status == "missed_start":
            retry("fund-manager", fm_session, FM_JOB_ID, state, retries)
            status, detail = "pending", f"missed start; one retry requested ({detail})"
        elif status == "ran_ok":
            status = "ok" if fm_artifact(fm_session) else "delivery_missing"
            if status == "delivery_missing":
                detail += "; no delivered canonical forecast"
        slots["fund-manager"] = {"state": status, "session": fm_session,
                                 "job_id": FM_JOB_ID, "detail": detail}

    # HSI: the 06:00 ET run after run_session close targets the next HKEX
    # session. Monitor the artifact whose target_session is today's HKT date.
    now_hkt = now.astimezone(HKT)
    hsi_session = now_hkt.date().isoformat()
    try:
        is_hk_open_day = hsi_calendar()
        is_hk_open = is_hk_open_day(now_hkt.date())
    except Exception:
        is_hk_open_day = None
        is_hk_open = False
        slots["hsi"] = {"state": "calendar_unknown", "session": hsi_session,
                        "detail": "HKEX calendar unavailable; no guessed run"}
    if "hsi" not in slots:
        if not is_hk_open:
            slots["hsi"] = {"state": "clean_skip", "session": hsi_session,
                            "detail": "HKEX closed"}
        else:
            hsi_run_day = now_hkt.date() - timedelta(days=1)
            while not is_hk_open_day(hsi_run_day):
                hsi_run_day -= timedelta(days=1)
            hsi_slot = datetime.combine(hsi_run_day, time(6, 0), ET).astimezone(UTC)
            status, detail = job_status("hsi", HSI_JOB_ID, all_jobs, hsi_slot,
                                        hsi_slot + timedelta(minutes=140), now)
            if status == "missed_start":
                retry("hsi", hsi_run_day.isoformat(), HSI_JOB_ID, state, retries)
                status, detail = "pending", f"missed start; one retry requested ({detail})"
            elif status == "ran_ok":
                status = "ok" if hsi_artifact(hsi_session) else "delivery_missing"
                if status == "delivery_missing":
                    detail += "; no decision-grade delivered rehearsal"
            slots["hsi"] = {"state": status, "session": hsi_session,
                            "job_id": HSI_JOB_ID,
                            "detail": f"run_session={hsi_run_day} target={hsi_session}; {detail}"}

    # Polymarket: 24/7, one 4h artifact per ET schedule slot (ai-manager cron
    # is host-local ET), 10m start/30m deadline.
    pm_slot = polymarket_slot(now)
    pm_session = pm_slot.isoformat()
    status, detail = job_status("polymarket", pm_job, all_jobs, pm_slot,
                                pm_slot + timedelta(minutes=30), now)
    if status == "missed_start":
        retry("polymarket", pm_session, pm_job, state, retries)
        status, detail = "pending", f"missed start; one retry requested ({detail})"
    elif status == "ran_ok":
        status = "ok" if pm_artifact(pm_slot, now) else "delivery_missing"
        if status == "delivery_missing":
            detail += "; no posted current-slot artifact"
    slots["polymarket"] = {"state": status, "session": pm_session,
                           "job_id": pm_job, "detail": detail}

    payload = {"checked_at": now.isoformat(timespec="seconds"),
               "slots": slots, "retries": retries}
    save_state(state)
    for system, slot in slots.items():
        log(f"{system}: {slot['state']} ({slot.get('session')}) — {slot.get('detail', '')}")
    if not KEY:
        log("INGEST_API_KEY unset; watchdog status not pushed")
        return 2
    return 0 if push_status(payload) else 1


if __name__ == "__main__":
    sys.exit(main())
