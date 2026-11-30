"""Offline checks for the stdlib-only Polymarket MiroFish producer."""

from __future__ import annotations

import fcntl
import json
import os
import time

import pytest

from scripts import mirofish_polymarket as producer


def test_extract_forecast_requires_exact_finite_btc_eth_json():
    valid = '{"BTC":{"p_up":0.7,"confidence":0.9},"ETH":{"p_up":0.3,"confidence":0.8}}'
    assert producer._extract_forecast(f"report\n```json\n{valid}\n```") == \
        json.loads(valid)
    for invalid in (
        '{"BTC":{"p_up":true,"confidence":0.9},"ETH":{"p_up":0.3,"confidence":0.8}}',
        '{"BTC":{"p_up":NaN,"confidence":0.9},"ETH":{"p_up":0.3,"confidence":0.8}}',
        '{"BTC":{"p_up":0.7,"confidence":0.9,"size":5},"ETH":{"p_up":0.3,"confidence":0.8}}',
        '{"BTC":{"p_up":0.7,"p_up":0.8,"confidence":0.9},"ETH":{"p_up":0.3,"confidence":0.8}}',
        '{"BTC":{"p_up":0.7,"confidence":0.9}}',
    ):
        with pytest.raises(producer.ProducerError):
            producer._extract_forecast(invalid)


def test_seed_document_names_up_tokens_and_hashes_seed():
    seed = {"as_of": time.time(), "spots": {"BTC": {"price": 63000}},
            "windows": [{"id": "btc-updown-5m-1", "up_token": "named-up-token"}]}
    document = producer._seed_document(seed)
    assert "named-up-token" in document
    assert "next four hours" in document
    assert "do not propose orders" in document


def test_build_artifact_is_strict_and_seed_bound():
    now = time.time()
    seed = {"as_of": now - 60, "spots": {}, "windows": []}
    forecast = {"BTC": {"p_up": 0.7, "confidence": 0.9},
                "ETH": {"p_up": 0.3, "confidence": 0.8}}
    artifact = producer._build_artifact(seed, forecast, "sim-1", 1, 2)
    assert artifact["schema_version"] == "polymarket-mirofish/v1"
    assert artifact["horizon"] == "4h"
    assert artifact["simulation_id"] == "sim-1"
    assert len(artifact["seed_sha256"]) == 64
    assert artifact["seed_sha256"] == producer.hashlib.sha256(json.dumps(
        seed, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest()


def test_atomic_persist_writes_private_json(tmp_path):
    path = tmp_path / "pending" / "run.json"
    producer._atomic_json(path, {"run_id": "run-1"})
    assert json.loads(path.read_text()) == {"run_id": "run-1"}
    assert os.stat(path).st_mode & 0o777 == 0o600


def test_explicit_hk_proxy_ignores_broad_no_proxy(monkeypatch):
    request = producer.urllib.request.Request("https://polymarket.nexvision.cc")
    request.timeout = 5
    handler = producer._ForcedProxyHandler({"https": "http://hk-proxy:8888"})
    monkeypatch.setattr(producer.urllib.request, "proxy_bypass",
                        lambda host: pytest.fail("explicit HK route was bypassed"))
    assert handler.proxy_open(request, "http://hk-proxy:8888", "https") is None
    assert request.host == "hk-proxy:8888"
    assert request.type == "https"


def test_disabled_guard_does_no_network(monkeypatch, tmp_path):
    monkeypatch.setenv("PM_MIROFISH_ENABLED", "0")
    monkeypatch.setattr(producer, "STATE_DIR", tmp_path / "unused")
    monkeypatch.setattr(producer, "_print_egress",
                        lambda: pytest.fail("egress must not run while disabled"))
    assert producer.main() == 0


def test_nonblocking_lock_skips_before_egress(monkeypatch, tmp_path):
    monkeypatch.setenv("PM_MIROFISH_ENABLED", "1")
    monkeypatch.setattr(producer, "STATE_DIR", tmp_path)
    monkeypatch.setattr(producer, "_print_egress",
                        lambda: pytest.fail("egress must not run while locked"))
    with open(tmp_path / "producer.lock", "a+") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert producer.main() == 0


def test_run_mirofish_uses_strict_report_chat(monkeypatch):
    valid = '{"BTC":{"p_up":0.7,"confidence":0.9},"ETH":{"p_up":0.3,"confidence":0.8}}'

    def fake_request(url, deadline, **kwargs):
        if url.endswith("/api/graph/ontology/generate"):
            data = {"project_id": "proj-1"}
        elif url.endswith("/api/graph/build"):
            data = {"task_id": "task-1"}
        elif url.endswith("/api/graph/project/proj-1"):
            data = {"graph_id": "graph-1"}
        elif url.endswith("/api/simulation/create"):
            data = {"simulation_id": "sim-1"}
        elif url.endswith("/api/simulation/prepare"):
            data = {"task_id": "task-2"}
        elif url.endswith("/api/report/generate"):
            data = {"status": "completed"}
        elif url.endswith("/api/report/by-simulation/sim-1"):
            data = {"markdown_content": "report without forecast JSON"}
        elif url.endswith("/api/report/chat"):
            data = {"response": valid}
        else:
            raise AssertionError(url)
        return {"success": True, "data": data}

    monkeypatch.setattr(producer, "_request_json", fake_request)
    monkeypatch.setattr(producer, "_wait_graph_task", lambda *a: {})
    monkeypatch.setattr(producer, "_wait_prepare", lambda *a: None)
    monkeypatch.setattr(producer, "_run_parallel_no_wait", lambda *a: (1, 2))
    forecast, simulation_id, rounds, actions = producer._run_mirofish(
        {"as_of": time.time(), "spots": {}, "windows": []}, time.monotonic() + 30)
    assert forecast == json.loads(valid)
    assert (simulation_id, rounds, actions) == ("sim-1", 1, 2)


def test_parallel_run_uses_one_round_and_no_wait(monkeypatch):
    calls = []

    def fake_request(url, deadline, *, payload=None, **kwargs):
        calls.append((url, payload))
        if url.endswith("/api/simulation/start"):
            return {"success": True, "data": {"status": "started"}}
        if url.endswith("/run-status"):
            return {"success": True, "data": {
                "runner_status": "completed", "current_round": 1,
                "total_actions_count": 4,
            }}
        raise AssertionError(url)

    monkeypatch.setattr(producer, "_request_json", fake_request)
    assert producer._run_parallel_no_wait("http://127.0.0.1:5001", "sim-1",
                                          time.monotonic() + 30) == (1, 4)
    assert calls[0][1] == {
        "simulation_id": "sim-1", "platform": "parallel",
        "max_rounds": 1, "wait_for_commands": False,
    }
    assert calls[1][0].endswith("/api/simulation/sim-1/run-status")

