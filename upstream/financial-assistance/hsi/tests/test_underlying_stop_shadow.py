"""Underlying-stop shadow wiring — journal-only, never drives exits."""
import json
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hsi.position_monitor import (  # noqa: E402
    _atr14_latest,
    _journal_actions,
    PositionAction,
    monitor_positions,
    shadow_adverse_pts,
    shadow_stop_hit,
)
from hsi.time_window import HKT  # noqa: E402

CODE = "HK.HSI261218C22650000"


def test_shadow_helpers():
    assert shadow_adverse_pts("CALL", 22000.0, 21800.0) == 200.0
    assert shadow_adverse_pts("PUT", 22000.0, 21800.0) == -200.0
    assert shadow_adverse_pts(None, 22000.0, 21800.0) is None
    assert shadow_stop_hit(200.0, 250.0, 0.7) is True    # 200 >= 175
    assert shadow_stop_hit(100.0, 250.0, 0.7) is False
    assert shadow_stop_hit(None, 250.0) is False
    assert shadow_stop_hit(999.0, None) is False


def test_atr14_latest_from_parquet(tmp_path):
    rows = [{"date": f"2026-12-{i + 1:02d}", "high": 110.0, "low": 90.0, "close": 100.0}
            for i in range(20)]
    p = tmp_path / "bars.parquet"
    pd.DataFrame(rows).to_parquet(p)
    assert _atr14_latest(p) == pytest.approx(20.0)
    assert _atr14_latest(tmp_path / "missing.parquet") is None


def test_journal_writes_shadow_fields_only_when_set(tmp_path):
    a = PositionAction(code=CODE, action="HOLD", reason="x", qty=1, entry_cost=168.0,
                       current_bid=160.0, current_ask=162.0, pnl_pct=-0.05,
                       shadow_spot=21800.0, shadow_entry_spot=22000.0,
                       shadow_adverse_pts=200.0, shadow_atr=250.0, shadow_stop_hit=True)
    b = PositionAction(code=CODE, action="HOLD", reason="y", qty=1, entry_cost=168.0,
                       current_bid=160.0, current_ask=162.0, pnl_pct=-0.05)
    _journal_actions([a, b], tmp_path, today=datetime(2026, 12, 14).date())
    rows = [json.loads(x) for x in (tmp_path / "trades-2026-12-14.jsonl").read_text().splitlines()]
    assert rows[0]["shadow_stop_hit"] is True
    assert rows[0]["shadow_adverse_pts"] == 200.0
    assert "shadow_spot" not in rows[1]


class _FakeQuoteCtx:
    def __init__(self, spot):
        self.spot = spot

    def get_market_snapshot(self, codes):
        df = pd.DataFrame([{
            "code": codes[0], "bid_price": 160.0, "ask_price": 162.0,
            "last_price": 161.0,
        }])
        return 0, df


class _FakeClient:
    """Minimal monitor stub: positions + quotes + spot snapshot."""

    def __init__(self, spot):
        self._quote_ctx = _FakeQuoteCtx(spot)
        self._spot = spot

    def positions(self):
        return pd.DataFrame([{"code": CODE, "qty": 1}])

    def hsi_snapshot(self):
        return pd.DataFrame([{"last_price": self._spot}])


def _cfg(enabled=True):
    return {"strategy": {
        "underlying_stop_shadow": {"enabled": enabled, "atr_mult": 0.7},
        "stops_by_dte": [{"dte_max": 35, "stop_loss_pct": 0.4, "take_profit_pct": 1.5,
                          "trail_activate_pct": 0.25, "trail_pct": 0.2}],
        "max_hold_days": 4,
    }}


def _seed_journal(journal_dir: Path):
    journal_dir.mkdir(parents=True, exist_ok=True)
    row = {"date": "2026-12-14", "ts": "2026-12-14T01:35:00+00:00", "kind": "trade",
           "status": "SUBMITTED", "strategy_id": "s5_explore", "direction": "CALL",
           "code": CODE, "qty": 1, "ask": 168.0, "expiry": "2026-12-18",
           "contract_multiplier": 50.0, "order_id": "1"}
    (journal_dir / "trades-2026-12-14.jsonl").write_text(json.dumps(row) + "\n")


def test_shadow_two_cycles_hit_without_changing_action(tmp_path):
    journal = tmp_path / "journal"
    state = tmp_path / "state"
    _seed_journal(journal)
    now = datetime(2026, 12, 14, 10, 0, tzinfo=HKT)

    # Cycle 1: entry spot recorded (adverse 0, no hit), action stays HOLD.
    acts = monitor_positions(_FakeClient(22000.0), journal, cfg=_cfg(), dry_run=True,
                             state_dir=state, now_hkt=now)
    assert acts[0].action == "HOLD"
    assert acts[0].shadow_entry_spot == 22000.0
    assert acts[0].shadow_stop_hit is False

    # Cycle 2: spot -400pts adverse for a CALL -> shadow hit, STILL HOLD.
    acts = monitor_positions(_FakeClient(21600.0), journal, cfg=_cfg(), dry_run=True,
                             state_dir=state, now_hkt=now)
    assert acts[0].action == "HOLD"
    assert acts[0].shadow_adverse_pts == 400.0
    assert acts[0].shadow_stop_hit is True

    rows = [json.loads(x) for x in (journal / "trades-2026-12-14.jsonl").read_text().splitlines()]
    mon = [r for r in rows if r.get("kind") == "monitor"]
    assert mon[-1]["shadow_stop_hit"] is True
    assert all(r.get("shadow_spot") is not None for r in mon)


def test_shadow_disabled_default_no_spot_needed(tmp_path):
    journal = tmp_path / "journal"
    _seed_journal(journal)
    now = datetime(2026, 12, 14, 10, 0, tzinfo=HKT)
    acts = monitor_positions(_FakeClient(22000.0), journal, cfg={"strategy": {}},
                             dry_run=True, state_dir=tmp_path / "state", now_hkt=now)
    assert acts[0].shadow_spot is None
    assert acts[0].shadow_stop_hit is False
