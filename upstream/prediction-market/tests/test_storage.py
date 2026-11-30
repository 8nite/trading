"""TDD spec for engine/storage.py EngineRepository (architecture §2.4,
VAL-ENG-019 / VAL-ENG-020 storage layer).

Pinned contracts:

* schema      — eight engine_* tables per §2.4 (engine_windows,
                engine_orders, engine_fills, engine_positions, engine_cash,
                engine_tape, engine_equity, engine_live_fills);
                legacy tables untouched;
* durability  — WAL journal mode + busy_timeout 5000 ms are database-wide
                properties set on first connect and visible to any other
                connection (api.py's legacy readers included);
* idempotency — every write path is INSERT OR REPLACE keyed naturally:
                upserting a row twice leaves one row with the new values;
* REAL basis  — engine_positions.avg_price_cents is REAL; an int-cast here
                breaks the VAL-ENG-020 ledger identity;
* round-trip  — save_broker_snapshot → load_broker_state reproduces orders
                (incl. OPEN), fills, positions (float avg), ledger scalars;
* tape/equity — append-only mirrors of the in-memory tape and equity curve,
                meta preserved as JSON;
* isolation   — legacy tables keep their rows and schemas after engine
                writes; dropping an engine table never touches them.

Network-free: a temp DB path is injected via ENGINE_DB_PATH monkeypatching.
"""

import sqlite3
import time as _time

import pytest

from engine.config import config
from engine.execution import PaperBroker
from engine.state import reset_state_for_tests
from engine.storage import (
    ENGINE_TABLES,
    EngineRepository,
    ensure_deposit,
)
from engine.tape import TapeLog

UP = "1111111111111111111111111111111111111111111111111111111111111111"
DOWN = "2222222222222222222222222222222222222222222222222222222222222222"
LEGACY_TABLES = ("markets", "outcomes", "market_history", "predictions")


@pytest.fixture(autouse=True)
def _clean_state(tmp_path, monkeypatch):
    monkeypatch.setenv("ENGINE_DB_PATH", str(tmp_path / "engine.db"))
    config.ENGINE_DB_PATH = str(tmp_path / "engine.db")
    reset_state_for_tests()
    yield
    reset_state_for_tests()


def repo(tmp_path) -> EngineRepository:
    return EngineRepository(str(tmp_path / "engine.db"))


def seeded_broker() -> PaperBroker:
    """Broker with deterministic quotes + window metadata (network-free).

    o1: resting MAKER BUY 10@50 (stays OPEN); o2: TAKER BUY 5 DOWN@52
    (fills immediately, creating the position used by round-trip checks).
    """
    b = PaperBroker(
        cash=1000.0,
        quote_provider=lambda tok: {"best_bid": 46, "best_ask": 52},
        window_lookup=lambda wid: {"up_token": UP, "down_token": DOWN},
        deposit_key="storage-test",
    )
    b.submit("w1", UP, "BUY", 50, 10, kind="MAKER", ts=100.0)
    b.submit("w1", DOWN, "BUY", 52, 5, kind="TAKER", ts=101.0)
    return b


# ---------------------------------------------------------------------------
# schema / durability
# ---------------------------------------------------------------------------

class TestSchemaAndDurability:
    def test_creates_engine_tables(self, tmp_path):
        r = repo(tmp_path)
        r.ensure_schema()
        names = {row["name"] for row in r.query(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        expected = {
            "engine_windows", "engine_orders", "engine_fills",
            "engine_positions", "engine_cash", "engine_tape",
            "engine_equity", "engine_live_fills",
            "live_window_slots", "live_meta",  # Gate 5 auto-pilot
            "live_window_cooldown",  # per-window failure backoff
            "engine_mirror_fills",  # paper-mirror-live shadow lane
            "engine_advisor_artifacts",  # immutable MiroFish forecasts
        }
        assert expected <= names
        assert not (names - expected - set(LEGACY_TABLES)
                    - {"sqlite_sequence"})

    def test_wal_mode_and_busy_timeout_persist_database_wide(self, tmp_path):
        r = repo(tmp_path)
        r.ensure_schema()
        # any fresh connection (e.g. api.py's legacy reader) sees both.
        probe = sqlite3.connect(str(tmp_path / "engine.db"))
        try:
            mode = probe.execute("PRAGMA journal_mode").fetchone()[0]
            timeout = probe.execute("PRAGMA busy_timeout").fetchone()[0]
        finally:
            probe.close()
        assert str(mode).lower() == "wal"
        assert int(timeout) == 5000

    def test_legacy_tables_untouched_by_engine_writes(self, tmp_path):
        r = repo(tmp_path)
        con = sqlite3.connect(str(tmp_path / "engine.db"))
        con.execute("CREATE TABLE IF NOT EXISTS markets "
                    "(id TEXT PRIMARY KEY, question TEXT)")
        con.execute("INSERT OR REPLACE INTO markets (id, question) "
                    "VALUES ('m1', 'legacy?')")
        con.commit()
        con.close()

        r.ensure_schema()
        b = seeded_broker()
        r.save_broker_snapshot(b)

        check = sqlite3.connect(str(tmp_path / "engine.db"))
        check.row_factory = sqlite3.Row
        try:
            rows = [dict(x) for x in check.execute(
                "SELECT * FROM markets").fetchall()]
            cols = [c[1] for c in
                    check.execute("PRAGMA table_info(markets)").fetchall()]
        finally:
            check.close()
        assert rows == [{"id": "m1", "question": "legacy?"}]
        assert cols == ["id", "question"]

    def test_engine_tables_are_isolated_from_legacy(self, tmp_path):
        """Engine writes must be scoped to engine_* tables only."""
        r = repo(tmp_path)
        r.ensure_schema()
        assert ENGINE_TABLES == {
            "engine_windows", "engine_orders", "engine_fills",
            "engine_positions", "engine_cash", "engine_tape",
            "engine_equity", "engine_live_fills",
            "engine_mirror_fills",
            "engine_advisor_artifacts",
        }


# ---------------------------------------------------------------------------
# idempotent upserts
# ---------------------------------------------------------------------------

class TestIdempotency:
    def test_upsert_window_twice_single_row_updated(self, tmp_path):
        r = repo(tmp_path)
        r.upsert_window({"id": "w1", "asset": "BTC", "timeframe": "5m",
                         "window_start": 1, "window_end": 300,
                         "strike": None, "status": "ACTIVE",
                         "up_token": UP, "down_token": DOWN,
                         "condition_id": "0xc1", "question": "q?"})
        rec = dict(r.get_window("w1") or {})
        assert rec["status"] == "ACTIVE"

        r.upsert_window({"id": "w1", "status": "SETTLED",
                         "settled_outcome": "UP"})
        rows = r.query("SELECT * FROM engine_windows WHERE id='w1'")
        assert len(rows) == 1
        merged = dict(rows[0])
        assert merged["status"] == "SETTLED"
        assert merged["settled_outcome"] == "UP"
        assert merged["asset"] == "BTC"          # untouched columns survive
        assert merged["up_token"] == UP

    def test_open_ref_survives_merge_on_write(self, tmp_path):
        r = repo(tmp_path)
        r.upsert_window({"id": "w-or", "asset": "BTC", "timeframe": "15m",
                         "window_start": 1, "window_end": 900,
                         "strike": None, "status": "ACTIVE",
                         "up_token": UP, "down_token": DOWN})
        r.upsert_window({"id": "w-or", "open_ref": 100.5,
                         "open_source": "first_tick"})
        rec = dict(r.get_window("w-or") or {})
        assert rec["open_ref"] == 100.5
        assert rec["open_source"] == "first_tick"
        r.upsert_window({"id": "w-or", "status": "SETTLED",
                         "settled_outcome": "UP"})
        rec = dict(r.get_window("w-or") or {})
        assert rec["open_ref"] == 100.5     # verdict never blanks the anchor
        assert rec["status"] == "SETTLED"

    def test_save_order_same_id_no_duplicate(self, tmp_path):
        r = repo(tmp_path)
        order = {"id": "o7", "window_id": "w1", "side": "BUY",
                 "price_cents": 48, "size": 10, "kind": "MAKER",
                 "status": "OPEN", "created_at": 100.0, "filled_at": None}
        r.save_order(order)
        r.save_order({**order, "price_cents": 49})
        rows = r.query("SELECT * FROM engine_orders WHERE id='o7'")
        assert [dict(x)["price_cents"] for x in rows] == [49]

    def test_ensure_deposit_recorded_exactly_once_per_database(self, tmp_path):
        """One lifetime deposit per database: the idempotency key is the
        existence of the engine_cash(id=1) row itself — repeat calls (new
        repository instances / restarts included) never grow ``deposited``,
        and later amounts cannot rewrite history."""
        db = str(tmp_path / "engine.db")
        d1 = ensure_deposit(db, deposit_key="boot", amount=8600.0)
        d2 = ensure_deposit(db, deposit_key="engine-cli-boot", amount=8600.0)
        d3 = ensure_deposit(db, deposit_key="boot", amount=99999.0)  # ignored
        assert (d1, d2, d3) == (8600.0, 8600.0, 8600.0)
        r = EngineRepository(db)
        rows = r.query("SELECT deposited FROM engine_cash WHERE id=1")
        assert len(rows) == 1
        assert float(rows[0]["deposited"]) == 8600.0


# ---------------------------------------------------------------------------
# broker snapshot round-trip
# ---------------------------------------------------------------------------

class TestRoundTrip:
    def test_orders_fills_positions_ledger_round_trip(self, tmp_path):
        r = repo(tmp_path)
        r.ensure_schema()
        b = seeded_broker()
        r.save_broker_snapshot(b)

        loaded = r.load_broker_state()
        open_ids = {o["id"] for o in loaded["open_orders"]}
        filled_ids = {o["id"] for o in loaded["orders"]
                      if o["status"] == "FILLED"}
        assert open_ids == {"o1"}
        assert filled_ids == {"o2"}

        kinds = {(f["side"], f["price_cents"], f["size"], f["liquidity"])
                 for f in loaded["fills"]}
        assert ("BUY", 52, 5, "TAKER") in kinds

        pos = loaded["positions"]
        assert pos[("w1", "DOWN")] == {"shares": 5,
                                       "avg_price_cents": 52.0}

        cash = loaded["cash"]
        assert cash["deposited"] == pytest.approx(1000.0)
        assert cash["cash"] == pytest.approx(b.cash)
        assert cash["realized_pnl"] == pytest.approx(b.realized_pnl)

    def test_avg_price_cents_stays_real_never_int_truncated(self, tmp_path):
        """avg_price_cents must survive as REAL — int truncation breaks
        cash == deposited + realized − Σcost (VAL-ENG-020)."""
        r = repo(tmp_path)
        r.ensure_schema()
        b = PaperBroker(cash=500.0, quote_provider=lambda t: {"best_bid": 33,
                                                              "best_ask": 34},
                        window_lookup=lambda w: {"up_token": UP,
                                                 "down_token": DOWN},
                        deposit_key="real-test")
        b.submit("wx", UP, "BUY", 34, 5, kind="TAKER", ts=1.0)   # fills @34
        b._quote_provider = lambda t: {"best_bid": 32, "best_ask": 33}
        b.submit("wx", UP, "BUY", 33, 5, kind="TAKER", ts=2.0)   # fills @33
        assert b.positions[("wx", "UP")]["avg_price_cents"] == 33.5

        r.save_broker_snapshot(b)
        stored = dict(r.query("SELECT * FROM engine_positions "
                              "WHERE window_id='wx'")[0])
        assert isinstance(stored["avg_price_cents"], float)
        assert stored["avg_price_cents"] == 33.5

        again = PaperRepositoryProbe(r)
        restored = again.load_positions()
        assert restored[("wx", "UP")]["avg_price_cents"] == 33.5

    def test_fill_vwap_price_stays_real_in_single_and_bulk_paths(self, tmp_path):
        r = repo(tmp_path)
        r.ensure_schema()
        fill = {"order_id": "o-vwap", "window_id": "wx", "side": "BUY",
                "price_cents": 51.2, "size": 5, "fee_usd": 0.01,
                "gas_usd": 0.0, "liquidity": "TAKER", "ts": 1.0}
        assert r.record_fill(fill) is True
        b = PaperBroker(cash=500.0, quote_provider=lambda t: {"best_bid": 48,
                                                              "best_ask": 52},
                        window_lookup=lambda w: {"up_token": UP,
                                                 "down_token": DOWN})
        b.fills.append({**fill, "order_id": "o-bulk", "ts": 2.0})
        r.save_broker_snapshot(b)
        prices = [float(row["price_cents"]) for row in r.query(
            "SELECT price_cents FROM engine_fills ORDER BY ts")]
        assert prices == pytest.approx([51.2, 51.2])

    def test_save_broker_snapshot_seeds_deposit_once(self, tmp_path):
        """A cash=None broker (seeded from PAPER_DEPOSIT_USD) flushes its
        deposit into engine_cash exactly once across repeated saves."""
        r = repo(tmp_path)
        r.ensure_schema()
        b = PaperBroker(quote_provider=lambda t: {"best_bid": 50,
                                                  "best_ask": 51},
                        window_lookup=lambda w: {"up_token": UP,
                                                 "down_token": DOWN},
                        deposit_key="seed-once")
        r.save_broker_snapshot(b)
        r.save_broker_snapshot(b)
        rows = r.query("SELECT deposited, cash FROM engine_cash WHERE id=1")
        assert len(rows) == 1
        assert float(rows[0]["deposited"]) == pytest.approx(
            float(config.PAPER_DEPOSIT_USD))

    def test_second_save_replaces_not_appends(self, tmp_path):
        r = repo(tmp_path)
        r.ensure_schema()
        b = seeded_broker()
        r.save_broker_snapshot(b)
        r.save_broker_snapshot(b)  # double flush within one tick cycle
        counts = {t: len(r.query(f"SELECT * FROM {t}"))
                  for t in ("engine_orders", "engine_fills",
                            "engine_positions")}
        assert counts["engine_orders"] == 2   # o1 + o2, not 4
        assert counts["engine_fills"] == 1
        assert counts["engine_positions"] == 1


# ---------------------------------------------------------------------------
# tape & equity mirrors
# ---------------------------------------------------------------------------

class TestTapeAndEquityMirrors:
    def test_append_equity_rows_and_read_back(self, tmp_path):
        r = repo(tmp_path)
        r.append_equity(1234.0, 8600.0)
        r.append_equity(1240.0, 8612.5)
        rows = [dict(x) for x in r.query(
            "SELECT ts, equity FROM engine_equity ORDER BY ts")]
        assert rows == [{"ts": 1234.0, "equity": 8600.0},
                        {"ts": 1240.0, "equity": 8612.5}]

    def test_mirror_tape_preserves_fields_and_meta_json(self, tmp_path):
        r = repo(tmp_path)
        tape = TapeLog(shared=False)
        tape.append({"ts": 77.0, "kind": "FILL", "symbol": "BTC-5m",
                     "window_id": "w1", "text": "TAKER BUY 5@52¢ fee=$0.18",
                     "meta": {"order_id": "o9", "fee_usd": 0.182}})
        n = r.mirror_tape(tape)
        assert n == 1
        row = dict(r.query("SELECT * FROM engine_tape ORDER BY id DESC")[0])
        assert row["kind"] == "FILL"
        assert row["symbol"] == "BTC-5m"
        assert json_loads(row["meta_json"])["order_id"] == "o9"

    def test_mirror_tape_is_incremental(self, tmp_path):
        r = repo(tmp_path)
        tape = TapeLog(shared=False, max_events=500)
        tape.append({"ts": 10.0, "kind": "INFO", "text": "boot one"})
        assert r.mirror_tape(tape) == 1
        tape.append({"ts": 11.0, "kind": "INFO", "text": "boot two"})
        assert r.mirror_tape(tape) == 1     # only the new event
        ids = [int(x["id"]) for x in r.query(
            "SELECT id FROM engine_tape ORDER BY id")]
        assert ids == sorted(ids) and len(ids) == 2

    def test_equity_curve_round_trip_for_recovery(self, tmp_path):
        r = repo(tmp_path)
        r.append_equity(1.0, 100.0)
        curve = r.equity_curve(limit=10)
        assert curve == [{"ts": 1.0, "equity": 100.0}]


class TestBulkWindowMirror:
    def _win(self, i, **over):
        rec = {"id": f"w-{i}", "asset": "BTC", "timeframe": "5m",
               "window_start": i, "window_end": i + 300,
               "strike": None, "status": "ACTIVE",
               "up_token": UP, "down_token": DOWN}
        rec.update(over)
        return rec

    def test_bulk_matches_singles_and_skips_idless(self, tmp_path):
        r = repo(tmp_path)
        rows = [self._win(i, open_ref=100.0 + i, open_source="first_tick")
                for i in range(50)]
        assert r.upsert_windows_bulk(rows) == 50
        assert r.query("SELECT COUNT(*) c FROM engine_windows")[0]["c"] == 50
        rec = dict(r.get_window("w-7") or {})
        assert rec["open_ref"] == 107.0
        assert rec["open_source"] == "first_tick"
        # partial verdict rows merge without blanking discovery metadata
        assert r.upsert_windows_bulk([{"id": "w-7", "status": "SETTLED",
                                       "settled_outcome": "UP"},
                                      {"no": "id"}]) == 1
        rec = dict(r.get_window("w-7") or {})
        assert rec["status"] == "SETTLED"
        assert rec["open_ref"] == 107.0     # anchor survives the verdict
        assert rec["up_token"] == UP

    def test_repeated_snapshot_appends_no_duplicate_fills(self, tmp_path):
        r = repo(tmp_path)
        b = seeded_broker()
        first = r.save_broker_snapshot(b)
        assert first["fills_appended"] == 1
        second = r.save_broker_snapshot(b)
        assert second["fills_appended"] == 0
        assert second["orders_written"] == 0
        rows = r.query("SELECT COUNT(*) c FROM engine_fills")[0]["c"]
        assert rows == 1
        # a genuinely new fill still lands on the next drain
        b.submit("w1", UP, "BUY", 52, 5, kind="TAKER", ts=200.0)
        third = r.save_broker_snapshot(b)
        assert third["fills_appended"] == 1
        assert r.query("SELECT COUNT(*) c FROM engine_fills")[0]["c"] == 2


# ---------------------------------------------------------------------------
# implausible-epoch guard on persisted-window seams (flaky-kill9 handoff)
# ---------------------------------------------------------------------------
class TestJunkEpochWindowSeams:
    """``btc-updown-5m-100``-style rows (slug-grammar-valid, 1970-era epoch)
    reached engine_windows through the old unguarded sweep. They must never
    re-enter live state via boot recovery or the settlement worker's storage
    sweep — otherwise features fail against their NULL window bounds every
    tick ('features failed for btc-updown-5m-100' log noise)."""

    LIVE_START = 1787359200          # 2026 grid-aligned window start

    def test_load_open_windows_drops_junk_epochs(self, tmp_path):
        import time as _time

        r = repo(tmp_path)
        r.upsert_window({"id": f"btc-updown-5m-{self.LIVE_START}",
                         "status": "ACTIVE",
                         "window_start": float(self.LIVE_START),
                         "window_end": float(self.LIVE_START + 300)})
        r.upsert_window({"id": "btc-updown-5m-100", "status": "ACTIVE",
                         "window_start": None, "window_end": None})
        out = {row["id"] for row in r.load_open_windows()}
        assert out == {f"btc-updown-5m-{self.LIVE_START}"}

    def test_load_open_windows_keeps_recent_settled_rows_out(self, tmp_path):
        # SETTLED rows are excluded from open windows regardless of epoch.
        import time as _time

        r = repo(tmp_path)
        r.upsert_window({"id": f"eth-updown-15m-{self.LIVE_START}",
                         "status": "SETTLED", "settled_outcome": "UP",
                         "window_start": float(self.LIVE_START),
                         "window_end": float(self.LIVE_START + 900)})
        assert r.load_open_windows() == []

    def test_boot_keeps_junk_rows_from_settlement_sweep(self, tmp_path):
        """End-to-end seam: boot recovery freezes legacy junk-epoch rows, so
        the settlement worker's persisted-row sweep (fed by
        ``load_open_windows``) can never enumerate them as settle
        candidates — while genuinely expired recent windows remain visible."""
        from engine.settlement import SettlementWorker

        r = repo(tmp_path)
        r.upsert_window({"id": "btc-updown-5m-100", "status": "ACTIVE",
                         "window_start": None, "window_end": None})
        # previous 5m window relative to now: genuinely past endDate
        live_start = int(_time.time()) // 300 * 300 - 300
        r.upsert_window({"id": f"btc-updown-5m-{live_start}",
                         "status": "EXPIRING",
                         "window_start": float(live_start),
                         "window_end": float(live_start + 300)})
        r.boot_recovery()

        class _Registry:
            def windows_snapshot(self):
                return {}

        worker = SettlementWorker(registry=_Registry(), spot_feed=None,
                                  broker=None)
        extra = worker._extra_expired_candidates(_Registry(), [],
                                                 now=float(_time.time()))
        assert "btc-updown-5m-100" not in extra
        assert f"btc-updown-5m-{live_start}" in extra


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

class PaperRepositoryProbe:
    """Direct positions loader used to pin the REAL-basis contract."""

    def __init__(self, repo: EngineRepository):
        self.repo = repo

    def load_positions(self):
        out = {}
        for row in self.repo.query("SELECT * FROM engine_positions"):
            row = dict(row)
            out[(row["window_id"], row["side"])] = {
                "shares": int(row["shares"]),
                "avg_price_cents": float(row["avg_price_cents"]),
            }
        return out


def json_loads(raw):
    import json as _json
    return _json.loads(raw) if raw else {}
