"""EngineRepository — SQLite persistence for the paper-trading engine
(architecture §2.4, VAL-ENG-019 / VAL-ENG-020 storage layer).

One repository owns every ``engine_*`` table inside the shared database file
(``polymarket.db`` by default; validators point ``ENGINE_DB_PATH`` elsewhere):

======================  =====================================================
table                   contents (§2.4)
======================  =====================================================
engine_windows          discovered windows + lifecycle/settled_outcome
engine_orders           order lifecycle rows (idempotent by order id)
engine_fills            append-only fill ledger (AUTOINCREMENT)
engine_positions        per-(window_id, side) shares + avg basis (REAL!)
engine_cash             single row id=1: deposited/cash/realized/peak
engine_tape             append-only mirror of the in-memory tape
engine_equity           equity curve samples (ts, equity)
engine_advisor_artifacts immutable MiroFish forecast artifacts (latest-by-time)
======================  =====================================================

Durability: on first connect the database is switched to **WAL** journal mode
and ``busy_timeout=5000`` ms is set. Both PRAGMAs are database-wide and
persistent — api.py's separate legacy connections inherit them without any
schema change to the legacy tables (markets/outcomes/market_history/
predictions are never touched by this module).

Idempotency: every keyed write is ``INSERT OR REPLACE``; flushing a broker
snapshot repeatedly converges instead of duplicating. The starting-bankroll
deposit (:func:`ensure_deposit`) keys on the *existence* of the single
``engine_cash(id=1)`` row itself, so it survives restarts and multiple
repository instances — no process-local caches.

Recovery: :meth:`EngineRepository.boot_recovery` rebuilds a live
:class:`~engine.execution.PaperBroker` from these tables alone. It passes
**explicit** cash/deposited kwargs so the broker's class-level
``_seed_cache`` is never consulted (two brokers in one process must not
inherit each other's seed), restores positions/open orders verbatim,
re-freezes settled windows and hands back the ledger scalars for the
VAL-ENG-019 before/after comparison.

Ledger repair (VAL-ENG-020 round-1 user-testing failure)
--------------------------------------------------------
Every ``boot_recovery`` first runs :meth:`repair_orphan_positions`, healing
positions whose ``window_id`` has no ``engine_windows`` row (historical
settlements consumed positions without persisting outcomes, so every boot
re-materialized unconsumable cost basis and the ledger identity was durably
breached). Deterministic policy:

* **Historical orphans** (slug epoch ended longer than its natural lifetime
  plus a 120 s settlement grace ago, or non-slug ids): backfill a minimal
  ``engine_windows`` row ``(status='SETTLED', settled_outcome='DOWN')`` — no
  cash was ever credited, so DOWN is the identity-restoring verdict — then
  purge the position rows. A consistent pre-repair DB snapshot lands in
  ``/tmp`` (override with *backup_dir*), and a ``WARN`` audit row documents
  each healed window. Frozen SETTLED ids can never trade again; discovery's
  merge-on-write upserts would only enrich metadata, never resurrect them.
* **Live/race orphans** (slug epoch still within lifetime + grace): backfill
  the window row from real slug metadata and KEEP the position intact —
  deleting it would break the identity by exactly its basis while a live
  process still owns it.

The repair is idempotent: a second boot finds nothing to do.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from engine.config import config

#: busy_timeout for concurrent writers/readers (§2.4).
BUSY_TIMEOUT_MS = 5000


class AdvisorArtifactConflict(ValueError):
    """An immutable advisor run_id was reused with different content."""


class OwnershipWriteRefused(PermissionError):
    """Typed ownership refusal for engine_* write paths (misc-polish).

    Raised instead of a bare :class:`PermissionError` when single-owner
    discipline blocks a write beside a foreign owner. Subclassing keeps
    every ``except PermissionError`` caller working unchanged while letting
    consumers detect ownership refusal *structurally* (isinstance) rather
    than substring-matching message text — reworded messages can never
    break degraded-boot/self-heal detection again.
    """


#: Repair-path logger (kept module-level so tests/tools can observe it).
_repair_logger = logging.getLogger("engine.storage.repair")


def _ownership_enabled() -> bool:
    """True unless the documented ops escape hatch is set
    (``ENGINE_DISABLE_OWNERSHIP=1`` restores pre-guard write behavior)."""
    from engine import ownership as _ow
    return not _ow.disabled()

#: Exactly the engine tables this module owns (§2.4 — nothing else).
ENGINE_TABLES = {
    "engine_windows",
    "engine_orders",
    "engine_fills",
    "engine_positions",
    "engine_cash",
    "engine_tape",
    "engine_equity",
    "engine_live_fills",
    "engine_mirror_fills",
    "engine_advisor_artifacts",
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS engine_windows (
    id TEXT PRIMARY KEY,
    asset TEXT,
    timeframe TEXT,
    window_start REAL,
    window_end REAL,
    strike REAL,
    status TEXT,
    up_token TEXT,
    down_token TEXT,
    condition_id TEXT,
    question TEXT,
    settled_outcome TEXT,
    open_ref REAL,
    open_source TEXT,
    updated_at REAL
);
CREATE TABLE IF NOT EXISTS engine_orders (
    id TEXT PRIMARY KEY,
    window_id TEXT,
    token_id TEXT,
    side TEXT,
    price_cents INTEGER,
    size INTEGER,
    kind TEXT,
    status TEXT,
    created_at REAL,
    filled_at REAL
);
CREATE TABLE IF NOT EXISTS engine_fills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT,
    window_id TEXT,
    side TEXT,
    price_cents REAL,
    size INTEGER,
    fee_usd REAL,
    gas_usd REAL DEFAULT 0.0,
    liquidity TEXT,
    ts REAL
);
CREATE TABLE IF NOT EXISTS engine_positions (
    window_id TEXT NOT NULL,
    side TEXT NOT NULL,
    shares INTEGER NOT NULL,
    avg_price_cents REAL NOT NULL DEFAULT 0.0,
    PRIMARY KEY (window_id, side)
);
CREATE TABLE IF NOT EXISTS engine_cash (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    deposited REAL NOT NULL DEFAULT 0.0,
    cash REAL NOT NULL DEFAULT 0.0,
    realized_pnl REAL NOT NULL DEFAULT 0.0,
    peak_equity REAL
);
CREATE TABLE IF NOT EXISTS engine_tape (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,
    symbol TEXT,
    window_id TEXT,
    text TEXT,
    meta_json TEXT
);
CREATE TABLE IF NOT EXISTS engine_equity (
    ts REAL PRIMARY KEY,
    equity REAL NOT NULL
);
-- Gate 3 live outcomes: one row per send() outcome (fills, rejects,
-- cancels). Chain-tx join lands in tx_hash when the venue reports it
-- (NULL otherwise — recon treats NULL as unjoined, never as zero).
CREATE TABLE IF NOT EXISTS engine_live_fills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    arm_id TEXT,
    window_id TEXT,
    token_id TEXT,
    side TEXT,
    kind TEXT,
    limit_cents INTEGER,
    size INTEGER,
    avg_fill_cents REAL,
    status TEXT NOT NULL,
    reason TEXT,
    polymarket_order_id TEXT,
    tx_hash TEXT,
    ts REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS live_window_slots (
    window_id TEXT PRIMARY KEY,
    opened_ts REAL NOT NULL,
    release_ts REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS live_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS live_window_cooldown (
    window_id TEXT PRIMARY KEY,
    retry_after_ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_engine_live_fills_window
    ON engine_live_fills (window_id);
CREATE INDEX IF NOT EXISTS idx_engine_live_fills_status
    ON engine_live_fills (status);
CREATE TABLE IF NOT EXISTS engine_mirror_fills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    window_id TEXT,
    token_id TEXT,
    side TEXT,
    kind TEXT,
    limit_cents INTEGER,
    avg_fill_cents REAL,
    size INTEGER,
    paper_size INTEGER,
    status TEXT NOT NULL,
    reason TEXT,
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_engine_mirror_fills_window
    ON engine_mirror_fills (window_id);
CREATE INDEX IF NOT EXISTS idx_engine_mirror_fills_status
    ON engine_mirror_fills (status);
CREATE INDEX IF NOT EXISTS idx_engine_mirror_fills_status_ts
    ON engine_mirror_fills (status, ts);
-- Immutable MiroFish forecast artifacts. The strategy reads the latest row
-- once at boot; authenticated ingest persists here before swapping memory.
CREATE TABLE IF NOT EXISTS engine_advisor_artifacts (
    run_id TEXT PRIMARY KEY,
    schema_version TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    payload_sha256 TEXT NOT NULL,
    as_of REAL NOT NULL,
    generated_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    seed_sha256 TEXT NOT NULL,
    simulation_id TEXT NOT NULL,
    received_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_engine_advisor_artifacts_generated
    ON engine_advisor_artifacts (generated_at DESC, received_at DESC);
CREATE INDEX IF NOT EXISTS idx_engine_orders_status
    ON engine_orders (status);
CREATE INDEX IF NOT EXISTS idx_engine_orders_window
    ON engine_orders (window_id);
CREATE INDEX IF NOT EXISTS idx_engine_fills_window ON engine_fills (window_id);
CREATE INDEX IF NOT EXISTS idx_engine_fills_ts ON engine_fills (ts);
CREATE INDEX IF NOT EXISTS idx_engine_tape_ts ON engine_tape (ts);
CREATE INDEX IF NOT EXISTS idx_engine_tape_kind_ts ON engine_tape (kind, ts);
"""

#: Fill deduplication probes ``engine_fills`` by order id on every flushed
#: fill — without this index each probe was a full-table SCAN (round-1:
#: ~3.7k fills scanned per fill per tick inside save_broker_snapshot).
_FILL_DEDUPE_INDEX = """
CREATE INDEX IF NOT EXISTS idx_engine_fills_order_ts
    ON engine_fills (order_id, ts);
"""

#: Per-database memory of the last PERSISTED status per order id, so the
#: per-tick snapshot can skip unchanged rows: thousands of historical
#: FILLED/CANCELLED rows were rewritten every tick (round-1 write
#: amplification). Keyed by absolute DB path; entries appear only after a
#: row actually reached sqlite, so a fresh database always performs one
#: full sync (terminal rows included) and later ticks write changes only.
_PERSISTED_LOCK = threading.Lock()
_PERSISTED_ORDER_STATE: Dict[str, Dict[str, str]] = {}


def _persisted_state_for(db_path: str) -> Dict[str, str]:
    with _PERSISTED_LOCK:
        return _PERSISTED_ORDER_STATE.setdefault(db_path, {})


#: Per-database memory of order ids whose fill row already reached sqlite,
#: so the per-tick snapshot can skip the dedupe probe for them: every drain
#: re-probed all ~13k historical fills (one indexed SELECT each), a
#: measured multi-second cost on network block storage. Keyed by absolute
#: DB path; ids join only after a successful commit (rollback-safe), with a
#: one-time DISTINCT bootstrap from disk per process. Safe because the
#: broker writes at most one fill row per order id (atomic fills).
_PERSISTED_FILL_STATE: Dict[str, set] = {}


def _persisted_fills_for(db_path: str) -> set:
    with _PERSISTED_LOCK:
        return _PERSISTED_FILL_STATE.setdefault(db_path, set())


# ---------------------------------------------------------------------------
# single-owner ledger discipline (VAL-ENG-020 round-2 fix)
#
# Round-2 user testing proved the ledger identity exact under ONE writer but
# durably breached under two: a CLI --once boot-recovered beside the resident
# app, folded DB residuals into realized_pnl (_reconcile_residual), and the
# resident broker later overwrote cash from memory — fold/revert compounding.
# Every engine WRITE path below consults the advisory meta_engine.ledger_owner
# row (engine/ownership.py) so exactly one process mutates the ledger at a
# time; everyone else degrades to read-only.
# ---------------------------------------------------------------------------

#: How often a holding process refreshes its owner-row heartbeat.
OWNER_HEARTBEAT_INTERVAL_S = 10.0

_WINDOW_COLS = ("id", "asset", "timeframe", "window_start", "window_end",
                "strike", "status", "up_token", "down_token", "condition_id",
                "question", "settled_outcome", "open_ref", "open_source",
                "updated_at")
_ORDER_COLS = ("id", "window_id", "token_id", "side", "price_cents", "size",
               "kind", "status", "created_at", "filled_at")


class EngineRepository:
    """Thin, thread-safe SQLite wrapper over the eight engine_* tables."""

    def __init__(self, db_path: Optional[str] = None,
                 auto_schema: bool = True) -> None:
        self.db_path = os.path.abspath(str(db_path or config.ENGINE_DB_PATH))
        self._lock = threading.RLock()
        if auto_schema:
            self.ensure_schema()

    # -- connection management -----------------------------------------------

    @staticmethod
    def _tls() -> "threading.local":
        tls = getattr(EngineRepository, "_repo_tls", None)
        if tls is None:
            tls = EngineRepository._repo_tls = threading.local()
        return tls

    def _connect(self) -> sqlite3.Connection:
        """Per-thread, per-path connection; WAL + busy_timeout on first use.

        WAL is persistent and database-wide once set, but re-issuing both
        PRAGMAs is cheap and keeps independently-created connections
        (api.py's legacy readers included) correct too.

        ``synchronous=NORMAL`` is the WAL-mode standard: fully consistent
        and safe against *process* crashes (the SIGKILL recovery contract),
        while avoiding a full fsync per commit — the per-row-commit flush
        path otherwise spends ~10 ms of fsync per statement, which made one
        strategy tick take ~60 s on large ledgers (VAL-ENG-022 write
        amplification flagged by round-1 user testing).
        """
        pool = getattr(self._tls(), "conns", None)
        if pool is None:
            pool = self._tls().conns = {}
        con = pool.get(self.db_path)
        if con is None:
            con = sqlite3.connect(self.db_path,
                                  timeout=BUSY_TIMEOUT_MS / 1000.0)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA journal_mode=WAL")
            con.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
            con.execute("PRAGMA synchronous=NORMAL")
            pool[self.db_path] = con
        return con

    def close(self) -> None:
        pool = getattr(self._tls(), "conns", None) or {}
        con = pool.pop(self.db_path, None)
        if con is not None:
            con.close()

    # -- single-owner discipline (VAL-ENG-020 round-2 fix) --------------------

    def _owner_row(self):
        """Parsed advisory owner row from meta_engine (None when absent)."""
        from engine import ownership as _ow
        return _ow.read_owner_row(self.db_path)

    def _owns_db_now(self) -> bool:
        """True when the DB is exclusively OURS right now.

        Exclusive means the advisory owner row is absent (legacy single-
        writer shape — tests/tools, or ownership disabled) or names THIS
        process. A foreign row (even a stale one) means another engine
        process may legitimately hold memory state: never write.
        """
        if not _ownership_enabled():
            return True                     # escape hatch: legacy behavior
        try:
            cls = self._classification()
        except Exception:                 # noqa: BLE001 — unreadable meta row
            return True
        return cls in (None, "ours")

    def _classification(self) -> Optional[str]:
        """Owner-row classification: None | 'ours' | 'live' | 'stale'."""
        from engine import ownership as _ow
        return _ow.classify_owner(self._owner_row())

    def ownership_payload(self) -> Dict[str, Any]:
        """Observability block for health surfaces."""
        from engine import ownership as _ow
        return _ow.ownership_state(self.db_path)

    def _refuse_write(self, what: str, owner) -> OwnershipWriteRefused:
        raise OwnershipWriteRefused(
            f"{what} refused: another engine process owns this database "
            f"(owner_pid={getattr(owner, 'get', lambda k: None)('pid')}, "
            f"component="
            f"{getattr(owner, 'get', lambda k: None)('component')!r}); "
            f"this process stays READ-ONLY "
            f"(set ENGINE_DISABLE_OWNERSHIP=1 to override)")

    # -- WAL hygiene (VAL-ENG-022 round 2) ---------------------------------------

    def wal_size_bytes(self) -> int:
        """Current size of this database's WAL sidecar (0 when absent)."""
        try:
            return os.path.getsize(self.db_path + "-wal")
        except OSError:
            return 0

    def maybe_checkpoint(
            self, max_wal_bytes: Optional[int] = None) -> Optional[dict]:
        """Truncate the WAL when it grows past *max_wal_bytes* (default
        ``config.ENGINE_WAL_CHECKPOINT_BYTES``).

        A continuously-writing app never lets sqlite's automatic checkpoint
        catch up: the sidecar grew to 12.4 GB in ~2.5 h during round-1 user
        testing until disk pressure stalled HTTP responses. This runs
        ``PRAGMA wal_checkpoint(TRUNCATE)`` from the persistence writer's
        idle loop; TRUNCATE blocks only other writers for its duration and
        is a no-op on an already-small WAL.

        Returns ``{"wal_bytes_before", "wal_bytes_after"}`` when a
        checkpoint ran, ``None`` otherwise (small WAL / missing sidecar /
        busy database are all silent no-ops — never errors).
        """
        threshold = int(max_wal_bytes if max_wal_bytes is not None
                        else config.ENGINE_WAL_CHECKPOINT_BYTES)
        try:
            size = self.wal_size_bytes()
            if size <= 0 or size <= max(0, int(threshold)):
                return None
            before = size
            with self._lock:
                con = self._connect()
                try:
                    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except sqlite3.OperationalError:
                    return None          # busy peers: retry next sweep
            return {"wal_bytes_before": int(before),
                    "wal_bytes_after": self.wal_size_bytes()}
        except Exception:                 # noqa: BLE001 — hygiene, never fatal
            return None

    # -- schema ---------------------------------------------------------------

    # Process-wide schema cache, keyed (path, dev, ino): the old per-thread
    # TLS flag made EVERY new request thread re-run the full _SCHEMA
    # executescript + ALTERs + commit against the writer (Werkzeug spawns
    # a thread per connection) — a cold /mirror/status took >20s live.
    _schema_cache: set = set()
    _schema_cache_lock = threading.Lock()

    def _schema_key(self):
        try:
            st = os.stat(self.db_path)
            return (self.db_path, st.st_dev, st.st_ino)
        except OSError:
            return (self.db_path, 0, 0)

    def ensure_schema(self) -> None:
        """Create missing engine_* tables/indexes and enable WAL."""
        with EngineRepository._schema_cache_lock:
            if self._schema_key() in EngineRepository._schema_cache:
                con = self._connect()
                # Sentinel probe: a recycled inode after rm+recreate must
                # not skip schema creation on an empty file.
                row = con.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' "
                    "AND name='engine_fills'").fetchone()
                if row is not None:
                    return
        with self._lock:
            con = self._connect()
            with EngineRepository._schema_cache_lock:
                if self._schema_key() in EngineRepository._schema_cache:
                    row = con.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' "
                        "AND name='engine_fills'").fetchone()
                    if row is not None:
                        return
            con.executescript(_SCHEMA)
            con.execute(_FILL_DEDUPE_INDEX)   # added post-round-1; idempotent
            # Migrate pre-existing DBs that lack the open-reference columns
            # (windows created before open_ref persistence existed).
            for _ddl in ("ALTER TABLE engine_windows ADD COLUMN open_ref REAL",
                         "ALTER TABLE engine_windows ADD COLUMN open_source TEXT",
                         "ALTER TABLE engine_fills ADD COLUMN "
                         "gas_usd REAL DEFAULT 0.0",
                         "ALTER TABLE engine_mirror_fills ADD COLUMN "
                         "avg_fill_cents REAL",
                         "ALTER TABLE engine_mirror_fills ADD COLUMN "
                         "paper_size INTEGER"):
                try:
                    con.execute(_ddl)
                except Exception:  # noqa: BLE001 — column already exists
                    pass
            con.commit()
            with EngineRepository._schema_cache_lock:
                EngineRepository._schema_cache.add(self._schema_key())

    def query(self, sql: str, params: tuple = ()) -> List[sqlite3.Row]:
        with self._lock:
            return self._connect().execute(sql, params).fetchall()

    # -- MiroFish advisor artifacts -------------------------------------------

    @staticmethod
    def _artifact_timestamp(value: str) -> float:
        from datetime import datetime
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()

    def advisor_artifact(self, run_id: str) -> Optional[sqlite3.Row]:
        with self._lock:
            return self._connect().execute(
                "SELECT * FROM engine_advisor_artifacts WHERE run_id=?",
                (str(run_id),)).fetchone()

    def latest_advisor_artifact(self) -> Optional[sqlite3.Row]:
        with self._lock:
            return self._connect().execute(
                "SELECT * FROM engine_advisor_artifacts "
                "ORDER BY generated_at DESC, received_at DESC LIMIT 1"
            ).fetchone()

    def save_advisor_artifact(self, artifact: Dict[str, Any]) -> str:
        """Insert an immutable artifact; return ``stored`` or ``replay``.

        A run_id is permanently bound to its canonical payload hash. Same-id
        different-content writes raise AdvisorArtifactConflict and never
        replace the original row. The caller swaps in-memory state only after
        this transaction commits.
        """
        run_id = str(artifact["run_id"])
        canonical = json.dumps(artifact, sort_keys=True,
                               separators=(",", ":"), ensure_ascii=False,
                               allow_nan=False)
        payload_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        with self._lock:
            con = self._connect()
            owner = self._owner_row()
            if not self._owns_db_now():
                self._refuse_write("advisor artifact", owner)
            try:
                con.execute("BEGIN IMMEDIATE")
                existing = con.execute(
                    "SELECT payload_sha256 FROM engine_advisor_artifacts "
                    "WHERE run_id=?", (run_id,)).fetchone()
                if existing is not None:
                    same = existing["payload_sha256"] == payload_hash
                    con.rollback()
                    if not same:
                        raise AdvisorArtifactConflict(
                            "advisor artifact run_id conflicts with stored content")
                    return "replay"
                con.execute(
                    "INSERT INTO engine_advisor_artifacts "
                    "(run_id, schema_version, payload_json, payload_sha256, "
                    "as_of, generated_at, expires_at, seed_sha256, "
                    "simulation_id, received_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (run_id, artifact["schema_version"], canonical,
                     payload_hash,
                     self._artifact_timestamp(artifact["as_of"]),
                     self._artifact_timestamp(artifact["generated_at"]),
                     self._artifact_timestamp(artifact["expires_at"]),
                     artifact["seed_sha256"], artifact["simulation_id"],
                     time.time()))
                con.commit()
                return "stored"
            except AdvisorArtifactConflict:
                con.rollback()
                raise
            except Exception:
                con.rollback()
                raise

    # -- windows ----------------------------------------------------------------

    def upsert_window(self, rec: Dict[str, Any]) -> None:
        """Idempotent, merge-on-write window upsert.

        Partial records (e.g. a settlement verdict carrying only
        ``id``/``status``/``settled_outcome``) must not blank the stored
        discovery metadata: missing keys keep their existing column values.
        """
        wid = str(rec.get("id") or "")
        if not wid:
            raise ValueError("window record requires an 'id'")
        with self._lock:
            con = self._connect()
            existing = con.execute(
                "SELECT * FROM engine_windows WHERE id=?", (wid,)).fetchone()
            merged = {c: existing[c] for c in _WINDOW_COLS} \
                if existing else {c: None for c in _WINDOW_COLS}
            for col in _WINDOW_COLS:
                if col == "updated_at":
                    continue
                if rec.get(col) is not None:
                    merged[col] = rec[col]
            merged["updated_at"] = float(rec.get("updated_at")
                                         or time.time())
            con.execute(
                f"INSERT OR REPLACE INTO engine_windows "
                f"({', '.join(_WINDOW_COLS)}) "
                f"VALUES ({', '.join('?' for _ in _WINDOW_COLS)})",
                tuple(merged[c] for c in _WINDOW_COLS))
            con.commit()

    def upsert_windows_bulk(self, recs) -> int:
        """Merge-on-write upsert of many window rows in ONE transaction.

        Identical merge semantics to :meth:`upsert_window` (missing keys
        keep stored values; ``updated_at`` defaults to now), but every row
        rides a single ``BEGIN IMMEDIATE`` … ``COMMIT`` instead of one
        commit per row. At ~2k windows the per-row-commit shape costs
        seconds per writer pass on network block storage and starves the
        strategy tick; the bulk shape costs one fsync. Rows without an id
        are skipped (counted as unwritten, never fatal).
        """
        rows = [r for r in (recs or [])
                if isinstance(r, dict) and str(r.get("id") or "")]
        if not rows:
            return 0
        now = time.time()
        with self._lock:
            con = self._connect()
            placeholders = ",".join("?" for _ in rows)
            existing = {r["id"]: r for r in con.execute(
                f"SELECT * FROM engine_windows WHERE id IN ({placeholders})",
                tuple(str(r["id"]) for r in rows)).fetchall()}
            payload = []
            for rec in rows:
                wid = str(rec["id"])
                base = existing.get(wid)
                merged = {c: base[c] for c in _WINDOW_COLS} \
                    if base is not None else {c: None for c in _WINDOW_COLS}
                for col in _WINDOW_COLS:
                    if col == "updated_at":
                        continue
                    if rec.get(col) is not None:
                        merged[col] = rec[col]
                merged["id"] = wid
                merged["updated_at"] = float(rec.get("updated_at") or now)
                payload.append(tuple(merged[c] for c in _WINDOW_COLS))
            try:
                con.execute("BEGIN IMMEDIATE")
                con.executemany(
                    f"INSERT OR REPLACE INTO engine_windows "
                    f"({', '.join(_WINDOW_COLS)}) "
                    f"VALUES ({', '.join('?' for _ in _WINDOW_COLS)})",
                    payload)
                con.commit()
            except Exception:
                con.rollback()
                raise
            return len(payload)

    def get_window(self, window_id: str) -> Optional[sqlite3.Row]:
        rows = self.query("SELECT * FROM engine_windows WHERE id=?",
                          (str(window_id),))
        return rows[0] if rows else None

    def load_open_windows(self) -> List[Dict[str, Any]]:
        """Non-SETTLED windows (ACTIVE/EXPIRING/CREATED) for state rebuilds.

        Rows whose slug-grammar id encodes an implausible epoch (1970-era
        junk such as ``btc-updown-5m-100``, written before the parser guard
        existed) are excluded: boot recovery must never inject them into
        live state, where their NULL window bounds failed feature
        computation every tick.
        """
        from polymarket_fetcher.shortwindow import SLUG_RE, TF_SECONDS, \
            plausible_slug_epoch

        out: List[Dict[str, Any]] = []
        for row in self.query(
                "SELECT * FROM engine_windows WHERE status != 'SETTLED' "
                "ORDER BY window_end"):
            match = SLUG_RE.match(str(row["id"] or ""))
            if match is not None and not plausible_slug_epoch(
                    int(match.group(3)), TF_SECONDS[match.group(2)]):
                continue
            out.append(dict(row))
        return out

    # -- orders / fills ----------------------------------------------------------

    def save_order(self, order: Dict[str, Any]) -> None:
        row = {c: order.get(c) for c in _ORDER_COLS}
        if row.get("token_id") is not None:
            row["token_id"] = str(row["token_id"])
        with self._lock:
            con = self._connect()
            con.execute(
                f"INSERT OR REPLACE INTO engine_orders "
                f"({', '.join(_ORDER_COLS)}) "
                f"VALUES ({', '.join('?' for _ in _ORDER_COLS)})",
                tuple(row[c] for c in _ORDER_COLS))
            con.commit()

    def record_fill(self, fill: Dict[str, Any],
                    dedupe_window_s: float = 2.0) -> bool:
        """Append one fill unless an identical row already exists nearby.

        Fill rows are AUTOINCREMENT-appended (append-only history), so
        re-flushing an already-flushed broker snapshot would duplicate them;
        the (order_id, ts) pair within a small time window identifies a
        re-flush versus a genuinely new print.
        """
        with self._lock:
            con = self._connect()
            dup = con.execute(
                "SELECT 1 FROM engine_fills WHERE order_id=? AND ts>=? "
                "AND ts<=? LIMIT 1",
                (str(fill.get("order_id")),
                 float(fill.get("ts", 0)) - dedupe_window_s,
                 float(fill.get("ts", 0)) + dedupe_window_s)).fetchone()
            if dup:
                return False
            con.execute(
                "INSERT INTO engine_fills (order_id, window_id, side, "
                "price_cents, size, fee_usd, gas_usd, liquidity, ts) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (str(fill.get("order_id")), str(fill.get("window_id")),
                 str(fill.get("side")), float(fill.get("price_cents", 0.0)),
                 int(fill.get("size", 0)), float(fill.get("fee_usd", 0.0)),
                 float(fill.get("gas_usd", 0.0)),
                 str(fill.get("liquidity")), float(fill.get("ts", 0))))
            con.commit()
            return True

    # -- positions / cash -----------------------------------------------------------

    def replace_positions(
            self, positions: Dict[Any, Dict[str, Any]]) -> None:
        """Idempotent position flush: upsert each (window_id, side) row and
        delete stored rows that no longer exist in memory (sold out /
        consumed by settlement). ``avg_price_cents`` stays REAL throughout.
        """
        with self._lock:
            con = self._connect()
            keys = set()
            for (window_id, side), pos in (positions or {}).items():
                shares = int(pos.get("shares", 0))
                if shares <= 0:
                    continue
                keys.add((str(window_id), str(side)))
                con.execute(
                    "INSERT OR REPLACE INTO engine_positions "
                    "(window_id, side, shares, avg_price_cents) "
                    "VALUES (?,?,?,?)",
                    (str(window_id), str(side), shares,
                     float(pos.get("avg_price_cents", 0.0))))
            stored = {(r["window_id"], r["side"]) for r in
                      con.execute("SELECT window_id, side "
                                  "FROM engine_positions")}
            for stale in stored - keys:
                con.execute("DELETE FROM engine_positions WHERE "
                            "window_id=? AND side=?", stale)
            con.commit()

    def upsert_cash(self, deposited: float, cash: float,
                    realized_pnl: float,
                    peak_equity: Optional[float] = None) -> None:
        with self._lock:
            con = self._connect()
            con.execute(
                "INSERT OR REPLACE INTO engine_cash (id, deposited, cash, "
                "realized_pnl, peak_equity) VALUES (1, ?, ?, ?, ?)",
                (float(deposited), float(cash), float(realized_pnl),
                 None if peak_equity is None else float(peak_equity)))
            con.commit()

    def ensure_deposit(self, amount: Optional[float] = None,
                       deposit_key: str = "boot") -> float:
        """Seed the lifetime deposit exactly once per database.

        The idempotency key is the existence of the ``engine_cash(id=1)``
        row: once present, later calls (any key/amount, any repository
        instance, any restart) return the recorded value untouched.
        """
        amount = float(amount if amount is not None
                       else config.PAPER_DEPOSIT_USD)
        with self._lock:
            con = self._connect()
            row = con.execute("SELECT deposited FROM engine_cash "
                              "WHERE id=1").fetchone()
            if row is not None:
                return float(row["deposited"])
            con.execute(
                "INSERT OR REPLACE INTO engine_cash (id, deposited, cash, "
                "realized_pnl, peak_equity) VALUES (1, ?, ?, 0.0, NULL)",
                (amount, amount))
            con.commit()
            return amount

    # -- broker snapshot plumbing ---------------------------------------------

    def save_broker_snapshot(self, broker) -> Dict[str, int]:
        """Flush one PaperBroker's ledger state (orders/fills/positions/cash).

        Safe to call every tick: all writes are idempotent, fills are
        deduped via an indexed probe, terminal orders overwrite their OPEN
        predecessors. The whole flush is ONE sqlite transaction —
        per-statement commits cost ~10 ms each in fsync on large ledgers
        (write amplification flagged by round-1 user testing), so the
        snapshot commits exactly once.

        Write amplification guards (VAL-ENG-022 round 2):

        * Orders are written only on *change*: the first flush of an order
          id persists its full row (terminal rows included, so round-trips
          and recovery see FILLED/CANCELLED history), and later ticks
          rewrite a row only when its status changed (OPEN → FILLED/
          CANCELLED). Rewriting thousands of unchanged historical rows
          every tick was a measured dominant cost.
        * Returns ``{"orders_written", "fills_appended"}`` so callers and
          tests can verify the coalescing behavior.

        The broker lock is held only to grab list references; dict-building
        happens outside it. Holding the lock across 50k+ order/fill dict
        copies stalled the strategy tick for seconds on large ledgers
        (risk_evaluate waits on broker.equity → same lock). Fills are
        append-only (never mutated post-append) so copying outside is
        exact; order status flips race benignly (idempotent rewrites
        converge next drain).
        """
        with broker._lock:
            deposited = float(broker.deposited)
            cash = float(broker.cash)
            realized = float(broker.realized_pnl)
            order_refs = list(broker.orders)
            fill_refs = list(broker.fills)
            pos_refs = list(broker.positions.items())
        orders = [{
            "id": o.id, "window_id": o.window_id, "token_id": o.token_id,
            "side": o.side,
            "price_cents": o.price_cents, "size": o.size,
            "kind": o.kind, "status": o.status,
            "created_at": o.created_ts, "filled_at": o.filled_ts,
        } for o in order_refs]
        fills = [dict(f) for f in fill_refs]
        positions = {k: dict(v) for k, v in pos_refs}

        persisted_state = _persisted_state_for(self.db_path)
        with self._lock:
            con = self._connect()
            con.execute(
                "CREATE TABLE IF NOT EXISTS meta_engine ("
                "k TEXT PRIMARY KEY, v TEXT)")
            # single-owner discipline: a process that does not exclusively
            # own the DB must never overwrite cash/realized_pnl from its own
            # memory — that overwrite is the revert half of the fold/revert
            # cycle that compounded the round-2 residual. The whole snapshot
            # is refused (orders/fills/positions are equally memory-owned).
            if not self._owns_db_now():
                owner = self._owner_row()
                self._refuse_write("save_broker_snapshot", owner)
            try:
                con.execute("BEGIN IMMEDIATE")
                # one-time bootstrap of the per-DB status memory from disk
                if not persisted_state:
                    for row in con.execute(
                            "SELECT id, status FROM engine_orders"):
                        persisted_state[str(row["id"])] = str(row["status"])
                written = 0
                for order in orders:
                    oid = str(order["id"])
                    status = str(order["status"])
                    if persisted_state.get(oid) == status:
                        continue               # unchanged → skip the write
                    con.execute(
                        f"INSERT OR REPLACE INTO engine_orders "
                        f"({', '.join(_ORDER_COLS)}) "
                        f"VALUES ({', '.join('?' for _ in _ORDER_COLS)})",
                        tuple(order.get(c) for c in _ORDER_COLS))
                    persisted_state[oid] = status
                    written += 1
                appended = 0
                flushed_fills = _persisted_fills_for(self.db_path)
                if not flushed_fills:
                    # one-time bootstrap from disk (fresh DBs re-run this
                    # cheap empty probe per drain until the first fill
                    # lands — same pattern as the order-status memory).
                    for row in con.execute(
                            "SELECT DISTINCT order_id FROM engine_fills"):
                        flushed_fills.add(str(row["order_id"]))
                newly_flushed = []
                for fill in fills:
                    oid = str(fill.get("order_id"))
                    if oid in flushed_fills:
                        continue           # already durable; skip the probe
                    dup = con.execute(
                        "SELECT 1 FROM engine_fills WHERE order_id=? AND "
                        "ts>=? AND ts<=? LIMIT 1",
                        (oid,
                         float(fill.get("ts", 0)) - 2.0,
                         float(fill.get("ts", 0)) + 2.0)).fetchone()
                    if dup:
                        flushed_fills.add(oid)
                        continue
                    con.execute(
                        "INSERT INTO engine_fills (order_id, window_id, "
                        "side, price_cents, size, fee_usd, gas_usd, "
                        "liquidity, ts) "
                        "VALUES (?,?,?,?,?,?,?,?,?)",
                        (str(fill.get("order_id")),
                         str(fill.get("window_id")), str(fill.get("side")),
                         float(fill.get("price_cents", 0.0)),
                         int(fill.get("size", 0)),
                         float(fill.get("fee_usd", 0.0)),
                         float(fill.get("gas_usd", 0.0)),
                         str(fill.get("liquidity")),
                         float(fill.get("ts", 0))))
                    newly_flushed.append(oid)
                    appended += 1
                keys = set()
                for (window_id, side), pos in positions.items():
                    shares = int(pos.get("shares", 0))
                    if shares <= 0:
                        continue
                    keys.add((str(window_id), str(side)))
                    con.execute(
                        "INSERT OR REPLACE INTO engine_positions "
                        "(window_id, side, shares, avg_price_cents) "
                        "VALUES (?,?,?,?)",
                        (str(window_id), str(side), shares,
                         float(pos.get("avg_price_cents", 0.0))))
                stored = {(r["window_id"], r["side"]) for r in
                          con.execute("SELECT window_id, side "
                                      "FROM engine_positions")}
                for stale in stored - keys:
                    con.execute("DELETE FROM engine_positions WHERE "
                                "window_id=? AND side=?", stale)
                con.execute(
                    "INSERT OR REPLACE INTO engine_cash (id, deposited, "
                    "cash, realized_pnl, peak_equity) VALUES (1, ?, ?, ?, "
                    "COALESCE((SELECT peak_equity FROM engine_cash WHERE "
                    "id=1), NULL))",
                    (deposited, cash, realized))
                con.commit()
                # Mark fills durable only after the commit lands: on
                # rollback the rows are absent and the next drain must
                # re-probe them instead of trusting memory.
                flushed_fills.update(newly_flushed)
            except Exception:
                con.rollback()
                raise
            return {"orders_written": int(written),
                    "fills_appended": int(appended)}

    def load_broker_state(self) -> Dict[str, Any]:
        """Read back persisted broker state (no live objects constructed).

        Transaction-consistent snapshot (VAL-ENG-020 round-3 fix): all four
        SELECTs run inside ONE explicit ``BEGIN DEFERRED`` … ``COMMIT``
        span, so a writer committing mid-read (the busy app's per-tick
        snapshot flushes commit between any two of these statements) is
        invisible to the WHOLE result — CLI ``--once`` read-only summaries
        and boot recovery see one consistent ledger snapshot instead of the
        phantom residuals ($10-$81 on 16/48 paired reads in user-testing
        round 3) that autocommit-per-SELECT reads produced. DEFERRED keeps
        WAL readers non-blocking; the transaction is always terminated
        (commit or rollback), never left open on the pooled connection.
        """
        with self._lock:
            con = self._connect()
            try:
                con.execute("BEGIN DEFERRED")
                cash_row = con.execute(
                    "SELECT * FROM engine_cash WHERE id=1").fetchone()
                orders = [dict(r) for r in con.execute(
                    "SELECT * FROM engine_orders ORDER BY created_at")]
                fills = [dict(r) for r in con.execute(
                    "SELECT * FROM engine_fills ORDER BY ts")]
                positions = {
                    (r["window_id"], r["side"]): {
                        "shares": int(r["shares"]),
                        # REAL by contract — never round to int (VAL-ENG-020).
                        "avg_price_cents": float(r["avg_price_cents"]),
                    }
                    for r in con.execute("SELECT * FROM engine_positions")
                }
                con.commit()
            except Exception:
                try:
                    con.rollback()
                except sqlite3.Error:       # already rolled back / closed
                    pass
                raise
            cash = {
                "deposited": float(cash_row["deposited"]) if cash_row else 0.0,
                "cash": float(cash_row["cash"]) if cash_row else 0.0,
                "realized_pnl": (float(cash_row["realized_pnl"])
                                 if cash_row else 0.0),
                "peak_equity": (float(cash_row["peak_equity"])
                                if cash_row and
                                cash_row["peak_equity"] is not None else None),
            }
            return {"cash": cash,
                    "orders": orders,
                    "open_orders": [o for o in orders
                                    if o["status"] == "OPEN"],
                    "fills": fills,
                    "positions": positions}

    def open_order_rows(self) -> List[Dict[str, Any]]:
        return [dict(r) for r in self.query(
            "SELECT * FROM engine_orders WHERE status='OPEN'")]

    def delete_positions_for_window(self, window_id: str) -> int:
        with self._lock:
            con = self._connect()
            cur = con.execute("DELETE FROM engine_positions WHERE "
                              "window_id=?", (str(window_id),))
            con.commit()
            return cur.rowcount

    # -- tape & equity mirrors ---------------------------------------------------

    def mirror_tape(self, tape, batch_limit: int = 500) -> int:
        """Append tape events newer than the last mirrored one (incremental).

        Watermark (VAL-ENG-022 round 2, id-aware since round 3): the highest
        mirrored ``(ts, monotonic event id)`` pair is tracked per database in
        the private ``meta_engine`` table. A mirror pass appends exactly the
        buffer events ordered after that point — O(new) work, never a
        re-scan-and-dedupe of the whole tail, so a tick that appended no tape
        writes nothing (the round-1 last-row-match heuristic re-appended the
        entire 500-event buffer whenever the match missed, which was the
        12.4 GB WAL's main pump).

        Why the event id: two events can share one wall-clock second, and a
        strict ``ts >`` filter silently dropped the second of such pairs from
        the durable audit mirror. The strictly-increasing per-process event
        id breaks timestamp ties; ordering is lexicographic on (ts, id).

        Roll-safety: the in-memory buffer is capped (~500), so on the first
        pass after a long gap or process boot the watermark may sit BELOW
        the oldest buffered event; the pass then appends what it can see
        (``batch_limit`` newest) — history older than the buffer was never
        observable anyway.

        Reboot reconciliation: tape ids restart at 1 every process while
        ``engine_tape.id`` keeps its AUTOINCREMENT sequence. The stored
        ``tape_watermark_ids`` set therefore holds the ids already mirrored
        for the CURRENT watermark ts; same-ts events whose id is in the set
        are skipped as replays, unseen ids are appended once, and any
        strictly-later ts clears the set. Legacy round-2 rows (bare float)
        are upgraded lazily without re-appending history.

        Returns how many events were written. The watermark state lives in
        ``meta_engine`` (NOT one of the seven §2.4 tables, NOT
        ``engine_tape``) so the audit mirror stays purely tape events —
        every ``engine_tape`` row is a real event.
        """
        events = tape.snapshot()
        if not events:
            return 0
        with self._lock:
            con = self._connect()
            con.execute(
                "CREATE TABLE IF NOT EXISTS meta_engine ("
                "k TEXT PRIMARY KEY, v TEXT)")
            mark_ts = -1.0
            mark_ids: set = set()
            legacy_mark = False          # round-2 bare-float watermark?
            legacy_row = con.execute("SELECT v FROM meta_engine WHERE k=?",
                                     ("tape_watermark",)).fetchone()
            if legacy_row is not None:
                try:
                    parsed = json.loads(legacy_row["v"])
                    if isinstance(parsed, dict):
                        mark_ts = float(parsed.get("ts", -1.0))
                        raw_ids = parsed.get("ids") or []
                        mark_ids = {int(i) for i in raw_ids}
                    else:
                        # legacy bare-float watermark from commit 4cea873:
                        # its contract mirrored every event AT or BELOW the
                        # mark, so timestamp ties stay suppressed until the
                        # mark itself advances past them.
                        mark_ts = float(parsed)
                        legacy_mark = True
                except (TypeError, ValueError):
                    mark_ts = -1.0

            def _after(ts: float, ev_id: int) -> bool:
                if ts > mark_ts:
                    return True
                if ts < mark_ts:
                    return False
                if legacy_mark:
                    return False         # legacy: ties already mirrored
                return ev_id not in mark_ids  # tie broken by monotonic id

            fresh = [ev for ev in events
                     if _after(float(ev.get("ts", 0.0)),
                               int(ev.get("id") or 0))]
            if not fresh:
                return 0
            count = 0
            try:
                con.execute("BEGIN IMMEDIATE")
                for ev in fresh[-batch_limit:]:
                    con.execute(
                        "INSERT INTO engine_tape (ts, kind, symbol, "
                        "window_id, text, meta_json) VALUES (?,?,?,?,?,?)",
                        (float(ev.get("ts", 0.0)), str(ev.get("kind")),
                         ev.get("symbol"), ev.get("window_id"),
                         str(ev.get("text") or ""),
                         json.dumps(ev.get("meta") or {}, sort_keys=True)))
                    count += 1
                new_mark_ts = max(float(ev.get("ts", 0.0)) for ev in fresh)
                if new_mark_ts > mark_ts:
                    # strictly later ts: only its own events are "done"
                    new_mark_ids = {int(ev.get("id") or 0) for ev in fresh
                                    if float(ev.get("ts", 0.0)) == new_mark_ts}
                else:
                    # same watermark second: extend with the just-mirrored ids
                    new_mark_ids = (mark_ids | {int(ev.get("id") or 0)
                                                for ev in fresh})
                con.execute(
                    "INSERT OR REPLACE INTO meta_engine (k, v) VALUES (?,?)",
                    ("tape_watermark",
                     json.dumps({"ts": new_mark_ts,
                                 "ids": sorted(new_mark_ids),
                                 "v": 3}, sort_keys=True)))
                con.commit()
            except Exception:
                con.rollback()
                raise
            return count

    def append_equity(self, ts: float, equity: float) -> None:
        with self._lock:
            con = self._connect()
            con.execute(
                "INSERT OR REPLACE INTO engine_equity (ts, equity) "
                "VALUES (?, ?)", (float(ts), float(equity)))
            con.commit()

    def equity_curve(self, limit: int = 1000) -> List[Dict[str, float]]:
        # Newest-first selection, oldest-first wire order: the writer appends
        # ~1 sample/sec while running, so oldest-first LIMIT would freeze the
        # chart once the table outgrows the limit (curve lagging the live
        # equity number). Consumers (terminal chart, dashboard P&L) expect
        # ascending ts.
        rows = self.query(
            "SELECT ts, equity FROM engine_equity ORDER BY ts DESC LIMIT ?",
            (int(limit),))
        return [{"ts": float(r["ts"]), "equity": float(r["equity"])}
                for r in reversed(rows)]

    def equity_daily(self, days: int = 32,
                     now: Optional[float] = None) -> List[Dict[str, float]]:
        # Last sample per UTC day over the trailing `days` days, ascending.
        # Day-over-day consumers (dashboard 7d/30d P&L) cannot use the raw
        # curve: at ~1 append/sec the newest-100k cap spans only ~3d, so no
        # week-old baseline ever reaches the wire. One row per day keeps the
        # payload tiny regardless of append rate.
        now = float(now if now is not None else time.time())
        days = max(1, int(days))
        rows = self.query(
            "SELECT ts, equity FROM engine_equity "
            "WHERE ts IN (SELECT MAX(ts) FROM engine_equity "
            "WHERE ts >= ? GROUP BY date(ts, 'unixepoch')) "
            "ORDER BY ts ASC",
            (now - days * 86400.0,))
        return [{"ts": float(r["ts"]), "equity": float(r["equity"])}
                for r in rows]

    def tape_rows(self, limit: int = 200) -> List[Dict[str, Any]]:
        rows = self.query(
            "SELECT * FROM engine_tape ORDER BY id DESC LIMIT ?",
            (int(limit),))
        out = []
        for r in reversed(rows):  # ascending like the in-memory snapshot
            d = dict(r)
            try:
                d["meta"] = json.loads(d.pop("meta_json") or "{}")
            except (TypeError, ValueError):
                d["meta"] = {}
            out.append(d)
        return out

    # -- live outcomes (Gate 3) -------------------------------------------------

    def save_live_fill(self, entry: Dict[str, Any]) -> int:
        """Append one live send() outcome row; returns the row id."""
        self.ensure_schema()
        with self._lock:
            con = self._connect()
            cur = con.execute(
                "INSERT INTO engine_live_fills (arm_id, window_id, "
                "token_id, side, kind, limit_cents, size, avg_fill_cents, "
                "status, reason, polymarket_order_id, tx_hash, ts) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (entry.get("arm_id"), entry.get("window_id"),
                 entry.get("token_id"), entry.get("side"), entry.get("kind"),
                 entry.get("limit_cents"), entry.get("size"),
                 entry.get("avg_fill_cents"), entry.get("status"),
                 entry.get("reason"), entry.get("polymarket_order_id"),
                 entry.get("tx_hash"), float(entry.get("ts", 0.0))))
            con.commit()
            return int(cur.lastrowid)

    def live_fill_rows(self, limit: int = 200) -> List[Dict[str, Any]]:
        """Newest-first live outcome rows (recon + terminal audit)."""
        return [dict(r) for r in self.query(
            "SELECT * FROM engine_live_fills ORDER BY id DESC LIMIT ?",
            (int(limit),))]

    #: Send outcomes that moved (or committed) live money today.

    # -- Gate 5 auto-pilot: window slots + halt flag -----------------------

    def slot_hold(self, window_id: str, release_ts: float,
                  now: Optional[float] = None,
                  max_slots: Optional[int] = None) -> bool:
        """Claim a live-window slot up to ``ENGINE_LIVE_MAX_OPEN_WINDOWS``.

        Prunes expired holds first; re-claiming an already held window updates
        ``release_ts`` to ``max(existing, release_ts)`` and returns True.
        """
        now = time.time() if now is None else float(now)
        try:
            limit_slots = max(1, int(
                max_slots if max_slots is not None
                else getattr(config, "ENGINE_LIVE_MAX_OPEN_WINDOWS", 1)))
        except (TypeError, ValueError):
            limit_slots = 1
        with self._lock:
            con = self._connect()
            con.execute("DELETE FROM live_window_slots WHERE release_ts <= ?",
                        (now,))
            existing = con.execute(
                "SELECT release_ts FROM live_window_slots WHERE window_id=?",
                (str(window_id),)).fetchone()
            if existing is not None:
                new_rel = max(float(existing["release_ts"]), float(release_ts))
                if new_rel > float(existing["release_ts"]):
                    con.execute(
                        "UPDATE live_window_slots SET release_ts=? "
                        "WHERE window_id=?", (new_rel, str(window_id)))
                con.commit()
                return True
            cnt = int(con.execute(
                "SELECT COUNT(*) AS c FROM live_window_slots").fetchone()["c"]
                or 0)
            if cnt >= limit_slots:
                con.commit()
                return False
            con.execute(
                "INSERT OR IGNORE INTO live_window_slots "
                "(window_id, opened_ts, release_ts) VALUES (?, ?, ?)",
                (str(window_id), now, float(release_ts)))
            con.commit()
            return True

    def slot_held(self, now: Optional[float] = None) -> List[Dict[str, Any]]:
        """Unexpired slot holds (normally 0 or 1 rows)."""
        now = time.time() if now is None else float(now)
        return [dict(r) for r in self.query(
            "SELECT window_id, opened_ts, release_ts FROM live_window_slots "
            "WHERE release_ts > ? ORDER BY release_ts", (now,))]

    def release_slot(self, window_id: str) -> None:
        """Free a slot (send refused / rejected / failed: nothing live)."""
        with self._lock:
            con = self._connect()
            con.execute("DELETE FROM live_window_slots WHERE window_id=?",
                        (str(window_id),))
            con.commit()

    def cooldown_set(self, window_id: str, retry_after_ts: float) -> None:
        """Rate-limit re-attempts per window (failures must not spin)."""
        with self._lock:
            con = self._connect()
            con.execute("INSERT OR REPLACE INTO live_window_cooldown "
                        "(window_id, retry_after_ts) VALUES (?, ?)",
                        (str(window_id), float(retry_after_ts)))
            con.commit()

    def cooldown_active(self, window_id: str,
                        now: Optional[float] = None) -> bool:
        """True while a window's failure cooldown is unexpired."""
        now = time.time() if now is None else float(now)
        with self._lock:
            con = self._connect()
            con.execute("DELETE FROM live_window_cooldown "
                        "WHERE retry_after_ts <= ?", (now,))
            con.commit()
            row = con.execute("SELECT 1 FROM live_window_cooldown "
                              "WHERE window_id=?", (str(window_id),)
                              ).fetchone()
            return row is not None

    def get_halt(self) -> Optional[Dict[str, Any]]:
        """The live-trading halt flag, or None when clear."""
        rows = self.query("SELECT value FROM live_meta WHERE key='halt'")
        if not rows:
            return None
        try:
            return json.loads(rows[0]["value"])
        except (TypeError, ValueError):
            return {"reason": "unparseable halt row", "ts": 0.0}

    def set_halt(self, reason: str,
                 now: Optional[float] = None) -> Dict[str, Any]:
        """Set the halt flag (recon mismatch or operator). Idempotent."""
        doc = {"reason": str(reason),
               "ts": float(time.time() if now is None else now)}
        with self._lock:
            con = self._connect()
            con.execute("INSERT OR REPLACE INTO live_meta (key, value) "
                        "VALUES ('halt', ?)", (json.dumps(doc),))
            con.commit()
        return doc

    def clear_halt(self) -> None:
        """Clear the halt flag (operator act after review)."""
        with self._lock:
            con = self._connect()
            con.execute("DELETE FROM live_meta WHERE key='halt'")
            con.commit()
    LIVE_RISK_STATUSES = ("POSTED_FOK", "FILLED")

    def live_notional_today(self) -> float:
        """USD BUY notional committed by live sends since UTC midnight.

        Feeds the daily-notional halt (Gate 4): BUY fills + FOK posts count at
        limit × size; SELL exits, rejects, cancels, and terminals never add.
        """
        rows = self.query(
            "SELECT COALESCE(SUM(limit_cents * size), 0) AS notional "
            "FROM engine_live_fills "
            "WHERE status IN ('POSTED_FOK', 'FILLED') "
            "AND (side IS NULL OR UPPER(side) = 'BUY') "
            "AND date(ts, 'unixepoch') = date('now')")
        try:
            return float(rows[0]["notional"]) / 100.0 if rows else 0.0
        except (TypeError, ValueError, IndexError, KeyError) as exc:
            raise RuntimeError("unreadable live daily notional") from exc

    def live_bets_today(self) -> int:
        """Number of committed live BUY orders since UTC midnight."""
        rows = self.query(
            "SELECT COUNT(*) AS c FROM engine_live_fills "
            "WHERE status IN ('POSTED_FOK', 'FILLED') "
            "AND (side IS NULL OR UPPER(side) = 'BUY') "
            "AND date(ts, 'unixepoch') = date('now')")
        try:
            return int(rows[0]["c"] or 0) if rows else 0
        except (TypeError, ValueError, IndexError, KeyError) as exc:
            raise RuntimeError("unreadable live daily bets") from exc

    def live_held_shares(self, window_id: str, token_id: str) -> int:
        """Net held live shares for (window_id, token_id) across fills."""
        rows = self.query(
            "SELECT side, COALESCE(size, 0) AS sz FROM engine_live_fills "
            "WHERE window_id = ? AND token_id = ? "
            "AND status IN ('POSTED_FOK', 'FILLED', 'MATCHED')",
            (str(window_id), str(token_id)))
        net = 0
        for r in rows:
            sz = int(r["sz"] or 0)
            if str(r["side"] or "BUY").upper() == "SELL":
                net -= sz
            else:
                net += sz
        return max(0, net)

    def live_window_open_shares(self, window_id: str) -> int:
        """Total net open live shares across all tokens in *window_id*."""
        rows = self.query(
            "SELECT token_id, side, COALESCE(size, 0) AS sz "
            "FROM engine_live_fills WHERE window_id = ? "
            "AND status IN ('POSTED_FOK', 'FILLED', 'MATCHED')",
            (str(window_id),))
        by_tok: Dict[str, int] = {}
        for r in rows:
            tid = str(r["token_id"] or "")
            sz = int(r["sz"] or 0)
            if str(r["side"] or "BUY").upper() == "SELL":
                by_tok[tid] = by_tok.get(tid, 0) - sz
            else:
                by_tok[tid] = by_tok.get(tid, 0) + sz
        return sum(max(0, v) for v in by_tok.values())

    def _live_open_usd_for_windows(self, window_ids: List[str]) -> float:
        if not window_ids:
            return 0.0
        ph = ",".join("?" for _ in window_ids)
        rows = self.query(
            f"SELECT window_id, token_id, side, limit_cents, avg_fill_cents, size "
            f"FROM engine_live_fills WHERE window_id IN ({ph}) "
            f"AND status IN ('POSTED_FOK', 'FILLED', 'MATCHED')",
            tuple(window_ids))
        by_key: Dict[Tuple[str, str], Dict[str, float]] = {}
        for r in rows:
            key = (str(r["window_id"] or ""), str(r["token_id"] or ""))
            slot = by_key.setdefault(key, {"buy_sh": 0.0, "buy_usd": 0.0, "sell_sh": 0.0})
            sz = float(r["size"] or 0.0)
            if str(r["side"] or "BUY").upper() == "SELL":
                slot["sell_sh"] += sz
            else:
                px = float(r["avg_fill_cents"] if r["avg_fill_cents"] is not None
                           else (r["limit_cents"] or 0.0))
                slot["buy_sh"] += sz
                slot["buy_usd"] += sz * px / 100.0
        total = 0.0
        for slot in by_key.values():
            if slot["buy_sh"] <= 0:
                continue
            rem = max(0.0, slot["buy_sh"] - slot["sell_sh"])
            total += slot["buy_usd"] * (rem / slot["buy_sh"])
        return total

    def live_window_open_usd(self, window_id: str) -> float:
        """Net open live cost basis in USD for *window_id*."""
        try:
            return self._live_open_usd_for_windows([str(window_id)])
        except Exception as exc:
            raise RuntimeError("unreadable live window exposure") from exc

    def live_gross_open_usd(self) -> float:
        """Net committed notional in currently held live slots."""
        try:
            wids = [str(r["window_id"]) for r in self.slot_held() if r.get("window_id")]
            return self._live_open_usd_for_windows(wids)
        except Exception as exc:
            raise RuntimeError("unreadable live gross ledger") from exc

    def live_window_taker_count(self, window_id: str) -> int:
        """Durable per-window count of committed live TAKER BUY fills/posts."""
        rows = self.query(
            "SELECT COUNT(*) c FROM engine_live_fills "
            "WHERE window_id = ? AND kind = 'TAKER' "
            "AND (side IS NULL OR UPPER(side) = 'BUY') "
            "AND status IN ('POSTED_FOK', 'FILLED')",
            (str(window_id),))
        try:
            return int(rows[0]["c"] or 0) if rows else 0
        except (TypeError, ValueError, IndexError, KeyError) as exc:
            raise RuntimeError("unreadable live window taker count") from exc

    # -- paper-mirror-live shadow lane ------------------------------------

    def save_mirror_fill(self, entry: Dict[str, Any]) -> int:
        """Append one mirror verdict row; returns the row id."""
        self.ensure_schema()
        with self._lock:
            con = self._connect()
            cur = con.execute(
                "INSERT INTO engine_mirror_fills (window_id, "
                "token_id, side, kind, limit_cents, avg_fill_cents, "
                "size, paper_size, status, reason, ts) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (entry.get("window_id"), entry.get("token_id"),
                 entry.get("side"), entry.get("kind"),
                 entry.get("limit_cents"), entry.get("avg_fill_cents"),
                 entry.get("size"), entry.get("paper_size"),
                 entry.get("status"), entry.get("reason"),
                 float(entry.get("ts", 0.0))))
            con.commit()
            return int(cur.lastrowid)

    def save_mirror_fills_batch(self, entries: List[Dict[str, Any]]) -> int:
        """Persist a batch of mirror verdicts in a single SQLite transaction."""
        if not entries:
            return 0
        self.ensure_schema()
        with self._lock:
            con = self._connect()
            con.executemany(
                "INSERT INTO engine_mirror_fills (window_id, "
                "token_id, side, kind, limit_cents, avg_fill_cents, "
                "size, paper_size, status, reason, ts) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                [(e.get("window_id"), e.get("token_id"), e.get("side"),
                  e.get("kind"), e.get("limit_cents"), e.get("avg_fill_cents"),
                  e.get("size"), e.get("paper_size"), e.get("status"),
                  e.get("reason"), float(e.get("ts", 0.0))) for e in entries])
            con.commit()
            return len(entries)

    def mirror_fill_rows(self, limit: int = 200) -> List[Dict[str, Any]]:
        """Newest-first mirror verdict rows."""
        return [dict(r) for r in self.query(
            "SELECT * FROM engine_mirror_fills ORDER BY id DESC LIMIT ?",
            (int(limit),))]

    def mirror_window_count(self, window_id: str) -> int:
        """Accepted mirror BUY intents in a window (per-window cap gate)."""
        rows = self.query(
            "SELECT COUNT(*) c FROM engine_mirror_fills "
            "WHERE window_id = ? AND status = 'MIRROR_ACCEPT' "
            "AND (side IS NULL OR UPPER(side) = 'BUY')",
            (str(window_id),))
        try:
            return int(rows[0]["c"] or 0) if rows else 0
        except (TypeError, ValueError, IndexError, KeyError) as exc:
            raise RuntimeError("unreadable mirror window count") from exc

    def mirror_held_shares(self, window_id: str, token_id: str) -> int:
        """Net accepted mirror shares held on (window_id, token_id)."""
        rows = self.query(
            "SELECT side, COALESCE(size, 0) AS sz FROM engine_mirror_fills "
            "WHERE window_id = ? AND token_id = ? AND status = 'MIRROR_ACCEPT'",
            (str(window_id), str(token_id)))
        net = 0
        for r in rows:
            sz = int(r["sz"] or 0)
            if str(r["side"] or "BUY").upper() == "SELL":
                net -= sz
            else:
                net += sz
        return max(0, net)

    def mirror_window_open_shares(self, window_id: str) -> int:
        """Total net accepted mirror shares open across tokens on *window_id*."""
        rows = self.query(
            "SELECT token_id, side, COALESCE(size, 0) AS sz "
            "FROM engine_mirror_fills "
            "WHERE window_id = ? AND status = 'MIRROR_ACCEPT'",
            (str(window_id),))
        by_tok: Dict[str, int] = {}
        for r in rows:
            tid = str(r["token_id"] or "")
            sz = int(r["sz"] or 0)
            if str(r["side"] or "BUY").upper() == "SELL":
                by_tok[tid] = by_tok.get(tid, 0) - sz
            else:
                by_tok[tid] = by_tok.get(tid, 0) + sz
        return sum(max(0, v) for v in by_tok.values())

    def _mirror_open_usd_for_windows(self, window_ids: List[str]) -> float:
        if not window_ids:
            return 0.0
        ph = ",".join("?" for _ in window_ids)
        rows = self.query(
            f"SELECT window_id, token_id, side, limit_cents, avg_fill_cents, size "
            f"FROM engine_mirror_fills WHERE window_id IN ({ph}) "
            f"AND status = 'MIRROR_ACCEPT'",
            tuple(window_ids))
        by_key: Dict[Tuple[str, str], Dict[str, float]] = {}
        for r in rows:
            key = (str(r["window_id"] or ""), str(r["token_id"] or ""))
            slot = by_key.setdefault(key, {"buy_sh": 0.0, "buy_usd": 0.0, "sell_sh": 0.0})
            sz = float(r["size"] or 0.0)
            if str(r["side"] or "BUY").upper() == "SELL":
                slot["sell_sh"] += sz
            else:
                px = float(r["avg_fill_cents"] if r["avg_fill_cents"] is not None
                           else (r["limit_cents"] or 0.0))
                slot["buy_sh"] += sz
                slot["buy_usd"] += sz * px / 100.0
        total = 0.0
        for slot in by_key.values():
            if slot["buy_sh"] <= 0:
                continue
            rem = max(0.0, slot["buy_sh"] - slot["sell_sh"])
            total += slot["buy_usd"] * (rem / slot["buy_sh"])
        return total

    def mirror_window_open_usd(self, window_id: str) -> float:
        """Net open mirror USD basis for *window_id*."""
        try:
            return self._mirror_open_usd_for_windows([str(window_id)])
        except Exception as exc:
            raise RuntimeError("unreadable mirror window exposure") from exc

    def mirror_slot_held(self, window_id: str, now: float) -> bool:
        """True while active other windows fill ``ENGINE_LIVE_MAX_OPEN_WINDOWS``.

        A mirror accept holds a slot until window_end + hold_min (or until
        TRIM SELL flattens the window). Pure read — no writes.
        """
        try:
            from engine.mirror import _window_end as _wend
            from engine.config import config as _cfg
        except Exception as exc:
            raise RuntimeError("mirror slot helpers unavailable") from exc
        hold_min = 30.0
        max_slots = 1
        try:
            hold_min = float(getattr(
                _cfg, "ENGINE_LIVE_SLOT_HOLD_MIN", 30.0))
            max_slots = max(1, int(getattr(
                _cfg, "ENGINE_LIVE_MAX_OPEN_WINDOWS", 1)))
        except (TypeError, ValueError):
            pass
        lookback = max(86400.0, hold_min * 60.0 + 3600.0)
        cutoff = float(now) - lookback
        rows = self.query(
            "SELECT DISTINCT window_id FROM engine_mirror_fills "
            "WHERE status = 'MIRROR_ACCEPT' "
            "AND (side IS NULL OR UPPER(side) = 'BUY') AND ts >= ?",
            (cutoff,))
        active_other = 0
        for r in rows:
            wid = str(r["window_id"] or "")
            if not wid or wid == str(window_id):
                continue
            end = _wend(wid)
            if end is not None and now < end + hold_min * 60.0:
                if self.mirror_window_open_shares(wid) > 0:
                    active_other += 1
                    if active_other >= max_slots:
                        return True
        return False

    def mirror_notional_day(self, day: str) -> float:
        """USD BUY notional of mirror accepts on a UTC day (YYYY-MM-DD)."""
        rows = self.query(
            "SELECT COALESCE(SUM(limit_cents * size), 0) AS notional "
            "FROM engine_mirror_fills "
            "WHERE status = 'MIRROR_ACCEPT' "
            "AND (side IS NULL OR UPPER(side) = 'BUY') "
            "AND date(ts, 'unixepoch') = ?",
            (str(day),))
        try:
            return float(rows[0]["notional"]) / 100.0 if rows else 0.0
        except (TypeError, ValueError, IndexError, KeyError) as exc:
            raise RuntimeError("unreadable mirror daily notional") from exc

    def mirror_bets_day(self, day: str) -> int:
        """Count of mirror BUY accepts on a UTC day (YYYY-MM-DD)."""
        rows = self.query(
            "SELECT COUNT(*) AS c FROM engine_mirror_fills "
            "WHERE status = 'MIRROR_ACCEPT' "
            "AND (side IS NULL OR UPPER(side) = 'BUY') "
            "AND date(ts, 'unixepoch') = ?",
            (str(day),))
        try:
            return int(rows[0]["c"] or 0) if rows else 0
        except (TypeError, ValueError, IndexError, KeyError) as exc:
            raise RuntimeError("unreadable mirror daily bets") from exc

    def mirror_gross_open_usd(self, now: Optional[float] = None) -> float:
        """Net open committed mirror notional across unexpired window slots."""
        try:
            from engine.mirror import _window_end as _wend
            from engine.config import config as _cfg
        except Exception as exc:
            raise RuntimeError("mirror gross helpers unavailable") from exc
        ref = time.time() if now is None else float(now)
        hold_min = 30.0
        try:
            hold_min = float(getattr(_cfg, "ENGINE_LIVE_SLOT_HOLD_MIN", 30.0))
        except (TypeError, ValueError):
            pass
        cutoff = ref - max(86400.0, hold_min * 60.0 + 3600.0)
        rows = self.query(
            "SELECT DISTINCT window_id FROM engine_mirror_fills "
            "WHERE status = 'MIRROR_ACCEPT' "
            "AND (side IS NULL OR UPPER(side) = 'BUY') AND ts >= ?",
            (cutoff,))
        active_wids = []
        for r in rows:
            wid = str(r["window_id"] or "")
            end = _wend(wid)
            if end is not None and ref < end + hold_min * 60.0:
                active_wids.append(wid)
        return self._mirror_open_usd_for_windows(active_wids)

    def prune_historical_telemetry(
            self, keep_days: Optional[float] = None,
            batch_limit: int = 50000) -> Dict[str, int]:
        """Delete old engine_equity and non-SETTLE/WARN engine_tape rows.

        Preserves all financial ledger tables (fills, orders, positions, cash,
        live/mirror fills) and all SETTLE/WARN tape audit rows. Equity keeps
        the last sample of every UTC day indefinitely (one row/day — the
        dashboard's 7d/30d P&L needs week-old baselines the raw curve's
        newest-window cap can never ship); intraday samples past the cutoff
        are deleted. Bounded per call so SQLite locks stay short.
        """
        if not self._owns_db_now():
            return {"equity_deleted": 0, "tape_deleted": 0}
        days = float(keep_days if keep_days is not None
                     else getattr(config, "ENGINE_DB_RETENTION_DAYS", 14.0))
        if days <= 0:
            return {"equity_deleted": 0, "tape_deleted": 0}
        cutoff = time.time() - days * 86400.0
        lim = max(1, int(batch_limit))
        with self._lock:
            con = self._connect()
            try:
                con.execute("BEGIN IMMEDIATE")
                c1 = con.execute(
                    "DELETE FROM engine_equity WHERE rowid IN ("
                    "SELECT rowid FROM engine_equity WHERE ts < ? "
                    "AND ts NOT IN (SELECT MAX(ts) FROM engine_equity "
                    "WHERE ts < ? GROUP BY date(ts, 'unixepoch')) "
                    "LIMIT ?)",
                    (cutoff, cutoff, lim))
                eq_del = int(c1.rowcount or 0)
                c2 = con.execute(
                    "DELETE FROM engine_tape WHERE id IN ("
                    "SELECT id FROM engine_tape "
                    "WHERE ts < ? AND kind NOT IN ('SETTLE', 'WARN') LIMIT ?)",
                    (cutoff, lim))
                tp_del = int(c2.rowcount or 0)
                con.commit()
                return {"equity_deleted": eq_del, "tape_deleted": tp_del}
            except Exception:
                con.rollback()
                raise

    # -- ledger repair (VAL-ENG-020 round-1 fix) ---------------------------------

    def detect_orphan_positions(self) -> List[Tuple[str, float, int]]:
        """Positions whose ``window_id`` has no ``engine_windows`` row.

        These are historical settlements that consumed positions/cash but
        never persisted an outcome row: on every boot the position rows
        re-materialize as open basis no settlement can ever consume, so the
        ledger identity ``cash == deposited + realized - Σcost`` is breached
        durably. Returns ``[(window_id, cost_basis_usd, row_count), ...]``
        ordered by window_id.
        """
        rows = self.query(
            "SELECT p.window_id AS wid, "
            "       SUM(p.shares * p.avg_price_cents / 100.0) AS cost, "
            "       COUNT(*) AS n "
            "FROM engine_positions p "
            "LEFT JOIN engine_windows w ON w.id = p.window_id "
            "WHERE w.id IS NULL "
            "GROUP BY p.window_id ORDER BY p.window_id")
        return [(str(r["wid"]), float(r["cost"] or 0.0), int(r["n"]))
                for r in rows]

    def repair_orphan_positions(self, tape=None,
                                backup_dir: Optional[str] = None) -> Dict[str, Any]:
        """One-time deterministic ledger repair for orphaned positions.

        Chosen behavior — **backfill a minimal window row, then purge the
        position rows**:

        1. Every distinct orphan ``window_id`` gets an ``engine_windows`` row
           ``(status='SETTLED', settled_outcome='DOWN', updated_at=now)``.
           ``DOWN`` is the *identity-restoring* verdict for the historical
           damage this targets: no cash was ever credited for those positions
           (the settlement that consumed them never persisted its outcome),
           so treating the held side as lost makes ``realized_pnl`` carry
           exactly the removed basis. Backfilling also freezes the id forever
           (boot recovery re-freezes SETTLED ids), and discovery upserts are
           merge-on-write, so real metadata fills in without touching the
           verdict.
        2. The orphan ``engine_positions`` rows are deleted, moving their
           basis out of the identity's Σcost term.
        3. Before any write, the pre-repair database snapshot (consistent
           sqlite backup API) is written once per repair to *backup_dir*
           (default ``/tmp`` per feature scope); failures are non-fatal.
        4. A ``WARN`` tape event per repaired window documents the surgery in
           the sqlite audit trail.

        Live/race orphans are NOT damaged by the purge: a slug-grammar
        ``window_id`` whose epoch is still current or recent (its natural
        lifetime plus a settlement grace of 120 s — i.e. a window a live
        process could still be trading or about to settle legitimately) is
        backfilled with its REAL metadata and left in place. Deleting such a
        position would break the identity by exactly its basis while the
        owning process still holds it.

        Idempotent: with no orphans left nothing is detected, written or
        backed up. Returns ``{"windows": [...], "basis_removed": float}``.
        """
        orphans = self.detect_orphan_positions()
        healed_regressions = self._heal_regressed_verdicts()
        breach = self.detect_ledger_breach()
        if not orphans and not healed_regressions and breach is None:
            return {"windows": [], "basis_removed": 0.0,
                    "reconciliation": None}

        now = time.time()
        purge: List[Tuple[str, float, int]] = []
        keep: List[str] = []
        for wid, cost, n_rows in orphans:
            if self._is_live_orphan_window(str(wid), now):
                keep.append(str(wid))
                self.upsert_window(self._slug_metadata_row(str(wid), now))
                # merge-on-write: real slug metadata fills the row without
                # touching lifecycle status
            else:
                purge.append((str(wid), cost, n_rows))

        backup_path = (self._backup_before_repair(backup_dir)
                       if purge else None)
        windows = []
        for wid, _cost, _n_rows in purge:
            self.upsert_window({"id": wid, "status": "SETTLED",
                                "settled_outcome": "DOWN",
                                "updated_at": now})
            windows.append(wid)
        removed_basis = sum(cost for _w, cost, _n in purge)

        if not purge:
            reconciliation, residual_warned = self._maybe_reconcile(
                breach, now)
            return {"windows": [], "basis_removed": 0.0,
                    "reconciliation": reconciliation,
                    "residual_warned": residual_warned}

        with self._lock:
            con = self._connect()
            try:
                con.execute("BEGIN IMMEDIATE")
                for wid, cost, n_rows in purge:
                    con.execute("DELETE FROM engine_positions WHERE "
                                "window_id=?", (wid,))
                    try:
                        text = (f"LEDGER REPAIR: backfilled missing outcome "
                                f"row for {wid} as SETTLED/DOWN and purged "
                                f"{n_rows} orphan position(s) "
                                f"(basis ${cost:.2f}); historical settlement "
                                f"consumed these positions without "
                                f"persisting its outcome")
                        meta = {"repair": True, "orphan_positions": n_rows,
                                "basis_usd": round(cost, 6),
                                "settled_outcome": "DOWN"}
                        if backup_path:
                            meta["backup"] = backup_path
                        con.execute(
                            "INSERT INTO engine_tape (ts, kind, symbol, "
                            "window_id, text, meta_json) VALUES (?,?,?,?,?,?)",
                            (now, "WARN", None, wid, text,
                             json.dumps(meta, sort_keys=True)))
                    except Exception:    # noqa: BLE001 — WARN is advisory
                        pass
                for wid in keep:
                    try:
                        text = (f"LEDGER REPAIR: live/race orphan on {wid} "
                                f"kept intact; window row backfilled from "
                                f"slug metadata")
                        con.execute(
                            "INSERT INTO engine_tape (ts, kind, symbol, "
                            "window_id, text, meta_json) VALUES (?,?,?,?,?,?)",
                            (now, "WARN", None, wid, text,
                             json.dumps({"repair": True,
                                         "kept_live": True},
                                        sort_keys=True)))
                    except Exception:    # noqa: BLE001 — WARN is advisory
                        pass
                con.commit()
            except Exception:
                con.rollback()
                raise

        if tape is not None:                 # live shared-tape mirror too
            try:
                for wid, cost, n_rows in purge:
                    tape.append({
                        "ts": now, "kind": "WARN", "window_id": wid,
                        "text": (f"LEDGER REPAIR: orphaned position(s) on "
                                 f"{wid} purged (basis ${cost:.2f}), window "
                                 f"backfilled SETTLED/DOWN"),
                        "meta": {"repair": True},
                    })
                for wid in keep:
                    tape.append({
                        "ts": now, "kind": "WARN", "window_id": wid,
                        "text": (f"LEDGER REPAIR: live/race orphan on {wid} "
                                 f"kept intact"),
                        "meta": {"repair": True, "kept_live": True},
                    })
            except Exception:                # noqa: BLE001 — tape advisory
                pass

        _repair_logger.warning(
            "ledger repair: %d orphan window(s) healed (%.2f USD basis)%s"
            "%s", len(windows), removed_basis,
            f", backup at {backup_path}" if backup_path else "",
            f"; {len(keep)} live/race orphan(s) kept" if keep else "")
        reconciliation, residual_warned = self._maybe_reconcile(
            self.detect_ledger_breach(), now)
        return {"windows": windows, "basis_removed": float(removed_basis),
                "reconciliation": reconciliation,
                "residual_warned": residual_warned}

    def _maybe_reconcile(self, breach: Optional[float], now: float
                         ) -> Tuple[Optional[float], bool]:
        """Run the residual fold and report ``(result, warn_only)``.

        ``warn_only`` is True when a residual was detected but deliberately
        left in place because this process does not exclusively own the DB.
        """
        if breach is None:
            return None, False
        folded = self._reconcile_residual(breach, now)
        if folded is None:
            return None, True               # gated → WARN-only happened
        return folded, False

    def detect_ledger_breach(self) -> Optional[float]:
        """Signed residual ``cash − (deposited + realized − Σcost)``.

        ``None`` when the persisted identity already holds (< $0.01). A
        residual that survives the position-level repairs above is
        pre-session historical noise no surviving record can explain.
        """
        row = self.query("SELECT deposited, cash, realized_pnl "
                         "FROM engine_cash WHERE id=1")
        if not row:
            return None
        cost = self.query(
            "SELECT COALESCE(SUM(shares * avg_price_cents / 100.0), 0.0) "
            "AS c FROM engine_positions")[0]["c"]
        breach = (float(row[0]["cash"])
                  - (float(row[0]["deposited"])
                     + float(row[0]["realized_pnl"]) - float(cost)))
        return None if abs(breach) < 0.01 else float(breach)

    def _reconcile_residual(self, breach: Optional[float],
                            now: float) -> Optional[float]:
        """Fold an irreducible historical residual into ``realized_pnl``.

        Last step of the deterministic repair: after every explainable
        adjustment has been applied, any remaining breach cannot be attributed
        to a surviving record. Booking it into ``realized_pnl`` restores the
        identity exactly while keeping the number visible in the ledger; one
        WARN row documents it. Idempotent — once booked, no breach remains.

        Single-owner gate (VAL-ENG-020 round-2 fix): the fold happens ONLY
        when this process exclusively owns the DB (no advisory owner row, or
        a row naming THIS process — i.e. no other engine can be holding a
        memory ledger that would later revert the fold). Beside a foreign
        owner row the residual is left untouched and one WARN audit row says
        so; callers report ``reconciliation=None, residual_warned=True``.
        """
        if breach is None or abs(breach) < 0.01:
            return None
        if not self._owns_db_now():
            owner = self._owner_row()
            with self._lock:
                con = self._connect()
                try:
                    con.execute(
                        "INSERT INTO engine_tape (ts, kind, symbol, "
                        "window_id, text, meta_json) VALUES (?,?,?,?,?,?)",
                        (now, "WARN", "OWNERSHIP", None,
                         f"LEDGER REPAIR: identity residual ${-breach:.2f} "
                         f"detected but NOT folded — another engine process "
                         f"owns this database (owner_pid="
                         f"{(owner or {}).get('pid')}); folding now would be "
                         f"reverted by its in-memory ledger and compound the "
                         f"residual (single-owner discipline)",
                         json.dumps({"repair": True,
                                     "residual_usd": round(float(breach), 6),
                                     "residual_warned": True,
                                     "owner_pid": (owner or {}).get("pid")},
                                    sort_keys=True)))
                    con.commit()
                except Exception:
                    con.rollback()
                    raise
            _repair_logger.warning(
                "ledger repair: residual %.2f USD NOT folded beside foreign "
                "owner pid=%s (WARN-only)", breach, (owner or {}).get("pid"))
            return None
        # The residual is defined as cash − (deposited + realized − Σcost).
        # To zero it, realized must absorb +breach (not −breach): adding the
        # breach to realized raises the right-hand side until it equals cash.
        with self._lock:
            con = self._connect()
            try:
                con.execute("BEGIN IMMEDIATE")
                con.execute(
                    "UPDATE engine_cash SET realized_pnl = realized_pnl + ? "
                    "WHERE id=1", (float(breach),))
                con.execute(
                    "INSERT INTO engine_tape (ts, kind, symbol, window_id, "
                    "text, meta_json) VALUES (?,?,?,?,?,?)",
                    (now, "WARN", None, None,
                     f"LEDGER REPAIR: reconciled irreducible historical "
                     f"ledger residual ${-breach:.2f} into realized_pnl "
                     f"(pre-session damage with no surviving audit trail)",
                     json.dumps({"repair": True,
                                 "residual_usd": round(float(breach), 6)},
                                sort_keys=True)))
                con.commit()
            except Exception:
                con.rollback()
                raise
        _repair_logger.warning(
            "ledger repair: reconciled residual %.2f USD into realized_pnl",
            breach)
        return float(breach)

    #: Settlement grace beyond a window's natural lifetime before its
    #: positions may be treated as historical damage (DEFER_GRACE_S).
    LIVE_ORPHAN_GRACE_S = 120.0

    def _heal_regressed_verdicts(self) -> int:
        """Re-freeze rows whose settled verdict regressed to a live status.

        A terminal verdict is sticky by contract, but a state mirror that
        flushes a stale in-memory record can overwrite ``status`` back to
        EXPIRING/ACTIVE while ``settled_outcome`` survives. Any past-end row
        carrying a verdict but no remaining positions is re-frozen SETTLED.
        Returns how many rows were healed.
        """
        try:
            with self._lock:
                con = self._connect()
                cur = con.execute(
                    "UPDATE engine_windows SET status='SETTLED' "
                    "WHERE settled_outcome IS NOT NULL AND status != 'SETTLED' "
                    "AND window_end < ? AND id NOT IN "
                    "(SELECT window_id FROM engine_positions)",
                    (time.time(),))
                con.commit()
                return int(cur.rowcount or 0)
        except Exception:                    # noqa: BLE001 — advisory repair
            _repair_logger.exception("verdict re-freeze failed")
            return 0

    def _slug_metadata_row(self, window_id: str, now: float) -> Dict[str, Any]:
        """Real metadata derivable from a slug-grammar window id.

        ``{asset}-updown-{tf}-{epoch}`` yields asset, timeframe and the exact
        window start/end — enough for discovery to enrich later and for the
        lifecycle to keep running normally. Junk epochs (e.g. ``-100``,
        ended decades ago) yield an empty metadata row: they are never
        treated as live windows.
        """
        from polymarket_fetcher.shortwindow import SLUG_RE, TF_SECONDS, \
            _SECONDS_TF, plausible_slug_epoch

        row: Dict[str, Any] = {"id": str(window_id), "updated_at": now}
        match = SLUG_RE.match(str(window_id or ""))
        if match is None:
            return row
        asset, tf_str, epoch = match.group(1), match.group(2), int(
            match.group(3))
        tf_seconds = TF_SECONDS.get(tf_str)
        if tf_seconds is None or not plausible_slug_epoch(epoch, tf_seconds,
                                                          now=now):
            return row
        row.update({
            "asset": asset.upper(),
            "timeframe": _SECONDS_TF.get(tf_seconds),
            "window_start": float(epoch),
            "window_end": float(epoch + tf_seconds) if tf_seconds else None,
            "strike": None,
            "status": "ACTIVE",
        })
        return row

    def _is_live_orphan_window(self, window_id: str, now: float) -> bool:
        """True when an orphan window id could still be traded/settled live.

        Slug-grammar ids encode their epoch: ``epoch + timeframe + grace``
        bounds how long a legitimate live process could still hold positions
        on that window (trading until endDate, then settling within the
        documented 120 s grace). Anything older than that is historical
        damage; anything younger must never be purged. Junk epochs (window
        ended implausibly long ago, e.g. ``...-100``) are never live.
        """
        from polymarket_fetcher.shortwindow import SLUG_RE, TF_SECONDS, \
            plausible_slug_epoch

        match = SLUG_RE.match(str(window_id or ""))
        if match is None:
            return False
        tf = TF_SECONDS.get(match.group(2))
        if tf is None:
            return False
        try:
            epoch = int(match.group(3))
        except ValueError:
            return False
        if not plausible_slug_epoch(epoch, tf, now=now):
            return False
        end = epoch + tf
        return float(now) < end + self.LIVE_ORPHAN_GRACE_S

    def _backup_before_repair(self, backup_dir: Optional[str] = None) \
            -> Optional[str]:
        """One consistent snapshot of the DB before repair surgery.

        Uses :meth:`sqlite3.Connection.backup` (not a raw file copy) so the
        snapshot includes WAL-journal content and stands alone as a valid
        database. Best-effort: a failed backup logs but never blocks the
        repair (the WARN trail still documents it).
        """
        try:
            directory = os.path.abspath(backup_dir or "/tmp")
            os.makedirs(directory, exist_ok=True)
            base = os.path.basename(self.db_path)
            path = os.path.join(
                directory, f"{base}.prerpare-backup.{int(time.time())}")
            src = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True,
                                  timeout=BUSY_TIMEOUT_MS / 1000.0)
            try:
                dst = sqlite3.connect(path)
                try:
                    src.backup(dst)
                finally:
                    dst.close()
            finally:
                src.close()
            return path
        except Exception:                    # noqa: BLE001 — best-effort
            from engine.storage import _repair_logger
            _repair_logger.exception(
                "pre-repair DB backup failed (continuing anyway)")
            return None

    # -- boot recovery -------------------------------------------------------------

    def boot_recovery(self, deposit_key: str = "boot",
                      backup_dir: Optional[str] = None,
                      component: Optional[str] = None):
        """Rebuild a live broker from persisted engine_* state.

        Returns ``{"broker", "deposited", "cash", "realized_pnl",
        "peak_equity", "positions", "open_orders"}``. The broker is built
        with **explicit** cash/deposited kwargs so PaperBroker never consults
        its class-level ``_seed_cache`` (two brokers in one process stay
        independent); an empty database seeds the configured deposit once.

        Single-owner discipline (VAL-ENG-020 round-2 fix): pass *component*
        (e.g. ``"app"`` / ``"engine-cli"``) to declare this process an engine
        WRITER — boot then refuses (OwnershipError) while a live foreign
        owner row exists on the DB. Omitting *component* keeps bare-boot
        behavior for tests/tools (validation-only; never claims ownership).

        Ledger repair (VAL-ENG-020 round-1 fix): before any broker is built,
        orphan ``engine_positions`` rows are healed via
        :meth:`repair_orphan_positions` (minimal SETTLED/DOWN window backfill
        + position purge + WARN tape event + one pre-repair DB backup under
        *backup_dir*, default ``/tmp``). The residual fold inside that repair
        runs only under exclusive ownership (round-2 gate). The repair is
        idempotent and runs ahead of recovery so the returned broker's ledger
        identity

            cash == deposited + realized_pnl − Σ(shares × avg_price_cents/100)

        holds to <1e-6 on every boot.
        """
        self.ensure_schema()
        if component is not None and _ownership_enabled() \
                and self._classification() != "ours":
            from engine import ownership as _ow
            # Throws OwnershipError beside a live foreign owner; when THIS
            # process already holds the DB (runtime claimed at start()) the
            # claim is simply left untouched — never re-acquired, so no
            # second guard can release the shared row later.
            _ow.acquire_ownership(component=str(component),
                                  db_path=self.db_path)
        repair = self.repair_orphan_positions(backup_dir=backup_dir)
        self._freeze_junk_epoch_rows()
        state = self.load_broker_state()
        cash = state["cash"]
        recovered_wins, recovered_losses = self.wins_losses_from_settlements()
        if not self.query("SELECT 1 FROM engine_cash WHERE id=1"):
            deposited = self.ensure_deposit(deposit_key=deposit_key)
            cash = {"deposited": deposited, "cash": deposited,
                    "realized_pnl": 0.0, "peak_equity": None}
        else:
            cash["deposited"] = self.ensure_deposit(deposit_key=deposit_key)

        from engine.execution import PaperBroker

        broker = PaperBroker(
            cash=cash["cash"],                       # explicit: bypass seed
            deposit_key=deposit_key,
        )
        settled_ids = set(self.settled_window_ids())
        reconciled = 0
        with broker._lock:
            broker.deposited = float(cash["deposited"])
            broker.realized_pnl = float(cash["realized_pnl"])
            for (wid, side), pos in state["positions"].items():
                broker.positions[(wid, side)] = dict(pos)
            next_oid = 0
            for row in state["orders"]:
                order = PaperBroker._restore_order(broker, row)
                # Zombie reconciliation (VAL-CROSS-106b live defect): a crash
                # between order placement and the settlement flush can leave
                # OPEN rows on windows that are already SETTLED. Restoring
                # them verbatim resurrects unfillable zombies that pollute
                # /api/engine/orders, the ribbon IN FLIGHT counts and every
                # later boot. Flip them CANCELLED here (memory + persisted).
                if order.status == "OPEN" and \
                        str(order.window_id) in settled_ids:
                    order.status = "CANCELLED"
                    reconciled += 1
                broker.orders.append(order)
                try:
                    next_oid = max(next_oid, int(str(row["id"]).lstrip("o")))
                except ValueError:
                    pass
            broker._oid = max(next_oid, getattr(broker, "_oid", 0))
            for wid in settled_ids:
                broker._settled_windows.add(wid)
        if reconciled:
            try:
                self.save_broker_snapshot(broker)
                _repair_logger.warning(
                    "boot recovery: reconciled %d zombie OPEN order(s) on "
                    "already-settled windows to CANCELLED", reconciled)
            except Exception:             # noqa: BLE001 — advisory only
                _repair_logger.exception(
                    "boot recovery: zombie-order persistence failed")

        peak = cash.get("peak_equity")
        return {
            "broker": broker,
            "deposited": float(cash["deposited"]),
            "cash": float(cash["cash"]),
            "realized_pnl": float(cash["realized_pnl"]),
            "peak_equity": float(peak) if peak is not None else None,
            "positions": dict(state["positions"]),
            "open_orders": [o for o in broker.orders if o.status == "OPEN"],
            # lifetime W/L re-derived from persisted SETTLE rows so the
            # wallet win-rate survives restarts (terminal-ui milestone).
            "wins": int(recovered_wins),
            "losses": int(recovered_losses),
            "repair": repair,
        }

    def _freeze_junk_epoch_rows(self) -> int:
        """Deterministically freeze legacy junk-epoch ``engine_windows`` rows.

        Before the discovery-side plausibility guard existed, the tag sweep
        could write rows like ``btc-updown-5m-100`` (slug-grammar-valid,
        1970-era epoch, NULL window bounds). They carry no orders, fills or
        positions (the parser rejected them before any trade logic ran) and
        no real metadata exists for them, so the deterministic repair is to
        mark them SETTLED/DOWN — the identity-restoring verdict used for
        every historical backfill — which keeps them out of every
        non-SETTLED query and out of live state forever. Idempotent.
        """
        from polymarket_fetcher.shortwindow import SLUG_RE, TF_SECONDS, \
            plausible_slug_epoch

        now = time.time()
        junk_ids: List[str] = []
        for row in self.query(
                "SELECT id FROM engine_windows WHERE status != 'SETTLED'"):
            # Only slug-grammar rows can be junk-EPOCH rows; non-slug ids
            # (synthetic/legacy identifiers) are never touched here.
            match = SLUG_RE.match(str(row["id"] or ""))
            if match is None:
                continue
            if plausible_slug_epoch(int(match.group(3)),
                                    TF_SECONDS[match.group(2)], now=now):
                continue
            junk_ids.append(str(row["id"]))
        for wid in junk_ids:
            self.upsert_window({"id": wid, "status": "SETTLED",
                                "settled_outcome": "DOWN",
                                "updated_at": now})
            try:
                with self._lock:
                    con = self._connect()
                    con.execute(
                        "INSERT INTO engine_tape (ts, kind, symbol, "
                        "window_id, text, meta_json) VALUES (?,?,?,?,?,?)",
                        (now, "WARN", None, wid,
                         "WINDOW REPAIR: legacy junk-epoch window row frozen "
                         "SETTLED/DOWN (implausible slug epoch, never a real "
                         "tradable window)",
                         json.dumps({"repair": True, "junk_epoch": True},
                                    sort_keys=True)))
                    con.commit()
            except Exception:            # noqa: BLE001 — WARN is advisory
                pass
        if junk_ids:
            _repair_logger.warning(
                "window repair: froze %d legacy junk-epoch row(s): %s",
                len(junk_ids), ", ".join(junk_ids))
        return len(junk_ids)

    def settled_window_ids(self) -> List[str]:
        return [r["id"] for r in self.query(
            "SELECT id FROM engine_windows WHERE status='SETTLED'")]

    def wins_losses_from_settlements(self) -> Tuple[int, int]:
        """Derive (wins, losses) from persisted SETTLE evidence.

        A settlement WON when its ``credited_usd`` tape meta is > 0 (winning
        shares redeemed at $1.00); credited 0.0 with a position means the
        held paper expired worthless. SETTLE rows lacking parsable credit
        metadata are skipped rather than guessed. Used by boot recovery to
        re-seed the wallet's win-rate counters across restarts.
        """
        wins = losses = 0
        try:
            rows = self.query(
                "SELECT window_id, meta_json FROM engine_tape "
                "WHERE kind='SETTLE' ORDER BY id ASC")
        except Exception:                     # noqa: BLE001 — degraded DB
            return 0, 0
        # Duplicate-immune classification (VAL-CROSS-103): a settlement
        # decision is per WINDOW, not per tape row. Historic rows contain
        # racy duplicates (a losing $0 row beside the real credited row), so
        # each distinct window is classified once by its strongest observed
        # evidence: any credited_usd > 0 row ⇒ win, else loss.
        best_credit: Dict[str, float] = {}
        has_position: Dict[str, Optional[bool]] = {}
        for row in rows:
            wid = str(row["window_id"] or "")
            raw = row["meta_json"]
            if not wid or not raw:
                continue
            try:
                meta = json.loads(raw)
                credited = float((meta or {}).get("credited_usd") or 0.0)
            except (TypeError, ValueError):
                continue                      # unparsable meta → skip
            if credited > best_credit.get(wid, float("-inf")):
                best_credit[wid] = credited
            hp = (meta or {}).get("had_position") if isinstance(meta, dict) else None
            if hp is True:
                has_position[wid] = True
            elif wid not in has_position and hp is False:
                has_position[wid] = False
        for wid, credited in best_credit.items():
            if credited > 0.0:
                wins += 1
            elif has_position.get(wid) is False:
                continue  # flat zero-share window expiry is neither win nor loss
            else:
                losses += 1
        return wins, losses


# ---------------------------------------------------------------------------
# module-level convenience
# ---------------------------------------------------------------------------

def ensure_deposit(db_path: str, amount: float,
                   deposit_key: str = "boot") -> float:
    """Functional form used by tests/tools: one deposit per database."""
    repo = EngineRepository(db_path)
    repo.ensure_schema()
    return repo.ensure_deposit(amount=amount, deposit_key=deposit_key)


def boot_recovery(db_path: Optional[str] = None,
                  deposit_key: str = "boot",
                  backup_dir: Optional[str] = None,
                  component: Optional[str] = None) -> Dict[str, Any]:
    """Module-level recovery entrypoint (used by app wiring / cli)."""
    return EngineRepository(db_path).boot_recovery(deposit_key=deposit_key,
                                                   backup_dir=backup_dir,
                                                   component=component)
