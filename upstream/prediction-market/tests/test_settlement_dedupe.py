"""Regression spec: settlement idempotence across rescans and racers.

VAL-CROSS-103 evidence (2026-08-26, live :5002) exposed a real integration
defect: ``SettlementWorker`` declared ``self._settled`` but never populated
it, so any scan that saw a settled window's record still marked unsettled
(a persisted ``engine_windows`` row read before the writer flush, or a Gamma
absorb regressing the lifecycle status) re-ran the whole settlement:

* duplicate ``SETTLE`` tape events (live: 7,691 SETTLE rows for 1,307
  distinct windows — ~6x each),
* a mis-booking race: the losing duplicate observed live flipped a real
  $5.00 win into a loss in the wallet counters,
* inflated lifetime W/L via ``wins_losses_from_settlements``, whose
  first-tape-row-per-window parse picked racy duplicates.

Pinned contracts added here:

* rescan-idempotence — after a window settles, a later scan must NOT settle
  it again even when the visible record regressed to unsettled (persisted
  row pre-flush / status churn); no second SETTLE event, W/L unchanged;
* sweep-guard — ``_extra_expired_candidates`` never proposes a window this
  process already settled;
* racer-exactly-once — two workers sharing broker/registry racing the same
  expired window produce exactly ONE SETTLE event, ONE $1/share credit, and
  one win across their combined counters;
* W/L derivation — ``wins_losses_from_settlements`` counts each distinct
  window exactly once and classifies by its strongest credited_usd evidence
  (any credited>0 row ⇒ win), immune to duplicate rows.
"""

import json
import sqlite3
import threading
import time

import pytest

from engine.execution import PaperBroker
from engine.settlement import SettlementWorker
from engine.state import reset_state_for_tests
from engine.storage import EngineRepository
from engine.tape import TapeLog

from test_settlement import (  # reuse pinned fixtures/helpers
    # NOTE: plain top-level import, not `tests.test_settlement` — the
    # py-clob-client wheel ships its own top-level `tests` package that
    # shadows ours on sys.path.
    DOWN,
    UP,
    _Clock,
    _feed,
    _seed_position,
    _Registry,
    _window,
    _worker,
)


@pytest.fixture(autouse=True)
def _clean_state():
    reset_state_for_tests()
    yield
    reset_state_for_tests()


# --------------------------------------------------------------------------
# 1. Rescan idempotence against unsettled-looking records
# --------------------------------------------------------------------------

class TestRescanIdempotence:
    def test_regression_to_expiring_never_resettles(self):
        """A settled window whose visible record lost its verdict (Gamma
        absorb / persisted-row race) must not produce a second SETTLE."""
        w = _window()
        reg = _Registry({w["id"]: w})
        tape = TapeLog(shared=False)
        feed = _feed({"BTC": [(999_895, 110.0)]})
        worker, clock = _worker(reg, feed, tape=tape)

        clock.advance(1_000)
        assert worker.scan_once(now=clock()) == "UP"
        assert [e for e in tape.snapshot() if e["kind"] == "SETTLE"]

        # Simulate the live failure: an external source re-absorbs the row
        # without the sticky verdict (status churn back to EXPIRING).
        reg._windows[w["id"]]["status"] = "EXPIRING"
        reg._windows[w["id"]]["settled_outcome"] = None

        second = worker.scan_once(now=clock())
        assert second is None, \
            "already-settled window must be invisible to later scans"
        settles = [e for e in tape.snapshot() if e["kind"] == "SETTLE"]
        assert len(settles) == 1
        # brokerless worker + no held position ⇒ no W/L movement (a
        # positionless settlement books neither win nor loss by contract)
        assert worker.wins_losses() == (0, 0)

    def test_sweep_candidates_exclude_process_settled_ids(self):
        """The extra-expired sweep must not propose ids this process already
        settled, whatever the state mirror / persisted rows still claim."""
        w = _window()
        reg = _Registry({w["id"]: w})
        feed = _feed({"BTC": [(999_895, 110.0)]})
        worker, clock = _worker(reg, feed)

        clock.advance(1_000)
        worker.scan_once(now=clock())

        # State mirror still shows the stale pre-verdict shape
        from engine.state import get_state
        get_state().upsert_window(dict(_window(status="EXPIRING")))
        extra = worker._extra_expired_candidates(reg, [], now=clock())
        assert w["id"] not in extra


# --------------------------------------------------------------------------
# 2. Two racers settle exactly once
# --------------------------------------------------------------------------

class TestExactlyOnceUnderRace:
    def test_concurrent_scans_emit_single_settle_and_credit(self):
        w = _window(strike=100.0)
        reg = _Registry({w["id"]: w})
        tape = TapeLog(shared=False)
        feed = _feed({"BTC": [(999_850, 102.0), (999_895, 106.0)]})
        broker = PaperBroker(
            cash=10_000.0,
            quote_provider=lambda tok: {"best_bid": 40, "best_ask": 42},
            window_lookup=lambda wid: w)
        _seed_position(broker, UP, price_cents=42, size=10)
        cash_before = broker.cash

        barrier = threading.Barrier(2)
        results = {}

        def _race(tag):
            worker = SettlementWorker(registry=reg, spot_feed=feed,
                                      broker=broker, tape=tape)
            barrier.wait()
            results[tag] = worker.scan_once(now=999_905.0)

        threads = [threading.Thread(target=_race, args=(i,)) for i in (1, 2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        settles = [e for e in tape.snapshot()
                   if e["kind"] == "SETTLE" and e.get("window_id") == w["id"]]
        assert len(settles) == 1, \
            f"exactly one SETTLE event allowed, saw {len(settles)}"
        assert broker.cash == pytest.approx(cash_before + 10.0), \
            "winning shares credit $1.00/share exactly once"
        assert broker.ledger_invariant_error() < 1e-6
        outcomes = list(results.values())
        assert sorted(outcomes, key=lambda v: v is None) in (
            [["UP"], [None]], ["UP", "UP"]) or outcomes.count("UP") >= 1


# --------------------------------------------------------------------------
# 3. W/L derivation counts distinct windows once (duplicate-immune)
# --------------------------------------------------------------------------

class TestWinsLossesDistinctWindows:
    def _repo_with_rows(self, db, rows):
        repo = EngineRepository(str(db))
        repo.ensure_schema()
        now = time.time()
        con = sqlite3.connect(str(db))
        for i, (wid, credited) in enumerate(rows):
            con.execute(
                "INSERT INTO engine_tape (ts, kind, symbol, window_id, "
                "text, meta_json) VALUES (?,?,?,?,?,?)",
                (now - 500 + i, "SETTLE", "BTC-5m", wid,
                 f"SETTLED {wid}",
                 json.dumps({"credited_usd": credited, "outcome": "UP"})))
        con.commit()
        con.close()
        return repo

    def test_duplicate_rows_count_window_once(self, tmp_path,
                                              monkeypatch):
        db = tmp_path / "wl.db"
        monkeypatch.setattr("engine.config.config.ENGINE_DB_PATH", str(db))
        # Live-shaped damage: win row followed by racy zero-credit dupes.
        repo = self._repo_with_rows(db, [
            ("w-win", 5.0), ("w-win", 0.0), ("w-win", 0.0)])
        wins, losses = repo.wins_losses_from_settlements()
        assert (wins, losses) == (1, 0)

    def test_zero_credit_only_rows_still_a_loss(self, tmp_path,
                                                monkeypatch):
        db = tmp_path / "wl2.db"
        monkeypatch.setattr("engine.config.config.ENGINE_DB_PATH", str(db))
        repo = self._repo_with_rows(db, [("w-loss", 0.0)])
        wins, losses = repo.wins_losses_from_settlements()
        assert (wins, losses) == (0, 1)

    def test_strongest_evidence_wins_over_racy_loss_row(self, tmp_path,
                                                        monkeypatch):
        db = tmp_path / "wl3.db"
        monkeypatch.setattr("engine.config.config.ENGINE_DB_PATH", str(db))
        # Loss row landed FIRST historically (the live mis-booking), the
        # true credited row after — the window is still one WIN.
        repo = self._repo_with_rows(db, [
            ("w-racy", 0.0), ("w-racy", 12.5)])
        wins, losses = repo.wins_losses_from_settlements()
        assert (wins, losses) == (1, 0)

    def test_distinct_windows_each_counted(self, tmp_path, monkeypatch):
        db = tmp_path / "wl4.db"
        monkeypatch.setattr("engine.config.config.ENGINE_DB_PATH", str(db))
        repo = self._repo_with_rows(db, [
            ("wa", 5.0), ("wb", 0.0), ("wc", 3.0), ("wb", 0.0)])
        wins, losses = repo.wins_losses_from_settlements()
        assert (wins, losses) == (2, 1)


# --------------------------------------------------------------------------
# silence unused-import linters (DOWN kept for fixture parity readability)
# --------------------------------------------------------------------------

_ = DOWN
