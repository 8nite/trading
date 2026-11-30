"""Gate-5 auto-pilot gates: bounded live fire on the paper-submit path.

Auto mode fires ONLY when every gate holds (enabled + auto flag,
TAKER-only, exact pilot size, min notional, US hours, halt clear,
free window slot). Anything else skips silently; maybe_auto_pilot
NEVER raises (paper fills survive any live-side failure).
"""
from __future__ import annotations

import time

import pytest

from engine import live_exec as LE
from engine.config import config
from engine.storage import EngineRepository


def _repo(tmp_path, name="auto.db"):
    return EngineRepository(str(tmp_path / name))


def _wid(offset_s=3600):
    return f"eth-updown-5m-{int(time.time()) + offset_s}"


def _intent(**kw):
    d = {"window_id": _wid(), "token_id": "tok", "side": "BUY",
         "price_cents": 30, "size": 5, "kind": "TAKER"}
    d.update(kw)
    return d


@pytest.fixture()
def env_on(monkeypatch, tmp_path):
    monkeypatch.setenv("ENGINE_LIVE_TRADING_ENABLED", "1")
    monkeypatch.setenv("ENGINE_LIVE_AUTO_PILOT", "1")
    monkeypatch.setattr(config, "ENGINE_DB_PATH",
                        str(tmp_path / "auto.db"))
    monkeypatch.setattr(LE, "et_hour", lambda now=None: 12)
    return tmp_path


def test_auto_off_by_default_returns_none():
    live = LE.LiveExecutor()
    assert live.maybe_auto_pilot(_intent()) is None
    assert live.audit() == []


def test_off_hours_skips(monkeypatch, env_on):
    monkeypatch.setattr(LE, "et_hour", lambda now=None: 3)
    live = LE.LiveExecutor()
    assert live.maybe_auto_pilot(_intent()) is None


def test_non_taker_kinds_skip(env_on):
    live = LE.LiveExecutor()
    for kind in ("TRIM", "HEDGE", "MAKER", ""):
        assert live.maybe_auto_pilot(_intent(kind=kind)) is None


def test_wrong_size_skips(env_on):
    live = LE.LiveExecutor()
    assert live.maybe_auto_pilot(_intent(size=1)) is None
    assert live.maybe_auto_pilot(_intent(size=6)) is None


def test_below_floor_notional_skips(env_on):
    live = LE.LiveExecutor()
    assert live.maybe_auto_pilot(_intent(price_cents=10)) is None  # $0.50


def test_halt_blocks_send_and_auto_skips(env_on):
    repo = _repo(env_on)
    repo.set_halt("recon mismatch")
    live = LE.LiveExecutor()
    assert live.maybe_auto_pilot(_intent()) is None
    arm_id = live.arm(_intent())
    live.confirm(arm_id)
    with pytest.raises(LE.LiveTradingHalted):
        live.send(arm_id)
    repo.clear_halt()
    assert repo.get_halt() is None


def test_slot_single_claim_and_expiry(env_on):
    repo = _repo(env_on)
    assert repo.slot_hold("w1", 9999999999.0) is True
    assert repo.slot_hold("w1", 9999999999.0) is True  # own re-claim ok
    assert repo.slot_hold("w2", 9999999999.0) is False  # one window at a time
    assert len(repo.slot_held()) == 1
    # expired holds prune: w9 released at 100, w8 live until 200
    repo2 = _repo(env_on, "auto2.db")
    assert repo2.slot_hold("w9", 100.0, now=50.0) is True
    assert repo2.slot_hold("w8", 200.0, now=150.0) is True
    assert [s["window_id"] for s in repo2.slot_held(now=150.0)] == ["w8"]


def test_over_price_cap_skips_before_slot(env_on):
    live = LE.LiveExecutor()
    assert live.maybe_auto_pilot(_intent(price_cents=41)) is None
    from engine.storage import EngineRepository
    assert EngineRepository(
        config.ENGINE_DB_PATH).slot_held() == []


def test_slot_released_on_rejected_send(monkeypatch, env_on):
    live = LE.LiveExecutor()

    def fake_send(arm_id):
        return {"status": "REJECTED", "reason": "no depth"}

    monkeypatch.setattr(live, "send", fake_send)
    intent = _intent()
    out = live.maybe_auto_pilot(intent)
    assert out is not None and out["status"] == "REJECTED"
    from engine.storage import EngineRepository
    assert EngineRepository(
        config.ENGINE_DB_PATH).slot_held() == []
    actions = [a["action"] for a in live.audit()]
    assert "auto_slot_released" in actions
    # same window now cooling down: next intent skips silently
    assert live.maybe_auto_pilot(intent) is None
    actions = [a["action"] for a in live.audit()]
    assert "auto_skip" in actions


def test_slot_held_on_posted(monkeypatch, env_on):
    live = LE.LiveExecutor()
    calls = []

    def fake_send(arm_id):
        calls.append(arm_id)
        return {"status": "POSTED_FOK", "polymarket_order_id": "0xabc"}

    monkeypatch.setattr(live, "send", fake_send)
    out = live.maybe_auto_pilot(_intent())
    assert out is not None and out["status"] == "POSTED_FOK"
    assert len(calls) == 1
    # slot now held: second intent for another window skips
    assert live.maybe_auto_pilot(_intent(window_id=_wid(7200))) is None


def test_maybe_never_raises(monkeypatch, env_on):
    live = LE.LiveExecutor()

    def boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(LE, "et_hour", boom)
    assert live.maybe_auto_pilot(_intent()) is None


def test_telegram_without_creds_is_noop(env_on):
    live = LE.LiveExecutor()
    live.telegram("hello pilot")
    kinds = [a["action"] for a in live.audit()]
    assert "telegram_skip" in kinds
