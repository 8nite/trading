"""Daily P&L day-window attribution (hsi.appr-pnl-day-attribution-2026-09-22).

Realized P&L must only count closes that executed on the target HKT trading
day. Regression: 09-22's report re-listed 09-21's closes (-31 HKD) because
_load_journal_rows accepted every CLOSED row from the prior-day file.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from hsi.pnl import _load_journal_rows


def _write(dir_: Path, name: str, rows: list[dict]) -> None:
    dir_.mkdir(parents=True, exist_ok=True)
    (dir_ / name).write_text("\n".join(json.dumps(r) for r in rows) + "\n")


def _close(ts: str, order_id: str = "999", code: str = "HK.HSI260925C25000000") -> dict:
    return {
        "ts": ts, "kind": "monitor", "action": "CLOSE_DTE_URGENCY",
        "order_id": order_id, "status": "CLOSED", "code": code,
        "qty": 1, "current_bid": 139.0,
    }


def test_target_day_only(tmp_path: Path) -> None:
    _write(tmp_path, "trades-2026-09-21.jsonl", [
        _close("2026-09-21T02:30:00+00:00", order_id="8360932"),
        _close("2026-09-21T06:30:00+00:00", order_id="8361667"),
    ])
    _write(tmp_path, "trades-2026-09-22.jsonl", [
        _close("2026-09-22T02:30:00+00:00", order_id="9000000"),
        {"kind": "skip", "ts": "2026-09-22T01:00:00+00:00"},
    ])

    _, closes_21 = _load_journal_rows(tmp_path, date(2026, 9, 21))
    assert [c["order_id"] for c in closes_21] == ["8360932", "8361667"]

    _, closes_22 = _load_journal_rows(tmp_path, date(2026, 9, 22))
    assert [c["order_id"] for c in closes_22] == ["9000000"]


def test_interleaved_stamp_uses_ts_not_file(tmp_path: Path) -> None:
    # A prior-day close stored in the target file must NOT be credited to the
    # target day; a target-day close stored in the prior file MUST be.
    _write(tmp_path, "trades-2026-09-21.jsonl", [
        _close("2026-09-22T05:00:00+00:00", order_id="day22-open-early"),
    ])
    _write(tmp_path, "trades-2026-09-22.jsonl", [
        _close("2026-09-21T05:00:00+00:00", order_id="day21-stray"),
    ])

    _, closes_22 = _load_journal_rows(tmp_path, date(2026, 9, 22))
    assert [c["order_id"] for c in closes_22] == ["day22-open-early"]


def test_giveback_close_counts(tmp_path: Path) -> None:
    # Regression 2026-10-09: CLOSE_GIVEBACK CLOSED rows were silently dropped
    # from realized P&L (reported closed 1 / -79, journal held 2 / -90).
    row = _close("2026-10-09T07:15:00+00:00", order_id="8449837")
    row["action"] = "CLOSE_GIVEBACK"
    _write(tmp_path, "trades-2026-10-09.jsonl", [row])

    _, closes = _load_journal_rows(tmp_path, date(2026, 10, 9))
    assert [c["order_id"] for c in closes] == ["8449837"]


def test_eod_close_counts(tmp_path: Path) -> None:
    # Regression 2026-11-14: CLOSE_EOD CLOSED rows (intraday-only CALL
    # flatten, 2026-10-19) were silently dropped from realized P&L —
    # the 11-04 s1_control EOD-flatten win (+115 HKD) never counted.
    row = _close("2026-11-04T07:30:00+00:00", order_id="8545500")
    row["action"] = "CLOSE_EOD"
    _write(tmp_path, "trades-2026-11-04.jsonl", [row])

    _, closes = _load_journal_rows(tmp_path, date(2026, 11, 4))
    assert [c["order_id"] for c in closes] == ["8545500"]