"""Zombie OPEN-order reconciliation at boot (VAL-CROSS-106b / VAL-CROSS-113).

Live evidence (2026-08-26, :5002): 166 OPEN orders visible via REST while
only ~13 belonged to live windows — the rest were zombies on windows
SETTLED days earlier. Origin: crash windows between order placement and
settlement-flush left OPEN rows in ``engine_orders``; every subsequent
boot restored them verbatim and nothing ever cancelled them (matching
skips settled windows, but the rows themselves stayed OPEN forever).

Consequences: /api/engine/orders and the state snapshot overstate activity,
execution-ribbon IN FLIGHT counts disagree with live-window reality, and
restart recovery fails the "open orders cleanly reconciled" clause.

Pinned contract: boot recovery flips OPEN orders on already-SETTLED
windows to CANCELLED (in memory AND persisted), so a rebooted process
never resurrects unfillable zombies.
"""

import json
import sqlite3
import time

import pytest

from engine.execution import PaperBroker
from engine.storage import EngineRepository


@pytest.fixture()
def db(tmp_path, monkeypatch):
    path = tmp_path / "zombie.db"
    monkeypatch.setattr("engine.config.config.ENGINE_DB_PATH", str(path))
    return path


def _seed_zombie(db_path):
    """One SETTLED window + one OPEN maker order stranded on it."""
    repo = EngineRepository(str(db_path))
    repo.ensure_schema()
    now = time.time()
    con = sqlite3.connect(str(db_path))
    con.execute(
        "INSERT INTO engine_cash (id, deposited, cash, realized_pnl) "
        "VALUES (1, 8600.0, 8600.0, 0.0)")
    con.execute(
        "INSERT INTO engine_windows (id, asset, timeframe, window_start, "
        "window_end, status, settled_outcome, updated_at) "
        "VALUES (?, 'BTC', '5m', ?, ?, 'SETTLED', 'UP', ?)",
        ("btc-updown-5m-999600", now - 900, now - 600, now))
    con.execute(
        "INSERT INTO engine_orders (id, window_id, token_id, side, "
        "price_cents, size, kind, status, created_at) "
        "VALUES ('o1', 'btc-updown-5m-999600', 'tok-up', 'BUY', 49, 5, "
        "'MAKER', 'OPEN', ?)",
        (now - 700,))
    # one healthy OPEN order on a still-live window must survive untouched
    con.execute(
        "INSERT INTO engine_orders (id, window_id, token_id, side, "
        "price_cents, size, kind, status, created_at) "
        "VALUES ('o2', 'btc-updown-5m-live', 'tok-up2', 'BUY', 49, 5, "
        "'MAKER', 'OPEN', ?)",
        (now - 10,))
    con.commit()
    con.close()
    return repo


def test_boot_reconciles_open_orders_on_settled_windows(db):
    repo = _seed_zombie(db)
    result = repo.boot_recovery(deposit_key="t", component="app")

    broker = result["broker"]
    statuses = {o.id: o.status for o in broker.orders}
    assert statuses["o1"] == "CANCELLED", \
        "OPEN order on an already-SETTLED window must be cancelled at boot"
    assert statuses["o2"] == "OPEN", \
        "live-window orders must be preserved"
    assert all(o.window_id != "btc-updown-5m-999600"
               for o in result["open_orders"])

    # persisted: a following snapshot flush writes the reconciliation once
    repo.save_broker_snapshot(broker)
    con = sqlite3.connect(str(db))
    row = con.execute(
        "SELECT status FROM engine_orders WHERE id='o1'").fetchone()
    con.close()
    assert row[0] == "CANCELLED"


def test_reconciliation_is_idempotent_across_boots(db):
    repo = _seed_zombie(db)
    first = repo.boot_recovery(deposit_key="t", component="app")
    repo.save_broker_snapshot(first["broker"])
    second = repo.boot_recovery(deposit_key="t2", component="app")
    statuses = {o.id: o.status for o in second["broker"].orders}
    assert statuses["o1"] == "CANCELLED"
    assert statuses["o2"] == "OPEN"
    assert second["broker"].ledger_invariant_error() < 1e-6
