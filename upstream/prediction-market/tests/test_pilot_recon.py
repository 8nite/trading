"""pilot_recon leg-4 must skip fills older than tape retention.

2026-11-30: v4.56 prunes non-SETTLE/WARN engine_tape older than 14d, but
leg-4 demanded a SHADOW twin for EVERY live fill including the Oct-2026
pilot fills. Twins aged out -> 5 straight recon failures (exit 2) with a
standing halt. Old fills skip; recent fills without twins still halt.
"""
import importlib.util
import sqlite3
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location(
        "pilot_recon", REPO / "scripts" / "pilot_recon.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _repo(tmp_path):
    con = sqlite3.connect(tmp_path / "t.db")
    con.row_factory = sqlite3.Row
    con.execute("CREATE TABLE engine_tape (ts REAL, window_id TEXT, "
                "kind TEXT)")
    now = time.time()
    con.execute("INSERT INTO engine_tape VALUES (?, 'w-recent', 'SHADOW')",
                (now,))
    con.commit()

    def qfn(sql, params=()):
        return con.execute(sql, params).fetchall()

    return qfn, now


def test_should_clear_halt_only_recon_set():
    mod = _load()
    assert mod.should_clear_halt("pilot-recon mismatch: no shadow twin ...")
    assert not mod.should_clear_halt("R1 equity floor breached: ...")
    assert not mod.should_clear_halt("manual kill by operator")
    assert not mod.should_clear_halt(None)
    assert not mod.should_clear_halt("")


def test_old_fill_without_twin_skipped(tmp_path):
    mod = _load()
    qfn, now = _repo(tmp_path)
    fills = [{"window_id": "w-oct", "ts": now - 38 * 86400.0}]
    assert mod.missing_shadow_twins(qfn, fills, now, 14.0) == []


def test_recent_fill_without_twin_flagged(tmp_path):
    mod = _load()
    qfn, now = _repo(tmp_path)
    fills = [{"window_id": "w-gone", "ts": now - 3600.0}]
    out = mod.missing_shadow_twins(qfn, fills, now, 14.0)
    assert out == ["no shadow twin for live fill w-gone"]


def test_recent_fill_with_twin_ok(tmp_path):
    mod = _load()
    qfn, now = _repo(tmp_path)
    fills = [{"window_id": "w-recent", "ts": now}]
    assert mod.missing_shadow_twins(qfn, fills, now, 14.0) == []
