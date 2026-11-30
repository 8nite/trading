"""Regression spec for settlement-path atomicity (VAL-ENG-020 round 3).

User-testing round 3 proved the ledger tuple could tear exactly across a
settlement burst: observers saw POST-settlement cash, PRE-settlement
realized_pnl and already-consumed positions — residual +$2839.80, constant
once incurred (gH consolidated_timeline.csv: residual jumped +$2667.87 at
the 12:30:03Z burst where $4230 was credited while loser basis $1562.13
was consumed without booking realized_pnl).

Root cause (this file pins the fix): ``PaperBroker.settle_window`` read the
position book through ``positions_snapshot()`` OUTSIDE the lock it later
used to apply the credit/consume/book deltas, so a fill completing in that
gap mutated positions/cash between delta computation and application; the
window freeze also ran LAST, leaving the window tradable mid-sequence.
``PaperBroker.publish`` mirrored scalars and collections across separate
lock acquisitions (same torn cross-section downstream into EngineState /
persistence), and ``storage.load_broker_state`` ran its SELECTs in
autocommit mode so a writer committing mid-read yielded phantom residuals
($10-$81 on 16/48 paired CLI reads).

Pinned contracts:

* settle_window applies consume+credit+book+freeze as ONE step under a
  single broker-lock acquisition — no partially-applied settlement is
  observable, whatever fills land concurrently;
* the window is frozen (open orders cancelled) BEFORE the settlement's
  ledger mutation consumes the positions;
* PaperBroker.publish mirrors ONE consistent (cash, realized, positions)
  tuple — never a torn cross-section;
* storage.load_broker_state() reads all tables inside ONE explicit
  deferred transaction: a writer committing mid-read is invisible to the
  whole result (CLI --once summaries read one consistent snapshot);
* concurrency regression: interleaved fills x settlements over a heavy
  position book keep the ledger identity exact (<1e-6) after EVERY
  operation.

Network-free: injectable quote providers and window lookups throughout.
"""

from __future__ import annotations

import random
import sqlite3
import sys
import threading
import time

import pytest

from engine.execution import PaperBroker, Rejected
from engine.state import reset_state_for_tests
from engine.storage import EngineRepository

UP = "1111111111111111111111111111111111111111111111111111111111111111"
DOWN = "2222222222222222222222222222222222222222222222222222222222222222"

#: Heavy-book inflation: zero-share sentinel entries keep the ledger
#: identity exact while making the position map big enough that the legacy
#: out-of-lock ``positions_snapshot()`` takes long enough for a concurrent
#: fill to land in the gap reliably (the round-3 production signature).
_DUMMY_POSITIONS = 1500


@pytest.fixture(autouse=True)
def _clean_state(tmp_path, monkeypatch):
    monkeypatch.delenv("ENGINE_DB_PATH", raising=False)
    reset_state_for_tests()
    yield
    reset_state_for_tests()


def _lookup(_wid):
    return {"up_token": UP, "down_token": DOWN}


def _identity_error(cash: float, deposited: float, realized: float,
                    positions: dict) -> float:
    """|cash − (deposited + realized − Σcost)| over any ledger tuple."""
    cost = sum(p["shares"] * p["avg_price_cents"] / 100.0
               for p in positions.values())
    return abs(float(cash) - (float(deposited) + float(realized) - cost))


def _inflate_book(broker: PaperBroker, n: int = _DUMMY_POSITIONS) -> None:
    """Zero-share sentinels: identity-neutral, snapshot-slowing bulk."""
    for i in range(n):
        broker.positions[(f"zz-dummy-{i}", "UP")] = {
            "shares": 0, "avg_price_cents": 0.0}


class _CaptureState:
    """Records every broker_update payload publish() pushes downstream."""

    def __init__(self):
        self.payloads: list = []

    def broker_update(self, **fields):
        self.payloads.append(fields)


# ---------------------------------------------------------------------------
# settle_window: one atomic step, frozen before mutation
# ---------------------------------------------------------------------------

class TestSettleWindowAtomicStep:
    def _broker_with_open_interest(self):
        b = PaperBroker(cash=500_000.0,
                        quote_provider=lambda t: {"best_bid": 50,
                                                  "best_ask": 52},
                        window_lookup=_lookup,
                        max_gross_usd=50_000_000.0,
                        deposit_key="atomic")
        b.submit("wz", UP, "BUY", 52, 20, kind="TAKER", ts=1.0)
        # resting interest AFTER the taker buy: the maker SELL offers part
        # of the just-acquired UP inventory (sells require held shares on
        # the SAME side), and both resters must survive into the settlement
        # so the freeze spy sees them cancelled.
        b.submit("wz", UP, "BUY", 51, 25, kind="MAKER", ts=1.1)  # resting
        b.submit("wz", UP, "SELL", 60, 10, kind="MAKER", ts=1.2)  # resting
        return b

    def test_window_frozen_before_positions_consumed(self):
        """The freeze must precede the first ledger mutation of a settlement.

        Round-3 mechanism guard: the legacy sequence consumed the positions
        first and only then ran mark_settled(), so a cancellation spy saw an
        EMPTY book while cash had already been credited — the window was
        tradable mid-settlement. The fixed sequence cancels every OPEN
        order while the position book is still intact, inside the same
        lock hold that applies the redemption.
        """
        b = self._broker_with_open_interest()
        pre_shares = sum(int(p["shares"]) for (wid, _s), p in b.positions.items()
                         if wid == "wz")
        assert pre_shares == 20

        seen_at_cancel: dict = {}
        original_cancel = b.cancel_all_for_window

        def spy(window_id: str) -> int:
            seen_at_cancel[window_id] = {
                k: int(v["shares"]) for k, v in b.positions.items()
                if k[0] == window_id}
            return original_cancel(window_id)

        b.cancel_all_for_window = spy  # noqa: B010 — deliberate test seam
        credited = b.settle_window("wz", "UP")

        assert credited == pytest.approx(20.0)
        # the freeze saw the FULL position book, not a consumed one
        assert sum(seen_at_cancel.get("wz", {}).values()) == pre_shares
        assert all(o.status != "OPEN" for o in b.orders
                   if o.window_id == "wz")
        assert b.ledger_invariant_error() < 1e-6

    def test_settlement_visible_only_in_final_state(self):
        """After settle_window returns, the ledger reflects the WHOLE
        settlement — never a partially-applied one."""
        b = self._broker_with_open_interest()
        pos = b.positions[("wz", "UP")]
        basis = pos["shares"] * pos["avg_price_cents"] / 100.0
        pre_cash, pre_realized = b.cash, b.realized_pnl

        b.settle_window("wz", "UP")

        assert b.cash == pytest.approx(pre_cash + 20.0)
        assert b.realized_pnl == pytest.approx(pre_realized + 20.0 - basis)
        assert not [k for k in b.positions if k[0] == "wz"]
        assert "wz" in b.settled_windows()
        assert b.ledger_invariant_error() < 1e-6


# ---------------------------------------------------------------------------
# publish: one consistent tuple downstream
# ---------------------------------------------------------------------------

class TestPublishAtomicSnapshot:
    def test_publish_payload_satisfies_identity(self):
        b = PaperBroker(cash=500_000.0,
                        quote_provider=lambda t: {"best_bid": 44,
                                                  "best_ask": 55},
                        window_lookup=_lookup,
                        max_gross_usd=50_000_000.0,
                        deposit_key="pub")
        b.submit("wp", UP, "BUY", 55, 30, kind="TAKER", ts=1.0)
        b.submit("wq", DOWN, "BUY", 55, 15, kind="TAKER", ts=1.1)
        cap = _CaptureState()

        b.publish(cap)

        assert len(cap.payloads) == 1
        payload = cap.payloads[-1]
        err = _identity_error(payload["cash"], payload["deposited"],
                              payload["realized_pnl"], payload["positions"])
        assert err < 1e-6, f"published tuple torn by {err}"
        assert payload["cash"] == pytest.approx(b.cash)
        assert payload["realized_pnl"] == pytest.approx(b.realized_pnl)


# ---------------------------------------------------------------------------
# load_broker_state: one transaction-consistent snapshot
# ---------------------------------------------------------------------------

class TestLoadBrokerStateConsistentSnapshot:
    def test_writer_committing_mid_read_is_invisible(self, tmp_path):
        """A writer committing between load_broker_state's SELECTs must not
        produce a torn aggregate (gH: phantom residuals $10-$81 on 16/48
        paired CLI reads — observer artifact of autocommit SELECTs).

        Deterministic harness: an external writer holds BEGIN IMMEDIATE
        with an uncommitted ledger change; a trace callback on the
        repository's own connection commits that writer exactly when the
        engine_orders SELECT fires — i.e. strictly BETWEEN the cash SELECT
        and the positions SELECT. The whole result must reflect the
        pre-commit snapshot.
        """
        db = str(tmp_path / "engine.db")
        repo = EngineRepository(db)
        repo.ensure_schema()
        b = PaperBroker(cash=500_000.0,
                        quote_provider=lambda t: {"best_bid": 45,
                                                  "best_ask": 47},
                        window_lookup=_lookup, deposit_key="snap")
        b.submit("wr", UP, "BUY", 47, 15, kind="TAKER", ts=1.0)
        repo.save_broker_snapshot(b)
        v1 = repo.load_broker_state()
        v1_cash = float(v1["cash"]["cash"])

        writer = sqlite3.connect(db)
        try:
            writer.row_factory = sqlite3.Row
            writer.execute("BEGIN IMMEDIATE")
            # Identity-CONSISTENT staged change (+$100 cash funded by
            # +$120 realized against a new $20-cost basis position), so the
            # post-commit world is itself coherent — only the MID-READ tear
            # is what the legacy autocommit reads exposed.
            writer.execute("UPDATE engine_cash SET cash = cash + 100.0, "
                           "realized_pnl = realized_pnl + 120.0 WHERE id=1")
            writer.execute("INSERT INTO engine_positions (window_id, side, "
                           "shares, avg_price_cents) VALUES "
                           "('zz-torn', 'UP', 50, 40.0)")

            con = repo._connect()
            fired = {"armed": True}

            def _commit_writer_between_selects(statement, *_a, **_k):
                sql = str(statement)
                if (fired["armed"] and sql.startswith("SELECT *")
                        and "engine_orders" in sql):
                    fired["armed"] = False
                    writer.commit()       # lands mid-load, deterministically
                return 0

            con.set_trace_callback(_commit_writer_between_selects)
            try:
                loaded = repo.load_broker_state()
            finally:
                con.set_trace_callback(None)

            cash = loaded["cash"]
            err = _identity_error(cash["cash"], cash["deposited"],
                                  cash["realized_pnl"], loaded["positions"])
            assert err < 1e-6, (
                "load_broker_state produced a torn snapshot across a "
                f"concurrent commit (identity off by {err})")
            # ...and specifically the PRE-commit values everywhere
            assert float(cash["cash"]) == pytest.approx(v1_cash)
            assert all(wid != "zz-torn" for wid, _s in loaded["positions"])
        finally:
            try:
                writer.rollback()
            except sqlite3.Error:
                pass
            writer.close()

        # The mid-read commit landed (the harness writer committed for real
        # between the SELECTs); a plain reload now must see the POST-commit
        # values consistently — proving the transaction terminated cleanly
        # and the repository connection is left with no lingering read txn.
        again = repo.load_broker_state()
        assert float(again["cash"]["cash"]) == pytest.approx(v1_cash + 100.0)
        assert any(wid == "zz-torn" for wid, _s in again["positions"])
        post_err = _identity_error(again["cash"]["cash"],
                                   again["cash"]["deposited"],
                                   again["cash"]["realized_pnl"],
                                   again["positions"])
        assert post_err < 1e-6
    def test_repeated_loads_leave_no_open_transaction(self, tmp_path):
        db = str(tmp_path / "engine.db")
        repo = EngineRepository(db)
        repo.ensure_schema()
        b = PaperBroker(cash=1000.0, quote_provider=lambda t: {
            "best_bid": 50, "best_ask": 52}, window_lookup=_lookup,
            deposit_key="txn-hygiene")
        repo.save_broker_snapshot(b)
        for _ in range(3):
            repo.load_broker_state()
        # a following write must succeed (an unterminated BEGIN would make
        # the implicit transaction machinery raise "within a transaction")
        repo.upsert_cash(deposited=1000.0, cash=995.0, realized_pnl=-5.0)
        assert float(repo.query(
            "SELECT cash FROM engine_cash WHERE id=1")[0]["cash"]) \
            == pytest.approx(995.0)


# ---------------------------------------------------------------------------
# concurrency regression: fills x settlements, identity after EVERY step
# ---------------------------------------------------------------------------

class TestConcurrentFillsSettlements:
    def test_interleaved_fills_and_settlements_keep_identity_exact(self):
        """Round-3 reproduction: a filler stream of taker fills races
        settle_window bursts over an inflated position book; the ledger
        identity is asserted after EVERY operation from BOTH threads.

        The legacy out-of-lock snapshot let a fill land between the delta
        computation and its application — cash moved without the matching
        realized_pnl booking (residual grew to $2839.80 in production).
        Every published payload is identity-checked too, mirroring what
        EngineState / persistence observers saw.
        """
        old_interval = sys.getswitchinterval()
        sys.setswitchinterval(1e-6)     # aggressive thread interleaving
        try:
            broker = PaperBroker(cash=5_000_000.0,
                                 quote_provider=lambda t: {"best_bid": 54,
                                                           "best_ask": 55},
                                 window_lookup=_lookup,
                                 max_gross_usd=500_000_000.0,
                                 deposit_key="race")
            _inflate_book(broker)
            wids = [f"hw{i}" for i in range(12)]

            errors: list = []
            stop = threading.Event()
            cap = _CaptureState()
            rng = random.Random(20260824)
            rounds = 8                 # 12 windows x 8 rounds = 96 settlements

            def check(where: str) -> None:
                err = broker.ledger_invariant_error()
                if err >= 1e-6:
                    errors.append(f"{where}: identity breached by {err:.6f}")

            def settler() -> None:
                for rnd in range(rounds):
                    for wid in wids:
                        broker.settle_window(wid, rng.choice(("UP", "DOWN")))
                        check(f"settle {wid} r{rnd}")
                        broker.publish(cap)
                        payload = cap.payloads[-1]
                        perr = _identity_error(
                            payload["cash"], payload["deposited"],
                            payload["realized_pnl"], payload["positions"])
                        if perr >= 1e-6:
                            errors.append(
                                f"publish after settle {wid} r{rnd}: "
                                f"torn tuple by {perr:.6f}")
                stop.set()

            def filler() -> None:
                i = 0
                while not stop.is_set():
                    wid = wids[i % len(wids)]
                    if wid not in broker.settled_windows():
                        tok = UP if i % 2 else DOWN
                        try:
                            broker.submit(wid, tok, "BUY", 55, 10,
                                          kind="TAKER",
                                          ts=10_000.0 + i * 0.001)
                        except Rejected:
                            pass
                        if i % 4 == 0:
                            check(f"fill #{i}")
                    i += 1

            t_settle = threading.Thread(target=settler, name="settler")
            t_fill = threading.Thread(target=filler, name="filler")
            t_settle.start()
            t_fill.start()
            t_settle.join(timeout=90.0)
            t_fill.join(timeout=90.0)
            assert not t_settle.is_alive(), "settler thread hung"
            assert not t_fill.is_alive(), "filler thread hung"
            assert not errors, (
                f"{len(errors)} identity breaches; first: {errors[0]}")
            assert broker.ledger_invariant_error() < 1e-6
            assert len(cap.payloads) == rounds * len(wids)
        finally:
            sys.setswitchinterval(old_interval)
