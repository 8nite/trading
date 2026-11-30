"""Unit and validation contract tests for HSI sim_replay Realism v2.

Verifies:
  - VAL-HSI-001: Bar-gap stop fills at open, not trigger price.
  - VAL-HSI-002: Seed determinism end-to-end and inter-seed variance.
  - VAL-HSI-003: Pessimistic slippage sweep (PF spread < 2x, draws within [-84%, -26%]).
  - VAL-HSI-004: Old vs New realism comparison mode and promotion verdicts.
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


def test_val_hsi_001_bar_gap_stop_fill():
    """VAL-HSI-001: Bar-gap stop fills at open (worse than trigger price)."""
    # 1. Run with gap-fill rule active vs disabled
    cmd_gap = [sys.executable, str(SCRIPTS / "sim_replay.py"), "--period", "93", "--seed", "42", "--no-pessimistic-slippage", "--json"]
    cmd_nogap = [sys.executable, str(SCRIPTS / "sim_replay.py"), "--period", "93", "--seed", "42", "--no-pessimistic-slippage", "--no-gap-fill", "--json"]

    res_gap = json.loads(subprocess.check_output(cmd_gap, cwd=str(ROOT), text=True))
    res_nogap = json.loads(subprocess.check_output(cmd_nogap, cwd=str(ROOT), text=True))

    s1_gap = next(r for r in res_gap if r["sleeve"] == "s1_control")
    s1_nogap = next(r for r in res_nogap if r["sleeve"] == "s1_control")

    # Realism flag reported active
    assert s1_gap["realism_model"] == "v2"
    assert s1_gap["gap_fill_rule"] is True
    assert s1_nogap["gap_fill_rule"] is False

    # Find gapped trades and verify exit price is worse than trigger
    gapped_trades = [t for t in s1_gap["sample_trades"] if t["gap_at_open"]]
    assert len(gapped_trades) > 0, "Expected at least one gapped trade in historical window"

    for tg, tn in zip(s1_gap["sample_trades"], s1_nogap["sample_trades"]):
        if tg["gap_at_open"]:
            # Exit price should be worse (strictly lower for long option) than trigger
            assert tg["exit"] < tg["trigger_price"]
            # PnL under gap-fill should be strictly worse than under trigger-fill
            assert tg["pnl"] < tn["pnl"]

    # Overall profit factor and net PnL should be strictly lower under gap filling
    assert s1_gap["net_pnl"] < s1_nogap["net_pnl"]
    assert s1_gap["profit_factor"] < s1_nogap["profit_factor"]


def test_val_hsi_002_seed_determinism():
    """VAL-HSI-002: Seed determinism and inter-seed variance.

    Staleness note (m2-hsi-test-staleness-fix): this test originally asserted
    strict inequality of the 2dp-ROUNDED profit factors between seeds 42 and
    43. As the live collector grows hsi_history.parquet (the sliding replay
    window shifts), both seeds' S1 PF can legitimately round to the same 2dp
    value while remaining distinct in full precision (observed: PF_full
    0.29046293 vs 0.29088035 -> both "0.29"; net_pnl can likewise collide at
    its 1dp JSON rounding). That collision is a rounding artifact, not lost
    determinism, so divergence is now asserted across ANY emitted granularity:
    (a) full-precision profit_factor_full (additive sim_replay JSON field),
    else (b) rounded net_pnl, else (c) the trade records themselves. The
    contract intent is unchanged: different seeds must NOT produce identical
    results.
    """
    cmd_42_a = [sys.executable, str(SCRIPTS / "sim_replay.py"), "--seed", "42", "--pessimistic-slippage", "--json"]
    cmd_42_b = [sys.executable, str(SCRIPTS / "sim_replay.py"), "--seed", "42", "--pessimistic-slippage", "--json"]
    cmd_43 = [sys.executable, str(SCRIPTS / "sim_replay.py"), "--seed", "43", "--pessimistic-slippage", "--json"]

    out_42_a = subprocess.check_output(cmd_42_a, cwd=str(ROOT), text=True)
    out_42_b = subprocess.check_output(cmd_42_b, cwd=str(ROOT), text=True)
    out_43 = subprocess.check_output(cmd_43, cwd=str(ROOT), text=True)

    # Bit-for-bit identical JSON
    assert out_42_a == out_42_b

    # Parsing payloads
    res_42 = json.loads(out_42_a)
    res_43 = json.loads(out_43)

    # Headline numbers match exactly between identical seeds
    for r_a, r_b in zip(res_42, json.loads(out_42_b)):
        assert r_a["net_pnl"] == r_b["net_pnl"]
        assert r_a["profit_factor"] == r_b["profit_factor"]
        assert r_a["expectancy"] == r_b["expectancy"]
        assert len(r_a["sample_trades"]) == len(r_b["sample_trades"])

    # Different seeds diverge
    s1_42 = next(r for r in res_42 if r["sleeve"] == "s1_control")
    s1_43 = next(r for r in res_43 if r["sleeve"] == "s1_control")

    # Rounding-tolerant divergence check: seeds must not produce IDENTICAL
    # results, compared at the finest granularity the payload offers. JSON
    # headline fields are rounded (PF to 2dp, net to 1dp) and can legitimately
    # collide on short/sliding windows, so require divergence in ANY of:
    # full-precision PF (additive field), rounded net, or the trade records.
    assert (
        s1_42.get("profit_factor_full") != s1_43.get("profit_factor_full")
        or s1_42["net_pnl"] != s1_43["net_pnl"]
        or s1_42["sample_trades"] != s1_43["sample_trades"]
    ), "Different seeds produced identical S1 results (determinism broken)"


def test_val_hsi_003_pessimistic_slippage_sweep():
    """VAL-HSI-003: Sweep across seeds with calibrated slippage draws [-84%, -26%]."""
    cmd = [sys.executable, str(SCRIPTS / "sim_replay.py"), "--sweep", "1,2,3,4,5", "--pessimistic-slippage", "--json"]
    out = subprocess.check_output(cmd, cwd=str(ROOT), text=True)
    payload = json.loads(out)

    assert "seeds" in payload
    assert payload["seeds"] == [1, 2, 3, 4, 5]

    # Check sweep runs
    assert len(payload["sweep_runs"]) == 15  # 5 seeds x 3 sleeves
    for run in payload["sweep_runs"]:
        assert isinstance(run["expectancy"], (int, float))
        assert math.isfinite(run["expectancy"])
        assert isinstance(run["net_pnl"], (int, float))
        assert math.isfinite(run["net_pnl"])

    # Check sleeve summary spread < 2x
    for summary in payload["sleeve_summary"]:
        assert summary["spread_bounded"] is True
        assert summary["pf_spread"] < 2.0
        assert math.isfinite(summary["min_expectancy"])
        assert math.isfinite(summary["median_expectancy"])
        assert math.isfinite(summary["max_expectancy"])

    # Check realized slippage distribution falls within [-84%, -26%]
    dist = payload["slippage_distribution"]
    assert dist["count"] > 0
    assert dist["in_calibrated_band"] is True
    assert dist["min"] >= -0.84 - 1e-6
    assert dist["max"] <= -0.26 + 1e-6
    assert -0.84 <= dist["median"] <= -0.26


def test_val_hsi_004_old_vs_new_comparison():
    """VAL-HSI-004: Comparison output comparing old vs new realism with promotion verdict."""
    cmd = [sys.executable, str(SCRIPTS / "sim_replay.py"), "--compare", "--seed", "42", "--json"]
    out = subprocess.check_output(cmd, cwd=str(ROOT), text=True)
    payload = json.loads(out)

    assert "old_realism" in payload
    assert "new_realism" in payload
    assert "comparison" in payload

    sleeves = {r["sleeve"] for r in payload["comparison"]}
    assert sleeves == {"s1_control", "s2_spread", "s4_ivsell"}

    for comp in payload["comparison"]:
        assert "old_pf" in comp
        assert "new_pf" in comp
        assert "old_expectancy" in comp
        assert "new_expectancy" in comp
        assert "old_avg_day_pnl" in comp
        assert "new_avg_day_pnl" in comp
        assert "promotion_bar" in comp
        assert "verdict" in comp
        assert "PROMOTED" in comp["verdict"] or "REJECTED" in comp["verdict"]
