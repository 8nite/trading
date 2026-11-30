"""TDD spec for the round-1 user-testing fixes:

* VAL-ENG-020 ledger repair — historical settlements consumed positions and
  cash but never persisted ``engine_windows`` outcome rows, leaving orphan
  ``engine_positions`` rows that every boot re-materializes as unconsumable
  cost basis. The identity
      cash == deposited + realized_pnl − Σ(shares × avg_price_cents/100)
  is therefore durably breached on the recovered broker. The storage layer
  must repair this deterministically at boot: orphan positions (window_id
  absent from engine_windows) get a minimal backfilled window row
  (status SETTLED, settled_outcome DOWN — the identity-restoring verdict:
  no cash was ever credited, so the held side must be treated as lost),
  the basis leaves the open-positions Σcost term via realized_pnl, a WARN
  tape event is mirrored to sqlite, and the pre-repair DB is backed up.
  The repair is idempotent: a second boot must be a no-op.

* Tape mirror — PaperBroker keeps a *private* TapeLog; SettlementWorker,
  RiskManager and StrategyEngine append to the process-wide shared one, but
  only the broker's private tape reached ``engine_tape`` via
  repo.mirror_tape. All engine components must route through ONE shared
  tape consumed by the mirror so sqlite audits see SETTLE/WARN events.

Network-free throughout.
"""

import os
import shutil
import sqlite3
import time

import pytest

from engine.execution import PaperBroker
from engine.state import reset_state_for_tests
from engine.storage import EngineRepository

UP = "1111111111111111111111111111111111111111111111111111111111111111"
DOWN = "2222222222222222222222222222222222222222222222222222222222222222"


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


def _sqlite_identity(db_path):
    """(cash, deposited + realized − Σopen-position-cost) from raw rows."""
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        row = con.execute(
            "SELECT deposited, cash, realized_pnl FROM engine_cash "
            "WHERE id=1").fetchone()
        if row is None:
            return None
        cost = con.execute(
            "SELECT COALESCE(SUM(shares * avg_price_cents / 100.0), 0.0) "
            "FROM engine_positions").fetchone()[0]
        return (float(row["cash"]),
                float(row["deposited"]) + float(row["realized_pnl"])
                - float(cost))
    finally:
        con.close()


def _count(db_path, sql, params=()):
    con = sqlite3.connect(db_path)
    try:
        return con.execute(sql, params).fetchone()[0]
    finally:
        con.close()


# ---------------------------------------------------------------------------
# helpers to build damaged fixtures
# ---------------------------------------------------------------------------

def _seed_deposit(db):
    r = EngineRepository(db)
    r.ensure_schema()
    r.ensure_deposit(amount=1000.0, deposit_key="repair")
    return r


def _orphan_position(db, wid="btc-updown-5m-999600", side="UP",
                     shares=20, avg=51.0):
    """Insert an orphan engine_positions row directly (no engine_windows row).

    Default id uses a long-past slug epoch (999600 + 300s ≪ now) so it
    classifies as historical damage under the repair's live/race rule.
    """
    r = EngineRepository(db)
    r.ensure_schema()
    with r._lock:
        con = r._connect()
        con.execute(
            "INSERT OR REPLACE INTO engine_positions "
            "(window_id, side, shares, avg_price_cents) VALUES (?,?,?,?)",
            (wid, side, shares, avg))
        con.commit()
    return r


def _damaged_ledger_cash(db, deposited=1000.0, cash=897.90,
                         realized=-102.10):
    """Cash scalars of a settlement that consumed positions/cash without an
    outcome row: basis left via realized_pnl and cash reduced by the same
    amount (identity-neutral damage that orphan rows then break)."""
    r = EngineRepository(db)
    r.upsert_cash(deposited=deposited, cash=cash, realized_pnl=realized)
    return r


# ---------------------------------------------------------------------------
# orphan detection + minimal window backfill + WARN event
# ---------------------------------------------------------------------------

class TestOrphanDetectionAndBackfill:
    def test_detect_reports_orphans_with_basis(self, tmp_path):
        db = str(tmp_path / "engine.db")
        _seed_deposit(db)
        _orphan_position(db, "w-a", "UP", shares=20, avg=51.0)
        _orphan_position(db, "w-b", "DOWN", shares=5, avg=40.0)
        # a healthy position with a real window row must not be flagged
        r = EngineRepository(db)
        r.upsert_window({"id": "w-live", "asset": "BTC", "timeframe": "5m",
                         "window_start": 1.0, "window_end": 300.0,
                         "strike": None, "status": "ACTIVE",
                         "up_token": UP, "down_token": DOWN})
        _orphan_position(db, "w-live", "UP", shares=5, avg=50.0)

        report = EngineRepository(db).detect_orphan_positions()

        assert {wid for wid, *_ in report} == {"w-a", "w-b"}
        assert report[0][1] == pytest.approx(20 * 51.0 / 100.0)

    def test_repair_backfills_settled_window_rows_and_deletes_orphan_pos(
            self, tmp_path):
        db = str(tmp_path / "engine.db")
        _seed_deposit(db)
        _orphan_position(db, "w-a", "UP", shares=20, avg=51.0)
        _orphan_position(db, "w-a", "DOWN", shares=5, avg=49.0)
        _orphan_position(db, "w-b", "DOWN", shares=15, avg=60.0)

        repaired = EngineRepository(db).repair_orphan_positions()

        assert sorted(repaired["windows"]) == ["w-a", "w-b"]
        assert _count(db, "SELECT COUNT(*) FROM engine_positions") == 0
        rows = EngineRepository(db).query(
            "SELECT id, status, settled_outcome FROM engine_windows "
            "WHERE id IN ('w-a','w-b') ORDER BY id")
        assert [(r["id"], r["status"], r["settled_outcome"]) for r in rows] == [
            ("w-a", "SETTLED", "DOWN"),
            ("w-b", "SETTLED", "DOWN"),
        ]

    def test_repair_emits_warn_tape_event_per_window(self, tmp_path):
        db = str(tmp_path / "engine.db")
        _seed_deposit(db)
        _orphan_position(db, "w-a", "UP", shares=20, avg=51.0)
        _orphan_position(db, "w-b", "DOWN", shares=15, avg=60.0)

        EngineRepository(db).repair_orphan_positions(tape=None)

        kinds = [r["kind"] for r in
                 EngineRepository(db).tape_rows(limit=50)]
        assert kinds.count("WARN") >= 2
        texts = " ".join(r["text"] for r in
                         EngineRepository(db).tape_rows(limit=50)
                         if r["kind"] == "WARN")
        assert "w-a" in texts and "w-b" in texts

    def test_repair_passes_through_injected_tape(self, tmp_path):
        from engine.tape import TapeLog
        db = str(tmp_path / "engine.db")
        _seed_deposit(db)
        _orphan_position(db, "btc-updown-5m-999601", "UP", shares=20,
                         avg=51.0)
        tape = TapeLog(shared=False)
        EngineRepository(db).repair_orphan_positions(tape=tape)
        kinds = {e["kind"] for e in tape.snapshot()}
        assert "WARN" in kinds

    def test_live_race_orphan_is_kept_not_purged(self, tmp_path):
        """A slug-grammar orphan whose epoch is still current/recent must be
        backfilled with real metadata and KEPT — purging it would break the
        identity by exactly its basis while a live process still holds it."""
        from polymarket_fetcher.shortwindow import window_epoch
        live_epoch = window_epoch(time.time(), 300)   # current 5m window
        wid = f"btc-updown-5m-{live_epoch}"

        db = str(tmp_path / "engine.db")
        _seed_deposit(db)
        _orphan_position(db, wid, "UP", shares=5, avg=37.0)

        repaired = EngineRepository(db).repair_orphan_positions()

        assert repaired["windows"] == []          # nothing purged
        assert _count(db, "SELECT COUNT(*) FROM engine_positions "
                          f"WHERE window_id='{wid}'") == 1   # kept intact
        row = EngineRepository(db).get_window(wid)
        assert row is not None
        assert row["asset"] == "BTC"              # real slug metadata
        assert row["timeframe"] == "5m"
        assert row["status"] != "SETTLED"         # still tradeable lifecycle

    def test_no_orphans_is_a_clean_noop(self, tmp_path):
        db = str(tmp_path / "engine.db")
        _seed_deposit(db)
        r = EngineRepository(db)
        r.upsert_window({"id": "w-ok", "asset": "BTC", "timeframe": "5m",
                         "window_start": 1.0, "window_end": 300.0,
                         "strike": None, "status": "ACTIVE"})
        _orphan_position(db, "w-ok", "UP", shares=5, avg=50.0)

        report = r.detect_orphan_positions()
        assert report == []
        repaired = r.repair_orphan_positions()
        assert repaired["windows"] == []
        assert repaired["basis_removed"] == 0.0
        # the healthy position's basis is consistent with its cash, so no
        # reconciliation fires (deposited 1000 = cash 950 + basis 50)
        assert _count(db, "SELECT COUNT(*) FROM engine_positions") == 1


# ---------------------------------------------------------------------------
# identity restoration + durability + idempotence + backup
# ---------------------------------------------------------------------------

class TestRepairRestoresIdentityDurably:
    def test_boot_recovery_after_repair_holds_identity(self, tmp_path):
        """The regression core: a damaged DB → boot_recovery() must hand back
        a broker whose ledger identity holds exactly (< 1e-6)."""
        db = str(tmp_path / "engine.db")
        _seed_deposit(db)
        _orphan_position(db, "w-a", "UP", shares=20, avg=51.0)
        _orphan_position(db, "w-a", "DOWN", shares=5, avg=49.0)
        _damaged_ledger_cash(db)   # consumed basis already in realized

        rec = EngineRepository(db).boot_recovery(deposit_key="repair")
        rb = rec["broker"]

        assert rb.ledger_invariant_error() < 1e-6
        assert rb.positions_snapshot() == {}
        # and the persisted scalars were healed too
        stored = _sqlite_identity(db)
        assert stored is not None
        assert abs(stored[0] - stored[1]) < 1e-6
        # the orphan windows are frozen so they can never trade again
        assert "w-a" in rb.settled_windows()

    def test_second_boot_is_a_noop_idempotent(self, tmp_path):
        db = str(tmp_path / "engine.db")
        _seed_deposit(db)
        _orphan_position(db, "btc-updown-5m-999600", "UP", shares=20,
                         avg=51.0)
        _damaged_ledger_cash(db)

        first = EngineRepository(db).boot_recovery(deposit_key="repair",
                                                   backup_dir=str(tmp_path))
        second = EngineRepository(db).boot_recovery(deposit_key="repair")

        assert first["broker"].ledger_invariant_error() < 1e-6
        assert second["broker"].ledger_invariant_error() < 1e-6
        assert second["positions"] == {}
        warn_count = _count(
            db, "SELECT COUNT(*) FROM engine_tape WHERE kind='WARN'")
        assert warn_count == 1          # no duplicate repair warnings

    def test_irreducible_residual_reconciled_once(self, tmp_path):
        """A breach with no surviving record to explain it (pre-session
        damage) is booked into realized_pnl exactly once, with an audit WARN;
        afterwards the identity holds to <1e-6 and further boots are no-ops."""
        db = str(tmp_path / "engine.db")
        _seed_deposit(db)
        # deposited 1000, cash 1032.97, realized 0, no positions: +$32.97
        # out of nowhere — the round-1 failure shape.
        _damaged_ledger_cash(db, deposited=1000.0, cash=1032.97,
                             realized=0.0)

        rec = EngineRepository(db).boot_recovery(deposit_key="repair")
        rb = rec["broker"]
        assert rb.ledger_invariant_error() < 1e-6
        assert rec["repair"]["reconciliation"] == pytest.approx(32.97)
        stored = _sqlite_identity(db)
        assert abs(stored[0] - stored[1]) < 1e-6
        warns = _count(db, "SELECT COUNT(*) FROM engine_tape "
                           "WHERE kind='WARN' AND text LIKE '%reconciled%'")
        assert warns == 1

        again = EngineRepository(db).boot_recovery(deposit_key="repair")
        assert again["broker"].ledger_invariant_error() < 1e-6
        assert again["repair"]["reconciliation"] is None   # idempotent

    def test_identity_survives_full_round_trip_after_repair(self, tmp_path):
        db = str(tmp_path / "engine.db")
        _seed_deposit(db)
        _orphan_position(db, "w-a", "UP", shares=20, avg=51.0)
        _damaged_ledger_cash(db)

        rec1 = EngineRepository(db).boot_recovery(deposit_key="repair")
        rb = rec1["broker"]
        # live trading continues on a healthy window after repair
        r2 = EngineRepository(db)
        r2.upsert_window({"id": "w-live", "asset": "BTC", "timeframe": "5m",
                          "window_start": 1.0, "window_end": 300.0,
                          "strike": None, "status": "ACTIVE",
                          "up_token": UP, "down_token": DOWN})
        rb.submit = rb.submit  # noqa: PLW0127 — clarity no-op
        rb._quote_provider = lambda tok: {"best_bid": 46, "best_ask": 52}
        rb.submit("w-live", UP, "BUY", 52, 10, kind="TAKER", ts=5.0)
        assert rb.ledger_invariant_error() < 1e-6
        r2.save_broker_snapshot(rb)
        rec2 = r2.boot_recovery(deposit_key="repair")

        assert rec2["broker"].ledger_invariant_error() < 1e-6
        # durable: the deliberate $5.20 trade moves cash by cost + taker fee
        from engine.execution import taker_fee_usd
        trade_fee = taker_fee_usd(52, 10)
        assert rec2["cash"] == pytest.approx(rec1["cash"] - 5.20 - trade_fee)
        assert rec2["realized_pnl"] == pytest.approx(
            rec1["realized_pnl"] - trade_fee)
        assert rec2["positions"] == {("w-live", "UP"): {
            "shares": 10, "avg_price_cents": 52.0}}

    def test_pre_repair_db_backup_created_once(self, tmp_path):
        db = str(tmp_path / "engine.db")
        backup_dir = str(tmp_path / "backups")
        _seed_deposit(db)
        _orphan_position(db, "w-a", "UP", shares=20, avg=51.0)
        _damaged_ledger_cash(db)

        r = EngineRepository(db)
        r.boot_recovery(deposit_key="repair", backup_dir=backup_dir)
        r.close()                       # flush WAL sidecars into the main file
        backups = [f for f in os.listdir(backup_dir)
                   if f.startswith("engine.db.prerpare-backup.")]
        assert len(backups) == 1
        backup_path = os.path.join(backup_dir, backups[0])
        assert _count(backup_path, "SELECT COUNT(*) FROM engine_positions") \
            == 1                        # snapshot taken before deletion
        assert os.path.getsize(backup_path) > 0

        # a second boot must NOT stack another backup copy
        EngineRepository(db).boot_recovery(deposit_key="repair",
                                           backup_dir=backup_dir)
        backups2 = [f for f in os.listdir(backup_dir)
                    if f.startswith("engine.db.prerpare-backup.")]
        assert len(backups2) == 1

    def test_healthy_db_never_backed_up_nor_warned(self, tmp_path):
        db = str(tmp_path / "engine.db")
        backup_dir = str(tmp_path / "backups")
        os.makedirs(backup_dir, exist_ok=True)
        _seed_deposit(db)
        r = EngineRepository(db)
        r.boot_recovery(deposit_key="repair", backup_dir=backup_dir)

        assert _count(db, "SELECT COUNT(*) FROM engine_tape "
                          "WHERE kind='WARN' AND text LIKE '%repair%'") == 0
        backups = [f for f in os.listdir(backup_dir)
                   if ".prerpare-backup." in f]
        assert backups == []


# ---------------------------------------------------------------------------
# tape mirror: one shared log consumed by the mirror
# ---------------------------------------------------------------------------

class TestTapeMirrorSharedLog:
    def _repo(self, tmp_path):
        db = str(tmp_path / "engine.db")
        r = EngineRepository(db)
        r.ensure_schema()
        return r, db

    def test_shared_log_events_reach_engine_tape(self, tmp_path):
        """A synthetic SETTLE appended to the process-wide shared tape must
        appear in the engine_tape table after mirroring."""
        from engine.tape import TapeLog
        r, db = self._repo(tmp_path)
        shared = TapeLog()                       # process-wide instance
        shared.append({"ts": 1234.5, "kind": "SETTLE", "symbol": "BTC-5m",
                       "window_id": "btc-updown-5m-x", "text": "SETTLED x",
                       "meta": {"outcome": "UP"}})
        n = r.mirror_tape(shared)
        assert n >= 1
        rows = r.tape_rows(limit=10)
        settles = [row for row in rows if row["kind"] == "SETTLE"]
        assert any("btc-updown-5m-x" in (row.get("window_id") or "")
                   for row in settles)

    def test_broker_private_and_engine_tapes_merge_into_one_stream(
            self, tmp_path):
        """Both producers land in the SAME backing buffer, so a single
        mirror pass persists QUOTE (broker-private producer) and SETTLE
        (settlement worker producer) without double-counting."""
        from engine.tape import TapeLog
        r, db = self._repo(tmp_path)

        broker = PaperBroker(cash=500.0, quote_provider=quotes,
                             window_lookup=lookup, deposit_key="tapemix")
        settlement_tape = TapeLog()              # same shared instance
        settlement_tape.append({"ts": 2000.0, "kind": "SETTLE",
                                "symbol": "BTC-5m", "window_id": "wx",
                                "text": "SETTLED wx outcome=UP",
                                "meta": {"outcome": "UP"}})
        broker.submit("wx", UP, "BUY", 50, 5, kind="MAKER", ts=2001.0)

        n1 = r.mirror_tape(broker.tape)
        n2 = r.mirror_tape(settlement_tape)
        total = _count(db, "SELECT COUNT(*) FROM engine_tape")
        assert n1 >= 1 and n2 == 0               # second pass: nothing new
        kinds = {row["kind"] for row in r.tape_rows(limit=50)}
        assert {"QUOTE", "SETTLE"} <= kinds
        assert total == n1                       # no duplicates

    def test_broker_default_tape_is_now_the_shared_one(self):
        """The fix itself: PaperBroker must publish into the process-wide
        shared tape (execution.py previously used shared=False), so every
        engine component's events share one stream."""
        from engine.tape import TapeLog
        b1 = PaperBroker(cash=100.0, quote_provider=quotes,
                         window_lookup=lookup, deposit_key="sharedcheck")
        shared_before = TapeLog().latest_id()
        b1.submit("wz", UP, "BUY", 50, 5, kind="MAKER", ts=1.0)
        assert TapeLog().latest_id() > shared_before
        assert b1.tape.snapshot(kinds=["QUOTE"])

    def test_live_settlement_produces_engine_tape_settle_row(self, tmp_path):
        """End-to-end: a synthetic settle through the production worker path
        lands a SETTLE row in sqlite (the gC audit gap)."""
        from engine.settlement import SettlementWorker
        from polymarket_fetcher.spotfeed import SpotFeed
        r, db = self._repo(tmp_path)

        feed = SpotFeed(stale_after=1e9)
        for ts, px in ((999_600, 100.0), (999_850, 105.0)):
            feed.record_tick("BTC", px, ts, source="test")
        broker = PaperBroker(cash=500.0, quote_provider=quotes,
                             window_lookup=lookup, deposit_key="live-settle")
        rec = {"id": "btc-updown-5m-999600", "asset": "BTC",
               "timeframe": "5m", "window_start": 999_600.0,
               "window_end": 999_900.0, "up_token": UP, "down_token": DOWN,
               "strike": None, "twap_lookback_seconds": 60,
               "status": "EXPIRING", "settled_outcome": None}

        class _Reg:
            def get_window(self, wid):
                return dict(rec)

            def set_window_settled(self, wid, outcome, now=None):
                rec["status"] = "SETTLED"
                rec["settled_outcome"] = outcome

            def items(self):
                return [("btc-updown-5m-999600", dict(rec))]

        worker = SettlementWorker(registry=_Reg(), spot_feed=feed,
                                  broker=broker)
        outcome = worker.scan_once(now=999_905.0)
        assert outcome in ("UP", "DOWN")

        r.mirror_tape(broker.tape)
        rows = r.tape_rows(limit=50)
        assert any(row["kind"] == "SETTLE" for row in rows), \
            f"no SETTLE row in engine_tape: {[row['kind'] for row in rows]}"

    def test_scan_settles_expired_window_absent_from_live_rotation(
            self, tmp_path):
        """Discovery only probes current+previous epochs, so an expired window
        disappears from a live registry's rotation while its verdict is still
        owed (observed live: stale ACTIVE rows + unconsumed positions across
        repeated --once runs). scan_once must consult get_window for expired
        ids it knows from state/storage — not just the item() rotation."""
        from engine.settlement import SettlementWorker
        from polymarket_fetcher.spotfeed import SpotFeed

        expired_id = "btc-updown-5m-999600"
        rec = {"id": expired_id, "asset": "BTC", "timeframe": "5m",
               "window_start": 999_600, "window_end": 999_900,
               "strike": None, "up_token": UP, "down_token": DOWN,
               "twap_lookback_seconds": 60, "status": "EXPIRING",
               "settled_outcome": None}

        class _Registry:
            """Live rotation already dropped the window; get_window remembers."""

            def __init__(self):
                self.windows = {}

            def get_window(self, wid):
                return dict(rec) if wid == expired_id else None

            def set_window_settled(self, wid, outcome, now=None):
                rec["status"] = "SETTLED"
                rec["settled_outcome"] = outcome
                self.windows[wid] = rec

            def items(self):
                return []          # the expired window is NOT in the rotation

        feed = SpotFeed(stale_after=1e9)
        feed.record_tick("BTC", 105.0, 999_850.0, source="test")
        b = PaperBroker(cash=500.0, quote_provider=quotes,
                        window_lookup=lookup, deposit_key="rot-settle")
        b.submit(expired_id, UP, "BUY", 52, 5, kind="TAKER", ts=1.0)
        pre_cash = b.cash

        from engine.state import get_state
        state = get_state()
        state.upsert_window(dict(rec))     # mirror knows the expired window
        worker = SettlementWorker(registry=_Registry(), spot_feed=feed,
                                  broker=b, state=state)
        got = worker.scan_once(now=1_000_010.0)

        assert got in ("UP", "DOWN"), \
            "expired window known to the registry must settle even when it " \
            "is absent from the registry's live rotation"
        assert ("btc-updown-5m-999600", "UP") not in b.positions
        assert b.cash > pre_cash or got == "DOWN"   # winners credited / loss consumed
        assert b.settled_windows() >= {expired_id}
