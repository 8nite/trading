"""Top-layer hook and producer contracts for the HSI MiroFish driver."""
import fcntl
import hashlib
import importlib.util
import json
import pathlib
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent / "scripts"
HKT = ZoneInfo("Asia/Hong_Kong")


def load(name, filename):
    sys.path.insert(0, str(SCRIPTS))
    old_argv = sys.argv
    sys.argv = [filename]
    try:
        spec = importlib.util.spec_from_file_location(name, SCRIPTS / filename)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.argv = old_argv


def hsi_run(**kw):
    run = {
        "schema_version": "hsi-mirofish-rehearsal/v1",
        "run_id": "run-1",
        "date": "2026-09-09",
        "run_session": "2026-09-09",
        "target_session": "2026-09-10",
        "generated_at": "2026-09-09T14:00:00+00:00",
        "status": "ok",
        "synthetic": False,
        "decision_grade": True,
        "dashboard_delivered": True,
        "project_id": "project-1",
        "simulation_id": "sim-1",
        "seed": {"sha256": "a" * 64, "bytes": 1234, "stale_seed": False},
        "run": {"runner_status": "completed", "rounds": 6, "actions": 120, "completed": True},
        "verdict": {"sentiment": 0.1, "panic": 0.1, "volatility": "normal",
                    "confidence": 0.8, "summary": "calm"},
        "gate": {"action": "normal", "triggered": False,
                 "reason": "below thresholds", "thresholds": {}},
        "errors": [],
    }
    run.update(kw)
    return run


def test_hsi_risk_off_builds_provenance_complete_session_hook():
    driver = load("mirofish_rehearsal", "mirofish-rehearsal.py")
    run = hsi_run(
        verdict={"sentiment": -0.6, "panic": 0.7, "volatility": "high",
                 "confidence": 0.8, "summary": "panic"},
        gate={"action": "risk_off", "triggered": True, "reason": "panic 0.70 >= 0.6",
              "thresholds": {"panic": 0.6, "sentiment": -0.4}},
    )
    hook = driver.build_opportunity(run)
    assert hook["system"] == "hsi"
    assert hook["kind"] == "risk.review_requested"
    assert hook["severity"] == "high"
    assert hook["instrument"] == "HSI"
    assert hook["session"] == "2026-09-10"
    assert hook["expires_at"] == "2026-09-10T08:00:00+00:00"  # 16:00 HKT close
    assert hook["evidence"]["sources"] == ["mirofish_runs"]
    assert hook["evidence"]["simulation_id"] == "sim-1"
    assert hook["evidence"]["seed_sha256"] == "a" * 64
    assert hook["evidence"]["run_id"] == "run-1"
    blob = str(hook).lower()
    for banned in ("lots", "shares", "qty", "market_buy", "market_sell"):
        assert f'"{banned}"' not in blob


def test_hsi_calm_run_emits_no_hook():
    driver = load("mirofish_rehearsal", "mirofish-rehearsal.py")
    assert driver.build_opportunity(hsi_run()) is None
    assert driver.build_opportunity(hsi_run(status="error")) is None
    assert driver.build_opportunity(None) is None


@pytest.mark.parametrize(("section", "field", "value"), [
    ("run", "schema_version", "hsi-mirofish-rehearsal/v0"),
    ("run", "run_id", ""),
    ("run", "project_id", None),
    ("run", "simulation_id", ""),
    ("run", "synthetic", True),
    ("run", "decision_grade", False),
    ("run", "errors", ["failed"]),
    ("run", "target_session", "2026-09-11"),
    ("seed", "sha256", "bad"),
    ("seed", "bytes", 0),
    ("seed", "stale_seed", True),
    ("progress", "runner_status", "stopped"),
    ("progress", "rounds", 0),
    ("progress", "actions", 0),
])
def test_hsi_hook_rejects_bad_provenance(section, field, value):
    driver = load("mirofish_rehearsal", "mirofish-rehearsal.py")
    run = hsi_run(
        verdict={"sentiment": -0.6, "panic": 0.7, "volatility": "high",
                 "confidence": 0.8, "summary": "panic"},
        gate={"action": "risk_off", "triggered": True, "reason": "panic"},
    )
    target = {"run": run, "seed": run["seed"], "progress": run["run"]}[section]
    target[field] = value
    assert driver.build_opportunity(run) is None


def test_hsi_dryrun_never_builds_hook():
    driver = load("mirofish_rehearsal", "mirofish-rehearsal.py")
    run = hsi_run(status="dryrun", synthetic=True, decision_grade=False)
    assert driver.build_opportunity(run) is None


@pytest.mark.parametrize("verdict", [
    {"sentiment": 0.0, "panic": 0.0, "volatility": "normal", "summary": "missing confidence"},
    {"sentiment": 2.0, "panic": 0.0, "volatility": "normal", "confidence": 0.8, "summary": "range"},
    {"sentiment": 0.0, "panic": 0.0, "volatility": "extreme", "confidence": 0.8, "summary": "vol"},
    {"sentiment": 0.0, "panic": 0.0, "volatility": "normal", "confidence": 0.8, "summary": "x" * 201},
    {"sentiment": False, "panic": 0.0, "volatility": "normal", "confidence": 0.8, "summary": "bool"},
])
def test_extract_verdict_rejects_malformed_instead_of_neutral_default(monkeypatch, verdict):
    driver = load("mirofish_rehearsal", "mirofish-rehearsal.py")
    monkeypatch.setattr(driver, "api", lambda *a, **k: {"data": {"response": json.dumps(verdict)}})
    with pytest.raises(ValueError):
        driver.extract_verdict("sim-1")


def test_run_timing_uses_hkt_and_skips_holidays():
    driver = load("mirofish_rehearsal", "mirofish-rehearsal.py")
    assert driver.run_timing(datetime(2026, 11, 26, 6, 0, tzinfo=HKT)) == (
        driver.date(2026, 11, 26), driver.date(2026, 11, 26),
    )
    assert driver.run_timing(datetime(2026, 10, 16, 18, 0, tzinfo=HKT)) == (
        driver.date(2026, 10, 16), driver.date(2026, 10, 20),
    )


def test_hk_holiday_main_clean_skips_without_sidecar(monkeypatch):
    driver = load("mirofish_rehearsal", "mirofish-rehearsal.py")
    monkeypatch.setattr(driver, "ENABLED", True)
    monkeypatch.setattr(driver, "DRYRUN", False)
    monkeypatch.setattr(driver, "api", lambda *a, **k: pytest.fail("holiday reached sidecar"))
    assert driver.main(datetime(2026, 12, 25, 19, 0, tzinfo=HKT)) == 0


def test_run_ids_are_unique():
    driver = load("mirofish_rehearsal", "mirofish-rehearsal.py")
    now = datetime(2026, 11, 26, 6, 0, tzinfo=HKT)
    assert driver.base_run("ok", now)["run_id"] != driver.base_run("ok", now)["run_id"]


def test_seed_hash_and_bytes_match_exact_sent_seed(monkeypatch):
    driver = load("mirofish_rehearsal", "mirofish-rehearsal.py")
    monkeypatch.setattr(driver, "DRYRUN", False)
    seed = b"# exact seed\n"
    monkeypatch.setattr(driver, "build_seed", lambda now: (seed, {"stale_seed": False}))

    def stop_after_seed(*args, **kwargs):
        raise RuntimeError("stop after seed")

    monkeypatch.setattr(driver, "api", stop_after_seed)
    run = driver.base_run("running", datetime(2026, 11, 26, 6, 0, tzinfo=HKT))
    with pytest.raises(RuntimeError, match="stop after seed"):
        driver.simulate(run)
    assert run["seed"]["sha256"] == hashlib.sha256(seed).hexdigest()
    assert run["seed"]["bytes"] == len(seed)
    assert run["seed"]["stale_seed"] is False


def test_dashboard_push_failure_makes_run_non_decision_grade(monkeypatch):
    driver = load("mirofish_rehearsal", "mirofish-rehearsal.py")
    run = hsi_run()
    monkeypatch.setattr(driver, "push_trace", lambda run: True)
    monkeypatch.setattr(driver, "push_opportunity", lambda run: True)
    monkeypatch.setattr(driver, "push", lambda run: False)
    assert driver.deliver_run(run) is False
    assert run["status"] == "error"
    assert run["decision_grade"] is False
    assert run["dashboard_delivered"] is False
    assert run["errors"] == ["dashboard delivery failed"]


def test_successful_delivery_is_decision_grade(monkeypatch):
    driver = load("mirofish_rehearsal", "mirofish-rehearsal.py")
    run = hsi_run(decision_grade=False, dashboard_delivered=False)
    monkeypatch.setattr(driver, "push_trace", lambda run: True)
    monkeypatch.setattr(driver, "push_opportunity", lambda run: True)
    monkeypatch.setattr(driver, "push", lambda run: True)
    assert driver.deliver_run(run) is True
    assert run["status"] == "ok"
    assert run["decision_grade"] is True
    assert run["dashboard_delivered"] is True


def test_stale_seed_delivery_is_never_decision_grade(monkeypatch):
    driver = load("mirofish_rehearsal", "mirofish-rehearsal.py")
    run = hsi_run()
    run["seed"]["stale_seed"] = True
    monkeypatch.setattr(driver, "push_trace", lambda run: True)
    monkeypatch.setattr(driver, "push_opportunity", lambda run: pytest.fail("stale hook pushed"))
    monkeypatch.setattr(driver, "push", lambda run: True)
    assert driver.deliver_run(run) is True  # the error row itself was delivered
    assert run["status"] == "error"
    assert run["decision_grade"] is False
    assert run["errors"] == ["run failed decision-grade validation"]


def test_dryrun_is_synthetic_and_never_decision_grade(monkeypatch, tmp_path):
    driver = load("mirofish_rehearsal", "mirofish-rehearsal.py")
    monkeypatch.setattr(driver, "ENABLED", False)
    monkeypatch.setattr(driver, "DRYRUN", True)
    monkeypatch.setattr(driver, "RUNS_PATH", str(tmp_path / "runs.jsonl"))
    monkeypatch.setattr(driver, "RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setattr(driver, "push_trace", lambda run: True)
    monkeypatch.setattr(driver, "push", lambda run: True)
    monkeypatch.setattr(driver, "push_opportunity", lambda run: pytest.fail("dry-run hook pushed"))
    assert driver.main(datetime(2026, 11, 26, 6, 0, tzinfo=HKT)) == 0
    row = json.loads((tmp_path / "runs.jsonl").read_text().splitlines()[-1])
    assert row["status"] == "dryrun"
    assert row["synthetic"] is True
    assert row["decision_grade"] is False
    assert row["seed"]["sha256"] == hashlib.sha256(b"").hexdigest()
    assert row["seed"]["bytes"] == 0


def _current_session_run():
    return hsi_run(
        date="2026-11-26", run_session="2026-11-26", target_session="2026-11-26",
        generated_at="2026-11-25T22:00:00+00:00",
    )


def test_same_session_valid_run_is_reused_and_repushed(monkeypatch, tmp_path):
    driver = load("mirofish_rehearsal", "mirofish-rehearsal.py")
    runs_path = tmp_path / "runs.jsonl"
    runs_path.write_text(json.dumps(_current_session_run()) + "\n")
    monkeypatch.setattr(driver, "ENABLED", True)
    monkeypatch.setattr(driver, "DRYRUN", False)
    monkeypatch.setattr(driver, "RUNS_PATH", str(runs_path))
    monkeypatch.setattr(driver, "RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setattr(driver, "api", lambda *a, **k: pytest.fail("simulation should not rerun"))
    pushed = []
    monkeypatch.setattr(driver, "push_trace", lambda run: True)
    monkeypatch.setattr(driver, "push_opportunity", lambda run: True)
    monkeypatch.setattr(driver, "push", lambda run: pushed.append(run["run_id"]) or True)
    assert driver.main(datetime(2026, 11, 26, 6, 0, tzinfo=HKT)) == 0
    assert pushed == ["run-1"]
    assert json.loads(runs_path.read_text().splitlines()[-1])["run_id"] == "run-1"


def test_per_session_flock_is_nonblocking(monkeypatch, tmp_path):
    driver = load("mirofish_rehearsal", "mirofish-rehearsal.py")
    monkeypatch.setattr(driver, "ENABLED", True)
    monkeypatch.setattr(driver, "DRYRUN", False)
    monkeypatch.setattr(driver, "RUNS_PATH", str(tmp_path / "runs.jsonl"))
    monkeypatch.setattr(driver, "RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setattr(driver, "api", lambda *a, **k: pytest.fail("locked run reached sidecar"))
    lock = driver.acquire_session_lock("2026-11-26")
    assert lock is not None
    try:
        assert driver.main(datetime(2026, 11, 26, 6, 0, tzinfo=HKT)) == 0
        assert driver.acquire_session_lock("2026-11-26") is None
    finally:
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        lock.close()


def test_mt4_hook_requires_fresh_bars_and_event():
    ctx = load("mt4_mirofish_context", "mt4-mirofish-context.py")
    fresh = {"runtime": {"bars": {"symbols": {"XAUUSD": {"stale": False, "age_seconds": 42}}}}}
    stale = {"runtime": {"bars": {"symbols": {"XAUUSD": {"stale": True, "age_seconds": 99999}}}}}
    assert ctx.bar_status(fresh, "XAUUSD") == {"stale": False, "age_seconds": 42}
    assert ctx.bar_status(stale, "XAUUSD")["stale"] is True
    assert ctx.bar_status(fresh, "NOPE") is None

    hook = ctx.build_hook("XAUUSD", "FOMC minutes tonight", {"stale": False, "age_seconds": 42})
    assert hook["system"] == "mt4"
    assert hook["kind"] == "review_requested"
    assert hook["instrument"] == "XAUUSD"
    assert datetime.fromisoformat(hook["expires_at"]) > datetime.now(HKT)
    blob = str(hook).lower()
    for banned in ("lots", "shares", "qty", "market_buy", "market_sell", "exec"):
        assert f'"{banned}"' not in blob
