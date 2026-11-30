"""Gate-2 shadow_recon pilot-size model (scripts/shadow_recon.py).

Builds a scratch sqlite with the engine_tape / engine_orders / engine_fills
subset and asserts:
* touch-backed rows re-evaluate the depth gate at pilot size
* pre-fix rows (no touch) fall back without crashing
* gas/share projection scales by (paper shares/fill / pilot size)
"""

import json
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))


def _db(path, rows):
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE engine_tape (ts REAL, window_id TEXT, "
                "kind TEXT, text TEXT, meta_json TEXT)")
    con.execute("CREATE TABLE engine_orders (id TEXT PRIMARY KEY, "
                "window_id TEXT, token_id TEXT, side TEXT, price_cents INT, "
                "size INT, kind TEXT, status TEXT, created_at REAL, "
                "filled_at REAL)")
    con.execute("CREATE TABLE engine_fills (id INTEGER PRIMARY KEY "
                "AUTOINCREMENT, order_id TEXT, window_id TEXT, side TEXT, "
                "price_cents INT, size INT, fee_usd REAL, gas_usd REAL, "
                "liquidity TEXT, ts REAL)")
    now = time.time()
    for i, (kind, side, size, touch, fee, gas) in enumerate(rows):
        oid = f"o{i}"
        meta = {"order_id": oid, "side": side, "limit_cents": 52,
                "size": size, "kind": kind, "shadow": True}
        if touch is not None:
            key = ("touch_ask_size" if side == "BUY" else "touch_bid_size")
            meta[key] = touch
        con.execute("INSERT INTO engine_tape VALUES (?,?,?, ?, ?)",
                    (now, "w1", "SHADOW", "shadow", json.dumps(meta)))
        con.execute("INSERT INTO engine_orders VALUES (?,?,?,?,?,?,?, ?,?,?)",
                    (oid, "w1", "tok", side, 52, size, kind, "FILLED",
                     now, now))
        con.execute("INSERT INTO engine_fills "
                    "(order_id, window_id, side, price_cents, size, fee_usd, "
                    "gas_usd, liquidity, ts) VALUES (?,?,?,?,?,?,?,?,?)",
                    (oid, "w1", side, 52, size, fee, gas, "TAKER", now))
    con.commit()
    con.close()


def test_pilot_depth_and_gas_projection(tmp_path, capsys):
    import shadow_recon
    db = tmp_path / "recon.db"
    # (kind, side, size, touch, fee_usd, gas_usd)
    _db(db, [("TAKER", "BUY", 7, 10.0, 0.05, 0.02),   # would fill @1sh
             ("TAKER", "BUY", 5, 0.5, 0.05, 0.02),    # touch < 1sh
             ("TRIM", "BUY", 4, None, 0.02, 0.01)])   # pre-fix row
    rc = shadow_recon.main(["--db", str(db), "--days", "1",
                            "--pilot-size", "1"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "pilot@1 TAKER: 1/2 would fill (50.0%)" in out
    assert "no touch rows yet" in out  # TRIM pre-fix fallback line
    assert "cost/share TAKER:" in out
    assert "pilot@1 gas" in out
