"""Expected-slot watchdog state machine; no network or LLM calls."""
import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
spec = importlib.util.spec_from_file_location("mirofish_slot_watchdog", SCRIPTS / "mirofish-slot-watchdog.py")
wd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wd)
UTC = timezone.utc


def job(job_id, cron, directory, runs=None, enabled=True):
    return {"id": job_id, "cron": cron, "dir": directory, "enabled": enabled, "runs": runs or []}


def test_polymarket_slot_uses_et_like_ai_manager():
    assert wd.polymarket_slot(datetime(2026, 11, 26, 21, 0, tzinfo=UTC)) == \
        datetime(2026, 11, 26, 21, 0, tzinfo=UTC)
    assert wd.polymarket_slot(datetime(2026, 11, 26, 20, 59, tzinfo=UTC)) == \
        datetime(2026, 11, 26, 17, 0, tzinfo=UTC)


def test_missing_job_and_disabled_job_are_scheduler_missing():
    slot = datetime(2026, 11, 26, 21, 45, tzinfo=UTC)
    assert wd.job_status("fund-manager", None, {}, slot, slot + timedelta(hours=2), slot)[0] == "scheduler_missing"
    rows = {wd.FM_JOB_ID: job(wd.FM_JOB_ID, wd.EXPECTED["fund-manager"]["cron"], wd.EXPECTED["fund-manager"]["dir"], enabled=False)}
    assert wd.job_status("fund-manager", wd.FM_JOB_ID, rows, slot, slot + timedelta(hours=2), slot)[0] == "scheduler_missing"


def test_start_grace_running_failed_and_overdue_states():
    slot = datetime(2026, 11, 26, 21, 45, tzinfo=UTC)
    rows = {wd.FM_JOB_ID: job(wd.FM_JOB_ID, wd.EXPECTED["fund-manager"]["cron"], wd.EXPECTED["fund-manager"]["dir"])}
    assert wd.job_status("fund-manager", wd.FM_JOB_ID, rows, slot, slot + timedelta(hours=2), slot + timedelta(minutes=5))[0] == "pending"
    assert wd.job_status("fund-manager", wd.FM_JOB_ID, rows, slot, slot + timedelta(hours=2), slot + timedelta(minutes=11))[0] == "missed_start"
    run = {"id": "r", "at": int((slot + timedelta(minutes=1)).timestamp() * 1000), "status": "running", "exitCode": 0}
    rows[wd.FM_JOB_ID]["runs"] = [run]
    assert wd.job_status("fund-manager", wd.FM_JOB_ID, rows, slot, slot + timedelta(hours=2), slot + timedelta(minutes=20))[0] == "running"
    assert wd.job_status("fund-manager", wd.FM_JOB_ID, rows, slot, slot + timedelta(hours=2), slot + timedelta(hours=3))[0] == "overdue"
    run.update(status="failed", exitCode=1)
    assert wd.job_status("fund-manager", wd.FM_JOB_ID, rows, slot, slot + timedelta(hours=2), slot + timedelta(minutes=20))[0] == "failed"
    run.update(status="running", exitCode=None,
               at=int((slot + timedelta(hours=1)).timestamp() * 1000))
    assert wd.job_status("fund-manager", wd.FM_JOB_ID, rows, slot, slot + timedelta(hours=2), slot + timedelta(hours=2, minutes=30))[0] == "running"


def test_retry_is_once_per_system_session(monkeypatch):
    state = {}
    retries = []
    calls = []

    def fake(url, *, payload=None, timeout=15):
        calls.append(url)
        return {"id": "run-1"}

    monkeypatch.setattr(wd, "get_json", fake)
    wd.retry("fund-manager", "2026-11-26", wd.FM_JOB_ID, state, retries)
    wd.retry("fund-manager", "2026-11-26", wd.FM_JOB_ID, state, retries)
    assert len(calls) == 1
    assert len(retries) == 1


def test_hsi_artifact_matches_target_session_not_run_date(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    state = tmp_path / ".mirofish"
    state.mkdir()
    row = {
        "schema_version": "hsi-mirofish-rehearsal/v1",
        "run_session": "2026-11-26", "target_session": "2026-11-27",
        "status": "ok", "decision_grade": True, "dashboard_delivered": True,
        "seed": {"stale_seed": False},
    }
    (state / "runs.jsonl").write_text(json.dumps(row) + "\n")
    assert wd.hsi_artifact("2026-11-27")
    assert not wd.hsi_artifact("2026-11-26")


def test_push_status_retries_transient_failure(monkeypatch):
    calls = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b"{}"

    def fake(req, timeout=15):
        calls.append(req)
        if len(calls) == 1:
            raise OSError("transient")
        return Response()

    sleeps = []
    monkeypatch.setattr(wd.urllib.request, "urlopen", fake)
    monkeypatch.setattr(wd.time_module, "sleep", sleeps.append)
    assert wd.push_status({"slots": {}}) is True
    assert len(calls) == 2
    assert sleeps == [2]


def test_push_status_gives_up_after_three_attempts(monkeypatch):
    calls = []

    def fake(req, timeout=15):
        calls.append(req)
        raise OSError("down")

    monkeypatch.setattr(wd.urllib.request, "urlopen", fake)
    monkeypatch.setattr(wd.time_module, "sleep", lambda _: None)
    assert wd.push_status({"slots": {}}) is False
    assert len(calls) == 3


def test_pm_artifact_must_be_current_slot_and_unexpired(tmp_path, monkeypatch):
    monkeypatch.setenv("PM_MIROFISH_STATE_DIR", str(tmp_path))
    posted = tmp_path / "posted"
    posted.mkdir()
    slot = datetime(2026, 11, 26, 4, 0, tzinfo=UTC)
    now = slot + timedelta(minutes=6)
    row = {
        "schema_version": "polymarket-mirofish/v1",
        "as_of": slot.isoformat(),
        "expires_at": (slot + timedelta(hours=4)).isoformat(),
    }
    (posted / "run.json").write_text(json.dumps(row))
    assert wd.pm_artifact(slot, now)
    assert not wd.pm_artifact(slot + timedelta(hours=4), slot + timedelta(hours=4, minutes=6))
    assert not wd.pm_artifact(slot, slot + timedelta(hours=5))
