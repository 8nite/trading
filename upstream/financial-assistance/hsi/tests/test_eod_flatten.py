"""EOD-flatten + entry-day urgency-exemption tests — pure helpers, no broker."""
import sys
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hsi.position_monitor import (  # noqa: E402
    _entry_opened_today_hkt,
    _eod_flatten_hit,
)
from hsi.time_window import HKT  # noqa: E402


def _hkt(y, mo, d, h, mi):
    return datetime(y, mo, d, h, mi, tzinfo=HKT)


def _cfg(enabled=True):
    return {"strategy": {"eod_flatten_calls": {"enabled": enabled, "from_hkt": "15:15"}}}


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


def test_entry_opened_today_hkt():
    # 06:00 UTC = 14:00 HKT same day
    assert _entry_opened_today_hkt("2026-10-20T06:00:00+00:00", date(2026, 10, 20)) is True
    assert _entry_opened_today_hkt("2026-10-19T16:00:00+00:00", date(2026, 10, 20)) is True  # 00:00 HKT crossover
    assert _entry_opened_today_hkt("2026-10-19T06:00:00+00:00", date(2026, 10, 20)) is False
    assert _entry_opened_today_hkt(None, date(2026, 10, 20)) is False
    assert _entry_opened_today_hkt("garbage", date(2026, 10, 20)) is False
    # naive timestamps treated as UTC
    assert _entry_opened_today_hkt("2026-10-20T06:00:00", date(2026, 10, 20)) is True
