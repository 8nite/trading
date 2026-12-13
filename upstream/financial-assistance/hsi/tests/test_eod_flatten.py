"""EOD-flatten + entry-day urgency-exemption tests — pure helpers, no broker."""
import sys
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hsi.position_monitor import (  # noqa: E402
    _entry_opened_today_hkt,
    _eod_flatten_hit,
    _load_entry_costs,
)
from hsi.time_window import HKT  # noqa: E402


def _hkt(y, mo, d, h, mi):
    return datetime(y, mo, d, h, mi, tzinfo=HKT)


def _cfg(enabled=True, from_hkt="15:15"):
    return {"strategy": {"eod_flatten_calls": {"enabled": enabled, "from_hkt": from_hkt}}}


def test_eod_fires_for_naked_call_at_last_afternoon_run():
    assert _eod_flatten_hit(direction="CALL", strategy_id="s5_explore",
                            now_hkt=_hkt(2026, 10, 20, 15, 15), cfg=_cfg()) is True
    assert _eod_flatten_hit(direction="CALL", strategy_id="s1_control",
                            now_hkt=_hkt(2026, 10, 20, 15, 29), cfg=_cfg()) is True


def test_eod_skipped_before_cutoff_and_outside_afternoon():
    assert _eod_flatten_hit(direction="CALL", strategy_id="s5_explore",
                            now_hkt=_hkt(2026, 10, 20, 15, 0), cfg=_cfg()) is False
    assert _eod_flatten_hit(direction="CALL", strategy_id="s5_explore",
                            now_hkt=_hkt(2026, 10, 20, 10, 0), cfg=_cfg()) is False
    assert _eod_flatten_hit(direction="CALL", strategy_id="s5_explore",
                            now_hkt=_hkt(2026, 10, 20, 15, 45), cfg=_cfg()) is False


def test_eod_two_slot_window_from_1500():
    """2026-12-13 widening: from_hkt 15:00 gives monitor slots 15:00+15:15,
    so a deferred 15:00 close retries at 15:15 instead of holding overnight."""
    cfg = _cfg(from_hkt="15:00")
    assert _eod_flatten_hit(direction="CALL", strategy_id="s5_explore",
                            now_hkt=_hkt(2026, 12, 14, 15, 0), cfg=cfg) is True
    assert _eod_flatten_hit(direction="CALL", strategy_id="s5_explore",
                            now_hkt=_hkt(2026, 12, 14, 15, 15), cfg=cfg) is True
    assert _eod_flatten_hit(direction="CALL", strategy_id="s5_explore",
                            now_hkt=_hkt(2026, 12, 14, 14, 45), cfg=cfg) is False


def test_eod_skipped_for_puts_spreads_and_disabled():
    assert _eod_flatten_hit(direction="PUT", strategy_id="s5_explore",
                            now_hkt=_hkt(2026, 10, 20, 15, 15), cfg=_cfg()) is False
    assert _eod_flatten_hit(direction="CALL", strategy_id="s2_spread",
                            now_hkt=_hkt(2026, 10, 20, 15, 15), cfg=_cfg()) is False
    assert _eod_flatten_hit(direction="CALL", strategy_id="s4_ivsell",
                            now_hkt=_hkt(2026, 10, 20, 15, 15), cfg=_cfg()) is False
    assert _eod_flatten_hit(direction="CALL", strategy_id="s5_explore",
                            now_hkt=_hkt(2026, 10, 20, 15, 15), cfg=_cfg(False)) is False
    assert _eod_flatten_hit(direction="CALL", strategy_id="s5_explore",
                            now_hkt=_hkt(2026, 10, 20, 15, 15), cfg={}) is False


def test_load_entry_costs_monitor_rows_do_not_clobber_identity(tmp_path):
    """Regression (2026-12-13): MONITOR rows overwrite direction/opened_at,
    which disabled EOD CALL-flatten (direction=None) and max_hold_days
    (opened_at refreshed every cycle) on the 2026-12-09 CALL (-79% STOP)."""
    import json as _json

    rows = [
        {"kind": "trade", "status": "SUBMITTED", "code": "HK.HSI261218C22650000",
         "direction": "CALL", "strategy_id": "s5_explore", "qty": 1,
         "ask": 168.0, "expiry": "2026-12-18", "ts": "2026-12-09T06:00:33+00:00",
         "contract_multiplier": 50.0},
        {"kind": "monitor", "status": "MONITOR", "code": "HK.HSI261218C22650000",
         "strategy_id": "s5_explore", "qty": 1, "entry_cost": 168.0,
         "current_bid": 168.0, "ts": "2026-12-09T07:15:03+00:00"},
    ]
    (tmp_path / "trades-2026-12-09.jsonl").write_text(
        "\n".join(_json.dumps(r) for r in rows) + "\n")
    e = _load_entry_costs(tmp_path)["HK.HSI261218C22650000"]
    assert e["direction"] == "CALL"
    assert e["opened_at"] == "2026-12-09T06:00:33+00:00"
    assert e["expiry"] == "2026-12-18"
    assert e["strategy_id"] == "s5_explore"
    # ...and the EOD gate sees the preserved identity at 15:15 HKT.
    assert _eod_flatten_hit(direction=e["direction"], strategy_id=e["strategy_id"],
                            now_hkt=_hkt(2026, 12, 9, 15, 15), cfg=_cfg()) is True


def test_entry_opened_today_hkt():
    # 06:00 UTC = 14:00 HKT same day
    assert _entry_opened_today_hkt("2026-10-20T06:00:00+00:00", date(2026, 10, 20)) is True
    assert _entry_opened_today_hkt("2026-10-19T16:00:00+00:00", date(2026, 10, 20)) is True  # 00:00 HKT crossover
    assert _entry_opened_today_hkt("2026-10-19T06:00:00+00:00", date(2026, 10, 20)) is False
    assert _entry_opened_today_hkt(None, date(2026, 10, 20)) is False
    assert _entry_opened_today_hkt("garbage", date(2026, 10, 20)) is False
    # naive timestamps treated as UTC
    assert _entry_opened_today_hkt("2026-10-20T06:00:00", date(2026, 10, 20)) is True
