"""TDD spec for the cash-ledger integrity invariant (VAL-ENG-020,
storage layer complement to the broker's matching-side proof).

Pinned contracts:

* property — for randomized buy/sell/settle workloads, at every instant
  cash == deposited + realized_pnl − Σ(shares × avg_price_cents/100),
  both against PaperBroker.ledger_invariant_error() and directly against
  the sqlite rows (engine_cash joined with engine_positions);
* settle algebra — settlement credits gross $1/win-share to cash and moves
  realized by credited − removed_basis (the unique adjustment keeping the
  identity exact); PaperBroker.settle_window is the public seam;
* storage fidelity — avg_price_cents stays REAL through a save/load cycle
  so the identity survives restarts to <1e-6.

Network-free: injectable quote providers and window lookups throughout.
"""

import random
import sqlite3

import pytest

from engine.execution import PaperBroker, Rejected
from engine.state import reset_state_for_tests
from engine.storage import EngineRepository

UP = "1111111111111111111111111111111111111111111111111111111111111111"
DOWN = "2222222222222222222222222222222222222222222222222222222222222222"
WINDOWS = ["wa", "wb", "wc"]


@pytest.fixture(autouse=True)
def _clean_state(tmp_path, monkeypatch):
    monkeypatch.delenv("ENGINE_DB_PATH", raising=False)
    reset_state_for_tests()
    yield
    reset_state_for_tests()


def _lookup(wid):
    return {"up_token": UP, "down_token": DOWN}


def _identity_parts(broker: PaperBroker):
    """(cash, deposited + realized − Σcost) snapshot of live broker state."""
    cost = sum(p["shares"] * p["avg_price_cents"] / 100.0
               for p in broker.positions.values())
    return broker.cash, broker.deposited + broker.realized_pnl - cost


def _sqlite_identity(db_path):
    """Same identity computed purely from persisted rows."""
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        cash_row = con.execute(
            "SELECT deposited, cash, realized_pnl FROM engine_cash "
            "WHERE id=1").fetchone()
        if cash_row is None:
            return None
        cost = con.execute(
            "SELECT COALESCE(SUM(shares * avg_price_cents / 100.0), 0.0) "
            "FROM engine_positions").fetchone()[0]
        return (float(cash_row["cash"]),
                float(cash_row["deposited"])
                + float(cash_row["realized_pnl"]) - float(cost))
    finally:
        con.close()


# ---------------------------------------------------------------------------
# randomized property over broker + storage
# ---------------------------------------------------------------------------

class TestLedgerInvariantProperty:
    def test_random_workload_invariant_holds_broker_and_sqlite(self, tmp_path):
        rng = random.Random(20260823)
        db = str(tmp_path / "engine.db")
        repo = EngineRepository(db)
        repo.ensure_schema()
        broker = PaperBroker(cash=None, deposit_key="prop",
                             quote_provider=lambda t: {
                                 "best_bid": rng.choice((40, 44, 48)),
                                 "best_ask": rng.choice((52, 56, 60))},
                             window_lookup=_lookup)

        checks = 0
        for step in range(120):
            wid = rng.choice(WINDOWS)
            side_tok = UP if rng.random() < 0.5 else DOWN
            side = "BUY" if rng.random() < 0.6 else "SELL"
            price = rng.randint(30, 70)
            size = rng.randrange(5, 40, 5)
            kind = "MAKER" if rng.random() < 0.5 else "TAKER"
            try:
                broker.submit(wid, side_tok, side, price, size, kind=kind,
                              ts=1000.0 + step)
            except Rejected:
                pass  # rejections must leave the ledger untouched
            if rng.random() < 0.4:
                broker.match()

            err = broker.ledger_invariant_error()
            assert err < 1e-6, f"step {step}: ledger drift {err}"
            got = _identity_parts(broker)
            assert abs(got[0] - got[1]) < 1e-6

            if step % 7 == 0:                      # periodic flush + verify
                repo.save_broker_snapshot(broker)
                stored = _sqlite_identity(db)
                assert stored is not None
                assert abs(stored[0] - stored[1]) < 1e-6, \
                    f"step {step}: sqlite identity broke: {stored}"
                checks += 1
        assert checks >= 10

    def test_identity_survives_storage_round_trip(self, tmp_path):
        db = str(tmp_path / "engine.db")
        repo = EngineRepository(db)
        repo.ensure_schema()
        broker = PaperBroker(cash=None, deposit_key="rt",
                             quote_provider=lambda t: {"best_bid": 45,
                                                       "best_ask": 47},
                             window_lookup=_lookup)
        broker.submit("wr", UP, "BUY", 47, 15, kind="TAKER", ts=1.0)
        broker.submit("wr2", DOWN, "BUY", 47, 25, kind="TAKER", ts=2.0)
        before = _identity_parts(broker)
        assert abs(before[0] - before[1]) < 1e-6

        repo.save_broker_snapshot(broker)
        stored = _sqlite_identity(db)
        assert abs(stored[0] - stored[1]) < 1e-6

        loaded = repo.load_broker_state()["positions"]
        total_cost = sum(v["shares"] * v["avg_price_cents"] / 100.0
                         for v in loaded.values())
        # avg bases preserved exactly → recomputed identity still closes
        cash_row = repo.query(
            "SELECT deposited, cash, realized_pnl FROM engine_cash")[0]
        recomputed = (float(cash_row["deposited"])
                      + float(cash_row["realized_pnl"]) - total_cost)
        assert abs(float(cash_row["cash"]) - recomputed) < 1e-6


# ---------------------------------------------------------------------------
# settlement algebra via the public seam
# ---------------------------------------------------------------------------

class TestSettleWindowSeam:
    def _broker_with_position(self):
        b = PaperBroker(cash=500.0,
                        quote_provider=lambda t: {"best_bid": 50,
                                                  "best_ask": 52},
                        window_lookup=_lookup, deposit_key="seam")
        b.submit("wz", UP, "BUY", 52, 20, kind="TAKER", ts=1.0)
        return b

    def test_settle_window_returns_credited_and_preserves_identity(self):
        b = self._broker_with_position()
        pos = b.positions[("wz", "UP")]
        basis = (pos["shares"] * pos["avg_price_cents"] / 100.0)
        pre_cash = b.cash
        pre_realized = b.realized_pnl

        credited = b.settle_window("wz", "UP")

        assert credited == pytest.approx(20 * 1.0)     # $1 per winning share
        assert b.cash == pytest.approx(pre_cash + credited)
        assert b.realized_pnl == pytest.approx(
            pre_realized + credited - basis)
        assert ("wz", "UP") not in b.positions         # consumed
        assert b.ledger_invariant_error() < 1e-6
    def test_losing_side_expires_worthless(self):
        b = self._broker_with_position()
        credited = b.settle_window("wz", "UP")   # settle first (freeze)
        assert credited == pytest.approx(20.0)
        # Re-open a DOWN position on a fresh window, then lose it.
        b._quote_provider = lambda t: {"best_bid": 40, "best_ask": 42}
        b.submit("wz2", UP, "BUY", 42, 10, kind="TAKER", ts=3.0)
        pos2 = b.positions[("wz2", "UP")]
        basis2 = pos2["shares"] * pos2["avg_price_cents"] / 100.0
        pre_realized = b.realized_pnl
        credited2 = b.settle_window("wz2", "DOWN")      # held side loses
        assert credited2 == 0.0
        assert ("wz2", "UP") not in b.positions
        assert b.realized_pnl == pytest.approx(
            pre_realized - basis2)                      # realized the loss
        assert b.ledger_invariant_error() < 1e-6

    def test_settled_window_frozen_against_new_orders(self):
        b = self._broker_with_position()
        b.settle_window("wz", "UP")
        with pytest.raises(Rejected):
            b.submit("wz", UP, "BUY", 50, 5, kind="MAKER", ts=2.0)

    def test_settlement_worker_uses_public_seam(self):
        from engine.settlement import SettlementWorker

        b = self._broker_with_position()
        worker = SettlementWorker(broker=b)
        credited, had_position = worker._credit_winners("wz", "UP")
        assert credited == pytest.approx(20.0)
        assert had_position == 1
        assert b.ledger_invariant_error() < 1e-6

    def test_settle_window_idempotent_second_call_zero(self):
        b = self._broker_with_position()
        first = b.settle_window("wz", "UP")
        second = b.settle_window("wz", "UP")   # positions already consumed
        assert first == pytest.approx(20.0)
        assert second == 0.0
        assert b.ledger_invariant_error() < 1e-6


# ---------------------------------------------------------------------------
# mixed settle+trade fuzz: identity across the seam
# ---------------------------------------------------------------------------

class TestSettleTradeFuzz:
    def test_identity_across_settlements_in_random_sequence(self, tmp_path):
        rng = random.Random(99)
        db = str(tmp_path / "engine.db")
        repo = EngineRepository(db)
        repo.ensure_schema()
        b = PaperBroker(cash=None, deposit_key="fuzz",
                        quote_provider=lambda t: {"best_bid": 44,
                                                  "best_ask": 55},
                        window_lookup=_lookup)
        settled = set()
        for step in range(80):
            wid = rng.choice(WINDOWS + ["wd"])
            tok = UP if rng.random() < 0.5 else DOWN
            try:
                if step % 11 == 5 and wid not in settled:
                    b.settle_window(wid, rng.choice(("UP", "DOWN")))
                    settled.add(wid)
                else:
                    b.submit(wid, tok, rng.choice(("BUY", "SELL")),
                             rng.randint(35, 65), rng.randrange(5, 25, 5),
                             kind=rng.choice(("MAKER", "TAKER")),
                             ts=2000.0 + step)
            except Rejected:
                continue
            if rng.random() < 0.5:
                b.match()
            assert b.ledger_invariant_error() < 1e-6, f"step {step}"

        repo.save_broker_snapshot(b)
        stored = _sqlite_identity(db)
        assert stored is not None and abs(stored[0] - stored[1]) < 1e-6
