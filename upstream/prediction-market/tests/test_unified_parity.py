"""Unified paper <-> mirror <-> live parity, V2 fees, Gamma settle, R1 halt, and DB compaction tests."""

from __future__ import annotations

import json
import os
import time

import pytest

from engine import live_exec as le
from engine.config import config
from engine.execution import PaperBroker, taker_fee_usd
from engine.storage import EngineRepository
from engine.tape import TapeLog


def _quote(bids=None, asks=None, received_ts=None):
    bids = bids or []
    asks = asks or []
    return {
        "best_bid": max((int(b["price"]) for b in bids), default=None),
        "best_ask": min((int(a["price"]) for a in asks), default=None),
        "bids": bids,
        "asks": asks,
        "received_ts": received_ts,
        "stale": False,
    }


def test_v2_live_fee_formula_and_zero_gas(monkeypatch):
    # On-chain Polymarket V2 verified: 40sh @ 3c -> $0.081480
    assert taker_fee_usd(3, 40, rate=1.0, model="v2_live") == pytest.approx(0.08148, abs=1e-6)
    assert taker_fee_usd(50, 100, rate=1.0, model="v2_live") == pytest.approx(1.75, abs=1e-6)

    monkeypatch.setattr(config, "ENGINE_FEE_MODEL", "v2_live")
    b = PaperBroker(
        cash=500.0,
        fee_rate=1.0,
        quote_provider=lambda t: _quote(asks=[{"price": 30, "size": 20}], received_ts=time.time()),
        window_lookup=lambda w: {"up_token": "tok-up", "down_token": "tok-dn"},
        gas_source=lambda: {"usd_per_order": 0.15},
        tape=TapeLog(shared=False),
    )
    b.submit("btc-updown-5m-9999999999", "tok-up", "BUY", 30, 10, kind="TAKER")
    fill = b.fills[-1]
    assert fill["gas_usd"] == 0.0
    assert fill["fee_usd"] == pytest.approx(0.07 * 0.30 * 0.70 * 10, abs=1e-7)


def test_gamma_resolver_uses_id_when_window_id_absent():
    from engine.settlement import SettlementWorker

    seen = []

    class FakeReg:
        def all_windows(self):
            return {}

        def set_window_settled(self, *a, **kw):
            pass

    class FakeFeed:
        def history_snapshot(self, asset):
            return [(990.0, 95.0)]

        def is_stale(self, asset, now=None):
            return False

    rec = {
        "id": "btc-updown-5m-700",
        "asset": "BTC",
        "window_start": 700.0,
        "window_end": 1000.0,
        "strike": None,
        "status": "ACTIVE",
    }
    b = PaperBroker(cash=100.0, tape=TapeLog(shared=False))
    sw = SettlementWorker(
        registry=FakeReg(),
        spot_feed=FakeFeed(),
        broker=b,
        tape=TapeLog(shared=False),
        gamma_resolver=lambda wid: seen.append(wid) or "UP",
        gamma_wait_s=300.0,
    )
    res = sw._resolve_outcome(rec, 1010.0)
    assert seen == ["btc-updown-5m-700"]
    assert res is not None and res["outcome"] == "UP" and res["source"] == "gamma"


def test_advisor_live_guard_override(monkeypatch):
    from engine.advisor import _live_guard

    monkeypatch.setattr(config, "ENGINE_LIVE_TRADING_ENABLED", True)
    monkeypatch.setattr(config, "ENGINE_MIROFISH_ALLOW_LIVE", False)
    assert _live_guard() is True
    monkeypatch.setattr(config, "ENGINE_MIROFISH_ALLOW_LIVE", True)
    assert _live_guard() is False


def test_multi_window_slots_and_net_open_usd(tmp_path, monkeypatch):
    db = tmp_path / "slots.db"
    monkeypatch.setattr(config, "ENGINE_DB_PATH", str(db))
    monkeypatch.setattr(config, "ENGINE_LIVE_MAX_OPEN_WINDOWS", 4)
    monkeypatch.setattr(config, "ENGINE_LIVE_PARITY_MODE", True)
    monkeypatch.setattr(config, "ENGINE_LIVE_SLOT_HOLD_MIN", 1)
    repo = EngineRepository(str(db))

    now = time.time()
    for i in range(4):
        assert repo.slot_hold(f"w-{i}", now + 600, now=now) is True
    assert repo.slot_hold("w-4", now + 600, now=now) is False

    # BUY 10sh @ 30c ($3.00), then TRIM SELL 5sh @ 60c -> net open $1.50
    repo.save_live_fill({
        "arm_id": "a1", "window_id": "w-0", "token_id": "tok-0",
        "side": "BUY", "kind": "TAKER", "limit_cents": 30, "size": 10,
        "avg_fill_cents": 30.0, "status": "POSTED_FOK", "ts": now,
    })
    assert repo.live_gross_open_usd() == pytest.approx(3.0)
    repo.save_live_fill({
        "arm_id": "a2", "window_id": "w-0", "token_id": "tok-0",
        "side": "SELL", "kind": "TRIM", "limit_cents": 60, "size": 5,
        "avg_fill_cents": 60.0, "status": "POSTED_FOK", "ts": now + 1,
    })
    assert repo.live_held_shares("w-0", "tok-0") == 5
    assert repo.live_window_open_usd("w-0") == pytest.approx(1.5)
    assert repo.live_gross_open_usd() == pytest.approx(1.5)
    # Daily BUY notional ignores TRIM SELLs
    assert repo.live_notional_today() == pytest.approx(3.0)
    assert repo.live_bets_today() == 1


def test_parity_trim_forwarded_to_live_and_mirror(tmp_path, monkeypatch):
    from engine.mirror import drain_mirror_queue

    db = tmp_path / "parity.db"
    monkeypatch.setattr(config, "ENGINE_DB_PATH", str(db))
    monkeypatch.setattr(config, "ENGINE_LIVE_PARITY_MODE", True)
    monkeypatch.setattr(config, "ENGINE_PAPER_MIRROR_LIVE", True)
    monkeypatch.setattr(config, "ENGINE_LIVE_MAX_SINGLE_ORDER_SHARES", 15)
    monkeypatch.setattr(config, "ENGINE_LIVE_TAKER_MAX_PRICE_CENTS", 60)
    monkeypatch.setattr(config, "ENGINE_LIVE_PILOT_START_ET", 0)
    monkeypatch.setattr(config, "ENGINE_LIVE_PILOT_END_ET", 24)
    monkeypatch.setattr(config, "ENGINE_LIVE_TAKER_CUTOFF_S", 30.0)
    monkeypatch.setattr(config, "ENGINE_LIVE_MAX_OPEN_WINDOWS", 4)
    monkeypatch.setattr(config, "ENGINE_LIVE_SLOT_HOLD_MIN", 1)

    seen_live = []

    class CaptureLive:
        def shadow(self, *a, **kw):
            pass

        def maybe_auto_pilot(self, intent):
            seen_live.append(dict(intent))
            return None

    now = time.time()
    wid = f"btc-updown-5m-{int(now)}"
    quotes = {
        "tok-up": _quote(
            bids=[{"price": 55, "size": 20}],
            asks=[{"price": 30, "size": 20}],
            received_ts=now,
        ),
    }
    b = PaperBroker(
        cash=500.0,
        quote_provider=lambda t: quotes[t],
        window_lookup=lambda w: {"up_token": "tok-up", "down_token": "tok-dn"},
        live_executor=CaptureLive(),
        tape=TapeLog(shared=False),
    )
    b.submit(wid, "tok-up", "BUY", 30, 10, kind="TAKER", ts=now)
    # Resting TRIM SELL must NOT fire until match() fills it
    b.submit(wid, "tok-up", "SELL", 55, 10, kind="TRIM", ts=now + 1)
    assert len(seen_live) == 1
    b.match()
    assert len(seen_live) == 2
    assert seen_live[1]["kind"] == "TRIM" and seen_live[1]["side"] == "SELL"
    assert seen_live[1]["size"] == 10

    repo = EngineRepository(str(db))
    assert drain_mirror_queue(repo) == 2
    rows = sorted(repo.mirror_fill_rows(limit=10), key=lambda r: r["id"])
    assert [r["status"] for r in rows] == ["MIRROR_ACCEPT", "MIRROR_ACCEPT"]
    assert repo.mirror_held_shares(wid, "tok-up") == 0
    assert repo.mirror_gross_open_usd(now + 5) == pytest.approx(0.0)


def test_r1_equity_floor_halts_live_and_parity_signs_walked_price(tmp_path, monkeypatch):
    from eth_account import Account

    db = tmp_path / "r1.db"
    acct = Account.create()
    key_path = tmp_path / "keys.json"
    key_path.write_text(json.dumps({
        "private_key": acct.key.hex(),
        "api_key": "k",
        "api_secret": "s",
        "api_passphrase": "p",
        "funder": acct.address,
    }))
    os.chmod(key_path, 0o600)

    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:8888")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:8888")
    monkeypatch.setenv("ENGINE_LIVE_TRADING_ENABLED", "1")
    monkeypatch.setenv("ENGINE_LIVE_AUTO_PILOT", "1")
    monkeypatch.setattr(config, "ENGINE_DB_PATH", str(db))
    monkeypatch.setattr(config, "ENGINE_LIVE_KEY_PATH", str(key_path))
    monkeypatch.setattr(config, "ENGINE_LIVE_PARITY_MODE", True)
    monkeypatch.setattr(config, "ENGINE_LIVE_MAX_SINGLE_ORDER_SHARES", 15)
    monkeypatch.setattr(config, "ENGINE_LIVE_TAKER_MAX_PRICE_CENTS", 60)
    monkeypatch.setattr(config, "ENGINE_LIVE_PILOT_START_ET", 0)
    monkeypatch.setattr(config, "ENGINE_LIVE_PILOT_END_ET", 24)
    monkeypatch.setattr(config, "ENGINE_LIVE_TAKER_CUTOFF_S", 30.0)
    monkeypatch.setattr(config, "ENGINE_LIVE_EQUITY_FLOOR_USD", 162.46)

    ex = le.LiveExecutor()
    client = ex.build_client()
    token = "7" * 40
    client._ClobClient__tick_sizes[token] = "0.01"  # noqa: SLF001
    client._ClobClient__neg_risk[token] = False  # noqa: SLF001
    client._ClobClient__fee_rates[token] = 1000  # noqa: SLF001
    client._ClobClient__cached_version = 2  # noqa: SLF001

    signed_prices = []
    posted_types = []

    monkeypatch.setattr(client, "get_order_book", lambda t: {
        "asks": [{"price": "0.30", "size": "20"}],
        "bids": [{"price": "0.55", "size": "20"}],
    })
    orig_create = ex.build_signed_order

    def spy_build(window_id, token_id, side, price_cents, size, **kw):
        signed_prices.append((side, price_cents, size, kw.get("no_expiration")))
        return orig_create(window_id, token_id, side, price_cents, size, **kw)

    monkeypatch.setattr(ex, "build_signed_order", spy_build)
    monkeypatch.setattr(client, "post_order", lambda s, ot: (posted_types.append(str(ot)), {"orderID": "clob-99"})[1])

    # Balance healthy ($187.46 >= $162.46) -> BUY limit 40c signs at walked ask 30c
    monkeypatch.setattr(ex, "_fetch_pusd_balance", lambda f: 187.46)
    wid = f"btc-updown-5m-{int(time.time())}"
    out_buy = ex.maybe_auto_pilot({
        "window_id": wid, "token_id": token, "side": "BUY",
        "price_cents": 40, "size": 10, "kind": "TAKER", "ts": time.time(),
    })
    assert out_buy is not None and out_buy["status"] == "POSTED_FOK"
    assert signed_prices[0] == ("BUY", 30, 10, True)

    # TRIM SELL uses FOK at walked bid (55c) without _monitor blocking
    out_sell = ex.maybe_auto_pilot({
        "window_id": wid, "token_id": token, "side": "SELL",
        "price_cents": 55, "size": 10, "kind": "TRIM", "ts": time.time(),
    })
    assert out_sell is not None and out_sell["status"] == "POSTED_FOK"
    assert signed_prices[1] == ("SELL", 55, 10, True)

    # Balance drops below R1 floor -> halts repo and blocks BUY
    ex._pusd_cache = None
    monkeypatch.setattr(ex, "_fetch_pusd_balance", lambda f: 150.0)
    wid2 = f"eth-updown-5m-{int(time.time())}"
    out_halted = ex.maybe_auto_pilot({
        "window_id": wid2, "token_id": token, "side": "BUY",
        "price_cents": 30, "size": 10, "kind": "TAKER", "ts": time.time(),
    })
    assert out_halted is None
    halt = EngineRepository(str(db)).get_halt()
    assert halt is not None and "R1 equity floor" in halt["reason"]


def test_prune_historical_telemetry_preserves_financial_and_settle_rows(tmp_path):
    db = tmp_path / "compact.db"
    repo = EngineRepository(str(db))
    now = time.time()
    old = now - 20 * 86400
    recent = now - 2 * 86400

    repo.append_equity(old - 3600, 90.0)    # intraday sample, same UTC day as `old`
    repo.append_equity(old, 100.0)          # last sample of its day → preserved indefinitely
    repo.append_equity(recent, 200.0)
    tape = TapeLog(shared=False)
    tape.append({"ts": old, "kind": "QUOTE", "symbol": "BTC-5m", "text": "old quote"})
    tape.append({"ts": old, "kind": "SETTLE", "symbol": "BTC-5m", "window_id": "w-old", "text": "old settle"})
    tape.append({"ts": old, "kind": "WARN", "symbol": "BTC-5m", "text": "old warn"})
    tape.append({"ts": recent, "kind": "FILL", "symbol": "BTC-5m", "text": "recent fill"})
    repo.mirror_tape(tape)

    res = repo.prune_historical_telemetry(keep_days=14.0, batch_limit=1000)
    assert res["equity_deleted"] == 1   # only the intraday old-day sample; the day-last survives
    assert res["tape_deleted"] == 1
    eq_rows = repo.query("SELECT ts FROM engine_equity ORDER BY ts")
    assert [r["ts"] for r in eq_rows] == pytest.approx([old, recent])
    tape_kinds = [r["kind"] for r in repo.query("SELECT kind FROM engine_tape ORDER BY id")]
    assert tape_kinds == ["SETTLE", "WARN", "FILL"]


def test_twap_benchmark_open_reference_and_fallback(monkeypatch):
    from engine.features import open_reference
    from engine.settlement import resolve_open_reference

    ticks = [
        (950.0, 59_900.0),
        (970.0, 60_000.0),
        (990.0, 60_100.0),
        (1001.0, 60_500.0),  # post-open spike
    ]
    # Legacy mode uses instantaneous first_tick
    monkeypatch.setattr(config, "ENGINE_TWAP_BENCHMARK_MODE", False)
    assert open_reference(ticks, 1000.0) == (60_500.0, "first_tick")
    assert resolve_open_reference(ticks, 1000.0) == (60_500.0, "first_tick")

    # TWAP benchmark mode uses mean of [start - 60, start] -> (59900+60000+60100)/3 = 60000
    monkeypatch.setattr(config, "ENGINE_TWAP_BENCHMARK_MODE", True)
    p_feat, src_feat = open_reference(ticks, 1000.0, lookback_s=60.0)
    p_settle, src_settle = resolve_open_reference(ticks, 1000.0, lookback_s=60.0)
    assert src_feat == "open_twap_60s" and p_feat == pytest.approx(60_000.0)
    assert src_settle == "open_twap_60s" and p_settle == pytest.approx(60_000.0)

    # Cold-boot without pre-open history still falls back cleanly to first_tick
    assert open_reference([(1001.0, 60_500.0)], 1000.0, lookback_s=60.0) == (60_500.0, "first_tick")


def test_twap_projected_close_and_deadzone_prevents_whipsaw(monkeypatch):
    from engine.features import compute_features_for_window

    class _StubState:
        def __init__(self, spot_price):
            self._spot_price = spot_price

        def spots_snapshot(self):
            return {"BTC": {"price": self._spot_price}}

        def books_snapshot(self):
            return {}

        def broker_snapshot(self):
            return {"positions": {}}

        def live_windows_snapshot(self):
            return {}

        def upsert_window(self, rec):
            pass

    class _StubFeed:
        def __init__(self, ticks):
            self._ticks = ticks

        def history_snapshot(self, asset):
            return list(self._ticks)

    win = {
        "id": "btc-updown-5m-1000",
        "asset": "BTC",
        "timeframe": "5m",
        "window_start": 1000.0,
        "window_end": 1300.0,
        "twap_lookback_seconds": 60.0,
        "strike": None,
        "open_ref": 60_000.0,
        "status": "ACTIVE",
        "up_token": "tok-up",
    }
    now = 1270.0  # 30s remaining -> locked_span = 30s ([1240, 1270])
    # Locked 30s window averaged 59,900; in last 2s Coinbase bounces to 60,020 (+3.3bp vs open)
    ticks = [
        (1245.0, 59_900.0),
        (1255.0, 59_900.0),
        (1264.0, 59_900.0),
        (1268.0, 60_020.0),
        (1270.0, 60_020.0),
    ]
    state = _StubState(60_020.0)
    feed = _StubFeed(ticks)

    monkeypatch.setattr(config, "ENGINE_TWAP_BENCHMARK_MODE", False)
    vec_legacy = compute_features_for_window(win, state, feed, now=now)
    assert vec_legacy["spot_distance"] > 0.0  # Fooled by last-second bounce above 60,000

    monkeypatch.setattr(config, "ENGINE_TWAP_BENCHMARK_MODE", True)
    monkeypatch.setattr(config, "ENGINE_TWAP_BASIS_DEADZONE_BPS", 2.0)
    vec_twap = compute_features_for_window(win, state, feed, now=now)
    # 0.5 * 59900 + 0.5 * 60020 = 59960 < 60000 -> negative projected TWAP distance
    assert vec_twap["spot_distance"] < 0.0

    # Tiny +1.0 bp move inside the 2.0 bp cross-venue deadzone clamps to 0.0
    small_ticks = [(1268.0, 60_006.0), (1270.0, 60_006.0)]
    vec_dead = compute_features_for_window(win, _StubState(60_006.0), _StubFeed(small_ticks), now=now)
    assert vec_dead["spot_distance"] == 0.0
