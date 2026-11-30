"""Advisory single-owner guard for the shared engine ledger DB.

VAL-ENG-020 round-2 root cause: any second engine process (``engine.cli
--once`` beside the resident Flask app) boot-recovers and folds DB residuals
into ``engine_cash.realized_pnl`` while the resident broker later overwrites
cash from memory — fold/revert cycles compounded a +$12994.50 residual.

The fix is **single-owner ledger discipline**: an advisory ownership row in
the private ``meta_engine`` table (NOT one of the seven §2.4 tables), so
engine processes on one database coordinate without touching legacy data.

Row shape (``meta_engine``, key ``ledger_owner``)::

    {"pid": int, "boot_id": str, "component": str, "heartbeat_ts": float}

Rules
-----
* **Live owner** (pid alive AND heartbeat < :data:`STALE_AFTER_S` old):
  a second writer is refused with :class:`OwnershipError`.
* **Stale owner** (pid dead, OR heartbeat expired): takeover-eligible — the
  new claimant replaces the row and appends a WARN tape event naming the
  displaced pid. The fresh-heartbeat rule wins even when PID liveness reads
  dead (PID reuse would otherwise let a newcomer steal a running owner).
* **Same process** (pid + boot_id match): reacquire refreshes the row —
  idempotent for multi-component processes.
* Release deletes the row only when it still names THIS guard (a late
  release after someone else's takeover must not delete their claim).

All operations are advisory (no OS file locks): correctness relies on every
engine write path consulting the same row. ``ENGINE_DISABLE_OWNERSHIP=1``
is the documented escape hatch restoring pre-guard behavior wholesale.

The WARN tape events land directly in sqlite (surviving short-lived CLI
processes that never mirror an in-memory tape); they are advisory audit rows
and never fatal.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import sqlite3
import threading
import time
import uuid

logger = logging.getLogger("engine.ownership")

#: Heartbeat older than this (seconds) marks the owner stale/takeover-
#: eligible even while its PID still answers.
STALE_AFTER_S = 30.0

#: Owner-row heartbeat cadence used by :meth:`OwnershipGuard.start_heartbeat`.
DEFAULT_HEARTBEAT_INTERVAL_S = 10.0

_OWNER_KEY = "ledger_owner"

#: Module-level liveness seam (monkeypatched by tests; os.kill(0)-based in
#: production). Kept as module state so tests can simulate crashed owners
#: regardless of which PIDs actually exist on the host.
pid_alive = None          # set below; replaced freely by tests


def _default_pid_alive(pid: int) -> bool:
    """True when *pid* names a live process we can signal.

    ``os.kill(pid, 0)`` performs the permission check without delivering a
    signal. ``PermissionError`` still proves the process exists (owned by
    another user), so only ``ProcessLookupError`` means dead.
    """
    if pid is None or int(pid) <= 0:
        return False
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        # Unknown failure mode: assume alive (never steal on a maybe).
        return True


pid_alive = _default_pid_alive


class OwnershipError(RuntimeError):
    """Raised when a live foreign owner already holds the ledger DB."""

    def __init__(self, owner: dict, message: str | None = None) -> None:
        self.owner = dict(owner or {})
        super().__init__(message or self._describe(self.owner))

    @staticmethod
    def _describe(owner: dict) -> str:
        age = max(0.0, time.time() - float(owner.get("heartbeat_ts", 0.0)))
        return (
            f"another engine process owns this database "
            f"(owner_pid={owner.get('pid')}, "
            f"component={owner.get('component')!r}, "
            f"heartbeat_age={age:.1f}s); refusing to start a second writer")


# ---------------------------------------------------------------------------
# low-level row plumbing (sqlite only — no EngineRepository dependency)
# ---------------------------------------------------------------------------

def _ensure_meta(con: sqlite3.Connection) -> None:
    con.execute("CREATE TABLE IF NOT EXISTS meta_engine "
                "(k TEXT PRIMARY KEY, v TEXT)")


def read_owner_row(db_path: str) -> "dict | None":
    """Parsed ``meta_engine.ledger_owner`` row, or ``None`` when absent."""
    con = sqlite3.connect(db_path, timeout=5.0)
    try:
        con.row_factory = sqlite3.Row
        _ensure_meta(con)
        row = con.execute("SELECT v FROM meta_engine WHERE k=?",
                          (_OWNER_KEY,)).fetchone()
        if row is None:
            return None
        try:
            parsed = json.loads(row["v"])
            return parsed if isinstance(parsed, dict) else None
        except (TypeError, ValueError):
            return None
    finally:
        con.close()


def _write_owner_row(db_path: str, row: dict) -> None:
    con = sqlite3.connect(db_path, timeout=5.0)
    try:
        _ensure_meta(con)
        con.execute("INSERT OR REPLACE INTO meta_engine (k, v) VALUES (?,?)",
                    (_OWNER_KEY, json.dumps(row, sort_keys=True)))
        con.commit()
    finally:
        con.close()


def _delete_owner_row(db_path: str) -> bool:
    """Delete the owner row unconditionally; returns whether it existed."""
    con = sqlite3.connect(db_path, timeout=5.0)
    try:
        _ensure_meta(con)
        cur = con.execute("DELETE FROM meta_engine WHERE k=?", (_OWNER_KEY,))
        con.commit()
        return bool(cur.rowcount)
    finally:
        con.close()


def _delete_owner_row_if_matches(db_path: str, boot_id: str) -> bool:
    """Release semantics: delete ONLY when the row still names our boot."""
    con = sqlite3.connect(db_path, timeout=5.0)
    try:
        _ensure_meta(con)
        row = con.execute("SELECT v FROM meta_engine WHERE k=?",
                          (_OWNER_KEY,)).fetchone()
        if row is None:
            return False
        try:
            parsed = json.loads(row[0])   # plain-tuple row (no row_factory)
        except (TypeError, ValueError):
            parsed = {}
        if str(parsed.get("boot_id")) != str(boot_id):
            return False                    # someone else owns it now
        con.execute("DELETE FROM meta_engine WHERE k=?", (_OWNER_KEY,))
        con.commit()
        return True
    finally:
        con.close()


def _warn_tape(db_path: str, text: str, meta: dict) -> None:
    """Append a WARN row straight into engine_tape (advisory, never fatal).

    Directly into sqlite because claimants may be short-lived CLI processes
    whose in-memory tape never gets mirrored anywhere. A missing engine_tape
    table (claim before any schema exists) is silently skipped.
    """
    con = sqlite3.connect(db_path, timeout=5.0)
    try:
        con.row_factory = sqlite3.Row
        has_tape = con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND "
            "name='engine_tape'").fetchone()
        if not has_tape:
            return
        con.execute("INSERT INTO engine_tape (ts, kind, symbol, window_id, "
                    "text, meta_json) VALUES (?,?,?,?,?,?)",
                    (time.time(), "WARN", "OWNERSHIP", None, text,
                     json.dumps(meta, sort_keys=True)))
        con.commit()
    except Exception:                     # noqa: BLE001 — advisory only
        logger.debug("ownership WARN tape append failed", exc_info=True)
    finally:
        con.close()


# ---------------------------------------------------------------------------
# classification
# ---------------------------------------------------------------------------

def classify_owner(row: "dict | None",
                   now: "float | None" = None) -> "str | None":
    """Classify an owner row against THIS process.

    Returns ``"ours"`` (same pid — reacquire/refresh is legal), ``"stale"``
    (takeover-eligible: dead pid or >STALE_AFTER_S silent heartbeat),
    ``"live"`` (a healthy foreign owner), or ``None`` (no row at all).

    A FRESH heartbeat always classifies live — even when the pid check says
    dead — because PID reuse must never let a newcomer steal a running
    writer. Only an expired heartbeat makes the pid verdict decisive.
    """
    if not row:
        return None
    now = float(now if now is not None else time.time())
    if int(row.get("pid") or -1) == os.getpid():
        return "ours"
    try:
        beat_age = now - float(row.get("heartbeat_ts") or 0.0)
    except (TypeError, ValueError):
        beat_age = STALE_AFTER_S * 10.0         # corrupt row → stale
    if beat_age < STALE_AFTER_S:
        return "live"                            # fresh beat: never steal
    # Heartbeat expired: the pid verdict is decisive — a dead pid means the
    # owner is gone (takeover-eligible); a live-looking pid with an expired
    # heartbeat is treated as a HUNG writer: still refused (never steal from
    # a maybe-alive process), but flagged so operators can see it.
    return "stale" if not pid_alive(int(row.get("pid") or 0)) else "hung"


def ownership_state(db_path: str) -> dict:
    """Observability payload for health surfaces / tests."""
    row = read_owner_row(db_path)
    cls = classify_owner(row)
    held = cls == "ours"
    return {
        "held": held,
        "owner": row,
        "classification": cls,
        "foreign_owner_alive": cls == "live",
        "disabled": disabled(),
    }


# ---------------------------------------------------------------------------
# disable switch
# ---------------------------------------------------------------------------

def disabled() -> bool:
    from engine.config import config
    flag = getattr(config, "ENGINE_DISABLE_OWNERSHIP", None)
    if isinstance(flag, bool):
        return flag
    import os as _os
    return _os.environ.get("ENGINE_DISABLE_OWNERSHIP", "") in (
        "1", "true", "True")


# ---------------------------------------------------------------------------
# guard object
# ---------------------------------------------------------------------------

class OwnershipGuard:
    """One process's advisory claim on the ledger DB (+ heartbeat thread)."""

    def __init__(self, db_path: "str | None" = None, component: str = "engine",
                 boot_id: "str | None" = None) -> None:
        self.db_path = str(db_path if db_path is not None
                           else _config_db_path())
        self.component = str(component)
        self.boot_id = str(boot_id or _boot_id())
        self.held = False
        self._hb_stop = threading.Event()
        self._hb_thread: "threading.Thread | None" = None

    @classmethod
    def start(cls, component: str = "engine",
              db_path: "str | None" = None,
              heartbeat_interval_s: float =
              DEFAULT_HEARTBEAT_INTERVAL_S) -> "OwnershipGuard":
        """Acquire + start the heartbeat in one call (app-runtime shape)."""
        guard = acquire_ownership(component=component, db_path=db_path)
        guard.start_heartbeat(heartbeat_interval_s)
        return guard

    # -- lifecycle -----------------------------------------------------------

    def start_heartbeat(self, interval_s: float =
                        DEFAULT_HEARTBEAT_INTERVAL_S) -> None:
        """Keep the row's heartbeat fresh on a daemon thread."""
        if self._hb_thread is not None and self._hb_thread.is_alive():
            return
        interval = max(0.05, float(interval_s))
        self._hb_stop.clear()

        def loop():
            while not self._hb_stop.wait(interval):
                try:
                    self.beat()
                except Exception:         # noqa: BLE001 — never fatal
                    logger.debug("ownership heartbeat failed", exc_info=True)

        self._hb_thread = threading.Thread(target=loop,
                                           name=f"owner-hb-{self.component}",
                                           daemon=True)
        self._hb_thread.start()

    def stop_heartbeat(self) -> None:
        self._hb_stop.set()
        thread, self._hb_thread = self._hb_thread, None
        if thread is not None and thread.is_alive():
            thread.join(timeout=max(0.5, DEFAULT_HEARTBEAT_INTERVAL_S))

    def beat(self) -> None:
        """Refresh the heartbeat timestamp (only when still OUR row)."""
        if not self.held:
            return
        con = sqlite3.connect(self.db_path, timeout=5.0)
        try:
            _ensure_meta(con)
            row = con.execute("SELECT v FROM meta_engine WHERE k=?",
                              (_OWNER_KEY,)).fetchone()
            if row is None:
                self.held = False
                return
            try:
                parsed = json.loads(row[0])   # plain-tuple row
            except (TypeError, ValueError):
                parsed = {}
            if str(parsed.get("boot_id")) == self.boot_id \
                    and int(parsed.get("pid") or -1) == os.getpid():
                parsed["heartbeat_ts"] = time.time()
                con.execute("UPDATE meta_engine SET v=? WHERE k=?",
                            (json.dumps(parsed, sort_keys=True), _OWNER_KEY))
                con.commit()
        finally:
            con.close()

    def release(self) -> None:
        """Stop the heartbeat and delete the row when it is still ours.

        NEVER called implicitly (no ``__del__``): an abandoned temporary
        guard must not release a claim another object in this process still
        holds — release is always an explicit lifecycle decision by the
        owner (runtime.stop(), CLI end-of-tick).
        """
        self.stop_heartbeat()
        if not self.held:
            return
        # Mark released FIRST: a heartbeat racing us must not re-stamp a
        # row we are about to delete.
        self.held = False
        try:
            _delete_owner_row_if_matches(self.db_path, self.boot_id)
        except Exception:                 # noqa: BLE001 — best-effort release
            logger.debug("ownership release failed", exc_info=True)

    # context-manager sugar
    def __enter__(self) -> "OwnershipGuard":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


def _boot_id() -> str:
    """Identity of THIS interpreter instance (stable across threads)."""
    cell = getattr(OwnershipGuard, "_boot_cell", None)
    if cell is None:
        cell = OwnershipGuard._boot_cell = [None]
    if cell[0] is None:
        cell[0] = uuid.uuid4().hex[:16]
    return cell[0]


# ---------------------------------------------------------------------------
# public acquire/release API
# ---------------------------------------------------------------------------

_ACQUIRE_LOCK = threading.Lock()


def acquire_ownership(component: str = "engine",
                      db_path: "str | None" = None,
                      heartbeat_interval_s:
                      "float | None" = None) -> "OwnershipGuard | None":
    """Claim exclusive write ownership of the ledger DB.

    Returns a held :class:`OwnershipGuard`, or ``None`` when the ownership
    layer is disabled (``ENGINE_DISABLE_OWNERSHIP=1``). Raises
    :class:`OwnershipError` when a LIVE foreign owner holds the DB.

    Stale owners (dead pid / expired heartbeat) are taken over with a WARN
    tape event naming the displaced pid.
    """
    if disabled():
        return None
    path = str(db_path if db_path is not None else _config_db_path())
    with _ACQUIRE_LOCK:                   # serialize intra-process claims
        row = read_owner_row(path)
        cls = classify_owner(row)
        if cls == "live":
            raise OwnershipError(row)
        if cls == "stale":
            _warn_tape(path, (
                f"OWNERSHIP TAKEOVER: previous owner pid={row.get('pid')} "
                f"(component={row.get('component')!r}) appears dead/stale; "
                f"this process ({os.getpid()}, {component!r}) took over the "
                f"ledger database"), {"takeover": True,
                                      "previous_pid": row.get("pid"),
                                      "component": component})
        guard = OwnershipGuard(path, component=component)
        _write_owner_row(path, {
            "pid": os.getpid(),
            "boot_id": guard.boot_id,
            "component": guard.component,
            "heartbeat_ts": time.time(),
            "host": socket.gethostname(),
        })
        guard.held = True
        if heartbeat_interval_s is not None:
            guard.start_heartbeat(heartbeat_interval_s)
        return guard


def release_ownership(guard: "OwnershipGuard | None") -> None:
    """Functional form of :meth:`OwnershipGuard.release` (None-safe)."""
    if guard is not None:
        guard.release()


def _config_db_path() -> str:
    """Configured DB path resolved exactly like EngineRepository does
    (absolute against the process CWD) so both layers address one file."""
    from engine.config import config
    return os.path.abspath(str(config.ENGINE_DB_PATH))


def ensure_table(db_path: str) -> None:
    """Public helper: create meta_engine if missing (used by storage)."""
    con = sqlite3.connect(str(db_path), timeout=5.0)
    try:
        _ensure_meta(con)
        con.commit()
    finally:
        con.close()
