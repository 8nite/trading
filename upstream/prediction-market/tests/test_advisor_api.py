"""Advisor API auth, immutable replay, status, and seed privacy."""

from __future__ import annotations

import json
import time

import pytest

import api
from engine.config import config
from engine.state import get_state, reset_state_for_tests
from engine.tape import TapeLog

TOKEN = "test-advisor-token"
WINDOW_ID = "btc-updown-5m-1800000000"


@pytest.fixture()
def clean_advisor_api(tmp_path, monkeypatch):
    from engine import appwiring
    reset_state_for_tests()
    TapeLog._shared_instance = None
    appwiring.reset_runtime_for_tests()
    monkeypatch.setattr(config, "ENGINE_DB_PATH", str(tmp_path / "api.db"))
    monkeypatch.setattr(config, "ENGINE_MIROFISH_INGEST_TOKEN", TOKEN)
    monkeypatch.setattr(config, "ENGINE_MIROFISH_MODE", "shadow")
    monkeypatch.setattr(config, "ENGINE_LIVE_TRADING_ENABLED", False)
    monkeypatch.setattr(config, "ENGINE_LIVE_AUTO_PILOT", False)
    yield api.app.test_client()
    appwiring.reset_runtime_for_tests()
    reset_state_for_tests()
    TapeLog._shared_instance = None


def _auth(token=TOKEN):
    return {"Authorization": f"Bearer {token}"}


def _post(client, artifact, token=TOKEN):
    return client.post("/api/engine/advisor/artifact",
                       data=json.dumps(artifact),
                       content_type="application/json",
                       headers=_auth(token))


def test_artifact_auth_fail_closed_and_body_limit(clean_advisor_api,
                                                   advisor_artifact):
    client = clean_advisor_api
    artifact = advisor_artifact()
    assert client.post("/api/engine/advisor/artifact",
                       data=json.dumps(artifact),
                       content_type="application/json").status_code == 401
    assert _post(client, artifact, token="wrong").status_code == 401
    assert _post(client, artifact).status_code == 200

    config.ENGINE_MIROFISH_INGEST_TOKEN = ""
    assert _post(client, artifact).status_code == 503
    config.ENGINE_MIROFISH_INGEST_TOKEN = TOKEN

    oversized = b"x" * (api._ADVISOR_MAX_BODY_BYTES + 1)
    response = client.post("/api/engine/advisor/artifact", data=oversized,
                           content_type="application/json", headers=_auth())
    assert response.status_code == 413
    response = client.post("/api/engine/advisor/artifact", data="not-json",
                           content_type="application/json", headers=_auth())
    assert response.status_code == 400
    duplicate = '{"schema_version":"polymarket-mirofish/v1","schema_version":"other"}'
    response = client.post("/api/engine/advisor/artifact", data=duplicate,
                           content_type="application/json", headers=_auth())
    assert response.status_code == 400


def test_artifact_validation_replay_and_conflict(clean_advisor_api,
                                                 advisor_artifact):
    client = clean_advisor_api
    artifact = advisor_artifact()
    stored = _post(client, artifact)
    assert stored.status_code == 200
    assert stored.get_json()["result"] == "stored"

    replay = _post(client, artifact)
    assert replay.status_code == 200
    assert replay.get_json()["result"] == "replay"

    conflict = dict(artifact)
    conflict["forecasts"] = {
        "BTC": {"p_up": 0.2, "confidence": 0.9},
        "ETH": {"p_up": 0.3, "confidence": 0.8},
    }
    assert _post(client, conflict).status_code == 409

    invalid = dict(artifact)
    invalid["run_id"] = "run-invalid"
    invalid["order"] = {"side": "BUY"}
    response = _post(client, invalid)
    assert response.status_code == 400
    assert "unknown" in response.get_json()["detail"]


def test_status_is_sanitized(clean_advisor_api, advisor_artifact):
    client = clean_advisor_api
    assert _post(client, advisor_artifact()).status_code == 200
    response = client.get("/api/engine/advisor/status")
    assert response.status_code == 200
    body = response.get_json()
    assert body["effective_mode"] == "shadow"
    assert body["latest"]["run_id"] == "run-1"
    assert body["counters"]["loaded"] >= 1
    assert TOKEN not in json.dumps(body)
    assert "ENGINE_MIROFISH_INGEST_TOKEN" not in body


def test_seed_contains_only_public_compact_market_inputs(clean_advisor_api):
    client = clean_advisor_api
    state = get_state()
    now = time.time()
    state.update_spot("BTC", {"price": 63000.0, "ts": now, "source": "fake"})
    state.update_spot("ETH", {"price": 3100.0, "ts": now, "source": "fake"})
    state.update_spot("DOGE", {"price": 1.0, "ts": now})
    base = {"asset": "BTC", "timeframe": "5m", "window_start": now - 60,
            "window_end": now + 240, "strike": 63000.0,
            "up_token": "up-1", "down_token": "down-1",
            "condition_id": "cond-1"}
    state.upsert_window({**base, "id": WINDOW_ID, "status": "ACTIVE"})
    state.upsert_window({**base, "id": "eth-updown-15m-1", "asset": "ETH",
                         "timeframe": "15m", "status": "EXPIRING",
                         "up_token": "up-2", "down_token": "down-2"})
    state.upsert_window({**base, "id": "btc-updown-5m-settled",
                         "status": "SETTLED"})
    state.upsert_window({**base, "id": "btc-updown-1h-1",
                         "timeframe": "1h", "status": "ACTIVE"})
    state.upsert_window({**base, "id": "doge-updown-5m-1", "asset": "DOGE",
                         "status": "ACTIVE"})
    state.set_fair(WINDOW_ID, {"p_up": 0.62, "confidence": 0.8})
    state.update_book("up-1", {"best_bid": 48, "best_ask": 52,
                               "mid": 50, "timestamp": now})
    state.update_book("down-1", {"best_bid": 48, "best_ask": 52,
                                 "mid": 50, "timestamp": now})
    state.broker_update(cash=999999.0, positions={"secret-position": 5},
                        open_orders=[{"secret-order": True}])

    response = client.get("/api/engine/advisor/seed")
    assert response.status_code == 200
    body = response.get_json()
    assert set(body) == {"as_of", "spots", "windows"}
    assert set(body["spots"]) == {"BTC", "ETH"}
    assert len(body["windows"]) == 2
    assert {window["id"] for window in body["windows"]} == {
        WINDOW_ID, "eth-updown-15m-1"}
    window = next(window for window in body["windows"]
                  if window["id"] == WINDOW_ID)
    assert set(window) == {
        "id", "asset", "timeframe", "status", "window_start", "window_end",
        "strike", "up_token", "down_token", "condition_id", "model", "quotes",
    }
    assert window["model"] == {"p_up": 0.62, "confidence": 0.8}
    assert window["quotes"]["up_token"]["best_ask"] == 52
    serialized = json.dumps(body)
    for forbidden in ("cash", "positions", "orders", "secret-position",
                      "secret-order", TOKEN, "ENGINE_MIROFISH_INGEST_TOKEN"):
        assert forbidden not in serialized
