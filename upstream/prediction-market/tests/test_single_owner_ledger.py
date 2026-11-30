"""TDD spec for single-owner ledger discipline (VAL-ENG-020 round-2 fix).

Round-2 user testing proved the ledger identity exact under ONE writer but
durably breached under two: every ``engine.cli --once`` boot-recovers beside
the resident app, ``storage._reconcile_residual`` folds the DB identity
residual into ``engine_cash.realized_pnl``, and the resident broker later
overwrites cash/realized_pnl from memory — fold/revert cycles compounded a
+$12994.50 residual on polymarket.db from an exactly-$0 setup.

Pinned contracts (this module):

* ownership guard  — the DB carries one advisory owner row
  (``meta_engine.ledger_owner`` = pid + boot_id + component + heartbeat).
  A second engine process REFUSES to claim write-mode ownership while a live
  owner (alive PID + fresh heartbeat) holds it; stale owners (dead PID /
  heartbeat >30 s old) are takeover-eligible with a WARN tape event;
* reconcile discipline — ``_reconcile_residual`` folds a residual into
  realized_pnl ONLY when the DB shows no competing owner (no owner row, or
  our own pid); beside a foreign owner row it is WARN-only and never writes
  cash;
* CLI read-only fallback — ``engine.cli --once`` beside a live owner prints
  its JSON summary attached to DB truth (``read_only: true``), emits a clear
  stderr refusal message, performs ZERO writes (no orders, no fills, no
  equity samples, no cash overwrite) and still exits 0;
* fold/revert immunity — a simulated CLI-pass beside a LIVE resident cannot
  fold anything or write anything, so the resident's subsequent memory flush
  cannot revert a phantom fold; the persisted identity stays EXACT (<1e-6);
* snapshot-writer discipline — ``save_broker_snapshot`` refuses to overwrite
  cash/realized from memory while a foreign owner row exists (the revert
  half of the cycle), with ``ENGINE_DISABLE_OWNERSHIP=1`` as the documented
  ops escape hatch restoring legacy behavior;
* app wiring — EngineRuntime claims ownership at start() (with heartbeat),
  releases it in stop(), and surfaces it in health().

Network-free except the fold/revert subprocess scenario, which spawns only
local python processes against a temp DB.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import time

import pytest

from engine.config import config
from engine.execution import PaperBroker
from engine.state import reset_state_for_tests
from engine.tape import TapeLog

UP = "1111111111111111111111111111111111111111111111111111111111111111"
DOWN = "2222222222222222222222222222222222222222222222222222222222222222"
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(autouse=True)
def _clean_env(tmp_path, monkeypatch):
    """Fresh state/tape/config per test; ownership guard ENABLED by default."""
    monkeypatch.delenv("ENGINE_DB_PATH", raising=False)
    monkeypatch.delenv("ENGINE_DISABLE_OWNERSHIP", raising=False)
    monkeypatch.setattr(config, "ENGINE_DB_PATH", str(tmp_path / "engine.db"))
    reset_state_for_tests()
    TapeLog._shared_instance = None
    yield
    reset_state_for_tests()
    TapeLog._shared_instance = None


def _db() -> str:
    return config.ENGINE_DB_PATH


def _repo():
    from engine.storage import EngineRepository
    r = EngineRepository(_db())
    r.ensure_schema()
    return r


def _con():
    con = sqlite3.connect(_db())
    con.row_factory = sqlite3.Row
    return con


def _cash_row():
    con = _con()
    try:
        row = con.execute("SELECT deposited, cash, realized_pnl "
                          "FROM engine_cash WHERE id=1").fetchone()
        return tuple(row) if row else None
    finally:
        con.close()


def _identity_residual():
    dep, cash, real = _cash_row()
    con = _con()
    try:
        cost = con.execute(
            "SELECT COALESCE(SUM(shares * avg_price_cents / 100.0), 0.0) "
            "FROM engine_positions").fetchone()[0]
    finally:
        con.close()
    return float(cash) - (float(dep) + float(real) - float(cost))


def _set_owner_row(row):
    """Write (or replace) the meta_engine.ledger_owner row directly."""
    con = _con()
    try:
        con.execute("CREATE TABLE IF NOT EXISTS meta_engine "
                    "(k TEXT PRIMARY KEY, v TEXT)")
        con.execute("INSERT OR REPLACE INTO meta_engine (k, v) "
                    "VALUES ('ledger_owner', ?)", (json.dumps(row),))
        con.commit()
    finally:
        con.close()


def _owner_row():
    con = _con()
    try:
        row = con.execute("SELECT v FROM meta_engine WHERE k='ledger_owner'"
                          ).fetchone()
        return json.loads(row["v"]) if row else None
    except sqlite3.OperationalError:
        return None
    finally:
        con.close()


def _foreign_owner(component="resident-app"):
    """Owner row pointing at a definitely-alive process that is NOT us."""
    return {
        "pid": _live_foreign_pid(),
        "boot_id": "foreign-boot-id",
        "component": component,
        "heartbeat_ts": time.time(),
    }


def _live_foreign_pid() -> int:
    """A definitely-live PID that is NOT this process (the pytest runner's)."""
    ppid = os.getppid()
    assert ppid != os.getpid()
    return ppid


def _warn_tape_texts():
    con = _con()
    try:
        con.execute("CREATE TABLE IF NOT EXISTS engine_tape ("
                    "id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, "
                    "kind TEXT NOT NULL, symbol TEXT, window_id TEXT, "
                    "text TEXT, meta_json TEXT)")
        rows = con.execute("SELECT text FROM engine_tape WHERE kind='WARN' "
                           "ORDER BY id").fetchall()
        return [r["text"] for r in rows]
    finally:
        con.close()


def wait_until(pred, timeout=10.0, interval=0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if pred():
                return True
        except Exception:                     # noqa: BLE001 — probe errors
            pass
        time.sleep(interval)
    return False


# ---------------------------------------------------------------------------
# ownership guard primitives
# ---------------------------------------------------------------------------

class TestOwnershipGuardPrimitives:
    def test_acquire_then_release_leaves_no_row(self):
        from engine.ownership import acquire_ownership, release_ownership

        guard = acquire_ownership(component="test")
        assert guard is not None and guard.held
        owner = _owner_row()
        assert owner["pid"] == os.getpid()
        assert owner["component"] == "test"
        assert owner["boot_id"]
        release_ownership(guard)
        assert not guard.held
        assert _owner_row() is None

    def test_second_writer_refused_while_owner_alive(self):
        from engine.ownership import OwnershipError, acquire_ownership

        acquire_ownership(component="resident")
        _set_owner_row(_foreign_owner())          # live foreign pid

        with pytest.raises(OwnershipError) as ei:
            acquire_ownership(component="cli")
        assert ei.value.owner["pid"] == _live_foreign_pid()

    def test_stale_owner_dead_pid_takeover_with_warn(self):
        from engine import ownership as ow
        from engine.storage import EngineRepository
        from engine.ownership import acquire_ownership

        EngineRepository(_db()).ensure_schema()   # engine_tape must exist
        acquire_ownership(component="crashed")
        orig_liveness = ow.pid_alive
        ow.pid_alive = lambda pid: False          # simulate crashed owner
        try:
            row = _foreign_owner()
            row["heartbeat_ts"] = time.time() - 120.0   # >30 s stale
            _set_owner_row(row)

            second = acquire_ownership(component="takeover")
            assert second is not None and second.held
            texts = " ".join(_warn_tape_texts()).lower()
            assert "takeover" in texts
            assert str(_live_foreign_pid()) in texts
            assert _owner_row()["pid"] == os.getpid()
        finally:
            ow.pid_alive = orig_liveness

    def test_expired_heartbeats_alone_make_owner_takeover_eligible(self):
        """Live PID but >30 s silent heartbeat + dead pid: takeover-eligible
        with WARN. (A live pid with an expired heartbeat classifies 'hung'
        and stays refused — never steal from a maybe-alive writer.)"""
        from engine import ownership as ow
        from engine.storage import EngineRepository
        from engine.ownership import acquire_ownership

        EngineRepository(_db()).ensure_schema()   # engine_tape must exist
        row = _foreign_owner()
        row["heartbeat_ts"] = time.time() - 31.0
        _set_owner_row(row)

        orig = ow.pid_alive
        ow.pid_alive = lambda pid: False
        try:
            second = acquire_ownership(component="takeover")
        finally:
            ow.pid_alive = orig
        assert second.held
        assert "takeover" in " ".join(_warn_tape_texts()).lower()

    def test_fresh_heartbeat_blocks_even_if_pid_check_unreliable(self):
        """A live-looking foreign pid with a FRESH heartbeat blocks even
        when the liveness seam would claim the pid is dead (fresh
        heartbeat wins — never steal from a possibly-live writer)."""
        from engine import ownership as ow
        from engine.ownership import OwnershipError, acquire_ownership

        _set_owner_row(_foreign_owner())

        orig = ow.pid_alive
        ow.pid_alive = lambda pid: False
        try:
            with pytest.raises(OwnershipError):
                acquire_ownership(component="cli")
        finally:
            ow.pid_alive = orig

    def test_same_process_reacquire_is_idempotent(self):
        from engine.ownership import acquire_ownership

        g1 = acquire_ownership(component="a")
        g2 = acquire_ownership(component="b")     # same pid → refresh, not error
        assert g2.held
        assert _owner_row()["component"] == "b"

    def test_heartbeat_thread_keeps_row_fresh(self):
        from engine.ownership import OwnershipGuard

        guard = OwnershipGuard.start(component="hb", heartbeat_interval_s=0.1)
        try:
            first = _owner_row()["heartbeat_ts"]
            time.sleep(0.4)
            second = _owner_row()["heartbeat_ts"]
            assert second > first
        finally:
            guard.release()

    def test_release_of_never_held_guard_is_safe(self):
        from engine.ownership import OwnershipGuard

        g = OwnershipGuard(component="never")
        g.release()                      # no-op, no crash
        assert not g.held

    def test_release_does_not_delete_a_foreigners_row(self):
        """Race guard: after a takeover replaced the row, a late release of
        the ORIGINAL guard must not delete the new owner's row."""
        from engine import ownership as ow
        from engine.ownership import acquire_ownership

        g1 = acquire_ownership(component="old")
        _set_owner_row(_foreign_owner())           # someone else owns now
        released = {"deleted": None}

        orig_delete = ow._delete_owner_row

        def spy_delete(conn):
            released["deleted"] = True
            return orig_delete(conn)

        ow._delete_owner_row = spy_delete
        try:
            g1.release()
        finally:
            ow._delete_owner_row = orig_delete
        assert _owner_row() is not None            # foreign row survives


# ---------------------------------------------------------------------------
# storage layer: boot_recovery pre-flight, reconcile gating
# ---------------------------------------------------------------------------

class TestBootRecoveryOwnership:
    def test_boot_recovery_refuses_when_live_foreign_owner(self):
        from engine.ownership import OwnershipError, acquire_ownership
        from engine.storage import EngineRepository

        r = _repo()
        r.ensure_deposit(amount=1000.0, deposit_key="own")
        acquire_ownership(component="resident")
        _set_owner_row(_foreign_owner())

        with pytest.raises(OwnershipError):
            EngineRepository(_db()).boot_recovery(deposit_key="own",
                                                  component="cli")

    def test_boot_recovery_succeeds_after_owner_releases(self):
        from engine.ownership import acquire_ownership
        from engine.storage import EngineRepository

        r = _repo()
        foreign = acquire_ownership(component="previous-boot")
        foreign.release()
        rec = EngineRepository(_db()).boot_recovery(deposit_key="own")
        assert rec["broker"].ledger_invariant_error() < 1e-6

    def test_boot_recovery_default_component_does_not_claim(self):
        """Back-compat: bare boot_recovery() (tests/tools, no component)
        keeps working without any ownership ceremony."""
        from engine.storage import EngineRepository

        rec = EngineRepository(_db()).boot_recovery(deposit_key="bare")
        assert rec["broker"] is not None
        assert _owner_row() is None


class TestReconcileUnderExclusiveOwnership:
    def _damage_cash(self, cash=1032.97, realized=0.0):
        con = _con()
        try:
            con.execute("INSERT OR REPLACE INTO engine_cash (id, deposited,"
                        " cash, realized_pnl, peak_equity) "
                        "VALUES (1, 1000.0, ?, ?, NULL)", (cash, realized))
            con.commit()
        finally:
            con.close()

    def test_residual_not_folded_beside_foreign_owner_row(self):
        """The round-2 core gate, probe half: with a foreign owner row in
        place the residual is WARN-only — cash untouched, identity residual
        preserved byte-for-byte."""
        from engine.storage import EngineRepository

        _repo().ensure_deposit(amount=1000.0, deposit_key="nowrite")
        self._damage_cash()
        breach_before = _identity_residual()
        assert breach_before == pytest.approx(32.97)
        _set_owner_row(_foreign_owner())

        rec = EngineRepository(_db()).boot_recovery(deposit_key="nowrite")

        assert rec["repair"]["reconciliation"] is None
        assert rec["repair"].get("residual_warned") is True
        assert _cash_row()[1] == pytest.approx(1032.97)       # NOT folded
        assert abs(_identity_residual() - breach_before) < 1e-9
        texts = " ".join(_warn_tape_texts()).lower()
        assert "residual" in texts
        assert "not folded" in texts

    def test_residual_folded_under_exclusive_ownership(self):
        """With exclusive ownership (our own pid on the owner row) the
        residual folds exactly once and the stored identity closes <1e-6."""
        from engine.storage import EngineRepository

        _repo().ensure_deposit(amount=1000.0, deposit_key="repairer")
        self._damage_cash()
        _set_owner_row({"pid": os.getpid(), "boot_id": "mine",
                        "component": "repairer",
                        "heartbeat_ts": time.time()})

        rec = EngineRepository(_db()).boot_recovery(
            deposit_key="repairer", component="repairer")

        assert rec["repair"]["reconciliation"] == pytest.approx(32.97)
        assert abs(_identity_residual()) < 1e-6
        # realized absorbed the residual: 1032.97 − (1000 + 32.97) ≈ 0
        assert _cash_row()[2] == pytest.approx(32.97)

    def test_reconcile_direct_call_gated_by_ownership(self):
        """_reconcile_residual itself refuses to write beside a foreign
        owner row, and folds once ownership is claimed."""
        from engine.storage import EngineRepository

        r = _repo()
        _repo().ensure_deposit(amount=1000.0, deposit_key="direct")
        self._damage_cash(cash=1100.0)
        _set_owner_row(_foreign_owner())          # foreign writer holds DB

        out = r._reconcile_residual(r.detect_ledger_breach(), time.time())
        assert out is None                       # refused, WARN-only
        assert _cash_row()[1] == pytest.approx(1100.0)
        assert "not folded" in " ".join(_warn_tape_texts()).lower()

        from engine.ownership import OwnershipGuard
        guard = OwnershipGuard(component="direct")
        guard.held = True                        # claim OUR row in place
        _set_owner_row({"pid": os.getpid(), "boot_id": guard.boot_id,
                        "component": "direct",
                        "heartbeat_ts": time.time()})
        try:
            out = r._reconcile_residual(r.detect_ledger_breach(), time.time())
            assert out == pytest.approx(100.0)
            assert _cash_row()[2] == pytest.approx(100.0)
            assert abs(_identity_residual()) < 1e-9
        finally:
            guard.release()
        assert _owner_row() is None


class TestSnapshotWriterDiscipline:
    def test_save_broker_snapshot_allowed_when_no_owner_row(self):
        """Legacy shape: no owner row anywhere → plain repo/broker unit use
        keeps working (the entire pre-existing suite depends on this)."""
        from engine.storage import EngineRepository

        r = _repo()
        r.ensure_deposit(amount=8600.0, deposit_key="w0")
        b = PaperBroker(cash=8500.0, quote_provider=lambda t: {
            "best_bid": 46, "best_ask": 52}, deposit_key="w0",
            window_lookup=lambda wid: {"up_token": UP, "down_token": DOWN})
        b.deposited = 8600.0
        r.save_broker_snapshot(b)
        assert _cash_row()[1] == pytest.approx(8500.0)

    def test_save_broker_snapshot_refused_beside_foreign_owner(self):
        """A non-owner process must NEVER overwrite cash from memory (the
        revert half of the fold/revert cycle)."""
        from engine.storage import EngineRepository

        r = _repo()
        r.ensure_deposit(amount=8600.0, deposit_key="w")
        _set_owner_row(_foreign_owner())
        b = PaperBroker(cash=8500.0, quote_provider=lambda t: {
            "best_bid": 46, "best_ask": 52}, deposit_key="w",
            window_lookup=lambda wid: {"up_token": UP, "down_token": DOWN})
        b.deposited = 8600.0
        with pytest.raises(PermissionError):
            r.save_broker_snapshot(b)
        assert _cash_row()[1] == pytest.approx(8600.0)   # untouched

    def test_save_broker_snapshot_allowed_under_exclusive_ownership(self):
        from engine.ownership import acquire_ownership
        from engine.storage import EngineRepository

        r = _repo()
        r.ensure_deposit(amount=8600.0, deposit_key="w2")
        guard = acquire_ownership(component="writer")
        try:
            b = PaperBroker(cash=8500.0, quote_provider=lambda t: {
                "best_bid": 46, "best_ask": 52}, deposit_key="w2",
                window_lookup=lambda wid: {"up_token": UP,
                                           "down_token": DOWN})
            b.deposited = 8600.0
            r.save_broker_snapshot(b)
            assert _cash_row()[1] == pytest.approx(8500.0)
        finally:
            guard.release()

    def test_disable_switch_restores_legacy_behavior(self, monkeypatch):
        """ENGINE_DISABLE_OWNERSHIP=1 is the documented ops escape hatch."""
        monkeypatch.setattr(config, "ENGINE_DISABLE_OWNERSHIP", True)
        from engine.storage import EngineRepository

        r = EngineRepository(_db())
        r.ensure_schema()
        r.ensure_deposit(amount=8600.0, deposit_key="legacy")
        _set_owner_row(_foreign_owner())          # would refuse otherwise
        b = PaperBroker(cash=8500.0, quote_provider=lambda t: {
            "best_bid": 46, "best_ask": 52}, deposit_key="legacy",
            window_lookup=lambda wid: {"up_token": UP, "down_token": DOWN})
        b.deposited = 8600.0
        r.save_broker_snapshot(b)               # no PermissionError
        assert _cash_row()[1] == pytest.approx(8500.0)


# ---------------------------------------------------------------------------
# fold/revert immunity — the exact round-2 scenario, live resident process
# ---------------------------------------------------------------------------

_RESIDENT_CODE = """
import sys, time
from engine.storage import EngineRepository
from engine.ownership import acquire_ownership

r = EngineRepository()
g = acquire_ownership(component="app")
g.start_heartbeat(0.2)
rec = r.boot_recovery(deposit_key="app", component="app")
broker = rec["broker"]
assert broker.ledger_invariant_error() < 1e-6
print("RESIDENT_READY", flush=True)
deadline = time.time() + 120
while time.time() < deadline:
    line = sys.stdin.readline()
    cmd = line.strip()
    if cmd == "flush":
        r.save_broker_snapshot(broker)
        print("FLUSHED", flush=True)
    elif cmd == "quit":
        g.release()
        break
"""

_CLI_ONCE_CODE = """
import json
from engine.cli import main
rc = main(["--once"])
assert rc == 0, "cli --once must exit 0 in read-only mode"
"""


class TestFoldRevertImmunity:
    def test_identity_exact_after_cli_pass_beside_live_resident(
            self, tmp_path):
        """CLI --once beside a LIVE resident: read-only summary, zero
        writes, and the resident's subsequent authoritative memory flush
        leaves the persisted identity EXACT (<1e-6)."""
        db = str(tmp_path / "engine.db")
        env = {**os.environ, "ENGINE_DB_PATH": db}

        resident = subprocess.Popen(
            [sys.executable, "-c", _RESIDENT_CODE], cwd=REPO_ROOT, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, bufsize=1)
        try:
            ready = resident.stdout.readline().strip()
            assert ready == "RESIDENT_READY", resident.stderr.read()

            # damage appears ONLY in the DB scalars (whatever historical
            # noise produced the round-2 residual) while the resident holds
            # its consistent memory state
            con = sqlite3.connect(db)
            con.execute("UPDATE engine_cash SET cash=cash+12994.505273 "
                        "WHERE id=1")
            con.commit()
            con.close()
            residual_before = self._identity(db)
            assert residual_before == pytest.approx(12994.505273, abs=1e-3)

            # the CLI pass beside the live owner
            proc = subprocess.run(
                [sys.executable, "-c", _CLI_ONCE_CODE], cwd=REPO_ROOT,
                env=env, capture_output=True, text=True, timeout=180)
            assert proc.returncode == 0, proc.stderr
            payload_line = [l for l in proc.stdout.splitlines()
                            if l.startswith("{")][-1]
            payload = json.loads(payload_line)
            assert payload["read_only"] is True
            assert payload["ok"] is True
            assert payload["broker"]["deposited"] == pytest.approx(8600.0)
            assert "owner" in proc.stderr.lower() \
                or "read-only" in proc.stderr.lower()

            # NOTHING was written by the CLI pass: cash intact, no orders/
            # fills/equity samples appended
            con = sqlite3.connect(db)
            cash_now = con.execute("SELECT cash FROM engine_cash "
                                   "WHERE id=1").fetchone()[0]
            eq_rows = con.execute("SELECT COUNT(*) FROM engine_equity"
                                  ).fetchone()[0]
            order_rows = con.execute("SELECT COUNT(*) FROM engine_orders"
                                     ).fetchone()[0]
            fill_rows = con.execute("SELECT COUNT(*) FROM engine_fills"
                                    ).fetchone()[0]
            con.close()
            assert cash_now == pytest.approx(21594.505273, abs=1e-3)
            assert eq_rows == 0 and order_rows == 0 and fill_rows == 0

            # the resident flushes its OWN consistent memory (legal under
            # exclusive ownership — the old "revert", now the only writer)
            resident.stdin.write("flush\n")
            resident.stdin.flush()
            assert resident.stdout.readline().strip() == "FLUSHED"
        finally:
            try:
                resident.stdin.write("quit\n")
                resident.stdin.flush()
                resident.wait(timeout=15)
            except Exception:                 # noqa: BLE001 — best-effort
                resident.kill()
                resident.wait(timeout=10)

        final = self._identity(db)
        assert abs(final) < 1e-6, (
            f"identity breached after fold/revert scenario: {final}")

    @staticmethod
    def _identity(db):
        con = sqlite3.connect(db)
        try:
            dep, cash, real = con.execute(
                "SELECT deposited, cash, realized_pnl FROM engine_cash "
                "WHERE id=1").fetchone()
            cost = con.execute(
                "SELECT COALESCE(SUM(shares*avg_price_cents/100.0),0.0) "
                "FROM engine_positions").fetchone()[0]
            return float(cash) - (float(dep) + float(real) - float(cost))
        finally:
            con.close()


# ---------------------------------------------------------------------------
# CLI refusal UX + normal-mode ownership lifecycle
# ---------------------------------------------------------------------------

class TestCliRefusalUx:
    def _reset_cli_repo_memo(self):
        """run_once memoizes its EngineRepository singleton per process; the
        config DB path changed for THIS test, so drop the memo first."""
        from engine import cli
        cli._SHARED.pop("engine_repo", None)
        cli._SHARED.pop("broker", None)

    def test_main_once_prints_clear_stderr_error_and_read_only_summary(
            self, capsys):
        from engine import cli
        from engine.ownership import acquire_ownership

        self._reset_cli_repo_memo()
        _repo().ensure_deposit(amount=8600.0, deposit_key="ux")
        acquire_ownership(component="resident-app")
        _set_owner_row(_foreign_owner())

        cash_before = _cash_row()[1]
        rc = cli.main(["--once"])
        captured = capsys.readouterr()
        assert rc == 0                       # degraded read succeeds
        payload = json.loads(captured.out.strip().splitlines()[-1])
        assert payload["ok"] is True
        assert payload["read_only"] is True
        assert payload["broker"]["deposited"] == pytest.approx(8600.0)
        err = captured.err.lower()
        assert "owner" in err or "read-only" in err
        assert _cash_row()[1] == pytest.approx(cash_before)   # zero writes

    def test_unowned_cli_takes_ownership_trades_and_releases(self):
        """No owner at all → plain --once behaves like before: implicitly
        owns the DB for the tick, persists, then releases (short-lived
        process leaves no owner row behind)."""
        from engine import cli

        self._reset_cli_repo_memo()
        _repo().ensure_deposit(amount=8600.0, deposit_key="solo")
        summary = cli.run_once(offline=True)
        assert summary["ok"] is True
        assert summary.get("read_only") is not True
        assert _owner_row() is None


# ---------------------------------------------------------------------------
# app wiring integration
# ---------------------------------------------------------------------------

class TestAppWiringOwnership:
    def _runtime(self):
        from engine.appwiring import EngineRuntime
        rt = EngineRuntime(tick_seconds=0.2, enable_features=False,
                           enable_strategy=False)
        rt.spot_feed._fetch_tick = lambda asset: {          # noqa: SLF001
            "price": 63000.0, "ts": time.time(), "source": "fake"}
        rt.clob_client.fetch_books = lambda tokens: None
        return rt

    def test_runtime_acquires_ownership_at_start_and_releases_at_stop(self):
        from engine import appwiring as aw

        rt = self._runtime()
        aw.reset_runtime_for_tests()
        try:
            rt.start()
            assert wait_until(lambda: _owner_row() is not None, timeout=8), \
                "runtime never claimed ownership"
            owner = _owner_row()
            assert owner["pid"] == os.getpid()
            assert owner["component"] == "app"
            h = rt.health()
            assert h["ownership"]["held"] is True
            assert h["ownership"]["component"] == "app"
        finally:
            rt.stop()
            aw.reset_runtime_for_tests()
        assert wait_until(lambda: _owner_row() is None, timeout=5), \
            "ownership row survived runtime.stop()"

    def test_runtime_start_refused_beside_live_foreign_owner(self):
        from engine import appwiring as aw
        from engine.ownership import OwnershipError

        _set_owner_row(_foreign_owner())
        aw.reset_runtime_for_tests()
        rt = self._runtime()
        try:
            with pytest.raises(OwnershipError):
                rt.start()
        finally:
            rt.stop()
            aw.reset_runtime_for_tests()

    def test_health_reports_not_held_before_start(self):
        from engine import appwiring as aw

        aw.reset_runtime_for_tests()
        rt = self._runtime()
        try:
            h = rt.health()
            assert h["ownership"]["held"] is False
        finally:
            aw.reset_runtime_for_tests()
