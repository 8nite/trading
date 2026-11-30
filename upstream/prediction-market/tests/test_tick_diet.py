"""Tick-diet regression tests (latency: 43s median -> Gate 1 budget).

* Per-tick fair copies are live-only (fair_blocks), never the full dict.
* prune_fair drops long-expired fair blocks in place (no copy).
* prune_settled_memory drops terminal orders on settled windows (post-flush
  only in prod) and caps the fills tail; OPEN orders survive.
* Discovery base cadence honors poll_interval (12 s prod), final-30 s
  fast poll unchanged; broadcaster socket ticks slowed 1 s -> 5 s.
"""

import time

from engine.execution import PaperBroker
from engine.state import get_state, reset_state_for_tests
from engine.tape import TapeLog


def _broker(**kw):
    kw.setdefault("tape", TapeLog(shared=False))
    kw.setdefault("quote_provider", lambda tok: {"best_bid": 48,
                                                 "best_ask": 52})
    return PaperBroker(cash=10_000.0, **kw)


def test_fair_blocks_returns_only_requested_ids():
    reset_state_for_tests()
    st = get_state()
    st.set_fair("live-w", {"p_up": 0.6})
    st.set_fair("settled-w", {"p_up": 0.1})
    try:
        got = st.fair_blocks(["live-w", "missing-w"])
        assert set(got) == {"live-w"}
        assert got["live-w"]["p_up"] == 0.6
        got["live-w"]["p_up"] = 0.0  # copies, not views
        assert st.fair_snapshot()["live-w"]["p_up"] == 0.6
    finally:
        reset_state_for_tests()


def test_prune_fair_drops_only_long_expired():
    reset_state_for_tests()
    st = get_state()
    now = time.time()
    st.set_fair("old", {"p_up": 0.1, "window_end": now - 10_000})
    st.set_fair("recent", {"p_up": 0.5, "window_end": now - 100})
    st.set_fair("legacy", {"p_up": 0.5})  # no window_end -> kept
    try:
        assert st.prune_fair(7200.0, now) == 1
        remaining = st.fair_snapshot()
        assert set(remaining) == {"recent", "legacy"}
    finally:
        reset_state_for_tests()


def test_prune_settled_memory_keeps_open_and_other_windows():
    b = _broker()
    b.fills.extend([{"id": f"old-{i}"} for i in range(2500)])
    filled = b.submit("w-settled", "tok", "BUY", 52, 5, kind="TAKER")
    assert filled.status == "FILLED"
    resting = b.submit("w-open", "tok", "BUY", 40, 5, kind="MAKER")
    assert resting.status == "OPEN"
    b.mark_settled("w-settled")
    dropped = b.prune_settled_memory(keep_fills=2000)
    assert dropped == 1
    assert [o.id for o in b.orders] == [resting.id]
    assert len(b.fills) == 2000
    assert b.fills[-1]["order_id"] == filled.id  # newest retained


def test_prune_windows_drops_only_old_settled():
    from engine.state import get_state, reset_state_for_tests
    reset_state_for_tests()
    st = get_state()
    now = time.time()
    st.upsert_window({"id": "old-s", "status": "SETTLED",
                      "window_end": now - 200_000})
    st.upsert_window({"id": "recent-s", "status": "SETTLED",
                      "window_end": now - 100})
    st.upsert_window({"id": "live", "status": "ACTIVE",
                      "window_end": now + 200})
    st.upsert_window({"id": "legacy", "status": "SETTLED"})
    try:
        assert st.prune_windows(172800.0, now) == 1
        assert set(st.windows_snapshot()) == {"recent-s", "live", "legacy"}
    finally:
        reset_state_for_tests()


def test_shortwindow_prune_keeps_unsettled_expired():
    from polymarket_fetcher.shortwindow import ShortWindowSource
    src = ShortWindowSource()
    now = time.time()
    src._windows["old-s"] = {"id": "old-s", "status": "SETTLED",
                             "window_end": now - 200_000}
    src._windows["deferred"] = {"id": "deferred", "status": "ACTIVE",
                                "window_end": now - 200_000}
    assert src.prune_settled(172800.0, now) == 1
    assert set(src.windows_snapshot()) == {"deferred"}


def test_discovery_base_cadence_honors_poll_interval():
    from polymarket_fetcher.shortwindow import ShortWindowSource
    slow = ShortWindowSource(poll_interval=12.0)
    assert slow.next_poll_delay() == 12.0
    default = ShortWindowSource()
    assert default.next_poll_delay() == 2.0
    # final-30 s fast poll still collapses regardless of base
    soon_end = time.time() + 10.0
    slow._windows["btc-updown-5m-1"] = {
        "id": "btc-updown-5m-1", "window_start": soon_end - 290.0,
        "window_end": soon_end, "status": "ACTIVE"}
    assert slow.next_poll_delay() <= 0.5


def test_default_window_lookup_skips_full_snapshot():
    """_default_window_lookup must not deep-copy the whole registry.

    Regression: the seam ran windows_snapshot() (~1.5k settled rows) per
    position per equity/mark pass, making risk_evaluate ~1.5s. It now
    uses the O(1) window_copy().
    """
    from engine.execution import _default_window_lookup
    reset_state_for_tests()
    st = get_state()
    try:
        st.upsert_window({"id": "w-target", "status": "ACTIVE",
                          "asset": "BTC"})
        st.upsert_window({"id": "w-filler", "status": "SETTLED",
                          "asset": "ETH"})
        got = _default_window_lookup("w-target")
        assert got and got.get("status") == "ACTIVE"

        def _boom():
            raise AssertionError("full windows_snapshot on hot path")
        st.windows_snapshot = _boom  # type: ignore[method-assign]
        got2 = _default_window_lookup("w-target")
        assert got2 and got2.get("status") == "ACTIVE"
        assert got2.get("asset") == "BTC"
        assert _default_window_lookup("missing-w") in ({}, None)
    finally:
        reset_state_for_tests()


def test_runtime_defaults_are_diet_shaped(tmp_path, monkeypatch):
    from engine.appwiring import EngineRuntime
    from engine.config import config
    monkeypatch.setattr(config, "ENGINE_DB_PATH", str(tmp_path / "diet.db"))
    reset_state_for_tests()
    try:
        rt = EngineRuntime()
        assert rt.broadcaster.interval_s == 5.0
        assert rt.shortwindow.poll_interval == 12.0
        assert rt.live_executor is not None  # Gate 2 wire intact
    finally:
        reset_state_for_tests()
