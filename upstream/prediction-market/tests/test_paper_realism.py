"""Paper-realism fixes: sub-tick books, taker depth gate, bulk gas persist."""

import datetime
import time

import pytest

from engine import live_exec as LE
from engine.config import config
from engine.execution import PaperBroker, Rejected, taker_fee_usd
from engine.state import reset_state_for_tests
from engine.tape import TapeLog


@pytest.fixture()
def state():
    reset_state_for_tests()
    from engine.state import get_state
    yield get_state()
    reset_state_for_tests()


class TestSubTickBooksDropped:
    def test_zero_cent_ask_level_dropped(self):
        from polymarket_fetcher.clobclient import ClobClient
        raw = {
            "market": "0xabc", "asset_id": "tok",
            "bids": [{"price": "0.45", "size": "100"}],
            # 0.004 rounds to 0c — no executable quote
            "asks": [{"price": "0.004", "size": "50"},
                     {"price": "0.55", "size": "20"}],
        }
        b = ClobClient.parse_book(raw)
        assert all(lvl["price"] >= 1 for lvl in b["asks"])
        assert b["best_ask"] == 55

    def test_all_sub_tick_side_is_none(self):
        from polymarket_fetcher.clobclient import ClobClient
        raw = {
            "market": "0xabc", "asset_id": "tok",
            "bids": [{"price": "0.45", "size": "100"}],
            "asks": [{"price": "0.001", "size": "50"}],
        }
        b = ClobClient.parse_book(raw)
        assert b["best_ask"] is None
        assert b["asks"] == []


class TestTakerDepthGate:
    def _broker(self, book):
        from engine.execution import PaperBroker
        from engine.state import get_state
        get_state().update_book("tok-up", book)
        return PaperBroker(cash=1000.0)

    def _book(self, ask=10, ask_size=5):
        return {
            "token_id": "tok-up", "best_bid": 8, "best_ask": ask,
            "mid": 9, "bid_depth": 100.0, "ask_depth": float(ask_size),
            "imbalance": 0.0,
            "bids": [{"price": 8, "size": 100.0}],
            "asks": [{"price": ask, "size": float(ask_size)}],
        }

    def test_taker_rejects_beyond_touch_depth(self, state):
        from engine.execution import Rejected
        broker = self._broker(self._book(ask=10, ask_size=5))
        with pytest.raises(Rejected):
            broker.submit("w1", "tok-up", "BUY", 10, 15, kind="TAKER")
        assert broker.fills == []

    def test_taker_allows_within_touch_depth(self, state):
        broker = self._broker(self._book(ask=10, ask_size=20))
        order = broker.submit("w1", "tok-up", "BUY", 10, 15, kind="TAKER")
        assert order.status == "FILLED"
        assert broker.fills[-1]["size"] == 15

    def test_taker_allows_when_depth_missing(self, state):
        from engine.execution import PaperBroker
        broker = PaperBroker(
            cash=1000.0,
            quote_provider=lambda tok: {"best_bid": 8, "best_ask": 10})
        order = broker.submit("w1", "tok-up", "BUY", 10, 15, kind="TAKER")
        assert order.status == "FILLED"


class TestBulkSnapshotPersistsGas:
    def test_save_broker_snapshot_round_trips_gas(self, tmp_path, state):
        from engine.execution import PaperBroker
        from engine.storage import EngineRepository
        from engine.tape import TapeLog
        repo = EngineRepository(str(tmp_path / "t.db"))
        broker = PaperBroker(
            cash=1000.0,
            quote_provider=lambda tok: {"best_bid": 40, "best_ask": 45},
            tape=TapeLog(shared=False),
            gas_source=lambda: {"usd_per_order": 0.05},
            window_lookup=lambda wid: None,
        )
        broker.submit("w1", "tok-up", "BUY", 45, 10, kind="TAKER")
        assert broker.fills[-1]["gas_usd"] == pytest.approx(0.05)
        repo.save_broker_snapshot(broker)
        rows = repo.query(
            "SELECT gas_usd FROM engine_fills WHERE order_id=?",
            (broker.fills[-1]["order_id"],))
        assert rows and rows[0]["gas_usd"] == pytest.approx(0.05)


class TestLiveExecutorDisabled:
    def test_send_refuses_while_disabled(self):
        from engine.live_exec import LiveExecutor, LiveTradingDisabled
        ex = LiveExecutor()
        assert ex.enabled is False
        try:
            ex.send("w", "tok", "BUY", 10, 5)
        except LiveTradingDisabled:
            pass
        else:
            raise AssertionError("send must refuse while disabled")

    def test_shadow_records_without_sending(self):
        from engine.live_exec import LiveExecutor
        ex = LiveExecutor()
        e = ex.shadow("w1", "tok", "BUY", 10, 5)
        assert e["sent"] is False
        assert ex.shadow_all()[-1]["window_id"] == "w1"


# ---------------------------------------------------------------------------
# Cumulative-depth FOK/VWAP, limit enforcement, freshness and DST
# ---------------------------------------------------------------------------

UP = "tok-up"
DOWN = "tok-down"
W = "btc-updown-5m-1000"


def _broker(quote, *, cash=10_000.0):
    return PaperBroker(
        cash=cash,
        quote_provider=lambda token_id: dict(quote),
        window_lookup=lambda window_id: {"up_token": UP, "down_token": DOWN},
        tape=TapeLog(shared=False),
    )


def _quote(*, bids=None, asks=None, received_ts=None):
    bids = bids or []
    asks = asks or []
    out = {
        "best_bid": bids[-1]["price"] if bids else None,
        "best_ask": asks[0]["price"] if asks else None,
        "bid_size": bids[-1]["size"] if bids else None,
        "ask_size": asks[0]["size"] if asks else None,
        "bids": bids,
        "asks": asks,
    }
    if received_ts is not None:
        out["received_ts"] = received_ts
    return out


def test_taker_walks_levels_and_fills_at_vwap():
    b = _broker(_quote(
        bids=[{"price": 48, "size": 10}],
        asks=[{"price": 50, "size": 2}, {"price": 52, "size": 10}],
        received_ts=time.time(),
    ))
    order = b.submit(W, UP, "BUY", 52, 5, kind="TAKER", ts=1.0)
    assert order.status == "FILLED"
    assert b.fills[-1]["price_cents"] == pytest.approx(51.2)
    assert b.positions[(W, "UP")]["avg_price_cents"] == pytest.approx(51.2)
    expected_fee = (taker_fee_usd(50, 2, b._fee_rate)
                    + taker_fee_usd(52, 3, b._fee_rate))
    assert b.fills[-1]["fee_usd"] == pytest.approx(expected_fee)


def test_taker_rejects_when_limit_is_better_than_book():
    b = _broker(_quote(asks=[{"price": 52, "size": 10}]))
    with pytest.raises(Rejected, match="limit"):
        b.submit(W, UP, "BUY", 51, 5, kind="TAKER", ts=1.0)
    assert b.fills == []


def test_taker_rejects_cumulative_depth_shortfall():
    b = _broker(_quote(asks=[{"price": 50, "size": 2},
                             {"price": 52, "size": 2}]))
    with pytest.raises(Rejected, match="depth"):
        b.submit(W, UP, "BUY", 52, 5, kind="TAKER", ts=1.0)
    assert b.fills == []


def test_taker_rejects_stale_book(monkeypatch):
    monkeypatch.setattr(config, "ENGINE_BOOK_MAX_AGE_S", 2.0)
    b = _broker(_quote(asks=[{"price": 50, "size": 10}],
                       received_ts=time.time() - 10.0))
    with pytest.raises(Rejected, match="stale"):
        b.submit(W, UP, "BUY", 52, 5, kind="TAKER", ts=1.0)
    assert b.fills == []


def test_stale_book_has_no_mark(monkeypatch):
    monkeypatch.setattr(config, "ENGINE_BOOK_MAX_AGE_S", 2.0)
    b = _broker(_quote(bids=[{"price": 48, "size": 10}],
                       asks=[{"price": 52, "size": 10}],
                       received_ts=time.time() - 10.0))
    assert b.mark_mid(W) is None
    from engine.risk import _quote_for
    assert _quote_for(UP, b) == {}


def test_legacy_touch_only_provider_still_fills():
    b = _broker({"best_bid": 48, "best_ask": 52, "ask_size": 10})
    order = b.submit(W, UP, "BUY", 52, 5, kind="TAKER", ts=1.0)
    assert order.status == "FILLED"
    assert b.fills[-1]["price_cents"] == 52


def test_sell_walks_bids_and_fills_at_vwap():
    b = _broker(_quote(
        bids=[{"price": 46, "size": 10}, {"price": 48, "size": 2}],
        asks=[{"price": 50, "size": 10}],
    ))
    b.positions[(W, "UP")] = {"shares": 10, "avg_price_cents": 40.0}
    order = b.submit(W, UP, "SELL", 46, 5, kind="TAKER", ts=1.0)
    assert order.status == "FILLED"
    assert b.fills[-1]["price_cents"] == pytest.approx(46.8)
    assert b.positions[(W, "UP")]["shares"] == 5


def test_resting_aggressive_order_walks_depth_at_vwap():
    b = _broker(_quote(
        bids=[{"price": 48, "size": 10}],
        asks=[{"price": 50, "size": 2}, {"price": 52, "size": 10}],
    ))
    order = b.submit(W, UP, "BUY", 52, 5, kind="HEDGE", ts=1.0)
    assert order.status == "OPEN"
    produced = b.match()
    assert len(produced) == 1
    assert produced[0]["price_cents"] == pytest.approx(51.2)


def test_et_hour_uses_dst_not_fixed_edt():
    assert LE.et_hour(datetime.datetime(
        2026, 11, 2, 12, tzinfo=datetime.timezone.utc).timestamp()) == 7
    assert LE.et_hour(datetime.datetime(
        2026, 11, 2, 13, tzinfo=datetime.timezone.utc).timestamp()) == 8
    assert LE.et_hour(datetime.datetime(
        2026, 11, 2, 22, tzinfo=datetime.timezone.utc).timestamp()) == 17


def test_down_position_marked_in_down_space_not_up():
    quotes = {
        "tok-up": {"best_bid": 69, "best_ask": 71},
        "tok-dn": {"best_bid": 29, "best_ask": 31},
    }
    b = PaperBroker(
        cash=100.0,
        quote_provider=lambda t: quotes.get(t, {}),
        window_lookup=lambda w: {"up_token": "tok-up", "down_token": "tok-dn"},
    )
    b.positions[(W, "DOWN")] = {"shares": 10, "avg_price_cents": 25.0}
    assert b.mark_mid(W) == pytest.approx(70.0)
    assert b.mark_side_mid(W, "DOWN") == pytest.approx(30.0)
    assert b.unrealized_pnl == pytest.approx(0.50)
    assert b.equity == pytest.approx(103.0)
    # Single-sided DOWN quote inverts properly to UP complement
    quotes.pop("tok-up")
    quotes["tok-dn"] = {"best_bid": 29, "best_ask": None}
    assert b.mark_mid(W) == pytest.approx(71.0)
    assert b.mark_side_mid(W, "DOWN") == pytest.approx(29.0)


def test_same_snapshot_depletes_depth_across_back_to_back_takers():
    snap_ts = time.time()
    q = _quote(asks=[{"price": 30, "size": 6}], received_ts=snap_ts)
    b = _broker(q)
    o1 = b.submit(W, UP, "BUY", 30, 5, kind="TAKER", ts=1.0)
    assert o1.status == "FILLED"
    with pytest.raises(Rejected, match="shortfall"):
        b.submit(W, UP, "BUY", 30, 5, kind="TAKER", ts=2.0)


def test_strategy_walks_multilevel_asks_and_keeps_shortfall_shadow():
    from engine.strategy import StrategyEngine
    now = 1792878960.0
    rec = {
        "window_id": "btc-updown-5m-1792878900",
        "up_token": "tok-up",
        "down_token": "tok-dn",
        "status": "ACTIVE",
        "window_end": 1792879200.0,
        "asset": "BTC",
    }
    quotes = {
        "tok-up": _quote(
            bids=[{"price": 28, "size": 10}],
            asks=[{"price": 30, "size": 3}, {"price": 32, "size": 7}],
            received_ts=time.time(),
        ),
        "tok-dn": _quote(bids=[{"price": 67, "size": 10}],
                          asks=[{"price": 69, "size": 10}],
                          received_ts=time.time()),
    }
    tape = TapeLog(shared=False)
    broker = PaperBroker(
        cash=500.0,
        quote_provider=lambda t: quotes[t],
        window_lookup=lambda w: rec,
        tape=tape,
    )
    strat = StrategyEngine(
        broker=broker,
        fair_source=lambda w: {"p_up": 0.55},
        quote_provider=lambda t: quotes[t],
        registry_snapshot=lambda: {rec["window_id"]: rec},
        tape=tape,
    )
    strat.maker_enabled_override = False
    strat.edge_cents_override = 10
    out = strat.tick(now=now)
    orders = out[rec["window_id"]]
    assert len(orders) == 1
    assert orders[0].size == 10
    assert orders[0].price_cents == 32
    assert broker.fills[-1]["price_cents"] == pytest.approx(31.4)

    # Insufficient depth (only 2 shares @ 30c): fallback hits broker and emits SHADOW + REJECT
    quotes["tok-up"] = _quote(
        bids=[{"price": 28, "size": 10}],
        asks=[{"price": 30, "size": 2}],
        received_ts=time.time(),
    )
    tape2 = TapeLog(shared=False)
    broker2 = PaperBroker(
        cash=500.0,
        quote_provider=lambda t: quotes[t],
        window_lookup=lambda w: rec,
        tape=tape2,
        live_executor=LE.LiveExecutor(),
    )
    strat2 = StrategyEngine(
        broker=broker2,
        fair_source=lambda w: {"p_up": 0.55},
        quote_provider=lambda t: quotes[t],
        registry_snapshot=lambda: {rec["window_id"]: rec},
        tape=tape2,
    )
    strat2.maker_enabled_override = False
    strat2.edge_cents_override = 10
    out2 = strat2.tick(now=now)
    assert out2 == {}
    kinds = [ev["kind"] for ev in tape2.snapshot()]
    assert "SHADOW" in kinds and "REJECT" in kinds


def test_risk_cancels_stale_trim_and_features_drop_stale_books(monkeypatch):
    from engine.risk import RiskManager
    from engine.features import _fresh_book
    monkeypatch.setattr(config, "ENGINE_BOOK_MAX_AGE_S", 2.0)
    assert _fresh_book({"received_ts": 100.0}, 105.0) is None
    assert _fresh_book({"received_ts": 100.0}, 101.0) is not None

    quotes = {
        "tok-up": _quote(bids=[{"price": 40, "size": 20}],
                         asks=[{"price": 42, "size": 20}],
                         received_ts=time.time()),
        "tok-dn": _quote(bids=[{"price": 58, "size": 20}],
                         asks=[{"price": 60, "size": 20}],
                         received_ts=time.time()),
    }
    tape = TapeLog(shared=False)
    b = PaperBroker(
        cash=500.0,
        quote_provider=lambda t: quotes[t],
        window_lookup=lambda w: {"up_token": "tok-up", "down_token": "tok-dn"},
        tape=tape,
    )
    b.positions[(W, "UP")] = {"shares": 10, "avg_price_cents": 30.0}
    old_trim = b.submit(W, "tok-up", "SELL", 50, 5, kind="TRIM", ts=1.0)
    assert old_trim.status == "OPEN"
    rm = RiskManager(
        broker=b,
        registry_snapshot=lambda: {
            W: {"window_id": W, "up_token": "tok-up", "down_token": "tok-dn",
                "status": "ACTIVE", "window_end": time.time() + 100}},
        tape=tape,
    )
    rm.evaluate(now=time.time())
    assert old_trim.status == "CANCELLED"
    open_trims = [o for o in b.open_orders(W) if o.kind == "TRIM"]
    assert len(open_trims) == 1
    b.match()
    assert open_trims[0].status == "FILLED"


def test_gamma_first_settlement_and_flat_wl_excluded(tmp_path, monkeypatch):
    from engine.settlement import SettlementWorker
    from engine.storage import EngineRepository
    db = tmp_path / "settle.db"
    monkeypatch.setattr(config, "ENGINE_DB_PATH", str(db))
    repo = EngineRepository(str(db))
    repo.ensure_schema()
    tape = TapeLog(shared=False)
    end = 1000.0
    wid = "btc-updown-5m-700"
    rec = {"window_id": wid, "asset": "BTC", "window_start": 700.0,
           "window_end": end, "strike": 100.0, "status": "ACTIVE"}

    class FakeReg:
        def all_windows(self):
            return {wid: dict(rec)}

        def set_window_settled(self, *a, **kw):
            pass

    class FakeFeed:
        def history_snapshot(self, asset):
            return [(990.0, 95.0)]  # SpotFeed would say DOWN (<100)

        def is_stale(self, asset, now=None):
            return False

    b = PaperBroker(cash=100.0, tape=tape,
                    window_lookup=lambda w: {"up_token": "u", "down_token": "d"})
    # During 75s grace wait when Gamma isn't closed yet -> defers
    sw_wait = SettlementWorker(
        registry=FakeReg(), spot_feed=FakeFeed(), broker=b, tape=tape,
        gamma_resolver=lambda w: None, gamma_wait_s=75.0)
    assert sw_wait._resolve_outcome(rec, end + 10.0) is None
    # When Gamma resolves UP even though SpotFeed says DOWN -> UP wins
    sw_gamma = SettlementWorker(
        registry=FakeReg(), spot_feed=FakeFeed(), broker=b, tape=tape,
        gamma_resolver=lambda w: "UP", gamma_wait_s=75.0)
    res = sw_gamma._resolve_outcome(rec, end + 10.0)
    assert res is not None and res["outcome"] == "UP" and res["source"] == "gamma"

    # Zero-share $0 settlement with had_position=False must not increment losses
    t = TapeLog(shared=False)
    t.append({"kind": "SETTLE", "ts": 10.0, "window_id": "w_flat", "text": "s",
              "meta": {"outcome": "UP", "credited_usd": 0.0, "had_position": False}})
    t.append({"kind": "SETTLE", "ts": 20.0, "window_id": "w_win", "text": "s",
              "meta": {"outcome": "UP", "credited_usd": 5.0, "had_position": True}})
    t.append({"kind": "SETTLE", "ts": 30.0, "window_id": "w_loss", "text": "s",
              "meta": {"outcome": "UP", "credited_usd": 0.0, "had_position": True}})
    repo.mirror_tape(t)
    assert repo.wins_losses_from_settlements() == (1, 1)


def test_live_autopilot_preserves_slot_and_paper_clamps_pilot_size(
        tmp_path, monkeypatch):
    from engine.storage import EngineRepository
    db = tmp_path / "pilot.db"
    monkeypatch.setattr(config, "ENGINE_DB_PATH", str(db))
    monkeypatch.setenv("ENGINE_LIVE_TRADING_ENABLED", "1")
    monkeypatch.setenv("ENGINE_LIVE_AUTO_PILOT", "1")
    monkeypatch.setattr(LE, "et_hour", lambda now=None: 12)
    monkeypatch.setattr(config, "ENGINE_LIVE_MAX_SINGLE_ORDER_SHARES", 5)

    ok_sell, why = LE.auto_static_gate(
        {"window_id": W, "token_id": UP, "side": "SELL",
         "price_cents": 30, "size": 5, "kind": "TAKER"})
    assert not ok_sell and "SELL" in why

    # Clamping in PaperBroker._post_submit_live delivers size=5 & paper_size=15
    seen = []

    class CaptureLive:
        def shadow(self, *a, **kw):
            pass

        def maybe_auto_pilot(self, intent):
            seen.append(intent)
            return None

    b = PaperBroker(
        cash=500.0,
        quote_provider=lambda t: _quote(
            asks=[{"price": 30, "size": 20}], received_ts=time.time()),
        window_lookup=lambda w: {"up_token": UP, "down_token": "dn"},
        live_executor=CaptureLive(),
    )
    b.submit(W, UP, "BUY", 30, 15, kind="TAKER", ts=time.time())
    assert len(seen) == 1
    assert seen[0]["size"] == 5 and seen[0]["paper_size"] == 15

    # Active slot must NOT be deleted when a subsequent check fails cap/send
    repo = EngineRepository(str(db))
    wid = f"eth-updown-5m-{int(time.time()) + 600}"
    repo.slot_hold(wid, time.time() + 1800)
    live = LE.LiveExecutor()
    live._live_windows[wid] = [time.time(), time.time()]  # at per-window cap=2
    assert live.maybe_auto_pilot(
        {"window_id": wid, "token_id": UP, "side": "BUY",
         "price_cents": 30, "size": 5, "kind": "TAKER"}) is None
    assert [s["window_id"] for s in repo.slot_held()] == [wid]
