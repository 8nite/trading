"""Paper-mirror-live shadow lane: /api/engine/mirror/* + gate parity.

Hermetic (fake DB per test, no network, no keys, no live tables touched).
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


def _intent(**kw):
    # Fixed ts: 2026-10-24 21:56Z = 17:56 ET (in-hours) with 240s to
    # window end (inside the 60s cutoff gate). time.time() is off-hours
    # in CI depending on wall clock — never use it here.
    base = {"window_id": "btc-updown-5m-1792878900",
            "token_id": "tok-1", "side": "BUY", "price_cents": 30,
            "size": 5, "kind": "TAKER", "ts": 1792878960.0}
    base.update(kw)
    return base


def test_mirror_evaluate_static_gates(clean_engine):
    from engine.mirror import mirror_evaluate
    repo = EngineRepository(str(clean_engine))
    ok, reason = mirror_evaluate(_intent(), repo)
    assert ok, reason
    # price cap rejects (live TAKER_MAX_PRICE_CENTS default 40)
    ok, reason = mirror_evaluate(
        _intent(price_cents=60), repo)
    assert not ok and "price cap" in reason
    # wrong size rejects
    ok, reason = mirror_evaluate(_intent(size=100), repo)
    assert not ok and "size" in reason
    # non-TAKER kinds reject (v1 entries-only, mirrors live)
    ok, reason = mirror_evaluate(_intent(kind="TRIM"), repo)
    assert not ok and "TAKER" in reason
    # per-window cap: 2 accepts then the 3rd skips
    from engine.mirror import mirror_record
    mirror_record(_intent(), True, "")
    mirror_record(_intent(), True, "")
    ok, reason = mirror_evaluate(_intent(), repo)
    assert not ok and "window cap" in reason


def test_mirror_endpoints_shape_and_degrade(clean_engine, api_mod):
    from engine.mirror import mirror_record
    mirror_record(_intent(), True, "")
    mirror_record(_intent(price_cents=60), False, "over price cap 60c")
    client = api_mod.app.test_client()
    resp = client.get("/api/engine/mirror/fills")
    assert resp.status_code == 200
    fills = json.loads(resp.data)
    assert len(fills) == 2
    assert fills[0]["status"] == "MIRROR_SKIP"
    for key in ("window_id", "token_id", "side", "kind", "limit_cents",
                "size", "status", "reason", "ts"):
        assert key in fills[0], key
    blob = resp.data.decode()
    assert "private" not in blob.lower() and "api_secret" not in blob.lower()

    resp = client.get("/api/engine/mirror/status")
    assert resp.status_code == 200
    body = json.loads(resp.data)
    assert body["counts_by_status"] == {
        "MIRROR_ACCEPT": 1, "MIRROR_SKIP": 1}
    assert body["total_verdicts"] == 2
    assert body["logic_version"] == 3
    assert "TAKER entries only" in body["scope"]
    funnel = {k: v for d in body["skip_funnel"] for k, v in d.items()}
    assert funnel.get("over price cap 60c") == 1


def test_mirror_uses_dst_and_shared_live_gates(clean_engine):
    from engine.live_exec import auto_static_gate
    from engine.mirror import mirror_evaluate
    repo = EngineRepository(str(clean_engine))

    def at(ts):
        return _intent(window_id=f"btc-updown-5m-{int(ts)-120}", ts=ts)

    winter = at(1793620800.0)  # 2026-11-02 12:00Z = 07:00 EST
    assert auto_static_gate(winter)[0] is False
    ok, reason = mirror_evaluate(winter, repo)
    assert not ok and "off-hours ET7" in reason
    winter = at(1793624400.0)  # 13:00Z = 08:00 EST
    assert auto_static_gate(winter)[0] is True
    assert mirror_evaluate(winter, repo)[0] is True
    winter = at(1793656800.0)  # 22:00Z = 17:00 EST
    assert mirror_evaluate(winter, repo)[0] is True


def test_mirror_dynamic_state_errors_fail_closed(clean_engine):
    from engine.mirror import mirror_evaluate

    class Broken:
        def mirror_window_count(self, window_id):
            raise RuntimeError("db down")

    ok, reason = mirror_evaluate(_intent(), Broken())
    assert not ok and "unreadable" in reason


def test_mirror_flag_uses_runtime_config(clean_engine, monkeypatch):
    from engine.mirror import mirror_enabled
    monkeypatch.setenv("ENGINE_PAPER_MIRROR_LIVE", "0")
    monkeypatch.setattr(config, "ENGINE_PAPER_MIRROR_LIVE", True)
    assert mirror_enabled() is True


def test_mirror_slot_blocks_second_window_until_release(clean_engine):
    # Regression: mirror_slot_held once threw AttributeError on sqlite3.Row
    # (.get), swallowed by the never-break-paper guard — the slot gate
    # silently never fired and 60 intents accepted where ~4 should have.
    from engine.mirror import mirror_evaluate, mirror_record
    repo = EngineRepository(str(clean_engine))
    base = 1793016000.0  # 12:00 UTC
    w1 = "btc-updown-5m-1793016000"
    w2 = "eth-updown-5m-1793016000"
    ok, reason = mirror_evaluate(_intent(window_id=w1, ts=base + 10), repo)
    assert ok, reason
    mirror_record(_intent(window_id=w1, ts=base + 10), True, "")
    # Different window 65s later: slot held until window_end + 30min.
    ok, reason = mirror_evaluate(_intent(window_id=w2, ts=base + 65), repo)
    assert not ok and "slot held" in reason
    # Same window is unaffected by its own hold (per-window cap governs).
    ok, reason = mirror_evaluate(_intent(window_id=w1, ts=base + 70), repo)
    assert ok, reason
    # After end (base+300) + 30min hold the slot is free for a later window.
    ok, reason = mirror_evaluate(_intent(window_id="eth-updown-5m-1793018100",
                                         ts=base + 2110), repo)
    assert ok, reason


def test_mirror_never_touches_live_tables(clean_engine, api_mod):
    from engine.mirror import mirror_evaluate, mirror_record
    repo = EngineRepository(str(clean_engine))
    ok, _ = mirror_evaluate(_intent(), repo)
    assert ok
    mirror_record(_intent(), ok, "")
    live = repo.query("SELECT COUNT(*) c FROM engine_live_fills")
    assert int(live[0]["c"] or 0) == 0
    tables = {r["name"] for r in repo.query(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "engine_mirror_fills" in tables


def test_mirror_v3_gross_cap_and_async_queue(clean_engine, api_mod, monkeypatch):
    from engine.mirror import (
        drain_mirror_queue, mirror_evaluate, mirror_submit)
    monkeypatch.setattr(config, "ENGINE_LIVE_MAX_GROSS_USD", 2.0)
    monkeypatch.setattr(config, "ENGINE_PAPER_MIRROR_LIVE", True)
    repo = EngineRepository(str(clean_engine))
    assert mirror_submit(_intent(
        window_id="btc-updown-5m-1792878900",
        price_cents=35, size=5, paper_size=15, avg_fill_cents=34.2,
        ts=1792878960.0))
    assert mirror_submit(_intent(
        window_id="btc-updown-5m-1792878900",
        price_cents=35, size=5, paper_size=5, avg_fill_cents=35.0,
        ts=1792878965.0))
    assert drain_mirror_queue(repo) == 2
    rows = repo.mirror_fill_rows(limit=10)
    assert len(rows) == 2
    # Second buy ($1.75) + first ($1.71) = $3.46 > $2.00 gross cap -> skipped
    by_ts = sorted(rows, key=lambda r: r["ts"])
    assert by_ts[0]["status"] == "MIRROR_ACCEPT"
    assert by_ts[0]["paper_size"] == 15
    assert by_ts[0]["avg_fill_cents"] == pytest.approx(34.2)
    assert by_ts[1]["status"] == "MIRROR_SKIP"
    assert "gross cap" in (by_ts[1]["reason"] or "")
    ok_direct, reason = mirror_evaluate(_intent(
        window_id="btc-updown-5m-1792878900", price_cents=35, size=5,
        ts=1792878970.0), repo)
    assert not ok_direct and "gross cap" in reason
    client = api_mod.app.test_client()
    fills = json.loads(client.get("/api/engine/mirror/fills").data)
    assert fills[1]["paper_size"] == 15
    assert fills[1]["avg_fill_cents"] == pytest.approx(34.2)
