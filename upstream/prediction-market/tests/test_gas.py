"""GasOracle + per-fill Polygon gas charging (real-transaction paper costs).

* ``usd_per_order`` math: gasPrice(wei) × POL(USD) × gas/order ÷ 1e18.
* Oracle refresh mirrors into ``EngineState.gas`` (stale=False); total
  transport failure serves the conservative fallback flagged stale, and a
  later failure holds the last good value.
* Broker ``_fill`` deducts gas from cash AND realized (ledger identity
  intact), records ``gas_usd`` per fill, and charges 0 for MAKER fills.
* Persistence round-trips ``gas_usd`` through ``engine_fills``.

Network-free: transports are injected fakes.
"""

import pytest

from engine.execution import PaperBroker, taker_fee_usd
from engine.gas import GasOracle, usd_per_order


# --------------------------------------------------------------------------
# pure math
# --------------------------------------------------------------------------

def test_usd_per_order_math():
    # 30 gwei, POL $0.08, 140k gas → $0.000336
    assert usd_per_order(30_000_000_000, 0.08, 140_000) == pytest.approx(
        0.000336, rel=1e-9)
    # 283 gwei, POL $0.0814 (≈ live Polygon, 2026-09) → ~$0.0032
    assert usd_per_order(283_000_000_000, 0.0814, 140_000) == pytest.approx(
        0.00322, rel=1e-2)


# --------------------------------------------------------------------------
# oracle fakes
# --------------------------------------------------------------------------

class _Resp:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


class _Session:
    """Fake transport: gas-station gwei + Coinbase price, or total failure."""

    def __init__(self, max_fee_gwei=30.0, price="0.08", fail=False,
                 station_fail=False):
        self.max_fee_gwei = max_fee_gwei
        self.price = price
        self.fail = fail
        self.station_fail = station_fail

    def post(self, url, payload):
        if self.fail:
            raise ConnectionError("rpc down")
        return _Resp({"result": hex(int(self.max_fee_gwei * 1e9))})

    def get(self, url, **kw):
        if self.fail:
            raise ConnectionError("ticker down")
        if "gasstation" in url:
            if self.station_fail:
                raise ConnectionError("station down")
            return _Resp({"standard": {"maxFee": self.max_fee_gwei}})
        return _Resp({"data": {"amount": self.price}})


def _oracle(session, **kw):
    from engine.state import EngineState
    kw.setdefault("interval_s", 60)
    return GasOracle(state=EngineState(), session=session, **kw)


def test_refresh_mirrors_live_snapshot():
    oracle = _oracle(_Session())          # 30 gwei station, POL $0.08
    snap = oracle.refresh_once()
    assert snap["stale"] is False
    assert snap["usd_per_order"] == pytest.approx(0.000336, rel=1e-9)
    assert snap["gas_price_wei"] == 30_000_000_000.0
    assert snap["pol_usd"] == 0.08
    mirrored = oracle.state.gas_snapshot()
    assert mirrored["usd_per_order"] == snap["usd_per_order"]
    assert mirrored["stale"] is False


def test_station_down_falls_back_to_rpc():
    # station fails → eth_gasPrice RPC leg still yields a live snapshot
    oracle = _oracle(_Session(station_fail=True))
    snap = oracle.refresh_once()
    assert snap["stale"] is False
    assert snap["usd_per_order"] == pytest.approx(0.000336, rel=1e-9)


def test_parsers_reject_garbage():
    from engine.gas import _parse_pol_usd, _parse_station_gwei
    assert _parse_pol_usd({}) is None
    assert _parse_pol_usd({"data": {"amount": "abc"}}) is None
    assert _parse_pol_usd(
        {"matic-network": {"usd": 0.12}}) == pytest.approx(0.12)
    assert _parse_station_gwei({}) is None
    assert _parse_station_gwei(
        {"standard": {"maxFee": 401.3}}) == pytest.approx(401.3)


def test_total_failure_serves_fallback_flagged_stale():
    oracle = _oracle(_Session(fail=True), fallback_usd=0.10)
    snap = oracle.refresh_once()
    assert snap["stale"] is True
    assert snap["usd_per_order"] == pytest.approx(0.10)


def test_later_failure_holds_last_good_value():
    oracle = _oracle(_Session())
    good = oracle.refresh_once()["usd_per_order"]
    oracle._session = _Session(fail=True)
    snap = oracle.refresh_once()
    assert snap["stale"] is True
    assert snap["usd_per_order"] == pytest.approx(good)


# --------------------------------------------------------------------------
# broker charging
# --------------------------------------------------------------------------

def _book(bid, ask):
    def provider(token_id):
        return {"best_bid": bid, "best_ask": ask}
    return provider


def _win_lookup(window_id):
    return {"up_token": "UP", "down_token": "DN"}


def _broker_with_gas(gas_usd, **kw):
    from engine.tape import TapeLog
    kw.setdefault("tape", TapeLog(shared=False))
    return PaperBroker(
        cash=10_000.0, quote_provider=_book(40, 45),
        window_lookup=_win_lookup,
        gas_source=lambda: {"usd_per_order": gas_usd}, **kw)


def test_taker_fill_charges_fee_plus_gas_and_keeps_identity():
    b = _broker_with_gas(0.05)
    order = b.submit("w1", "UP", "BUY", 45, 10, kind="TAKER", ts=1.0)
    b.match()
    assert order.status == "FILLED"
    fill = b.fills[-1]
    fee = taker_fee_usd(45, 10)
    assert fill["fee_usd"] == pytest.approx(fee)
    assert fill["gas_usd"] == pytest.approx(0.05)
    assert b.cash == pytest.approx(10_000.0 - 4.50 - fee - 0.05)
    assert b.realized_pnl == pytest.approx(-fee - 0.05)
    assert b.ledger_invariant_error() == pytest.approx(0.0)


def test_maker_fill_charges_nothing():
    b = _broker_with_gas(0.05)
    order = b.submit("w1", "UP", "BUY", 41, 10, kind="MAKER", ts=1.0)
    b.match()                            # market ask 45 > 41… no fill
    assert order.status == "OPEN"
    # crossing book fills the maker leg free of fee AND gas
    b2 = PaperBroker(cash=10_000.0, quote_provider=_book(40, 41),
                     window_lookup=_win_lookup,
                     gas_source=lambda: {"usd_per_order": 0.05})
    from engine.tape import TapeLog
    b2.tape = TapeLog(shared=False)
    o2 = b2.submit("w1", "UP", "BUY", 41, 10, kind="MAKER", ts=1.0)
    b2.match()
    assert o2.status == "FILLED"
    assert b2.fills[-1]["fee_usd"] == 0.0
    assert b2.fills[-1]["gas_usd"] == 0.0
    assert b2.ledger_invariant_error() == pytest.approx(0.0)


def test_sell_fill_deducts_gas_from_proceeds():
    b = _broker_with_gas(0.05)
    b.submit("w1", "UP", "BUY", 45, 10, kind="TAKER", ts=1.0)
    b.match()
    b._quote_provider = _book(50, 55)
    b.submit("w1", "UP", "SELL", 50, 10, kind="TRIM", ts=2.0)
    b.match()
    fee_buy = taker_fee_usd(45, 10)
    fee_sell = taker_fee_usd(50, 10)
    # buy cost 4.50, sell proceeds 5.00, each leg paid fee+gas
    assert b.cash == pytest.approx(
        10_000.0 - 4.50 - fee_buy - 0.05 + 5.00 - fee_sell - 0.05)
    assert b.realized_pnl == pytest.approx(
        (5.00 - 4.50) - fee_buy - fee_sell - 0.10)
    assert b.ledger_invariant_error() == pytest.approx(0.0)


def test_broken_gas_source_never_breaks_fill():
    from engine.tape import TapeLog

    def bad():
        raise RuntimeError("oracle exploded")

    b = PaperBroker(cash=10_000.0, quote_provider=_book(40, 45),
                    window_lookup=_win_lookup, gas_source=bad,
                    tape=TapeLog(shared=False))
    o = b.submit("w1", "UP", "BUY", 45, 10, kind="TAKER", ts=1.0)
    b.match()
    assert o.status == "FILLED"
    assert b.fills[-1]["gas_usd"] == 0.0
    assert b.ledger_invariant_error() == pytest.approx(0.0)


# --------------------------------------------------------------------------
# persistence round-trip
# --------------------------------------------------------------------------

def test_fill_gas_persists_and_migrates(tmp_path):
    from engine.storage import EngineRepository
    repo = EngineRepository(str(tmp_path / "g.db"))
    repo.ensure_schema()
    assert repo.record_fill(
        {"order_id": "o1", "window_id": "w1", "side": "BUY",
         "price_cents": 45, "size": 10, "fee_usd": 0.01, "gas_usd": 0.05,
         "liquidity": "TAKER", "ts": 1.0})
    rows = repo.query(
        "SELECT fee_usd, gas_usd FROM engine_fills WHERE order_id='o1'")
    assert len(rows) == 1
    assert rows[0]["fee_usd"] == pytest.approx(0.01)
    assert rows[0]["gas_usd"] == pytest.approx(0.05)
    # pre-gas rows (no gas_usd key) persist as 0.0
    assert repo.record_fill(
        {"order_id": "o2", "window_id": "w1", "side": "BUY",
         "price_cents": 45, "size": 10, "fee_usd": 0.01,
         "liquidity": "TAKER", "ts": 2.0})
    rows = repo.query(
        "SELECT gas_usd FROM engine_fills WHERE order_id='o2'")
    assert rows[0]["gas_usd"] == pytest.approx(0.0)
