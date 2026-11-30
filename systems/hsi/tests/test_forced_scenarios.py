"""Unit tests for the HSI Pinned-Input & Forced-Scenario Test Harness.

Verifies:
  - Mock Futu contracts & offline trade/quote simulation.
  - Decision engine replay determinism & multi-factor aggregation.
  - Position monitor scenarios: min-hold throttle, bypass thresholds, noise band, giveback close.
  - Cooldown isolation & direction gating.
  - Degenerate input guard & s1 invariance.
  - Zero journal pollution in production directories (memory/trades/ and data/state/).
"""
from __future__ import annotations

import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

from hsi.config import load_settings
from hsi.cooldown import cooldown_status, reentry_cooldown_status
from hsi.execution import execute_trade
from hsi.harness import (
    DecisionScenarioRunner,
    MockFutuClient,
    MockQuoteContext,
    MockTradeContext,
    MonitorScenarioRunner,
    SignalSnapshot,
    SyntheticPosition,
    scenario_conflicted_signals,
    scenario_degenerate_guard,
    scenario_giveback_close,
    scenario_min_hold_throttle,
    scenario_noise_band,
    scenario_oscillating_series,
    scenario_reentry_cooldown,
    scenario_s1_invariance,
)
from hsi.journal import (
    REASON_BYPASS_GAIN,
    REASON_BYPASS_LOSS,
    REASON_GIVEBACK_CLOSE,
    REASON_MIN_HOLD_BLOCK,
    REASON_NOISE_BAND_BLOCK,
    SKIP_REENTRY_COOLDOWN,
    get_combine_mode,
    get_combine_smoothing,
    get_variant,
    journal_decision,
    journal_skip,
)
from hsi.position_monitor import PositionAction, monitor_positions
from hsi.strategy import TradeIdea
from hsi.time_window import HKT


@pytest.fixture
def hsi_root() -> Path:
    return Path(__file__).resolve().parents[1]


@pytest.fixture
def scratch_dir(tmp_path: Path) -> Path:
    return tmp_path / "scratch"


def test_mock_futu_client_contracts():
    """Verify MockFutuClient responds to positions, quotes, and order operations offline."""
    positions_df = pd.DataFrame([{"code": "HK.HSI260929C26000000", "qty": 1}])
    quotes_map = {"HK.HSI260929C26000000": {"bid": 120.0, "ask": 122.0, "last": 121.0}}

    client = MockFutuClient(
        positions_df=positions_df,
        quotes_map=quotes_map,
        pending_order_ids=["ORD_PENDING_01"],
    )

    assert client.ping() is True
    pos = client.positions()
    assert len(pos) == 1
    assert pos.iloc[0]["code"] == "HK.HSI260929C26000000"

    # Quote snapshot contract
    ret, qdf = client._quote_ctx.get_market_snapshot(["HK.HSI260929C26000000"])
    assert ret == 0
    assert len(qdf) == 1
    assert qdf.iloc[0]["bid_price"] == 120.0
    assert qdf.iloc[0]["ask_price"] == 122.0

    # Trade query contract
    ret, tdf = client._trade_ctx.order_list_query()
    assert ret == 0
    assert len(tdf) == 1
    assert tdf.iloc[0]["order_id"] == "ORD_PENDING_01"

    # Limit order & cancel contracts
    order = client.place_limit_order("HK.HSI260929C26000000", "SELL", 1, 120.0)
    assert order["side"] == "SELL"
    assert len(client.placed_orders) == 1

    client.cancel_order("ORD_PENDING_01")
    assert "ORD_PENDING_01" in client.cancelled_orders

    client.close()
    assert client.closed is True


def test_decision_scenario_runner_determinism(scratch_dir: Path):
    """Verify DecisionScenarioRunner produces byte-identical results across repeated runs."""
    jdir = scratch_dir / "trades"
    runner = DecisionScenarioRunner(default_journal_dir=jdir)
    snapshot = SignalSnapshot(
        model_prob=0.62,
        ta_overall=0.75,
        macro_prob=0.55,
        futures_prob=0.60,
    )

    t_date = date(2026, 8, 21)
    dec1, row1 = runner.run_decision(snapshot, today=t_date)
    dec2, row2 = runner.run_decision(snapshot, today=t_date)

    assert dec1.final_prob == dec2.final_prob
    assert dec1.direction == dec2.direction
    assert dec1.confidence == dec2.confidence
    assert dec1.agreement == dec2.agreement
    assert dec1.rationale == dec2.rationale


def test_decision_series_oscillating(scratch_dir: Path):
    """Verify oscillating series crossing decision thresholds tracks flip count accurately."""
    jdir = scratch_dir / "trades"
    runner = DecisionScenarioRunner(default_journal_dir=jdir)
    series = [0.54, 0.46, 0.55, 0.45, 0.54]
    res = runner.run_series(series, start_date=date(2026, 8, 21))

    assert len(res["decisions"]) == 5
    assert res["directions"] == ["CALL", "PUT", "CALL", "PUT", "CALL"]
    assert res["flip_count"] == 4


def test_monitor_min_hold_throttle(scratch_dir: Path):
    """Verify min-hold throttle (<90 min) blocks neutral close but allows loss and gain bypass."""
    m_runner = MonitorScenarioRunner(scratch_dir=scratch_dir)
    try:
        res = scenario_min_hold_throttle(runner=m_runner)
        assert res["neutral_action"] == "HOLD"
        assert res["loss_bypass_action"] == "CLOSE_STOP"
        assert res["loss_bypass_pnl"] == pytest.approx(-0.04, rel=1e-3)
        assert res["gain_bypass_action"] == "CLOSE_TAKE"
        assert res["gain_bypass_pnl"] == pytest.approx(0.09, rel=1e-3)
    finally:
        m_runner.cleanup()


def test_monitor_noise_band(scratch_dir: Path):
    """Verify position monitor ignores sub-noise wiggle and closes upon threshold breach."""
    m_runner = MonitorScenarioRunner(scratch_dir=scratch_dir)
    try:
        res = scenario_noise_band(runner=m_runner)
        assert res["in_band_action"] == "HOLD"
        assert res["out_of_band_action"] == "CLOSE_STOP"
    finally:
        m_runner.cleanup()


def test_monitor_giveback_close(scratch_dir: Path):
    """Verify trailing giveback arming (peak >= 5%) and trigger logic (giveback >= 40%)."""
    m_runner = MonitorScenarioRunner(scratch_dir=scratch_dir)
    try:
        res = scenario_giveback_close(runner=m_runner)
        # Case A: +3% peak (< 5% arm threshold) -> unarmed, does not close on pullback
        assert res["case_a_unarmed"]["giveback_armed"] is False
        assert res["case_a_unarmed"]["action"] == "HOLD"

        # Case B: +6% peak (armed >= 5%), pullback 45% -> CLOSE_GIVEBACK
        assert res["case_b_armed_giveback"]["giveback_armed"] is True
        assert res["case_b_armed_giveback"]["action"] == "CLOSE_GIVEBACK"
        assert res["case_b_armed_giveback"]["reason_code"] == "GIVEBACK_CLOSE"

        # Case C: +6% peak (armed >= 5%), pullback 30% -> HOLD
        assert res["case_c_armed_holding"]["giveback_armed"] is True
        assert res["case_c_armed_holding"]["action"] == "HOLD"
    finally:
        m_runner.cleanup()


def test_reentry_cooldown_gating(scratch_dir: Path):
    """Verify consecutive losses & re-entry cooldown block same-direction while leaving opposite free."""
    res = scenario_reentry_cooldown(scratch_dir=scratch_dir)
    assert res["call_blocked"] is True
    assert res["reentry_call_blocked"] is True
    assert res["reentry_put_blocked"] is False
    assert res["reentry_call_later_blocked"] is False


def test_degenerate_guard():
    """Verify decision engine gracefully handles empty / neutral inputs without NaN or exception."""
    res = scenario_degenerate_guard()
    assert res["final_prob"] == 0.50
    assert res["direction"] == "HOLD"
    assert res["is_nan"] is False


def test_s1_invariance(scratch_dir: Path):
    """Verify s1 control path remains invariant across multiple sleeve simulations."""
    res = scenario_s1_invariance(scratch_dir=scratch_dir)
    assert res["identical"] is True
    assert res["final_prob_1"] == res["final_prob_2"]
    assert res["direction"] == "CALL"


def test_zero_journal_pollution(hsi_root: Path, scratch_dir: Path):
    """Verify harness runs leave memory/trades/ and production data/state/ untouched."""
    real_trades_dir = hsi_root / "memory" / "trades"
    real_state_dir = hsi_root / "data" / "state"

    # Record files and modification timestamps before harness execution
    before_trade_files = {p: p.stat().st_mtime for p in real_trades_dir.glob("*.jsonl")}
    before_state_files = {p: p.stat().st_mtime for p in real_state_dir.glob("*.json") if "_scratch" not in str(p)}

    # Run decision and monitor harness in isolated scratch directory
    d_runner = DecisionScenarioRunner(default_journal_dir=scratch_dir / "trades")
    m_runner = MonitorScenarioRunner(scratch_dir=scratch_dir)

    scenario_conflicted_signals(runner=d_runner, journal_dir=scratch_dir / "trades")
    scenario_oscillating_series(runner=d_runner, journal_dir=scratch_dir / "trades")
    scenario_min_hold_throttle(runner=m_runner)
    scenario_noise_band(runner=m_runner)
    scenario_giveback_close(runner=m_runner)
    scenario_reentry_cooldown(scratch_dir=scratch_dir / "cooldown")
    m_runner.cleanup()

    # Re-verify production files are strictly unchanged
    after_trade_files = {p: p.stat().st_mtime for p in real_trades_dir.glob("*.jsonl")}
    after_state_files = {p: p.stat().st_mtime for p in real_state_dir.glob("*.json") if "_scratch" not in str(p)}

    assert before_trade_files == after_trade_files, "Production memory/trades/ was polluted!"
    assert before_state_files == after_state_files, "Production data/state/ was modified!"


# ── VAL-HSI-005 .. 008, 019 Assertion Tests ──────────────────────────────

def test_val_hsi_005_flags_off_v07x_regression(scratch_dir: Path, hsi_root: Path):
    """VAL-HSI-005: Flags OFF -> bit-identical decision path regression to v07x."""
    cfg = load_settings(hsi_root / "config" / "settings.yaml")
    # Pin the flags-OFF (v07x legacy) profile explicitly: the live settings.yaml
    # may legitimately carry v07y flags ON (relative/smoothing), so the regression
    # target must not depend on mutable live defaults.
    cfg["strategy"]["combine"] = {"mode": "weighted", "smoothing": {"enabled": False, "span": 3}}
    # Verify pinned config has combine flags off
    assert get_combine_mode(cfg) == "weighted"
    assert get_combine_smoothing(cfg)[0] is False
    assert get_variant(cfg) == "v07x"

    jdir = scratch_dir / "trades_v07x"
    runner = DecisionScenarioRunner(default_journal_dir=jdir)
    snapshot = SignalSnapshot(
        model_prob=0.62,
        ta_overall=0.75,
        macro_prob=0.55,
        futures_prob=0.60,
        vol_prob=0.50,
        flow_prob=0.50,
    )

    t_date = date(2026, 8, 21)
    dec, row = runner.run_decision(snapshot, cfg=cfg, journal_dir=jdir, today=t_date)

    assert dec.combine_mode == "weighted"
    assert dec.smoothing_enabled is False
    assert row is not None
    assert row["variant"] == "v07x"
    assert row["combine_mode"] == "weighted"
    assert row["smoothing_enabled"] is False
    assert row["direction"] == "CALL"
    assert row["final_prob"] > 0.53


def test_val_hsi_006_conflicted_signals_conviction_reduction(scratch_dir: Path):
    """VAL-HSI-006: Flags ON -> relative combine cancels conflicting signals, lowering final_prob/conviction."""
    jdir = scratch_dir / "trades_conflicted"
    runner = DecisionScenarioRunner(default_journal_dir=jdir)

    # 1. Run under weighted combine (legacy)
    res_weighted = scenario_conflicted_signals(
        runner=runner,
        combine_mode="weighted",
        journal_dir=jdir / "weighted",
        today=date(2026, 8, 21),
    )

    # 2. Run under relative combine (v07y)
    res_relative = scenario_conflicted_signals(
        runner=runner,
        combine_mode="relative",
        journal_dir=jdir / "relative",
        today=date(2026, 8, 21),
    )

    # Relative combine should yield lower final_prob (closer to neutral 0.5) vs weighted false confidence
    assert res_relative["final_prob"] < res_weighted["final_prob"]
    assert res_weighted["direction"] == "CALL"
    assert res_relative["direction"] == "HOLD"  # Cancelled out into neutral band (< 0.53)
    assert res_relative["confidence"] < res_weighted["confidence"]

    # Verify journal attribution
    rel_row = res_relative["row"]
    assert rel_row is not None
    assert rel_row["variant"] == "v07y"
    assert rel_row["combine_mode"] == "relative"


def test_val_hsi_007_ewm_smoothing_reduces_flapping(scratch_dir: Path):
    """VAL-HSI-007: EWM smoothing reduces threshold flapping on oscillating inputs while tracking mean."""
    jdir = scratch_dir / "trades_smoothing"
    runner = DecisionScenarioRunner(default_journal_dir=jdir)

    # Unsmoothed series
    res_unsmoothed = scenario_oscillating_series(
        runner=runner,
        smoothing_enabled=False,
        journal_dir=jdir / "unsmoothed",
    )

    # Smoothed series (span=3)
    res_smoothed = scenario_oscillating_series(
        runner=runner,
        smoothing_enabled=True,
        smoothing_span=3,
        journal_dir=jdir / "smoothed",
    )

    # Flip count strictly decreases with smoothing
    assert res_unsmoothed["flip_count"] >= 4
    assert res_smoothed["flip_count"] < res_unsmoothed["flip_count"]
    assert res_smoothed["flip_count"] <= 1

    # Smoothed final level still tracks series mean within ±0.02
    assert abs(res_smoothed["mean_prob"] - res_unsmoothed["mean_prob"]) <= 0.02


def test_val_hsi_008_journal_rows_record_variant_and_combine_mode(scratch_dir: Path):
    """VAL-HSI-008: All journal rows (decision, skip, trade) record variant + combine_mode when v07y flags on."""
    jdir = scratch_dir / "trades_v07y_fields"
    t_date = date(2026, 8, 21)

    runner = DecisionScenarioRunner(default_journal_dir=jdir)
    snapshot = SignalSnapshot(model_prob=0.85, ta_overall=0.80)

    # 1. Journal decision row
    dec, dec_row = runner.run_decision(
        snapshot,
        combine_mode="relative",
        smoothing_enabled=True,
        smoothing_span=3,
        journal_dir=jdir,
        today=t_date,
    )
    assert dec_row is not None
    assert dec_row["variant"] == "v07y"
    assert dec_row["combine_mode"] == "relative"
    assert dec_row["smoothing_enabled"] is True
    assert dec_row["smoothing_span"] == 3

    # 2. Journal skip row
    journal_skip(
        jdir,
        variant="v07y",
        strategy_id="s1_control",
        reason_code="CONVICTION_LOW",
        combine_mode="relative",
        smoothing_enabled=True,
        smoothing_span=3,
        today=t_date,
    )

    # 3. Journal trade row
    idea = TradeIdea(
        direction="CALL",
        code="HK.HSI260929C26000000",
        name="HSI 2026-09-29 Call 26000",
        strike=26000.0,
        expiry="2026-09-29",
        delta=0.50,
        bid=100.0,
        ask=102.0,
        mid=101.0,
        spread_pct=0.02,
        qty=1,
        est_cost_hkd=10100.0,
        rationale="test trade",
    )
    mock_client = MockFutuClient()
    execute_trade(
        client=mock_client,
        idea=idea,
        journal_dir=jdir,
        max_open_positions=5,
        daily_loss_limit_hkd=50000.0,
        dry_run=True,
        today=t_date,
        variant="v07y",
        strategy_id="s1_control",
        combine_mode="relative",
        smoothing_enabled=True,
        smoothing_span=3,
    )

    # Read back all logged rows and check fields
    log_path = jdir / f"trades-{t_date.isoformat()}.jsonl"
    rows = [json.loads(line) for line in log_path.read_text().splitlines()]
    assert len(rows) == 3

    for r in rows:
        assert r["variant"] == "v07y"
        assert r["combine_mode"] == "relative"
        assert r["smoothing_enabled"] is True
        assert r["smoothing_span"] == 3


def test_val_hsi_019_flag_cross_product_and_degenerate_guard(scratch_dir: Path):
    """VAL-HSI-019: Flag cross-product (4 combinations), variant bump rule, and degenerate guard."""
    jdir = scratch_dir / "trades_matrix"
    runner = DecisionScenarioRunner(default_journal_dir=jdir)
    snapshot = SignalSnapshot(model_prob=0.60, ta_overall=0.60)
    t_date = date(2026, 8, 21)

    combinations = [
        # (mode, smoothing_enabled, expected_variant)
        ("weighted", False, "v07x"),
        ("weighted", True, "v07y"),
        ("relative", False, "v07y"),
        ("relative", True, "v07y"),
    ]

    for mode, sm_enabled, exp_variant in combinations:
        sub_jdir = jdir / f"{mode}_{sm_enabled}"
        dec, row = runner.run_decision(
            snapshot,
            combine_mode=mode,
            smoothing_enabled=sm_enabled,
            smoothing_span=3,
            journal_dir=sub_jdir,
            today=t_date,
        )
        assert dec.combine_mode == mode
        assert dec.smoothing_enabled == sm_enabled
        assert row is not None
        assert row["variant"] == exp_variant, f"Failed for mode={mode}, sm={sm_enabled}"
        assert row["combine_mode"] == mode
        assert row["smoothing_enabled"] == sm_enabled

    # Degenerate input guard test: p_up + p_down ~ 0
    res_degen = scenario_degenerate_guard(combine_mode="relative", journal_dir=jdir / "degen")
    assert res_degen["final_prob"] == 0.50
    assert res_degen["direction"] == "HOLD"
    assert res_degen["is_nan"] is False


# ── VAL-HSI-009 .. 013, 018, 020, 021 Exit Quality Tests ────────────────

def test_val_hsi_009_min_hold_blocks_early_close_and_bypass_thresholds(scratch_dir: Path):
    """VAL-HSI-009: Min-hold blocks early close (<90m); price-basis bypasses (loss <= -3%, gain >= +8%) close immediately."""
    m_runner = MonitorScenarioRunner(scratch_dir=scratch_dir)
    try:
        res = scenario_min_hold_throttle(runner=m_runner)
        # (a) Neutral P&L inside window -> blocked
        assert res["neutral_action"] == "HOLD"
        assert res["neutral_reason_code"] == "MIN_HOLD_BLOCK"

        # (b) Premium loss -4% (<= -3% bypass) -> close immediately
        assert res["loss_bypass_action"] == "CLOSE_STOP"
        assert res["loss_bypass_reason_code"] == "BYPASS_LOSS"
        assert res["loss_bypass_pnl"] == pytest.approx(-0.04, rel=1e-3)

        # (c) Premium gain +9% (>= +8% bypass) -> close immediately
        assert res["gain_bypass_action"] == "CLOSE_TAKE"
        assert res["gain_bypass_reason_code"] == "BYPASS_GAIN"
        assert res["gain_bypass_pnl"] == pytest.approx(0.09, rel=1e-3)
    finally:
        m_runner.cleanup()


def test_val_hsi_010_noise_band_closes_are_blocked(scratch_dir: Path):
    """VAL-HSI-010: Noise-band closes inside [-2%, +3%] for <3h are blocked; breach outside band proceeds to close."""
    m_runner = MonitorScenarioRunner(scratch_dir=scratch_dir)
    try:
        res = scenario_noise_band(runner=m_runner)
        # (a) In-band move -> block reason NOISE_BAND_BLOCK + no close order
        assert res["in_band_action"] == "HOLD"
        assert res["in_band_reason_code"] == "NOISE_BAND_BLOCK"

        # (b) Out-of-band move -> close proceeds per policy
        assert res["out_of_band_action"] == "CLOSE_STOP"
        assert res["out_of_band_reason_code"] == "STOP_LOSS"
    finally:
        m_runner.cleanup()


def test_val_hsi_011_reentry_cooldown_enforced_per_direction(scratch_dir: Path):
    """VAL-HSI-011: Re-entry cooldown enforced per direction (same-direction blocked, counter-direction allowed, expiry unblocks)."""
    res = scenario_reentry_cooldown(scratch_dir=scratch_dir)
    assert res["reentry_call_blocked"] is True
    assert res["reentry_put_blocked"] is False
    assert res["reentry_call_later_blocked"] is False


def test_val_hsi_012_giveback_close_only_when_armed_and_40pct_surrendered(scratch_dir: Path):
    """VAL-HSI-012: Peak-gain arming (>= +5%) + >= 40% giveback triggers close; unarmed or <40% giveback does not close."""
    m_runner = MonitorScenarioRunner(scratch_dir=scratch_dir)
    try:
        res = scenario_giveback_close(runner=m_runner)
        # (a) Peak +3% (< +5% arm threshold), pullback 50% -> unarmed, HOLD
        assert res["case_a_unarmed"]["giveback_armed"] is False
        assert res["case_a_unarmed"]["action"] == "HOLD"

        # (b) Peak +6% (armed >= +5%), giveback 45% (>= 40%) -> CLOSE_GIVEBACK
        assert res["case_b_armed_giveback"]["giveback_armed"] is True
        assert res["case_b_armed_giveback"]["action"] == "CLOSE_GIVEBACK"
        assert res["case_b_armed_giveback"]["reason_code"] == "GIVEBACK_CLOSE"

        # (c) Peak +6% (armed >= +5%), giveback 30% (< 40%) -> HOLD
        assert res["case_c_armed_holding"]["giveback_armed"] is True
        assert res["case_c_armed_holding"]["action"] == "HOLD"
    finally:
        m_runner.cleanup()


def test_val_hsi_013_monitor_reason_codes_and_flags_off_legacy_behavior(scratch_dir: Path):
    """VAL-HSI-013: Monitor rows carry machine-readable reason codes; flags off reproduces legacy monitor behavior."""
    m_runner = MonitorScenarioRunner(scratch_dir=scratch_dir)
    t_date = date(2026, 8, 21)
    t_now = datetime(2026, 8, 21, 10, 0, tzinfo=HKT)
    opened_ts = (t_now - timedelta(minutes=30)).astimezone(timezone.utc).isoformat()

    pos = SyntheticPosition(
        code="HK.HSI260929C26000000",
        entry_cost=100.0,
        opened_at=opened_ts,
        expiry="2026-09-29",
        direction="CALL",
    )

    # 1. Flags ON: min-hold throttle produces coded monitor row (MIN_HOLD_BLOCK)
    cfg_on = {
        "strategy": {
            "stops_by_dte": [{"dte_max": 999, "stop_loss_pct": 0.01, "take_profit_pct": 0.01, "trail_activate_pct": 0.25, "trail_pct": 0.20}],
        },
        "exit_quality": {
            "enabled": True,
            "min_hold_minutes": 90.0,
            "bypass_loss_pct": -0.03,
            "bypass_gain_pct": 0.08,
            "noise_band": {"enabled": False},
            "giveback": {"enabled": False},
        },
    }
    actions_on = m_runner.run_monitor_cycle([pos], {pos.code: {"bid": 101.0, "ask": 102.0}}, cfg=cfg_on, now_hkt=t_now, today=t_date)
    assert len(actions_on) == 1
    assert actions_on[0].action == "HOLD"
    assert actions_on[0].reason_code == "MIN_HOLD_BLOCK"

    # 2. Flags OFF: legacy behavior fires CLOSE_TAKE directly (no min-hold throttling)
    cfg_off = {
        "strategy": {
            "stops_by_dte": [{"dte_max": 999, "stop_loss_pct": 0.01, "take_profit_pct": 0.01, "trail_activate_pct": 0.25, "trail_pct": 0.20}],
        },
        "exit_quality": {
            "enabled": False,
        },
    }
    actions_off = m_runner.run_monitor_cycle([pos], {pos.code: {"bid": 101.0, "ask": 102.0}}, cfg=cfg_off, now_hkt=t_now, today=t_date)
    assert len(actions_off) == 1
    assert actions_off[0].action == "CLOSE_TAKE"
    assert actions_off[0].reason_code == "TAKE_PROFIT"
    m_runner.cleanup()


def test_val_hsi_018_monitor_dry_run_cycle_completes_cleanly(hsi_root: Path, scratch_dir: Path):
    """VAL-HSI-018: Monitor dry-run cycle completes cleanly with exit_quality enabled, leaving unmanaged state unmutated."""
    cfg = load_settings(hsi_root / "config" / "settings.yaml")
    # Enable exit quality in loaded settings for dry run test
    cfg["exit_quality"]["enabled"] = True

    m_runner = MonitorScenarioRunner(scratch_dir=scratch_dir)
    pos = SyntheticPosition(code="HK.HSI260929C26000000", entry_cost=100.0, expiry="2026-09-29", direction="CALL")
    quotes = {pos.code: {"bid": 100.0, "ask": 101.0, "last": 100.5}}

    actions = m_runner.run_monitor_cycle([pos], quotes, cfg=cfg, dry_run=True)
    assert len(actions) == 1
    assert actions[0].action == "HOLD"
    assert actions[0].reason_code == "HOLD"
    m_runner.cleanup()


def _build_exit_quality_fixture_parquet(path: Path) -> Path:
    """Builds the pinned deterministic HSI OHLC fixture used by VAL-HSI-020.

    Shape (35 weekday rows starting Wed 2015-01-07, base index 25000):
      rows 1-19   alternating +/-0.5% wiggle (realized-vol feed), rows 16-19
                  +2%/day ramp -> mechanical 20d-MA trend signal fires CALL on
                  row 20 (first row with i >= 20);
      row 20      entry day (+0.05%, close>MA, r5>0); weekly expiry Fri
                  2015-02-13 gives 9-DTE runway before DTE_URGENCY;
      row 21      +0.8% green bar -> peak profit arms BOTH giveback configs;
      row 22      -0.05% shallow fade -> giveback fraction enters (1%, 40%)
                  band: extreme pair (arm .001/pct .01) exits GIVEBACK here,
                  defaults keep holding;
      row 23      -0.3% deep fade -> defaults' 40%-of-peak giveback fires,
                  flags-off has neither layer and rides on;
      rows 24+    -0.1%/day bleed -> later STOP/DTE_URGENCY re-entries.
    Dates are pinned in Feb-2015, BEFORE every iv_history.jsonl row (2026-05+)
    and every journal trade row, so growing those live files cannot touch this
    replay; the parquet itself is fully self-contained.
    """
    base = 25000.0
    days: list[date] = []
    d = date(2015, 1, 7)
    while len(days) < 35:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)

    opens = [base] * 35
    closes = [base] * 35
    c = base
    for i in range(1, 20):
        ret = 0.005 * (1 if i % 2 else -1)
        if 16 <= i <= 19:
            ret = 0.02
        c *= (1 + ret)
        closes[i] = c
        opens[i] = closes[i - 1]
    opens[20] = closes[19]
    closes[20] = closes[19] * 1.0005
    opens[21] = closes[20]
    closes[21] = closes[20] * 1.008
    opens[22] = closes[21]
    closes[22] = closes[21] * 0.9995
    opens[23] = closes[22]
    closes[23] = closes[22] * 0.997
    for i in range(24, 35):
        opens[i] = closes[i - 1]
        closes[i] = closes[i - 1] * 0.999

    df = pd.DataFrame({
        "date": [pd.Timestamp(x) for x in days],
        "open": opens,
        "high": [max(o, cl) * 1.0005 for o, cl in zip(opens, closes)],
        "low": [min(o, cl) * 0.9995 for o, cl in zip(opens, closes)],
        "close": closes,
        "volume": [1000.0] * 35,
        "turnover": [1000.0] * 35,
    })
    df.to_parquet(path)
    return path


@pytest.fixture
def eq_fixture_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Points hsi.config.load_settings at the pinned fixture parquet."""
    hsi_root_path = Path(__file__).resolve().parents[1]
    if str(hsi_root_path) not in sys.path:
        sys.path.insert(0, str(hsi_root_path))

    fixture = _build_exit_quality_fixture_parquet(tmp_path / "eq_fixture.parquet")

    import hsi.config as hsi_config

    real_load = hsi_config.load_settings

    def fake_load(path=None):
        cfg = real_load()
        cfg["data"]["hsi_history_path"] = str(fixture)
        return cfg

    monkeypatch.setattr(hsi_config, "load_settings", fake_load)
    import scripts.sim_replay as sim_replay_module

    monkeypatch.setattr(sim_replay_module, "load_settings", fake_load)
    return fixture


def test_val_hsi_020_sim_replay_exit_quality_tunability(
    hsi_root: Path, eq_fixture_settings: Path
):
    """VAL-HSI-020: Exit quality constants exposed to sim_replay; retuning alters exits, flags off matches legacy.

    Staleness note (m2-hsi-test-staleness-fix): this test originally ran on
    the live sliding window (period=365 over data/raw/hsi_history.parquet)
    with retuned pair (giveback_arm_pct=0.02, giveback_pct=0.10). As the live
    collector grew the parquet, that pair stopped discriminating: default
    (0.05/0.40) and retuned configs produced IDENTICAL S1 exit sets (verified
    pre-fix: 0 divergent exits across 90 trades; both thresholds sit below the
    ~+5% peak moves that arm givebacks on that window). Scrutiny round 2
    additionally showed NO pure retune stays discriminating across window
    shapes (the 0.001/0.01 extremes discriminate on the refreshed window but
    tie again on a minus-120-day-shifted one). Per the mission sanction the
    test therefore pins a small deterministic parquet fixture
    (_build_exit_quality_fixture_parquet) and replays THAT, making the
    assertion data-shape-insensitive by construction while exercising the
    exact same run_simulation exit-quality plumbing.

    On the pinned fixture the two giveback configs diverge through a distinct
    mechanism each: defaults GIVEBACK-close at the deep-fade bar (row 23),
    the extreme pair (arm=0.001/pct=0.01) GIVEBACK-closes two days earlier at
    the shallow-fade bar (row 21 peak -> row 22) and picks up an extra
    re-entry trade; flags-off exits via DTE_URGENCY/TIME instead. Contract
    intent unchanged: retuned constants must alter exits; flags-off matches
    legacy with zero throttles/givebacks.
    """
    if str(hsi_root) not in sys.path:
        sys.path.insert(0, str(hsi_root))
    from scripts.sim_replay import run_simulation

    # 1. Defaults replay with exit quality enabled (pinned fixture)
    res_default, n, _, _ = run_simulation(
        period=365, exit_quality_enabled=True, min_hold_minutes=90.0,
        giveback_arm_pct=0.05, giveback_pct=0.40, seed=42,
    )

    # 2. Retuned replay with aggressively early giveback arming/close
    res_retuned, _, _, _ = run_simulation(
        period=365, exit_quality_enabled=True, min_hold_minutes=90.0,
        giveback_arm_pct=0.001, giveback_pct=0.01, seed=42,
    )

    # 3. Flags-off replay (legacy baseline without exit quality layer)
    res_off, _, _, _ = run_simulation(
        period=365, exit_quality_enabled=False, seed=42,
    )

    # Replay runs completed cleanly
    assert len(res_default) > 0
    assert len(res_retuned) > 0
    assert len(res_off) > 0

    s1_def = next(r for r in res_default if r.sleeve == "s1_control")
    s1_ret = next(r for r in res_retuned if r.sleeve == "s1_control")
    s1_off = next(r for r in res_off if r.sleeve == "s1_control")

    # Extract exit signatures: (enter_date, exit_date, reason, exit_price, pnl)
    def_exits = [(t.enter_date, t.exit_date, t.reason, round(t.exit, 2), round(t.pnl, 2)) for t in s1_def.trades]
    ret_exits = [(t.enter_date, t.exit_date, t.reason, round(t.exit, 2), round(t.pnl, 2)) for t in s1_ret.trades]
    off_exits = [(t.enter_date, t.exit_date, t.reason, round(t.exit, 2), round(t.pnl, 2)) for t in s1_off.trades]

    # Explicit assertion: Retuned replay produces a DIFFERENT exit set than defaults
    assert def_exits != ret_exits, "Retuned exit-quality constants must produce a different exit set than defaults"

    # Verify at least one exit moved/appeared/disappeared or changed reason
    divergent_exits = [(d, r) for d, r in zip(def_exits, ret_exits) if d != r]
    assert len(divergent_exits) > 0, "Expected divergent exits between default and retuned exit-quality configs"

    # Explicit assertion: Flags-off replay differs from exit-quality on AND has zero throttles/givebacks
    assert def_exits != off_exits, "Exit-quality enabled must alter exit set vs legacy baseline"
    for r in res_off:
        assert r.exit_quality_enabled is False
        assert r.giveback_closes == 0
        assert r.throttled_exits == 0


def test_val_hsi_021_exit_quality_safe_coexistence_with_loss_streak(scratch_dir: Path):
    """VAL-HSI-021: Exit-quality and legacy loss-streak cooldown coexist with distinct codes; legacy unregressed."""
    jdir = scratch_dir / "trades_coex"
    jdir.mkdir(parents=True, exist_ok=True)
    today = date(2026, 8, 21)
    now_dt = datetime(2026, 8, 21, 11, 0, tzinfo=timezone.utc)

    # Seed 3 consecutive losses
    for i in range(1, 4):
        loss_date = today - timedelta(days=i)
        row = {
            "date": loss_date.isoformat(),
            "ts": f"{loss_date.isoformat()}T02:00:00+00:00",
            "kind": "monitor",
            "variant": "v07x",
            "strategy_id": "s1_control",
            "status": "CLOSED",
            "action": "CLOSE_STOP",
            "code": f"HK.HSI260828C2600000{i}",
            "direction": "CALL",
            "qty": 1,
            "entry_cost": 100.0,
            "current_bid": 50.0,
            "pnl_pct": -0.50,
            "realized_pnl_hkd": -50.0,
            "order_id": f"ORD_LOSS_{i}",
        }
        with (jdir / f"trades-{loss_date.isoformat()}.jsonl").open("a") as f:
            f.write(json.dumps(row) + "\n")

    # Seed a recent close 1h ago
    close_row = {
        "date": today.isoformat(),
        "ts": (now_dt - timedelta(hours=1)).isoformat(),
        "kind": "monitor",
        "variant": "v07x",
        "strategy_id": "s1_control",
        "status": "CLOSED",
        "action": "CLOSE_GIVEBACK",
        "code": "HK.HSI260828C26000099",
        "direction": "CALL",
        "qty": 1,
        "entry_cost": 100.0,
        "current_bid": 103.3,
        "pnl_pct": 0.033,
        "realized_pnl_hkd": 3.3,
        "order_id": "ORD_CLOSE_GB",
    }
    with (jdir / f"trades-{today.isoformat()}.jsonl").open("a") as f:
        f.write(json.dumps(close_row) + "\n")

    # Distinct checks in same cycle:
    loss_blocked, loss_detail = cooldown_status(jdir, "s1_control", "CALL", today=today)
    reentry_blocked, reentry_detail = reentry_cooldown_status(jdir, "s1_control", "CALL", hours=4.0, now_dt=now_dt, today=today)

    assert loss_blocked is True
    assert "3 CALL losses" in loss_detail
    assert reentry_blocked is True
    assert "re-entry cooldown active" in reentry_detail


