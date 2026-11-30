"""Gate 2 live shadow mirror (engine/live_exec.py + broker hook).

* PaperBroker.submit mirrors every TAKER/TRIM/HEDGE submit into the
  LiveExecutor ring + a durable SHADOW tape event; other kinds are
  untouched, valid TAKER rejects shadow for unbiased evidence, and a throwing
  executor can never break paper fills.
* GET /api/engine/debug/shadow exposes the ring behind the standard
  ENGINE_DEBUG gate (404 when disabled).
"""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.execution import PaperBroker, Rejected
from engine.live_exec import LiveExecutor
from engine.tape import TapeLog

UP = "tok-up"
W = "btc-updown-5m-1000"


def _book(bid, ask):
    def provider(token_id):
        return {"best_bid": bid, "best_ask": ask}
    return provider


def _broker(book=None, live=None, **kw):
    kw.setdefault("tape", TapeLog(shared=False))
    if live is not None:
        kw["live_executor"] = live
    return PaperBroker(cash=10_000.0, quote_provider=book or _book(48, 52),
                       **kw)


def _tape_kinds(broker):
    return [e.get("kind") for e in broker.tape.snapshot()]


def test_taker_submit_mirrors_ring_and_tape():
    live = LiveExecutor()
    b = _broker(live=live)
    order = b.submit(W, UP, "BUY", 52, 5, kind="TAKER")
    assert order is not None
    entries = live.shadow_all()
    assert len(entries) == 1
    e = entries[0]
    assert (e["window_id"], e["token_id"], e["side"]) == (W, UP, "BUY")
    assert (e["price_cents"], e["size"], e["kind"]) == (52, 5, "TAKER")
    assert e["sent"] is False
    shadows = [e for e in b.tape.snapshot() if e.get("kind") == "SHADOW"]
    assert len(shadows) == 1
    meta = shadows[0].get("meta") or {}
    assert meta.get("order_id") == order.id
    assert meta.get("limit_cents") == 52
    assert meta.get("shadow") is True


def test_resting_trim_mirrors_but_maker_does_not():
    live = LiveExecutor()
    b = _broker(live=live)
    trim = b.submit(W, UP, "BUY", 40, 5, kind="TRIM")
    assert trim is not None and trim.status == "OPEN"
    maker = b.submit(W, UP, "BUY", 40, 5, kind="MAKER")
    assert maker is not None
    kinds = [e["kind"] for e in live.shadow_all()]
    assert kinds == ["TRIM"]
    assert _tape_kinds(b).count("SHADOW") == 1


def test_valid_taker_reject_still_shadows_without_auto_fire():
    live = LiveExecutor()
    b = _broker(book=_book(None, None), live=live)
    with pytest.raises(Rejected):
        b.submit(W, UP, "BUY", 52, 5, kind="TAKER")
    assert len(live.shadow_all()) == 1
    shadows = [e for e in b.tape.snapshot() if e.get("kind") == "SHADOW"]
    assert len(shadows) == 1
    assert shadows[0]["meta"]["order_id"] not in {o.id for o in b.orders}


def test_no_executor_is_zero_behavior_change():
    b = _broker()
    order = b.submit(W, UP, "BUY", 52, 5, kind="TAKER")
    assert order is not None
    assert "SHADOW" not in _tape_kinds(b)


def test_throwing_executor_cannot_break_fills():
    class Boom:
        def shadow(self, *a, **k):
            raise RuntimeError("boom")

    b = _broker(live=Boom())
    order = b.submit(W, UP, "BUY", 52, 5, kind="TAKER")
    assert order is not None and order.status == "FILLED"


def test_shadow_kind_defaults_and_uppercases():
    live = LiveExecutor()
    e = live.shadow(W, UP, "buy", 52, 5)
    assert e["kind"] == ""
    e2 = live.shadow(W, UP, "buy", 52, 5, kind="taker")
    assert e2["kind"] == "TAKER"


def _sized_book():
    def provider(token_id):
        return {"best_bid": 48, "best_ask": 52,
                "bid_size": 10.0, "ask_size": 7.0}
    return provider


def test_taker_shadow_carries_touch_sizes():
    live = LiveExecutor()
    b = _broker(book=_sized_book(), live=live)
    b.submit(W, UP, "BUY", 52, 5, kind="TAKER")
    shadows = [e for e in b.tape.snapshot() if e.get("kind") == "SHADOW"]
    assert len(shadows) == 1
    meta = shadows[0].get("meta") or {}
    assert meta.get("touch_ask_size") == 7.0
    assert meta.get("touch_bid_size") == 10.0
    assert meta.get("touch_level_cents") == 52


def test_taker_shadow_carries_cumulative_depth_and_vwap():
    live = LiveExecutor()

    def provider(token_id):
        return {"best_bid": 48, "best_ask": 50, "bid_size": 10,
                "ask_size": 2, "bids": [{"price": 48, "size": 10}],
                "asks": [{"price": 50, "size": 2},
                         {"price": 52, "size": 10}]}

    b = _broker(book=provider, live=live)
    b.submit(W, UP, "BUY", 52, 5, kind="TAKER")
    meta = [e for e in b.tape.snapshot()
            if e.get("kind") == "SHADOW"][0]["meta"]
    assert meta["executable_shares"] == 5.0
    assert meta["expected_vwap_cents"] == pytest.approx(51.2)
    assert meta["shortfall_shares"] == 0.0


def test_trim_shadow_looks_up_touch_best_effort():
    live = LiveExecutor()
    b = _broker(book=_sized_book(), live=live)
    b.submit(W, UP, "BUY", 40, 5, kind="TRIM")
    shadows = [e for e in b.tape.snapshot() if e.get("kind") == "SHADOW"]
    assert len(shadows) == 1
    meta = shadows[0].get("meta") or {}
    assert meta.get("touch_ask_size") == 7.0
    assert meta.get("touch_level_cents") == 52


# --------------------------------------------------------------------------
# debug endpoint
# --------------------------------------------------------------------------

def _api():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import api
    return api


def test_debug_shadow_gated_when_disabled(monkeypatch):
    from engine.config import config
    api = _api()
    monkeypatch.setattr(config, "ENGINE_DEBUG", False)
    client = api.app.test_client()
    resp = client.get("/api/engine/debug/shadow")
    assert resp.status_code in (403, 404)
    assert resp.content_type.startswith("application/json")


def test_debug_shadow_reads_runtime_ring(monkeypatch):
    from engine.config import config
    import engine.appwiring as aw
    api = _api()
    monkeypatch.setattr(config, "ENGINE_DEBUG", True)
    live = LiveExecutor()
    live.shadow(W, UP, "BUY", 52, 5, kind="TAKER")
    monkeypatch.setattr(aw, "get_runtime",
                        lambda create=False: SimpleNamespace(
                            live_executor=live))
    client = api.app.test_client()
    resp = client.get("/api/engine/debug/shadow")
    assert resp.status_code == 200
    body = json.loads(resp.data)
    assert body["ok"] is True and body["count"] == 1
    assert body["shadow"][0]["kind"] == "TAKER"
