"""Env-hygiene guard tests (fm2-env-hygiene).

A duplicated key in .env is a silent-override hazard under last-occurrence-
wins dotenv semantics (the CHAN_MIN_GAIN 0.10 -> 0.05 silent revert). The
guard turns re-introduction of duplicate keys into a hard failure before
trading, and is wired into main.cmd_run as a fast preflight (no network).
"""

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import main as main_mod  # noqa: E402
import pytest  # noqa: E402

GUARD = REPO / "env_guard.py"
LIVE_ENV = REPO / ".env"


def _run_guard(path):
    return subprocess.run(
        [sys.executable, str(GUARD), str(path)],
        capture_output=True, text=True, timeout=30,
    )


def test_guard_passes_pristine_fixture(tmp_path):
    env = tmp_path / ".env"
    env.write_text("A=1\n# comment line\nB=2\nC=3\n", encoding="utf-8")
    proc = _run_guard(env)
    assert proc.returncode == 0, proc.stderr


def test_guard_fails_on_injected_duplicate(tmp_path):
    """Second CHAN_MIN_GAIN= line must fail the guard, naming the key only."""
    env = tmp_path / ".env"
    env.write_text(
        "CHAN_MIN_GAIN=0.05\nOTHER=1\nCHAN_MIN_GAIN=0.10\n",
        encoding="utf-8",
    )
    proc = _run_guard(env)
    assert proc.returncode != 0, (proc.stdout, proc.stderr)
    output = proc.stderr + proc.stdout
    assert "CHAN_MIN_GAIN" in output
    # guard reports keys/line numbers, never values (secrets stay redacted)
    assert "0.05" not in output and "0.10" not in output


def test_guard_missing_file_fails(tmp_path):
    proc = _run_guard(tmp_path / "missing.env")
    assert proc.returncode != 0


def test_live_env_has_no_duplicate_keys():
    """Live algo-trading/.env must contain exactly one active occurrence per key."""
    assert LIVE_ENV.exists(), "live .env missing"
    proc = _run_guard(LIVE_ENV)
    assert proc.returncode == 0, proc.stderr


def test_cmd_run_preflight_blocks_duplicates(monkeypatch):
    """A failing env preflight must abort before ETL/trading."""
    def _boom():
        raise RuntimeError("env guard: duplicate keys")

    monkeypatch.setattr(main_mod, "_preflight_env_guard", _boom)
    called = []
    monkeypatch.setattr(main_mod, "cmd_etl", lambda: called.append("etl"))
    monkeypatch.setattr(main_mod, "cmd_signals", lambda: called.append("signals"))
    with pytest.raises(RuntimeError, match="duplicate keys"):
        main_mod.cmd_run()
    assert called == []


def test_cmd_run_preflight_runs_before_trading(monkeypatch):
    """Preflight runs first, then ETL, then the signal/trading pass."""
    order = []
    monkeypatch.setattr(main_mod, "_preflight_env_guard", lambda: order.append("guard"))
    monkeypatch.setattr(main_mod, "cmd_etl", lambda: order.append("etl"))
    monkeypatch.setattr(main_mod, "cmd_signals", lambda: order.append("signals"))
    main_mod.cmd_run()
    assert order == ["guard", "etl", "signals"]
