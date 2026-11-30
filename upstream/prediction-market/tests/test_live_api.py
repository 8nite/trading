"""Live pilot read-only surface (Gate 5): /api/engine/live/*.

Covers the two oversight endpoints the dashboard polls for real trading
results — fills ledger + pilot state (halt/slot/notional/counts). Hermetic
(fake DB per test, no network, no keys); live-network proof is manual.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from engine.config import config
from engine.state import reset_state_for_tests
from engine.storage import EngineRepository
from engine.tape import TapeLog


@pytest.fixture()
def clean_engine(tmp_path, monkeypatch):
    from engine import appwiring as aw

    reset_state_for_tests()
    TapeLog._shared_instance = None
    aw.reset_runtime_for_tests()
    db = tmp_path / "engine.db"
    monkeypatch.setattr(config, "ENGINE_DB_PATH", str(db))
    yield db
    aw.reset_runtime_for_tests()
    reset_state_for_tests()
    TapeLog._shared_instance = None


@pytest.fixture()
def api_mod():
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import api

    yield api


def _seed_live(db, n=3):
    repo = EngineRepository(str(db))
    base = time.time() - 100
    for i in range(n):
        repo.save_live_fill({
            "arm_id": f"arm-{i}", "window_id": f"btc-updown-5m-{1787361000 + i}",
            "token_id": f"tok-{i}", "side": "BUY", "kind": "TAKER",
            "limit_cents": 30, "size": 5, "avg_fill_cents": None,
            "status": "POSTED_FOK" if i < n - 1 else "REJECTED",
            "reason": "" if i < n - 1 else "ask above limit",
            "polymarket_order_id": f"0x{i:04d}" if i < n - 1 else None,
            "tx_hash": None, "ts": base + i,
        })
    return repo


def test_live_fills_shape_and_limit(clean_engine, api_mod):
    _seed_live(clean_engine, n=3)
    client = api_mod.app.test_client()
    resp = client.get("/api/engine/live/fills")
    assert resp.status_code == 200
    fills = json.loads(resp.data)
    assert len(fills) == 3
    assert fills[0]["arm_id"] == "arm-2"  # newest-first
    for key in ("window_id", "token_id", "side", "kind", "limit_cents",
                "size", "status", "polymarket_order_id", "tx_hash", "ts"):
        assert key in fills[0], key
    # no key material rides along
    blob = resp.data.decode()
    assert "private" not in blob.lower() and "api_secret" not in blob.lower()

    resp = client.get("/api/engine/live/fills?limit=2")
    assert resp.status_code == 200
    assert len(json.loads(resp.data)) == 2

    resp = client.get("/api/engine/live/fills?limit=abc")
    assert resp.status_code == 400


def test_live_fills_empty_db(clean_engine, api_mod):
    client = api_mod.app.test_client()
    resp = client.get("/api/engine/live/fills")
    assert resp.status_code == 200
    assert json.loads(resp.data) == []


def test_live_status_shape(clean_engine, api_mod, monkeypatch):
    repo = _seed_live(clean_engine, n=2)
    repo.set_halt("test halt")
    monkeypatch.setenv("ENGINE_LIVE_TRADING_ENABLED", "1")
    monkeypatch.setenv("ENGINE_LIVE_AUTO_PILOT", "1")
    client = api_mod.app.test_client()
    resp = client.get("/api/engine/live/status")
    assert resp.status_code == 200
    body = json.loads(resp.data)
    assert body["live_enabled"] is True
    assert body["auto_pilot"] is True
    assert body["halt"]["reason"] == "test halt"
    assert isinstance(body["slot_held"], list)
    assert body["total_fills"] == 2
    assert body["counts_by_status"].get("POSTED_FOK") == 1
    assert body["counts_by_status"].get("REJECTED") == 1
    assert body["daily_cap_usd"] > 0
    assert "ts" in body
    blob = resp.data.decode()
    assert "private" not in blob.lower() and "api_secret" not in blob.lower()


def test_live_status_degraded_no_halt(clean_engine, api_mod, monkeypatch):
    monkeypatch.setenv("ENGINE_LIVE_TRADING_ENABLED", "0")
    monkeypatch.setenv("ENGINE_LIVE_AUTO_PILOT", "0")
    client = api_mod.app.test_client()
    resp = client.get("/api/engine/live/status")
    assert resp.status_code == 200
    body = json.loads(resp.data)
    assert body["live_enabled"] is False
    assert body["halt"] is None
    assert body["total_fills"] == 0
