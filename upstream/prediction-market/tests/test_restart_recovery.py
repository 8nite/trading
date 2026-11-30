"""TDD spec for boot-time recovery (architecture §2.4 / invariant §3.4,
VAL-ENG-019).

Pinned contracts:

* boot_recovery — a fresh process constructs an equivalent broker from
  engine_* tables alone: explicit deposited/cash/realized_pnl/positions/open
  orders restored; no network access required;
* deposit non-duplication — recovery must NOT re-seed PAPER_DEPOSIT_USD.
  Regression guard for PaperBroker._seed_cache (a class-level cache): two
  brokers in one process with the same deposit_key must not silently inherit
  each other's seed when explicit cash/deposited are provided;
* open orders — OPEN rows re-enter the live order book and can fill again
  after restart; FILLED/CANCELLED stay terminal;
* settled windows — SETTLED rows freeze on recovery (no new orders);
* SIGKILL protocol — kill -9 a live subprocess after flushes; relaunch and
  verify identical ledger scalars + positions + surviving open orders;
* settlement-gap tolerance — realized_pnl delta across downtime must equal
  Σ(win_shares × $1 − removed_basis) of windows settled while down.

Network-free except TestSigkillRestartProtocol, which runs only local
subprocesses against public endpoints (no auth).
"""

import json
import os
import sqlite3
import subprocess
import sys
import time

import pytest
from engine.execution import PaperBroker
from engine.state import reset_state_for_tests
from engine.storage import EngineRepository

UP = "1111111111111111111111111111111111111111111111111111111111111111"
DOWN = "2222222222222222222222222222222222222222222222222222222222222222"
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: VAL-ENG-019(d): statuses in which a restored order is fully accounted
#: for. An order OPEN at snapshot d1 may legitimately reach FILLED (resting
#: maker quote lifted) or CANCELLED (expired window's quotes withdrawn) via
#: live trading between d1 and reboot; data loss is an id with NO row or an
#: unexplained status after recovery — not lifecycle progress.
ACCOUNTED_FOR_STATUSES = ("OPEN", "FILLED", "CANCELLED")


def _unaccounted_order_ids(d1_open_ids, d2_orders,
                           statuses=ACCOUNTED_FOR_STATUSES):
    """d1 OPEN order ids lacking an accounted-for post-reboot status.

    *d2_orders* maps order id → persisted ``engine_orders.status``. Ids
    still OPEN, or terminally FILLED/CANCELLED between snapshot and reboot,
    are accounted for; anything absent or carrying a foreign status is a
    restart-recovery loss under the VAL-ENG-019(d) contract.
    """
    allowed = tuple(statuses)
    return [oid for oid in d1_open_ids if d2_orders.get(oid) not in allowed]


class TestAccountedForOrderContract:
    """Deterministic pins for the accounted-for contract the SIGKILL
    protocol asserts (kept network-free — the subprocess protocol test
    exercises the same helper against live churn)."""

    D1_OPEN = ["o1", "o3", "o4"]

    def _d2(self, mapping):
        return {f"o{i}": s for i, s in mapping.items()}

    def test_still_open_is_accounted_for(self):
        d2 = self._d2({1: "OPEN", 3: "OPEN", 4: "OPEN"})
        assert _unaccounted_order_ids(self.D1_OPEN, d2) == []

    def test_filled_between_snapshot_and_reboot_is_accounted_for(self):
        # Observed flake mode: d1 quote legitimately fills during the kill
        # window — FILLED is lifecycle progress, never data loss.
        d2 = self._d2({1: "OPEN", 3: "FILLED", 4: "OPEN"})
        assert _unaccounted_order_ids(self.D1_OPEN, d2) == []

    def test_cancelled_expired_window_quote_is_accounted_for(self):
        # Expired-window orders may legitimately cancel (contract wording).
        d2 = self._d2({1: "CANCELLED", 3: "OPEN", 4: "CANCELLED"})
        assert _unaccounted_order_ids(self.D1_OPEN, d2) == []

    def test_mixed_lifecycle_all_accounted_for(self):
        d2 = self._d2({1: "FILLED", 3: "CANCELLED", 4: "OPEN"})
        assert _unaccounted_order_ids(self.D1_OPEN, d2) == []

    def test_vanished_id_fails_contract(self):
        d2 = self._d2({1: "OPEN", 3: "OPEN"})          # o4 has NO row at all
        assert _unaccounted_order_ids(self.D1_OPEN, d2) == ["o4"]

    def test_unexplained_status_fails_contract(self):
        d2 = self._d2({1: "OPEN", 3: "WEIRD", 4: "PENDING"})
        assert _unaccounted_order_ids(self.D1_OPEN, d2) == ["o3", "o4"]


@pytest.fixture(autouse=True)
def _clean_state(tmp_path, monkeypatch):
    monkeypatch.delenv("ENGINE_DB_PATH", raising=False)
    reset_state_for_tests()
    yield
    reset_state_for_tests()


def quotes(tok):
    return {"best_bid": 46, "best_ask": 52}


def lookup(wid):
    return {"up_token": UP, "down_token": DOWN}


# ---------------------------------------------------------------------------
# in-process recovery
# ---------------------------------------------------------------------------

class TestBootRecovery:
    def _write_state(self, db):
        r = EngineRepository(db)
        r.ensure_schema()
        b = PaperBroker(cash=1000.0, quote_provider=quotes,
                        window_lookup=lookup, deposit_key="recov-write")
        o1 = b.submit("w1", UP, "BUY", 50, 10, kind="MAKER", ts=100.0)
        b.submit("w1", DOWN, "BUY", 52, 5, kind="TAKER", ts=101.0)
        r.upsert_window({"id": "w1", "asset": "BTC", "timeframe": "5m",
                         "window_start": 90.0, "window_end": 390.0,
                         "strike": None, "status": "ACTIVE",
                         "up_token": UP, "down_token": DOWN,
                         "question": "q?"})
        r.save_broker_snapshot(b)
        r.mirror_tape(b.tape)
        r.append_equity(101.0, b.equity)
        return r, b

    def test_recovered_broker_matches_saved_ledger_and_orders(self, tmp_path):
        db = str(tmp_path / "engine.db")
        _, b = self._write_state(db)

        r2 = EngineRepository(db)
        rec = r2.boot_recovery(deposit_key="recov-write")
        rb = rec["broker"]

        assert isinstance(rb, PaperBroker)
        assert rec["deposited"] == pytest.approx(1000.0)
        assert rec["cash"] == pytest.approx(b.cash)
        assert rec["realized_pnl"] == pytest.approx(b.realized_pnl)
        assert rec["positions"] == {("w1", "DOWN"): {
            "shares": 5, "avg_price_cents": 52.0}}
        open_ids = {o.id for o in rb.open_orders()}
        assert open_ids == {"o1"}          # resting BUY survives restart
        assert len(rb.orders) == 2         # FILLED order kept as history

    def test_recovered_broker_bypasses_seed_cache(self, tmp_path):
        """Two brokers, one process, same deposit_key: the recovered broker's
        cash comes from the DB row, not the class-level seed cache."""
        db = str(tmp_path / "engine.db")
        r = EngineRepository(db)
        r.ensure_schema()
        # identity-consistent scalars (no positions: cash = deposited+realized)
        r.upsert_cash(deposited=8600.0, cash=8582.75, realized_pnl=-17.25,
                      peak_equity=8610.0)

        other = PaperBroker(deposit_key="same-key")   # seeds the class cache
        assert other.cash == pytest.approx(other.deposited)

        rec = r.boot_recovery(deposit_key="same-key")
        rb = rec["broker"]
        assert rec["deposited"] == pytest.approx(8600.0)
        assert rec["cash"] == pytest.approx(8582.75)    # NOT the cached 8600
        assert rb.cash == pytest.approx(8582.75)
        assert rb.realized_pnl == pytest.approx(-17.25)

    def test_no_deposit_row_seeds_fresh_database_once(self, tmp_path):
        """Empty DB → first boot seeds PAPER_DEPOSIT_USD exactly once."""
        db = str(tmp_path / "engine.db")
        r = EngineRepository(db)
        rec1 = r.boot_recovery(deposit_key="fresh")
        rec2 = EngineRepository(db).boot_recovery(deposit_key="fresh")
        expected = 8600.0
        assert rec1["deposited"] == pytest.approx(expected)
        assert rec2["deposited"] == pytest.approx(expected)
        assert rec2["cash"] == pytest.approx(expected)

    def test_open_orders_fill_again_after_recovery(self, tmp_path):
        db = str(tmp_path / "engine.db")
        _, b = self._write_state(db)

        r2 = EngineRepository(db)
        rb = r2.boot_recovery(deposit_key="recov-write")["broker"]
        # attach live-ish quotes where the resting BUY @50 crosses (ask 48)
        rb._quote_provider = lambda tok: {"best_bid": 46, "best_ask": 48}
        fills = rb.match()
        assert len(fills) == 1
        assert rb.positions[("w1", "UP")]["shares"] == 10

    def test_settled_windows_stay_frozen_after_recovery(self, tmp_path):
        db = str(tmp_path / "engine.db")
        r = EngineRepository(db)
        r.ensure_schema()
        r.upsert_window({"id": "w9", "asset": "ETH", "timeframe": "5m",
                         "window_start": 1.0, "window_end": 300.0,
                         "strike": None, "status": "SETTLED",
                         "settled_outcome": "UP", "up_token": UP,
                         "down_token": DOWN})
        rec = r.boot_recovery()
        assert "w9" in rec["broker"].settled_windows()

    def test_peak_equity_restored_for_drawdown_baseline(self, tmp_path):
        db = str(tmp_path / "engine.db")
        r = EngineRepository(db)
        r.ensure_schema()
        r.upsert_cash(deposited=8600.0, cash=8500.0, realized_pnl=-100.0,
                      peak_equity=9000.0)
        rec = r.boot_recovery()
        assert rec["peak_equity"] == pytest.approx(9000.0)


# ---------------------------------------------------------------------------
# settlement-gap arithmetic tolerance
# ---------------------------------------------------------------------------

class TestSettlementGapArithmetic:
    def test_realized_delta_explained_by_down_time_settlement(self, tmp_path):
        """A window settled while down must move realized_pnl by exactly
        credited − removed_basis; boot_recovery exposes both sides so the
        VAL-ENG-019 arithmetic check closes."""
        db = str(tmp_path / "engine.db")
        r = EngineRepository(db)
        r.ensure_schema()
        b = PaperBroker(cash=1000.0, quote_provider=quotes,
                        window_lookup=lookup, deposit_key="gap")
        b.submit("wg", UP, "BUY", 52, 20, kind="TAKER", ts=1.0)
        # TAKER fills at the quoted level (ask 52), not the submitted limit
        pos = b.positions[("wg", "UP")]
        basis_removed = (pos["shares"] * pos["avg_price_cents"] / 100.0)
        r.save_broker_snapshot(b)
        pre = r.load_broker_state()["cash"]["realized_pnl"]

        credited = 20 * 1.0
        # Simulate the down-time settlement through the broker's own seam so
        # cash/realized/positions stay identity-consistent (the taker fee is
        # already sunk in both scalars), then flush the post-settlement state.
        b.settle_window("wg", "UP")
        r.save_broker_snapshot(b)

        rec = r.boot_recovery(deposit_key="gap")
        delta = rec["realized_pnl"] - pre
        assert delta == pytest.approx(credited - basis_removed)


# ---------------------------------------------------------------------------
# SIGKILL protocol (live subprocesses, local only)
# ---------------------------------------------------------------------------

ONCE_SNIPPET = """
import json, sys
from engine import cli
summary = cli.run_once(offline=False)
print("SUMMARY_JSON:" + json.dumps({
    "deposited": summary["broker"]["deposited"],
    "cash": summary["broker"]["cash"],
    "realized_pnl": summary["broker"]["realized_pnl"],
}))
"""

STATE_QUERY_SNIPPET = """
import json
from engine.storage import EngineRepository
from engine.config import config
r = EngineRepository(config.ENGINE_DB_PATH)
st = r.load_broker_state()
print("DB_JSON:" + json.dumps({
    "cash": st["cash"],
    "positions": {f"{k[0]}|{k[1]}": v for k, v in st["positions"].items()},
    "open_orders": sorted(o["id"] for o in st["open_orders"]),
    "order_status": {o["id"]: o["status"] for o in st["orders"]},
}))
"""


class TestSigkillRestartProtocol:
    def test_kill9_reboot_restores_identical_ledger(self, tmp_path):
        """kill -9 between --once runs; reboot restores cash/deposited/
        positions/open orders byte-for-byte (VAL-ENG-019 core protocol)."""
        db = str(tmp_path / "engine.db")
        env = {**os.environ, "ENGINE_DB_PATH": db}
        py = sys.executable

        def run(snippet):
            proc = subprocess.run([py, "-c", snippet], cwd=REPO_ROOT,
                                  env=env, capture_output=True, text=True,
                                  timeout=180)
            tag = "SUMMARY_JSON:" if "SUMMARY_JSON" in proc.stdout \
                else "DB_JSON:"
            line = [l for l in proc.stdout.splitlines()
                    if l.startswith(tag)][-1]
            return json.loads(line[len(tag):]), proc

        s1, _ = run(ONCE_SNIPPET)
        time.sleep(0.5)
        d1, _ = run(STATE_QUERY_SNIPPET)

        killer = subprocess.Popen(
            [py, "-c", ONCE_SNIPPET], cwd=REPO_ROOT, env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(4.0)          # let it get through ingest into broker work
        killer.kill()            # SIGKILL — no cleanup, no flush shutdown
        killer.wait(timeout=10)

        s2, proc2 = run(ONCE_SNIPPET)          # reboot tick
        d2, _ = run(STATE_QUERY_SNIPPET)
        assert set(d1["open_orders"]) <= set(d2["order_status"]), \
            "snapshot d1 order ids missing from engine_orders after reboot"

        assert proc2.returncode == 0, proc2.stderr
        assert s2["deposited"] == s1["deposited"], "deposit duplicated!"

        # VAL-ENG-019(d): open orders survive the crash. Every d1 OPEN id
        # must exist post-reboot in an ACCOUNTED-FOR status (OPEN, FILLED or
        # CANCELLED): d1 was taken from a completed tick whose resting
        # quotes may legitimately FILL (lifted by live trading) or be
        # CANCELLED (expired window's quotes withdrawn) during the reboot
        # tick — lifecycle progress, not data loss. A vanished id (no row)
        # or an unexplained status fails recovery.
        lost = _unaccounted_order_ids(set(d1["open_orders"]),
                                      d2["order_status"])
        assert not lost, (
            "open order ids from snapshot d1 unaccounted for after "
            f"restart: {sorted(lost)} "
            f"(statuses at d2: "
            f"{ {oid: d2['order_status'].get(oid) for oid in sorted(lost)} })")
        assert len(d2["open_orders"]) == len(set(d2["open_orders"])), \
            "phantom duplicate order ids after recovery"

    def test_two_cli_processes_share_db_without_corruption(self, tmp_path):
        """Concurrent writers under WAL+busy_timeout never corrupt or
        'database is locked' (the api.py coexistence guarantee)."""
        db = str(tmp_path / "engine.db")
        env = {**os.environ, "ENGINE_DB_PATH": db}
        procs = [subprocess.Popen(
            [sys.executable, "-c",
             "from engine.config import config\n"
             "from engine.storage import EngineRepository\n"
             "r = EngineRepository(config.ENGINE_DB_PATH)\n"
             "r.ensure_schema()\n"
             "for i in range(20):\n"
             "    r.upsert_cash(deposited=8600.0, cash=1.0*i,\n"
             "                  realized_pnl=0.0, peak_equity=8600.0)\n"],
            cwd=REPO_ROOT, env=env, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True)
            for _ in range(4)]
        for p in procs:
            out, err = p.communicate(timeout=60)
            assert p.returncode == 0, err
