"""shadow_recon must time-bound orders/fills (Gate-2 OOM fix).

2026-10-22/23 the nightly recon died 137/OOM in a 256Mi container:
_rows() loaded ALL of engine_orders (212k) + engine_fills (208k) as
Python dicts while only the tape queries were time-bounded. The DB
crossed the fit threshold and every run died ~1min in for two days.
Bounded queries keep memory flat as the DB grows; this test pins the
bound with old + new rows.
"""
import importlib.util
import json
import sqlite3
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _load_recon():
    spec = importlib.util.spec_from_file_location(
        "shadow_recon", REPO / "scripts" / "shadow_recon.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _fixture_db(path: Path, now: float):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE engine_tape (ts REAL, window_id TEXT, "
                "kind TEXT, text TEXT, meta_json TEXT)")
    con.execute("CREATE TABLE engine_orders (id TEXT PRIMARY KEY, "
                "window_id TEXT, token_id TEXT, side TEXT, "
                "price_cents INTEGER, size INTEGER, kind TEXT, status TEXT,"
                " created_at REAL, filled_at REAL)")
    con.execute("CREATE TABLE engine_fills (order_id TEXT, price_cents REAL,"
                " size REAL, fee_usd REAL, gas_usd REAL, ts REAL)")
    old = now - 3 * 86400.0
    meta_new = {"order_id": "o-new", "kind": "TAKER", "size": 6,
                "limit_cents": 30, "side": "BUY", "touch_ask_size": 5}
    meta_old = {"order_id": "o-old", "kind": "TAKER", "size": 6,
                "limit_cents": 30, "side": "BUY", "touch_ask_size": 5}
    con.execute("INSERT INTO engine_tape VALUES (?,?, 'SHADOW', '', ?)",
                (now, "w-new", json.dumps(meta_new)))
    con.execute("INSERT INTO engine_tape VALUES (?,?, 'SHADOW', '', ?)",
                (old, "w-old", json.dumps(meta_old)))
    con.execute("INSERT INTO engine_orders VALUES ('o-new','w-new','t',"
                "'BUY',30,6,'TAKER','FILLED',?,?)", (now, now))
    con.execute("INSERT INTO engine_orders VALUES ('o-old','w-old','t',"
                "'BUY',30,6,'TAKER','FILLED',?,?)", (old, old))
    con.execute("INSERT INTO engine_fills VALUES ('o-new',30,6,0.01,0.005,?)",
                (now,))
    con.execute("INSERT INTO engine_fills VALUES ('o-old',30,6,0.01,0.005,?)",
                (old,))
    con.commit()
    con.close()


def test_rows_bounded_to_window(tmp_path, capsys):
    db = tmp_path / "recon.db"
    now = time.time()
    _fixture_db(db, now)
    mod = _load_recon()
    assert mod.main(["--db", str(db), "--days", "1",
                     "--pilot-size", "1"]) == 0
    out = capsys.readouterr().out
    assert "shadow intents (last 1d): 1 over 1 windows" in out
    assert "pilot@1 TAKER: 1/1 would fill (100.0%)" in out
