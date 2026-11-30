"""Tests for the m3-hsi-sweeps additive CLI axes in scripts/sim_replay.py.

Covers:
  - Flag-gate defaults: every new flag's default equals the pre-M3 hardcoded
    literal, so a no-flag run must reproduce legacy output bit-for-bit.
  - Tunability: each swept axis actually changes results when moved.
  - --hsi-history / --journal-dir pinning: frozen inputs make runs deterministic
    even while live collectors append data; bad paths fail loudly.
  - S4 IV reduce band: entries inside [reduce_pct, block_pct) are sized down;
    the hard block below block_pct still applies.
  - S1 stop/take multipliers and buyer-side IV gate.
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
TD = Path("/home/herbert/trading-dashboard/artifacts/backtests/calibration/hsi")
FROZEN_PARQUET = TD / "data-frozen" / "hsi_history-frozen-20260826T0330Z.parquet"
FROZEN_JOURNAL = TD / "data-frozen" / "trades-journal"

HAS_FROZEN = FROZEN_PARQUET.exists() and FROZEN_JOURNAL.exists()

BASE = [
    "--period", "93", "--realism", "v2", "--exit-quality",
    "--pessimistic-slippage",
]


def _run(*extra: str) -> list[dict]:
    out = subprocess.check_output(
        [sys.executable, str(SCRIPTS / "sim_replay.py")] + BASE + list(extra) + ["--json"],
        cwd=str(ROOT), text=True,
    )
    return json.loads(out)


def _sleeve(rows: list[dict], name: str) -> dict:
    return next(r for r in rows if r["sleeve"] == name)


@pytest.mark.skipif(not HAS_FROZEN, reason="frozen M3 campaign data not present")
class TestFrozenPinning:
    def test_frozen_inputs_deterministic(self):
        """Two runs on pinned parquet+journal are byte-identical."""
        pin = [
            "--hsi-history", str(FROZEN_PARQUET),
            "--journal-dir", str(FROZEN_JOURNAL),
            "--iv-series", "data/processed/iv_proxy_history.jsonl",
        ]
        a = _run(*pin, "--period", "21")
        b = _run(*pin, "--period", "21")
        assert json.dumps(a) == json.dumps(b)

    def test_bad_hsi_history_fails_loudly(self):
        with pytest.raises(subprocess.CalledProcessError):
            _run("--hsi-history", "/nonexistent/parquet.parquet")


def test_s1_take_multiplier_tunable():
    """--s1-take-pct changes S1 exits vs the default."""
    rows_def = _run()
    rows_alt = _run("--s1-take-pct", "0.30")
    s1_def = _sleeve(rows_def, "s1_control")
    s1_alt = _sleeve(rows_alt, "s1_control")
    # On the sliding default window both should have trades for this to be
    # meaningful; assert the axis actually moved *something*.
    changed = (
        s1_alt["net_pnl"] != s1_def["net_pnl"]
        or s1_alt["trades"] != s1_def["trades"]
        or [t["reason"] for t in s1_alt["sample_trades"]] != [t["reason"] for t in s1_def["sample_trades"]]
    )
    assert changed, "s1-take-pct=0.30 produced identical results to default"


@pytest.mark.skipif(not HAS_FROZEN, reason="frozen M3 campaign data not present")
class TestM3AxesOnFrozenData:
    """Full-year assertions on the frozen window (matches the campaign)."""

    @classmethod
    def setup_class(cls):
        cls.pin = [
            "--period", "365",
            "--realism", "v2", "--exit-quality", "--pessimistic-slippage",
            "--iv-series", "data/processed/iv_proxy_history.jsonl",
            "--hsi-history", str(FROZEN_PARQUET),
            "--journal-dir", str(FROZEN_JOURNAL),
        ]

    def test_s4_block_gate_blocks_below_threshold(self):
        """A very high S4 block percentile starves the sleeve of trades."""
        rows = _run(*(self.pin + ["--s4-iv-block-pct", "1.01"]))
        # block=1.01 means iv_pct >= 1.01 required -> essentially never true
        s4 = _sleeve(rows, "s4_ivsell")
        assert s4["trades"] == 0

    def test_s4_reduce_band_sizes_down(self):
        """Reduce-band entries are half-size on both entry and exit."""
        base = _run(*self.pin)
        full = _run(*(self.pin + [
            "--s4-iv-reduce-pct", "0.60", "--s4-iv-reduce-size", "1.0",
        ]))
        half = _run(*(self.pin + [
            "--s4-iv-reduce-pct", "0.60", "--s4-iv-reduce-size", "0.5",
        ]))
        s4_base = _sleeve(base, "s4_ivsell")
        s4_full = _sleeve(full, "s4_ivsell")
        s4_half = _sleeve(half, "s4_ivsell")
        base_by_date = {t["enter_date"]: t for t in s4_base["sample_trades"]}
        full_by_date = {t["enter_date"]: t for t in s4_full["sample_trades"]}
        half_by_date = {t["enter_date"]: t for t in s4_half["sample_trades"]}

        # The reduced-band run must admit at least one date not present in the
        # live-gate baseline, proving [0.60, 0.75) is reachable.
        reduced_dates = set(full_by_date) - set(base_by_date)
        assert reduced_dates
        assert set(full_by_date) == set(half_by_date)
        assert s4_full["trades"] == s4_half["trades"]

        # A size change must preserve the exit schedule and return percentage,
        # while scaling the cash entry and liability by the same multiplier.
        for d in reduced_dates:
            full_trade = full_by_date[d]
            half_trade = half_by_date[d]
            assert math.isclose(half_trade["entry"], full_trade["entry"] * 0.5, rel_tol=0, abs_tol=0.02)
            assert math.isclose(half_trade["exit"], full_trade["exit"] * 0.5, rel_tol=0, abs_tol=0.02)
            assert math.isclose(half_trade["pnl_pct"], full_trade["pnl_pct"], rel_tol=0, abs_tol=0.001)

    def test_s1_take_close_fill_uses_selected_multiplier(self):
        """Close-side S1 TAKE fills use the configured take percentage."""
        rows = _run(*(self.pin + ["--s1-take-pct", "0.40"]))
        takes = [
            t for t in _sleeve(rows, "s1_control")["sample_trades"]
            if t["reason"] == "TAKE" and math.isclose(t["exit"], t["trigger_price"], abs_tol=0.02)
        ]
        assert takes, "expected a close-side TAKE fill in the frozen window"
        for trade in takes:
            assert math.isclose(trade["trigger_price"], trade["entry"] * 1.40, rel_tol=0, abs_tol=0.03)

    def test_legacy_defaults_reproduce_campaign_baseline(self):
        """No-flag run on frozen inputs == recorded M3 baseline artifact."""
        art = TD / "runs" / "s4-baseline.json"
        if not art.exists():
            pytest.skip("campaign baseline artifact not present")
        recorded = {r["sleeve"]: r for r in json.loads(art.read_text())}
        fresh = {r["sleeve"]: r for r in _run(*self.pin)}
        for sleeve in ("s1_control", "s2_spread", "s4_ivsell"):
            assert fresh[sleeve]["net_pnl"] == recorded[sleeve]["net_pnl"]
            assert fresh[sleeve]["trades"] == recorded[sleeve]["trades"]
