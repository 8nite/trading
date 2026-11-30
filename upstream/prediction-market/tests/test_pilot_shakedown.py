"""pilot_shakedown helpers: caps refuse pre-network, target picker is sound.

The money path (send) is NEVER exercised here — only cap_proofs()
(zero-network refusals) and pick_target() (read-only fixture DB).
"""
import importlib.util
import json
import sqlite3
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


def _load(name):
    spec = importlib.util.spec_from_file_location(
        name, REPO / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def shakedown():
    return _load("pilot_shakedown")


def test_cap_proofs_refuse_pre_network(shakedown, monkeypatch):
    monkeypatch.setenv("ENGINE_LIVE_TRADING_ENABLED", "1")
    from engine.live_exec import LiveExecutor
    lines = shakedown.cap_proofs(LiveExecutor())
    assert len(lines) == 3 and all(l.startswith("ok:") for l in lines), lines


def test_pick_target_newest_eligible(shakedown, tmp_path):
    db = tmp_path / "pm.db"
    now = time.time()
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE engine_tape (window_id TEXT, text TEXT, "
                "meta_json TEXT, kind TEXT, ts REAL)")
    con.execute("CREATE TABLE engine_orders (id TEXT PRIMARY KEY, "
                "token_id TEXT)")
    rows = [
        ("w-old", {"order_id": "o-old", "kind": "TAKER", "side": "BUY",
                   "limit_cents": 30, "touch_ask_size": 5}, now - 3600),
        ("w-rich", {"order_id": "o-rich", "kind": "TAKER", "side": "BUY",
                    "limit_cents": 60, "touch_ask_size": 9}, now - 60),
        ("w-sell", {"order_id": "o-sell", "kind": "TAKER", "side": "SELL",
                    "limit_cents": 30, "touch_bid_size": 9}, now - 50),
        ("w-new", {"order_id": "o-new", "kind": "TAKER", "side": "BUY",
                   "limit_cents": 25, "touch_ask_size": 6}, now - 40),
    ]
    for wid, meta, ts in rows:
        con.execute("INSERT INTO engine_tape VALUES (?,?,?, 'SHADOW', ?)",
                    (wid, "", json.dumps(meta), ts))
    for oid, tok in [("o-old", "tok-old"), ("o-rich", "tok-rich"),
                     ("o-sell", "tok-sell"), ("o-new", "tok-new")]:
        con.execute("INSERT INTO engine_orders VALUES (?, ?)", (oid, tok))
    con.commit()
    con.close()
    # newest eligible is w-new (w-rich over cap, w-sell wrong side)
    got = shakedown.pick_target(str(db), now=now)
    assert got["window_id"] == "w-new" and got["token_id"] == "tok-new"
    assert got["price_cents"] == 25 and got["size"] == shakedown.SIZE_SHARES


def test_pick_target_none_when_empty(shakedown, tmp_path):
    db = tmp_path / "empty.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE engine_tape (window_id TEXT, text TEXT, "
                "meta_json TEXT, kind TEXT, ts REAL)")
    con.execute("CREATE TABLE engine_orders (id TEXT PRIMARY KEY, "
                "token_id TEXT)")
    con.commit()
    con.close()
    assert shakedown.pick_target(str(db)) is None


class _StubExec:
    def __init__(self, outcomes):
        self._outcomes = list(outcomes)
        self.arms = 0

    def arm(self, intent):
        self.arms += 1
        return f"arm-{self.arms}"

    def confirm(self, arm_id):
        return {}

    def send(self, arm_id):
        return self._outcomes.pop(0)


def _shakedown_db(tmp_path):
    db = tmp_path / "pm.db"
    now = time.time()
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE engine_tape (window_id TEXT, text TEXT, "
                "meta_json TEXT, kind TEXT, ts REAL)")
    con.execute("CREATE TABLE engine_orders (id TEXT PRIMARY KEY, "
                "token_id TEXT)")
    meta = {"order_id": "o1", "kind": "TAKER", "side": "BUY",
            "limit_cents": 30, "touch_ask_size": 5}
    con.execute("INSERT INTO engine_tape VALUES (?,?,?, 'SHADOW', ?)",
                ("w1", "", json.dumps(meta), now - 10))
    con.execute("INSERT INTO engine_orders VALUES ('o1', 'tok-1')")
    con.commit()
    con.close()
    return str(db)


def test_attempt_once_success_shape(shakedown, tmp_path):
    db = _shakedown_db(tmp_path)
    stub = _StubExec([{"status": "FILLED", "polymarket_order_id": "abc"}])
    intent, result = shakedown.attempt_once(stub, db)
    assert intent["window_id"] == "w1" and stub.arms == 1
    assert result["status"] == "FILLED" and "_rtt_s" in result


def test_pick_target_skips_excluded(shakedown, tmp_path):
    db = _shakedown_db(tmp_path)
    got = shakedown.pick_target(db, exclude=frozenset({"tok-1"}))
    assert got is None  # only candidate excluded


def test_attempt_once_no_target(shakedown, tmp_path):
    db = tmp_path / "empty.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE engine_tape (window_id TEXT, text TEXT, "
                "meta_json TEXT, kind TEXT, ts REAL)")
    con.execute("CREATE TABLE engine_orders (id TEXT PRIMARY KEY, "
                "token_id TEXT)")
    con.commit()
    con.close()
    stub = _StubExec([])
    intent, result = shakedown.attempt_once(stub, db)
    assert intent is None and result["status"] == "NO_TARGET"
    assert stub.arms == 0  # nothing armed when there is no target
