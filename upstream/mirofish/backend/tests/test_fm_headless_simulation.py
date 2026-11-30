"""Offline FM handoff tests, including a real OASIS loop with a loopback LLM."""
import json
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from flask import Flask

from app.api import simulation as simulation_api
from app.services.simulation_manager import SimulationStatus
from app.services.simulation_runner import RunnerStatus, SimulationRunner


@pytest.mark.parametrize("value", ["false", 0, None, []])
def test_wait_for_commands_requires_a_json_boolean(value, monkeypatch):
    def unexpected_manager():
        raise AssertionError("invalid request must stop before loading simulation")

    monkeypatch.setattr(simulation_api, "SimulationManager", unexpected_manager)
    app = Flask(__name__)
    with app.test_request_context(
        "/api/simulation/start", method="POST",
        json={"simulation_id": "isolated-test", "wait_for_commands": value},
    ):
        response, status = simulation_api.start_simulation()
    assert status == 400
    assert "wait_for_commands" in response.get_json()["error"]


@pytest.mark.parametrize("value", [True, False])
def test_start_api_forwards_wait_policy(value, monkeypatch):
    state = SimpleNamespace(status=SimulationStatus.READY)
    monkeypatch.setattr(
        simulation_api, "SimulationManager",
        lambda: SimpleNamespace(get_simulation=lambda _: state),
    )
    calls = []

    def start(_cls, **kwargs):
        calls.append(kwargs)
        return SimpleNamespace(to_dict=lambda: {"runner_status": "running"})

    monkeypatch.setattr(SimulationRunner, "start_simulation", classmethod(start))
    app = Flask(__name__)
    with app.test_request_context(
        "/api/simulation/start", method="POST",
        json={"simulation_id": "isolated-test", "platform": "reddit",
              "wait_for_commands": value},
    ):
        response = simulation_api.start_simulation()
    assert response.get_json()["success"] is True
    assert calls[0]["wait_for_commands"] is value


def test_headless_reddit_finishes_with_real_action_telemetry(tmp_path, monkeypatch):
    class Stub(BaseHTTPRequestHandler):
        calls = 0

        def log_message(self, *_args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            type(self).calls += 1
            payload = json.dumps({
                "id": f"offline-{type(self).calls}", "object": "chat.completion",
                "created": 1, "model": "gpt-4o-mini",
                "choices": [{"index": 0, "finish_reason": "tool_calls",
                             "message": {"role": "assistant", "content": None,
                                         "tool_calls": [{
                                             "id": f"action-{type(self).calls}",
                                             "type": "function",
                                             "function": {
                                                 "name": "create_post",
                                                 "arguments": '{"content":"Offline fixture action."}',
                                             }}]}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    sim_id = "isolated-headless-reddit"
    sim_dir = tmp_path / sim_id
    sim_dir.mkdir()
    configs = [{"agent_id": i, "entity_name": f"Fixture {i}",
                "active_hours": list(range(24)), "activity_level": 1.0}
               for i in range(3)]
    config = {
        "simulation_id": sim_id, "agent_configs": configs,
        "time_config": {"total_simulation_hours": 2, "minutes_per_round": 60,
                        "agents_per_hour_min": 3, "agents_per_hour_max": 3},
        "event_config": {"initial_posts": [
            {"poster_agent_id": 0, "content": "First fixture seed."},
            {"poster_agent_id": 0, "content": "Second fixture seed."},
        ]},
    }
    (sim_dir / "simulation_config.json").write_text(json.dumps(config))
    profiles = [{"user_id": i, "username": f"fixture_{i}", "name": f"Fixture {i}",
                 "bio": "Offline test agent.", "persona": "Post short test observations.",
                 "karma": 0, "created_at": "2026-01-01", "age": 30,
                 "gender": "other", "mbti": "ISTJ", "country": "US",
                 "profession": "test agent", "interested_topics": ["testing"]}
                for i in range(3)]
    (sim_dir / "reddit_profiles.json").write_text(json.dumps(profiles))
    monkeypatch.setattr(SimulationRunner, "RUN_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(
        SimulationRunner, "_sync_simulation_status",
        classmethod(lambda *_args, **_kwargs: None),
    )
    monkeypatch.setenv("LLM_API_KEY", "offline-fixture")
    monkeypatch.setenv("LLM_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
    monkeypatch.setenv("LLM_MODEL_NAME", "gpt-4o-mini")
    monkeypatch.setenv("MIROFISH_CONCURRENCY", "3")
    monkeypatch.setenv("MIROFISH_SEED", "42")
    monkeypatch.delenv("LLM_BOOST_API_KEY", raising=False)
    try:
        state = SimulationRunner.start_simulation(
            sim_id, platform="reddit", max_rounds=2, wait_for_commands=False,
        )
        deadline = time.monotonic() + 45
        while state.runner_status in {RunnerStatus.RUNNING, RunnerStatus.STARTING}:
            assert time.monotonic() < deadline, "headless simulation did not terminate"
            time.sleep(0.25)
            state = SimulationRunner.get_run_state(sim_id)
        assert state.runner_status == RunnerStatus.COMPLETED, state.error
        assert state.current_round == 2 and state.reddit_completed is True
        assert Stub.calls >= 6
        log_path = sim_dir / "reddit" / "actions.jsonl"
        entries = [json.loads(line) for line in log_path.read_text().splitlines()]
        actions = [e for e in entries if "event_type" not in e]
        with sqlite3.connect(sim_dir / "reddit_simulation.db") as db:
            actual = db.execute(
                "SELECT COUNT(*) FROM trace WHERE action NOT IN ('refresh','sign_up')"
            ).fetchone()[0]
        assert state.to_dict()["total_actions_count"] == len(actions) == actual
        assert sum(e["round"] == 0 for e in actions) == 2
        assert any(e.get("event_type") == "simulation_end" for e in entries)
    finally:
        process = SimulationRunner._processes.get(sim_id)
        if process is not None:
            SimulationRunner.stop_simulation(sim_id)
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=3)
        SimulationRunner._run_states.pop(sim_id, None)
        SimulationRunner._graph_memory_enabled.pop(sim_id, None)
