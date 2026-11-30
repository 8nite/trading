"""Gate 3 phase-1 tests: creds, proxy guard, dry-run signing, approval.

All signing is offline (throwaway keys, pre-seeded market caches — no
network, no funds). send() must refuse in every state.
"""

import json
import os
import time

import pytest

from engine import live_exec as le
from engine.config import config


def _creds(private_key, funder="0x" + "ab" * 20):
    return {"private_key": private_key,
            "api_key": "k", "api_secret": "s", "api_passphrase": "p",
            "funder": funder}


def _write_creds(tmp_path, creds, mode=0o600):
    p = tmp_path / "keys.json"
    p.write_text(json.dumps(creds))
    os.chmod(p, mode)
    return str(p)


@pytest.fixture()
def throwaway():
    from eth_account import Account
    acct = Account.create()
    return acct


@pytest.fixture()
def proxied(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:8888")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:8888")


# --------------------------------------------------------------------------
# credential file

def test_load_creds_ok_and_fingerprint_safe(tmp_path, throwaway):
    path = _write_creds(tmp_path, _creds(throwaway.key.hex(),
                                         throwaway.address))
    creds = le.load_live_creds(path)
    assert creds["funder"] == throwaway.address
    fp = le.creds_fingerprint(creds)
    assert throwaway.address in fp
    assert throwaway.key.hex() not in fp


def test_load_creds_refuses_loose_perms(tmp_path, throwaway):
    path = _write_creds(tmp_path, _creds(throwaway.key.hex()),
                        mode=0o644)
    with pytest.raises(le.LiveCredsError):
        le.load_live_creds(path)


def test_load_creds_refuses_missing_and_malformed(tmp_path):
    with pytest.raises(le.LiveCredsError):
        le.load_live_creds(str(tmp_path / "nope.json"))
    bad = tmp_path / "bad.json"
    bad.write_text('{"private_key": "0x123"}')
    os.chmod(bad, 0o600)
    with pytest.raises(le.LiveCredsError):
        le.load_live_creds(str(bad))


# --------------------------------------------------------------------------
# proxy guard + depth gate

def test_proxy_guard_fails_closed(monkeypatch):
    monkeypatch.delenv("HTTP_PROXY", raising=False)
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    with pytest.raises(le.LiveProxyMissing):
        le.assert_proxy_egress()


def test_proxy_guard_passes(proxied):
    http_proxy, https_proxy = le.assert_proxy_egress()
    assert http_proxy and https_proxy


def test_depth_allows_mirrors_touch_gate():
    assert le.depth_allows({"ask_size": 10, "bid_size": 3},
                           "BUY", 5)[0] is True
    ok, reason = le.depth_allows({"ask_size": 10}, "BUY", 50)
    assert ok is False and "touch" in reason
    assert le.depth_allows({}, "BUY", 5000)[0] is True  # legacy unlimited
    assert le.depth_allows({"ask_size": "x"}, "BUY", 5)[0] is False


# --------------------------------------------------------------------------
# dry-run signing (offline)

def _seeded_client(ex, creds, token):
    client = ex.build_client(creds=creds)
    client._ClobClient__tick_sizes[token] = "0.01"  # noqa: SLF001
    client._ClobClient__neg_risk[token] = True  # noqa: SLF001
    client._ClobClient__fee_rates[token] = 156  # noqa: SLF001
    client._ClobClient__cached_version = 2  # noqa: SLF001 (no GET /version)
    return client


def test_build_signed_order_offline(proxied, throwaway, monkeypatch):
    from dataclasses import asdict
    monkeypatch.setattr(config, "ENGINE_LIVE_MAX_SINGLE_ORDER_SHARES", 5)
    ex = le.LiveExecutor()
    creds = _creds(throwaway.key.hex(), throwaway.address)
    token = "7" * 40
    _seeded_client(ex, creds, token)
    out = ex.build_signed_order("w1", token, "BUY", 52, 5)
    assert out["posted"] is False
    assert out["intent"]["price_cents"] == 52
    signed = out["signed"]
    wire = asdict(signed)
    assert wire.get("signature", "").startswith("0x")
    assert str(wire.get("maker", "")).lower() == throwaway.address.lower()
    assert str(wire.get("signer", "")).lower() == throwaway.address.lower()
    assert getattr(wire.get("side", ""), "name", wire.get("side")) == "BUY"
    assert any(a.get("action") == "build_signed_order"
               for a in ex.audit())


def test_build_signed_order_fok_has_zero_expiration(proxied, throwaway,
                                                   monkeypatch):
    from dataclasses import asdict
    monkeypatch.setattr(config, "ENGINE_LIVE_MAX_SINGLE_ORDER_SHARES", 5)
    ex = le.LiveExecutor()
    creds = _creds(throwaway.key.hex(), throwaway.address)
    token = "7" * 40
    _seeded_client(ex, creds, token)
    out = ex.build_signed_order("w1", token, "BUY", 52, 5,
                                no_expiration=True)
    assert int(asdict(out["signed"]).get("expiration")) == 0
    out2 = ex.build_signed_order("w1", token, "BUY", 52, 5)
    assert int(asdict(out2["signed"]).get("expiration")) > 0


def test_build_signed_order_enforces_pilot_cap(proxied, throwaway,
                                               monkeypatch):
    monkeypatch.setattr(config, "ENGINE_LIVE_MAX_SINGLE_ORDER_SHARES", 5)
    ex = le.LiveExecutor()
    creds = _creds(throwaway.key.hex(), throwaway.address)
    _seeded_client(ex, creds, "7" * 40)
    with pytest.raises(le.LiveCapExceeded):
        ex.build_signed_order("w1", "7" * 40, "BUY", 52, 6)


def test_build_client_needs_creds_or_path(proxied):
    ex = le.LiveExecutor()
    with pytest.raises(le.LiveCredsError):
        ex.build_client(key_path="/nonexistent/keys.json")


# --------------------------------------------------------------------------
# two-step approval + send refusal

def test_confirm_requires_enabled(monkeypatch):
    monkeypatch.delenv("ENGINE_LIVE_TRADING_ENABLED", raising=False)
    ex = le.LiveExecutor()
    arm_id = ex.arm({"window_id": "w", "side": "BUY",
                     "price_cents": 52, "size": 1})
    with pytest.raises(le.LiveTradingDisabled):
        ex.confirm(arm_id)


def test_arm_confirm_single_use_and_expiry(monkeypatch):
    monkeypatch.setenv("ENGINE_LIVE_TRADING_ENABLED", "1")
    monkeypatch.setattr(config, "ENGINE_LIVE_MAX_SINGLE_ORDER_SHARES", 5)
    monkeypatch.setattr(config, "ENGINE_LIVE_ARM_TTL_S", 60)
    ex = le.LiveExecutor()
    assert ex.enabled is True
    arm_id = ex.arm({"window_id": "w", "side": "BUY",
                     "price_cents": 52, "size": 1})
    intent = ex.confirm(arm_id)
    assert intent["size"] == 1
    with pytest.raises(le.LiveApprovalError):
        ex.confirm(arm_id)  # replay refused
    with pytest.raises(le.LiveApprovalError):
        ex.confirm("nope")  # unknown refused
    arm2 = ex.arm({"window_id": "w", "side": "BUY",
                   "price_cents": 52, "size": 1})
    ex._arms[arm2]["ts"] -= 3600  # noqa: SLF001 — force expiry
    with pytest.raises(le.LiveApprovalError):
        ex.confirm(arm2)


def test_send_refuses_even_when_enabled(monkeypatch):
    monkeypatch.setenv("ENGINE_LIVE_TRADING_ENABLED", "1")
    ex = le.LiveExecutor()
    with pytest.raises(le.LiveApprovalError):
        ex.send("unconfirmed-arm")
    monkeypatch.delenv("ENGINE_LIVE_TRADING_ENABLED", raising=False)
    with pytest.raises(le.LiveTradingDisabled):
        ex.send("whatever")


# --------------------------------------------------------------------------
# phase 2 sender (fake venue, real signing)

BOOK = {"asks": [{"price": "0.52", "size": "100"}],
        "bids": [{"price": "0.48", "size": "100"}]}


class FakeVenue:
    """Scripted stand-in for the network legs of ClobClient."""

    def __init__(self, book=None, order_states=None, trades=None):
        self.book = book if book is not None else dict(BOOK)
        self.order_states = list(order_states or [])
        self.trades = trades if trades is not None else []
        self.posts = []
        self.cancels = []

    def get_order_book(self, token_id):
        return dict(self.book)

    def get_fee_rate_bps(self, token_id):
        return 156

    def post_order(self, signed, order_type):
        self.posts.append(order_type)
        return {"orderID": f"clob-{len(self.posts)}"}

    def get_order(self, order_id):
        if self.order_states:
            return dict(self.order_states.pop(0))
        return {"status": "live", "size_matched": 0}

    def cancel_orders(self, order_hashes):
        self.cancels.extend(order_hashes)
        return {"success": True}

    def get_trades(self):
        return list(self.trades)


def _armed_sender(throwaway, monkeypatch, tmp_path, venue, token,
                  kind="TAKER", size=None):
    size = size if size is not None else 5
    monkeypatch.setenv("ENGINE_LIVE_TRADING_ENABLED", "1")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:8888")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:8888")
    monkeypatch.setattr(config, "ENGINE_LIVE_MAX_SINGLE_ORDER_SHARES", 5)
    monkeypatch.setattr(config, "ENGINE_LIVE_TAKER_MAX_PRICE_CENTS", 60)
    monkeypatch.setattr(config, "ENGINE_DB_PATH",
                        str(tmp_path / "live.db"))
    ex = le.LiveExecutor()
    creds = _creds(throwaway.key.hex(), throwaway.address)
    client = ex.build_client(creds=creds)
    client._ClobClient__tick_sizes[token] = "0.01"  # noqa: SLF001
    client._ClobClient__neg_risk[token] = True  # noqa: SLF001
    client._ClobClient__fee_rates[token] = 156  # noqa: SLF001
    client._ClobClient__cached_version = 2  # noqa: SLF001 (no GET /version)
    for leg in ("get_order_book", "get_fee_rate_bps", "post_order",
                "get_order", "cancel_orders", "get_trades"):
        monkeypatch.setattr(client, leg, getattr(venue, leg))
    arm_id = ex.arm({"window_id": "w", "token_id": token, "side": "BUY",
                     "price_cents": 52, "size": size, "kind": kind})
    ex.confirm(arm_id)
    return ex, arm_id


def test_taker_posts_fok_and_persists(throwaway, monkeypatch, tmp_path):
    from engine.storage import EngineRepository
    token = "7" * 40
    venue = FakeVenue()
    ex, arm_id = _armed_sender(throwaway, monkeypatch, tmp_path, venue,
                               token)
    out = ex.send(arm_id)
    assert out["status"] == "POSTED_FOK"
    assert out["polymarket_order_id"] == "clob-1"
    assert venue.posts and not venue.cancels
    rows = EngineRepository(str(tmp_path / "live.db")).live_fill_rows()
    assert len(rows) == 1 and rows[0]["status"] == "POSTED_FOK"
    assert rows[0]["polymarket_order_id"] == "clob-1"


def test_depth_reject_posts_nothing(throwaway, monkeypatch, tmp_path):
    token = "7" * 40
    thin = {"asks": [{"price": "0.52", "size": "1"}], "bids": []}
    venue = FakeVenue(book=thin)
    ex, arm_id = _armed_sender(throwaway, monkeypatch, tmp_path, venue,
                               token)
    out = ex.send(arm_id)
    assert out["status"] == "REJECTED"
    assert venue.posts == []


def test_taker_fok_uses_cumulative_depth_beyond_touch(throwaway, monkeypatch,
                                                       tmp_path):
    token = "7" * 40
    ladder = {"asks": [{"price": "0.50", "size": "2"},
                       {"price": "0.52", "size": "10"}],
              "bids": [{"price": "0.48", "size": "10"}]}
    venue = FakeVenue(book=ladder)
    ex, arm_id = _armed_sender(throwaway, monkeypatch, tmp_path, venue,
                               token)
    out = ex.send(arm_id)
    assert out["status"] == "POSTED_FOK"
    assert out["avg_fill_cents"] == pytest.approx(51.2)
    assert venue.posts == ["FOK"]


def test_trim_gtd_fills_and_joins_tx(throwaway, monkeypatch, tmp_path):
    token = "7" * 40
    venue = FakeVenue(
        order_states=[{"status": "live", "size_matched": 0},
                      {"status": "matched", "size_matched": 5,
                       "avg_price": 0.52}],
        trades=[{"order_id": "clob-1",
                 "transaction_hash": "0xabc"}])
    ex, arm_id = _armed_sender(throwaway, monkeypatch, tmp_path, venue,
                               token, kind="TRIM")
    out = ex.send(arm_id)
    assert out["status"] == "FILLED"
    assert out["avg_fill_cents"] == pytest.approx(52.0)
    assert out["tx_hash"] == "0xabc"
    assert venue.cancels == []


def test_trim_timeout_cancels(throwaway, monkeypatch, tmp_path):
    from engine.config import config as _cfg
    monkeypatch.setattr(_cfg, "ENGINE_LIVE_TAKER_CUTOFF_S", 0.0)
    token = "7" * 40
    venue = FakeVenue(order_states=[{"status": "live"}] * 10)
    ex, arm_id = _armed_sender(throwaway, monkeypatch, tmp_path, venue,
                               token, kind="TRIM")
    out = ex.send(arm_id)
    assert out["status"] == "CANCELLED"
    assert venue.cancels == ["clob-1"]


def test_trim_abort_fades_and_cancels(throwaway, monkeypatch, tmp_path):
    token = "7" * 40
    venue = FakeVenue(order_states=[{"status": "live"}] * 10)
    ex, arm_id = _armed_sender(throwaway, monkeypatch, tmp_path, venue,
                               token, kind="HEDGE")
    out = ex._send(arm_id, abort_if=lambda intent: True)
    assert out["status"] == "CANCELLED"
    assert venue.cancels == ["clob-1"]


def test_send_rejects_unconfirmed_and_recaps(throwaway, monkeypatch,
                                             tmp_path):
    monkeypatch.setenv("ENGINE_LIVE_TRADING_ENABLED", "1")
    ex = le.LiveExecutor()
    with pytest.raises(le.LiveApprovalError):
        ex.send("nope")
    arm_id = ex.arm({"window_id": "w", "token_id": "t", "side": "BUY",
                     "price_cents": 52, "size": 1})
    with pytest.raises(le.LiveApprovalError):
        ex.send(arm_id)  # armed but not confirmed


def test_walk_book_partial_and_sides():
    book = {"asks": [{"price": "0.50", "size": "2"},
                     {"price": "0.52", "size": "10"}],
            "bids": [{"price": "0.48", "size": "10"}]}
    walk = le.LiveExecutor.walk_book(book, "BUY", 5, 52)
    assert walk["shortfall"] == 0 and walk["avg_cents"] == 51.2
    walk = le.LiveExecutor.walk_book(book, "BUY", 20, 52)
    assert walk["shortfall"] == 8
    walk = le.LiveExecutor.walk_book(book, "BUY", 5, 49)
    assert walk["taken"] == []  # limit above touch
    walk = le.LiveExecutor.walk_book(book, "SELL", 5, 48)
    assert walk["shortfall"] == 0  # bids walk down from best
    assert le.LiveExecutor.walk_book({}, "BUY", 5, 52)["taken"] == []


# --------------------------------------------------------------------------
# Gate 4 pilot envelope

def _taker_arm(ex, token, size=5, price=52, kind="TAKER"):
    arm_id = ex.arm({"window_id": "w4", "token_id": token, "side": "BUY",
                     "price_cents": price, "size": size, "kind": kind})
    ex.confirm(arm_id)
    return arm_id


def test_gate4_price_cap_rejects_before_network(throwaway, monkeypatch,
                                                tmp_path):
    token = "7" * 40
    venue = FakeVenue()
    ex, _ = _armed_sender(throwaway, monkeypatch, tmp_path, venue, token)
    monkeypatch.setattr(config, "ENGINE_LIVE_TAKER_MAX_PRICE_CENTS", 40)
    arm_id = _taker_arm(ex, token, price=52)
    with pytest.raises(le.LiveCapExceeded):
        ex.send(arm_id)
    assert venue.posts == []


def test_gate4_window_taker_cap(throwaway, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ENGINE_LIVE_TAKER_MAX_PRICE_CENTS", 60)
    monkeypatch.setattr(config, "ENGINE_LIVE_MAX_TAKER_PER_WINDOW", 2)
    token = "7" * 40
    venue = FakeVenue()
    ex, _ = _armed_sender(throwaway, monkeypatch, tmp_path, venue, token)
    ex.send(_taker_arm(ex, token))
    ex.send(_taker_arm(ex, token))
    assert len(venue.posts) == 2
    with pytest.raises(le.LiveCapExceeded):
        ex.send(_taker_arm(ex, token))
    # trims never count against the chase cap (fast cutoff: outcome only)
    monkeypatch.setattr(config, "ENGINE_LIVE_TAKER_CUTOFF_S", 1.0)
    ex.send(_taker_arm(ex, token, kind="TRIM"))


def test_gate4_trim_needs_book_too(throwaway, monkeypatch, tmp_path):
    # TRIM above the price cap still refuses (caps cover every kind).
    token = "7" * 40
    venue = FakeVenue()
    ex, _ = _armed_sender(throwaway, monkeypatch, tmp_path, venue, token)
    monkeypatch.setattr(config, "ENGINE_LIVE_TAKER_MAX_PRICE_CENTS", 40)
    with pytest.raises(le.LiveCapExceeded):
        ex.send(_taker_arm(ex, token, price=52, kind="TRIM"))


def test_gate4_gross_cap_uses_held_slot_notional(throwaway, monkeypatch,
                                                  tmp_path):
    from engine.storage import EngineRepository
    token = "7" * 40
    venue = FakeVenue()
    ex, _ = _armed_sender(throwaway, monkeypatch, tmp_path, venue, token)
    repo = EngineRepository(str(tmp_path / "live.db"))
    repo.slot_hold("held", 9_999_999_999.0)
    repo.save_live_fill({"arm_id": "x", "window_id": "held", "token_id": token,
                         "side": "BUY", "kind": "TAKER", "limit_cents": 50,
                         "size": 5, "status": "POSTED_FOK", "ts": time.time()})
    monkeypatch.setattr(config, "ENGINE_LIVE_MAX_GROSS_USD", 3.0)
    with pytest.raises(le.LiveCapExceeded, match="gross cap"):
        ex.send(_taker_arm(ex, token, size=5))
    assert venue.posts == []


def test_manual_taker_rejects_below_floor_and_inside_cutoff(
        throwaway, monkeypatch, tmp_path):
    token = "7" * 40
    venue = FakeVenue()
    ex, _ = _armed_sender(throwaway, monkeypatch, tmp_path, venue, token)
    arm = ex.arm({"window_id": "btc-updown-5m-9999999999",
                  "token_id": token, "side": "BUY", "price_cents": 10,
                  "size": 5, "kind": "TAKER"})
    ex.confirm(arm)
    with pytest.raises(le.LiveCapExceeded, match="notional"):
        ex.send(arm)
    now = time.time()
    wid = f"btc-updown-5m-{int(now)-250}"  # 50s left
    arm = ex.arm({"window_id": wid, "token_id": token, "side": "BUY",
                  "price_cents": 30, "size": 5, "kind": "TAKER"})
    ex.confirm(arm)
    with pytest.raises(le.LiveCapExceeded, match="cutoff"):
        ex.send(arm)
    assert venue.posts == []


def test_gate4_daily_notional_halt(throwaway, monkeypatch, tmp_path):
    from engine.storage import EngineRepository
    monkeypatch.setattr(config, "ENGINE_LIVE_TAKER_MAX_PRICE_CENTS", 60)
    monkeypatch.setattr(config, "ENGINE_LIVE_DAILY_NOTIONAL_CAP_USD",
                        100.0)
    token = "7" * 40
    venue = FakeVenue()
    ex, arm0 = _armed_sender(throwaway, monkeypatch, tmp_path, venue,
                             token)
    repo = EngineRepository(str(tmp_path / "live.db"))
    repo.save_live_fill({"arm_id": "x", "window_id": "w", "token_id": token,
                         "side": "BUY", "kind": "TAKER", "limit_cents": 50,
                         "size": 198, "status": "FILLED", "ts": __import__(
                             "time").time()})
    assert repo.live_notional_today() == pytest.approx(99.0)
    with pytest.raises(le.LiveCapExceeded):
        ex.send(_taker_arm(ex, token, size=5))  # $2.60 more breaks $100
    assert venue.posts == []
