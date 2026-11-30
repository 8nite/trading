"""SIGTERM handler must identify the next clean exit (Gate-1 forensics).

2026-10-22 the engine exited 0 with zero log context (silent inline
lambda); attributing it cost a full Prometheus+Loki+events drill.
_on_sigterm now logs signum+pid+engine-uptime at WARNING so Loki shows
the cause, and a silent exit 0 with NO such line means an in-app path.
"""
import logging

import pytest

import api


def _patch_runtime(monkeypatch, started_at):
    class FakeRT:
        def __init__(self):
            self.started_at = started_at
            self.stopped = False

        def stop(self):
            self.stopped = True

    rt = FakeRT()
    monkeypatch.setattr("engine.appwiring.get_runtime",
                        lambda create=False: rt)
    return rt


def test_sigterm_logs_uptime_and_exits_zero(monkeypatch, caplog):
    rt = _patch_runtime(monkeypatch, started_at=1000.0)
    monkeypatch.setattr("time.time", lambda: 4600.0)
    with caplog.at_level(logging.WARNING):
        with pytest.raises(SystemExit) as exc:
            api._on_sigterm(15, None)
    assert exc.value.code == 0
    assert rt.stopped  # durable flush still runs
    assert "SIGTERM received" in caplog.text
    assert "signum=15" in caplog.text
    assert "engine_uptime=3600s" in caplog.text


def test_sigterm_survives_missing_runtime(monkeypatch, caplog):
    monkeypatch.setattr("engine.appwiring.get_runtime",
                        lambda create=False: None)
    with caplog.at_level(logging.WARNING):
        with pytest.raises(SystemExit) as exc:
            api._on_sigterm(15, None)
    assert exc.value.code == 0
    assert "engine_uptime=?" in caplog.text
