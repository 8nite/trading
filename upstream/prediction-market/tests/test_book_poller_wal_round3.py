"""TDD spec for VAL-ENG-022 round 3 — book poller re-homing, id-watermarked
tape mirror, observable honest latency.

Round-2 (commit 4cea873) landed the async persistence writer, non-blocking
CLOB pacing and ts-watermarked mirroring, but three gaps remained when
re-auditing the feature contract:

1. ``EngineRuntime`` constructs ``clob_client`` yet NOTHING ever calls
   ``fetch_books`` in the running app loop: removing the ingest stage from
   inside the timed tick was right, but the stage was never re-homed into
   the promised poller thread — books went stale, depth/flow features read
   zeros, and resting quotes could never fill.
2. ``mirror_tape`` filters strictly on ``ts > watermark``: two events stamped
   within the same float-second lose the second one from the durable audit
   mirror. The feature scope says "watermark by monotonic event id not
   last-row match" — the watermark must be a ``(ts, monotonic event id)``
   pair so same-timestamp events survive and replays stay impossible.
3. The honest pipeline latency is recorded in ``EngineState`` but invisible
   on the running app's own surface (``GET /api/engine/health`` omitted it),
   so evidence for the <5000 ms steady-state bound could not be gathered
   from the app itself.

Network-free throughout.
"""

from __future__ import annotations

import pytest
import requests
import sqlite3
import time

from engine.appwiring import EngineRuntime
from engine.config import config
from engine.state import reset_state_for_tests
from engine.storage import EngineRepository
from engine.tape import TapeLog

UP_TOKEN = "1111111111111111111111111111111111111111111111111111111111111111"
DOWN_TOKEN = "2222222222222222222222222222222222222222222222222222222222222222"


class _Resp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


@pytest.fixture(autouse=True)
def clean_env(tmp_path, monkeypatch):
    reset_state_for_tests()
    TapeLog._shared_instance = None
    db = str(tmp_path / "engine.db")
    monkeypatch.setattr(config, "ENGINE_DB_PATH", db)
    yield db
    reset_state_for_tests()
    TapeLog._shared_instance = None


# ---------------------------------------------------------------------------
# fakes + helpers
# ---------------------------------------------------------------------------

class _EmptyHTTP:
    """Silent gamma/CLOB stand-in: empty listings, no books."""

    def __init__(self):
        self.calls = []

    def get(self, url=None, timeout=None):
        self.calls.append(("GET", url))
        return _Resp([])

    def post(self, url=None, json=None, timeout=None):
        self.calls.append(("POST", url, tuple(json or [])))
        return _Resp([])


class EchoBooksHTTP(_EmptyHTTP):
    """Healthy CLOB batch path: answers POST /books with one book per token."""

    def post(self, url=None, json=None, timeout=None):
        self.calls.append(("POST", url, tuple(json or [])))
        books = [{
            "asset_id": entry.get("token_id"), "market": "m",
            "timestamp": "123",
            "bids": [{"price": "0.48", "size": "10"}],
            "asks": [{"price": "0.52", "size": "10"}],
        } for entry in (json or [])]
        return _Resp(books)


class DyingBooksHTTP(EchoBooksHTTP):
    """Batch transport always fails (CLOB down)."""

    def post(self, url=None, json=None, timeout=None):
        self.calls.append(("POST", url, tuple(json or [])))
        raise requests.exceptions.ConnectionError("clob down")


def _active_window(wid="btc-updown-5m-1000", *, status="ACTIVE",
                   end_in=120, up=UP_TOKEN, down=DOWN_TOKEN):
    now = time.time()
    return {
        "id": wid, "asset": "BTC", "timeframe": "5m",
        "window_start": int(now) - 60,
        "window_end": int(now) + end_in,
        "strike": None, "status": status,
        "up_token": up, "down_token": down,
        "condition_id": None, "question": None,
        "settled_outcome": None, "updated_at": now,
    }


def clean_env_local_db():
    """Current test's temp DB (config.ENGINE_DB_PATH patched by the fixture)."""
    return config.ENGINE_DB_PATH


def make_runtime(db, tick_ms=120, **kw):
    """Runtime wired to silent gamma/spot fakes; real ClobClient kept."""
    rt = EngineRuntime(tick_seconds=max(tick_ms, 50) / 1000.0, **kw)
    rt.repo = EngineRepository(db)
    rt.spot_feed._fetch_tick = lambda asset: None     # noqa: SLF001
    rt.shortwindow.http = _EmptyHTTP()                # noqa: SLF001
    return rt


def wait_until(predicate, timeout_s: float, step: float = 0.05) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(step)
    return predicate()


def _posted_tokens(http):
    out = []
    for call in http.calls:
        if call[0] == "POST":
            out.extend(tok for (_k, tok) in call[2])
    return out


# ---------------------------------------------------------------------------
# 1. Book ingest lives in its own poller thread OUTSIDE the timed span
# ---------------------------------------------------------------------------

class TestBookPollerThread:
    def test_runtime_starts_a_dedicated_book_poller(self):
        rt = make_runtime(clean_env_local_db())
        try:
            rt.start()
            roster = {t["name"]: t["alive"] for t in rt.thread_status()}
            assert roster.get("book-poller") is True, (
                f"no live book-poller thread in roster: {sorted(roster)}")
        finally:
            rt.stop()

    def test_poller_fetches_active_window_tokens_batched(self):
        rt = make_runtime(clean_env_local_db())
        http = EchoBooksHTTP()
        rt.clob_client.http = http                        # noqa: SLF001
        rt.state.upsert_window(_active_window())
        try:
            rt.start()
            assert wait_until(lambda: len(http.calls) >= 1, timeout_s=8), (
                "book poller never issued a single CLOB call")
            first_post = next(c for c in http.calls if c[0] == "POST")
            posted = {entry["token_id"] for entry in first_post[2]}
            assert posted == {UP_TOKEN, DOWN_TOKEN}, (
                f"batch POST must carry every active token (got {posted})")
            assert wait_until(
                lambda: bool(rt.state.books_snapshot().get(UP_TOKEN)),
                timeout_s=8), "fetched book never reached engine state"
        finally:
            rt.stop()

    def test_poller_never_touches_the_timed_span(self):
        rt = make_runtime(clean_env_local_db())
        http = EchoBooksHTTP()
        rt.clob_client.http = http                        # noqa: SLF001
        rt.state.upsert_window(_active_window())
        try:
            rt.start()
            assert wait_until(lambda: len(http.calls) >= 1, timeout_s=8)
            assert wait_until(lambda: rt.latency_samples() >= 5,
                              timeout_s=10)
            lat = rt.state.latency_snapshot()
            assert 0.0 < lat["median_ms"] < 5000.0, (
                f"median tick {lat['median_ms']}ms absorbed book-fetch I/O "
                "into the timed span")
        finally:
            rt.stop()

    def test_settled_and_expired_windows_are_not_polled(self):
        rt = make_runtime(clean_env_local_db())
        http = EchoBooksHTTP()
        rt.clob_client.http = http                        # noqa: SLF001
        rt.state.upsert_window(_active_window("w-settled", status="SETTLED"))
        rt.state.upsert_window(_active_window("w-expired", end_in=-60))
        try:
            rt.start()
            time.sleep(2.5)          # > one outbound pacing window
            assert _posted_tokens(http) == [], (
                f"dead/expired tokens were fetched: {_posted_tokens(http)}")
        finally:
            rt.stop()

    def test_outbound_posts_honor_min_spacing_without_blocking(self):
        rt = make_runtime(clean_env_local_db(), tick_ms=40)
        http = EchoBooksHTTP()
        rt.clob_client.http = http                        # noqa: SLF001
        rt.clob_client.min_interval_s = 1.0               # noqa: SLF001
        rt.state.upsert_window(_active_window())
        try:
            rt.start()
            assert wait_until(lambda: len(http.calls) >= 3, timeout_s=10), (
                "expected >=3 pacing windows within 10 s")
        finally:
            rt.stop()
        # >=3 posts over >=2 full 1.0 s intervals proves cadence bounded by
        # the pacing gate, not hammering (a hammer would issue hundreds).
        assert len(http.calls) <= 12, (
            f"{len(http.calls)} posts in 10 s — pacing gate not enforced")

    def test_transport_failure_does_not_kill_the_poller(self):
        rt = make_runtime(clean_env_local_db())
        http = DyingBooksHTTP()
        rt.clob_client.http = http                        # noqa: SLF001
        # short TTL so the negative cache expires between pacing windows and
        # the poller visibly retries instead of silently skipping forever
        rt.clob_client.negative_ttl_s = 0.05              # noqa: SLF001
        rt.state.upsert_window(_active_window())
        try:
            rt.start()
            assert wait_until(lambda: len(http.calls) >= 3, timeout_s=12), (
                "poller stopped retrying after batch failures")
            roster = {t["name"]: t["alive"] for t in rt.thread_status()}
            assert roster.get("book-poller") is True
            assert not rt.health()["last_tick_error"]
        finally:
            rt.stop()


# ---------------------------------------------------------------------------
# 2. mirror_tape — (ts, monotonic event id) watermark
# ---------------------------------------------------------------------------

class TestMirrorTapeIdWatermark:
    def test_same_timestamp_events_both_persist(self):
        db = clean_env_local_db()
        repo = EngineRepository(db)
        repo.ensure_schema()
        tape = TapeLog(shared=False)
        tape.append({"ts": 7.0, "kind": "INFO", "text": "first"})
        tape.append({"ts": 7.0, "kind": "INFO", "text": "second"})
        assert repo.mirror_tape(tape) == 2, (
            "second same-ts event dropped by strict ts-only watermark")
        assert repo.mirror_tape(tape) == 0                # no replay
        con = sqlite3.connect(db)
        try:
            assert con.execute("SELECT COUNT(*) FROM engine_tape"
                               ).fetchone()[0] == 2
        finally:
            con.close()

    def test_monotonic_id_breaks_timestamp_ties_both_ways(self):
        db = clean_env_local_db()
        repo = EngineRepository(db)
        repo.ensure_schema()
        tape = TapeLog(shared=False)
        tape.append({"ts": 10.0, "kind": "INFO", "text": "a"})     # id 1
        tape.append({"ts": 10.0, "kind": "INFO", "text": "b"})     # id 2
        assert repo.mirror_tape(tape) == 2
        # older-ts late arrival (id 3) must NOT resurrect old rows
        tape.append({"ts": 9.0, "kind": "INFO", "text": "late"})   # id 3
        assert repo.mirror_tape(tape) == 0
        # NEW event at the SAME ts (id 4) must NOT be swallowed
        tape.append({"ts": 10.0, "kind": "INFO", "text": "tie"})   # id 4
        assert repo.mirror_tape(tape) == 1, (
            "new same-ts event lost — watermark ignores the monotonic id")
        # replaying the unchanged buffer persists nothing further
        assert repo.mirror_tape(tape) == 0
        # strictly newer event flows through
        tape.append({"ts": 11.0, "kind": "INFO", "text": "next"})  # id 5
        assert repo.mirror_tape(tape) == 1
        con = sqlite3.connect(db)
        try:
            texts = [r[0] for r in con.execute(
                "SELECT text FROM engine_tape ORDER BY id").fetchall()]
        finally:
            con.close()
        assert texts == ["a", "b", "tie", "next"], texts

    def test_reboot_with_frozen_clock_appends_new_ids_exactly_once(self):
        db = clean_env_local_db()
        r1 = EngineRepository(db)
        r1.ensure_schema()
        tape1 = TapeLog(shared=False)
        tape1.append({"ts": 5.0, "kind": "INFO", "text": "x1"})   # id 1
        tape1.append({"ts": 5.0, "kind": "INFO", "text": "x2"})   # id 2
        assert r1.mirror_tape(tape1) == 2
        del r1                                    # process restart

        tape2 = TapeLog(shared=False)             # ids restart at 1
        tape2.append({"ts": 5.0, "kind": "INFO",
                      "text": "replay1"})         # id 1 (already mirrored)
        tape2.append({"ts": 5.0, "kind": "INFO",
                      "text": "replay2"})         # id 2 (already mirrored)
        tape2.append({"ts": 6.0, "kind": "INFO",
                      "text": "fresh"})           # id 3 (genuinely new)
        r2 = EngineRepository(db)
        assert r2.mirror_tape(tape2) == 1, (
            "post-reboot same-ts replays re-appended (or the fresh event "
            "was swallowed)")
        con = sqlite3.connect(db)
        try:
            texts = [r[0] for r in con.execute(
                "SELECT text FROM engine_tape ORDER BY id").fetchall()]
        finally:
            con.close()
        assert texts == ["x1", "x2", "fresh"], texts

    def test_legacy_ts_only_watermark_is_upgraded_without_replay(self):
        db = clean_env_local_db()
        repo = EngineRepository(db)
        repo.ensure_schema()
        con = sqlite3.connect(db)
        try:
            con.execute("CREATE TABLE IF NOT EXISTS meta_engine ("
                        "k TEXT PRIMARY KEY, v TEXT)")
            con.execute("INSERT OR REPLACE INTO meta_engine (k, v) VALUES "
                        "('tape_watermark', '100.0')")   # round-2 format
            con.commit()
        finally:
            con.close()
        tape = TapeLog(shared=False)
        tape.append({"ts": 100.0, "kind": "INFO", "text": "old-ts"})  # id 1
        tape.append({"ts": 101.0, "kind": "INFO", "text": "new-ts"})  # id 2
        assert repo.mirror_tape(tape) == 1, (
            "legacy watermark upgrade re-appended already-mirrored events")

    def test_incremental_mirroring_still_holds(self):
        repo = EngineRepository(clean_env_local_db())
        repo.ensure_schema()
        tape = TapeLog(shared=False)
        tape.append({"ts": 1.0, "kind": "INFO", "text": "one"})
        assert repo.mirror_tape(tape) == 1
        tape.append({"ts": 2.0, "kind": "INFO", "text": "two"})
        assert repo.mirror_tape(tape) == 1
        assert repo.mirror_tape(tape) == 0


# ---------------------------------------------------------------------------
# 3. Honest latency + WAL/writer stats observable on the running app surface
# ---------------------------------------------------------------------------

class TestHealthObservability:
    def test_health_reports_honest_pipeline_latency(self):
        rt = make_runtime(clean_env_local_db())
        try:
            rt.start()
            assert wait_until(lambda: rt.latency_samples() >= 3,
                              timeout_s=10)
            health = rt.health()
            lat = health.get("latency") or {}
            assert isinstance(lat.get("median_ms"), (int, float)), (
                f"health payload lacks honest latency: {sorted(health)}")
            assert isinstance(lat.get("p95_ms"), (int, float))
            assert lat["median_ms"] >= 0.0 and lat["p95_ms"] >= 0.0
        finally:
            rt.stop()

    def test_health_reports_writer_and_wal_stats(self):
        rt = make_runtime(clean_env_local_db())
        try:
            rt.start()
            assert wait_until(lambda: rt.latency_samples() >= 2,
                              timeout_s=10)
            persist = rt.health().get("persistence") or {}
            assert persist.get("writer_alive") is True
            assert isinstance(persist.get("flush_count"), int)
            assert persist["flush_count"] >= 0
            assert "last_error" in persist
            assert isinstance(persist.get("wal_bytes"), int)
            assert persist["wal_bytes"] >= 0
        finally:
            rt.stop()
