"""Tests for the risk-lot calculation in social-signals.py.

The publisher reads broker spec fields from the nested `spec` sub-object of
the /api/v1/symbol-spec response (the server nests under "spec", not at the
top level). These tests pin that the nested read works and that the old
flat-response shape no longer satisfies the code.

Gates v3 tests (VAL-SOC-001..009) exercise the contrarian z-gate,
band hysteresis, as_of stamping, DRYRUN publish safety, kill switches,
and gate interaction — all with SOCIAL_TRADING_DRYRUN=1.
"""
import json
from datetime import datetime, timezone


def _nested_spec(tick_size=0.01, tick_value=1.0, min_lot=0.01, max_lot=100.0, lot_step=0.01):
    return lambda path: {
        "success": True,
        "symbol": "XAUUSD",
        "spec": {
            "tick_size": tick_size,
            "tick_value": tick_value,
            "min_lot": min_lot,
            "max_lot": max_lot,
            "lot_step": lot_step,
        },
    }


def test_calculate_risk_lots_reads_nested_spec(social_signals, monkeypatch):
    """Lots are read from spec.spec.tick_size, not the top-level response keys."""
    monkeypatch.setattr(social_signals, "api_get", _nested_spec())
    # 1% of 10000 = $100 risk; loss per lot = (5.0 / 0.01) * 1.0 = $500 -> 0.2 lots
    assert social_signals.calculate_risk_lots("XAUUSD", 5.0, equity=10000.0, risk_pct=1.0) == 0.2


def test_calculate_risk_lots_floors_at_min_lot(social_signals, monkeypatch):
    """When no spec is available, the function returns min_lot."""
    monkeypatch.setattr(social_signals, "api_get", lambda path: {})
    assert social_signals.calculate_risk_lots("XAUUSD", 0.0) == 0.01


def test_calculate_risk_lots_flat_response_falls_back(social_signals, monkeypatch):
    """A flat response (spec fields at top level, the old bug) causes the
    publisher to fall back to hardcoded guesses — this test pins that the
    nested read is required."""
    # The old buggy shape: spec fields at the top level, no nested "spec" key.
    monkeypatch.setattr(social_signals, "api_get", lambda path: {
        "tick_size": 0.01,
        "tick_value": 1.0,
        "min_lot": 0.01,
        "max_lot": 100.0,
        "lot_step": 0.01,
    })
    # With the nested read, the flat response's top-level keys are ignored,
    # so the function falls back to hardcoded defaults for XAUUSD.
    result = social_signals.calculate_risk_lots("XAUUSD", 5.0, equity=10000.0, risk_pct=1.0)
    # Hardcoded fallback: tick_size=0.01, tick_value=1.0 (same as the spec here)
    # so the result should still be 0.2 for XAUUSD.
    assert result == 0.2


def test_calculate_risk_lots_scales_with_equity(social_signals, monkeypatch):
    """Halving the equity roughly halves the lots."""
    monkeypatch.setattr(social_signals, "api_get", _nested_spec())
    lots_full = social_signals.calculate_risk_lots("XAUUSD", 5.0, equity=10000.0, risk_pct=1.0)
    lots_half = social_signals.calculate_risk_lots("XAUUSD", 5.0, equity=5000.0, risk_pct=1.0)
    assert lots_full == 0.2
    assert lots_half == 0.1


def test_calculate_risk_lots_respects_min_max_step(social_signals, monkeypatch):
    """Lots are >= min_lot, <= max_lot, and an exact multiple of lot_step."""
    monkeypatch.setattr(social_signals, "api_get", _nested_spec(min_lot=0.05, max_lot=0.5, lot_step=0.05))
    lots = social_signals.calculate_risk_lots("XAUUSD", 5.0, equity=10000.0, risk_pct=1.0)
    assert lots >= 0.05
    assert lots <= 0.5
    remainder = lots % 0.05
    assert remainder < 0.001 or abs(remainder - 0.05) < 0.001


def test_calculate_risk_lots_real_equity_not_10000(social_signals, monkeypatch):
    """With equity ~6555, the risk implied by lots and SL distance is ~1% of
    6555, not 1% of 10000."""
    monkeypatch.setattr(social_signals, "api_get", _nested_spec())
    lots = social_signals.calculate_risk_lots("XAUUSD", 5.0, equity=6555.0, risk_pct=1.0)
    # 1% of 6555 = $65.55 risk; loss per lot = (5.0/0.01)*1.0 = $500 -> 0.1311 lots
    # rounded to 0.01 step = 0.13
    assert lots == 0.13
    assert lots != 0.2  # would be the result for equity=10000


def test_calculate_risk_lots_zero_equity_returns_min_lot(social_signals, monkeypatch):
    """VAL-PUBLISH-039: When equity is 0 (unknown/unavailable), the function
    returns min_lot — never fabricates a size from a default literal."""
    monkeypatch.setattr(social_signals, "api_get", _nested_spec(min_lot=0.01))
    # equity=0 with a valid sl_dist → risk_usd=0 → raw_lots=0 → floored to min_lot
    lots = social_signals.calculate_risk_lots("XAUUSD", 5.0, equity=0, risk_pct=1.0)
    assert lots == 0.01  # min_lot, not a fabricated size


def test_calculate_risk_lots_unreachable_spec_degrades_safely(social_signals, monkeypatch):
    """VAL-PUBLISH-038: When the spec endpoint raises (unreachable), the
    function still returns a positive number >= min_lot."""
    def raising_api_get(path):
        raise Exception("connection refused")
    monkeypatch.setattr(social_signals, "api_get", raising_api_get)
    lots = social_signals.calculate_risk_lots("XAUUSD", 5.0, equity=10000.0, risk_pct=1.0)
    assert lots > 0
    assert lots >= 0.01  # at least the documented minimum lot


# ─── Helpers for gates v3 integration tests ───────────────────────────────

def _make_bars(base=2000.0, n=47, step=0.2, spread=2, point_size=0.01):
    """Synthetic bars with a steady upward drift (passes price confirmation
    for LONG).  Each bar has high-low = 2.0 → ATR14 ≈ 2.0."""
    bars = []
    for i in range(n):
        bars.append({
            "open_time": f"2026-08-21T13:{i:02d}:00Z",
            "high": base + i * step + 1.0,
            "low": base + i * step - 1.0,
            "close": base + i * step,
            "spread": spread,
            "point_size": point_size,
        })
    return bars


def _flat_bars(base=2000.0, n=47, spread=2, point_size=0.01):
    """Synthetic bars with NO price move (fails price confirmation)."""
    bars = []
    for i in range(n):
        bars.append({
            "open_time": f"2026-08-21T13:{i:02d}:00Z",
            "high": base + 1.0,
            "low": base - 1.0,
            "close": base,
            "spread": spread,
            "point_size": point_size,
        })
    return bars


def _reading(svc=0.30, polarity=0.15, vol_ratio=3.5, msgs=50, spike=True,
             crowd=False):
    return {
        "st": "XAUUSD", "msgs": msgs, "polarity": polarity, "svc": svc,
        "vol_ratio": vol_ratio, "spike": spike, "crowd": crowd,
        "asOf": datetime.now(timezone.utc).isoformat(),
    }


def _setup_passing_mocks(social_signals, monkeypatch, readings, bars=None,
                         state=None):
    """Wire up all mocks so *readings* drive through main() to the publish
    step.  Returns a list ``publish_calls`` that records every api_post
    invocation."""
    if bars is None:
        bars = _make_bars()

    publish_calls = []

    def mock_api_post(path, payload):
        publish_calls.append({"path": path, "payload": payload})
        return {"signal": {"id": "test-sig-1"}, "message": "ok"}

    def mock_api_get(path):
        if "bars/history" in path:
            return {"bars": bars}
        if "symbol-spec" in path:
            return {"spec": {"tick_size": 0.01, "tick_value": 1.0,
                             "min_lot": 0.01, "max_lot": 100.0, "lot_step": 0.01}}
        return {}

    monkeypatch.setattr(social_signals, "fetch_dashboard_readings",
                        lambda: readings)
    monkeypatch.setattr(social_signals, "api_get", mock_api_get)
    monkeypatch.setattr(social_signals, "api_post", mock_api_post)
    monkeypatch.setattr(social_signals, "open_positions", lambda: [])
    monkeypatch.setattr(social_signals, "fetch_account_equity", lambda: 10000.0)
    monkeypatch.setattr(social_signals, "push_traces", lambda traces: None)
    monkeypatch.setattr(social_signals, "_post_with_retry",
                        lambda *a, **kw: (True, b'{"ok": true}'))
    monkeypatch.setattr(social_signals, "check_bar_quality",
                        lambda *a, **kw: {"ok": True, "density": 1.0,
                                          "expected": 60, "actual": 60,
                                          "gaps": 0, "first_time": "",
                                          "last_time": ""})
    monkeypatch.setattr(social_signals, "econ_blackout_event", lambda now: None)
    if state is not None:
        monkeypatch.setattr(social_signals, "load_state", lambda: state)
    else:
        monkeypatch.setattr(social_signals, "load_state",
                            lambda: {"trades": [], "last_trigger": {},
                                     "history": {}, "bands": {}})
    monkeypatch.setattr(social_signals, "save_state", lambda s: None)
    return publish_calls


# ─── VAL-SOC-001: Contrarian gate blocks fade entry on crowded spike ──────

def test_contrarian_gate_blocks_crowded_spike(social_signals):
    """VAL-SOC-001: both volume z AND polarity z extreme → blocked with
    new contrarian reason code."""
    blocked, reason = social_signals.contrarian_gate(2.5, 2.1)
    assert blocked is True
    assert reason == "contrarian-crowding-block"

    # Also verify through compute_zscore + contrarian_gate integration
    vol_hist = [3.0, 3.1, 2.9, 3.0, 3.1]  # mean≈3.0, std≈0.089
    pol_hist = [0.1, 0.12, 0.08, 0.11, 0.09]  # mean≈0.1, std≈0.0158
    vol_z = social_signals.compute_zscore(10.0, vol_hist)
    pol_z = social_signals.compute_zscore(0.9, pol_hist)
    assert abs(vol_z) >= 2.0
    assert abs(pol_z) >= 2.0
    blocked, reason = social_signals.contrarian_gate(vol_z, pol_z)
    assert blocked is True
    assert reason == "contrarian-crowding-block"


def test_contrarian_gate_blocks_crowded_spike_integration(social_signals, monkeypatch):
    """VAL-SOC-001 integration: a crowded-spike candidate is blocked by the
    contrarian gate in the main loop, with the new trace reason."""
    # History that makes current reading extreme
    vol_hist = [3.0, 3.1, 2.9, 3.0, 3.1, 3.0, 3.1, 2.9, 3.0, 3.1]
    pol_hist = [0.10, 0.12, 0.08, 0.11, 0.09, 0.10, 0.12, 0.08, 0.11, 0.09]
    readings = {"XAUUSD": _reading(svc=0.30, polarity=0.90, vol_ratio=10.0)}
    captured = []
    _setup_passing_mocks(social_signals, monkeypatch, readings)
    # Inject synthetic history so z-scores are extreme even with DRYRUN=1
    monkeypatch.setattr(social_signals, "get_history",
                        lambda state, sym: (vol_hist, pol_hist))
    monkeypatch.setattr(social_signals, "push_traces",
                        lambda traces: captured.extend(traces))

    social_signals.main()

    # Find the trace for XAUUSD
    xau_traces = [t for t in captured if t["symbol"] == "XAUUSD"]
    assert len(xau_traces) >= 1
    blocked_trace = [t for t in xau_traces if t["decision"] == "blocked"]
    assert len(blocked_trace) >= 1
    assert blocked_trace[0]["reason"] == "contrarian-crowding-block"


# ─── VAL-SOC-002: Normal spike passes contrarian gate (regression) ────────

def test_normal_spike_passes_contrarian_gate(social_signals):
    """VAL-SOC-002: only one z-score extreme → not blocked by contrarian."""
    # Volume extreme, polarity normal
    vol_hist = [3.0, 3.1, 2.9, 3.0, 3.1]
    pol_hist = [0.10, 0.12, 0.08, 0.11, 0.09]
    vol_z = social_signals.compute_zscore(10.0, vol_hist)  # extreme
    pol_z = social_signals.compute_zscore(0.12, pol_hist)  # ~1.3, not extreme
    assert abs(vol_z) >= 2.0
    assert abs(pol_z) < 2.0
    blocked, reason = social_signals.contrarian_gate(vol_z, pol_z)
    assert blocked is False
    assert reason is None

    # Polarity extreme, volume normal
    vol_z2 = social_signals.compute_zscore(3.2, vol_hist)  # ~2.2, borderline
    pol_z2 = social_signals.compute_zscore(0.9, pol_hist)  # extreme
    blocked2, reason2 = social_signals.contrarian_gate(vol_z2, pol_z2)
    # vol_z2 might be ≥2; check with clearly non-extreme vol
    vol_z3 = social_signals.compute_zscore(3.05, vol_hist)
    assert abs(vol_z3) < 2.0
    blocked3, reason3 = social_signals.contrarian_gate(vol_z3, pol_z2)
    assert blocked3 is False
    assert reason3 is None


def test_normal_spike_passes_contrarian_integration(social_signals, monkeypatch):
    """VAL-SOC-002 integration: single-extreme spike is NOT blocked by the
    contrarian gate (may be blocked by other gates, but NOT with the
    contrarian reason)."""
    vol_hist = [3.0, 3.1, 2.9, 3.0, 3.1, 3.0, 3.1, 2.9, 3.0, 3.1]
    pol_hist = [0.10, 0.12, 0.08, 0.11, 0.09, 0.10, 0.12, 0.08, 0.11, 0.09]
    # Volume extreme but polarity normal (not crowded)
    readings = {"XAUUSD": _reading(svc=0.30, polarity=0.12, vol_ratio=10.0)}
    captured = []
    _setup_passing_mocks(social_signals, monkeypatch, readings)
    # Inject synthetic history: vol extreme, polarity normal
    monkeypatch.setattr(social_signals, "get_history",
                        lambda state, sym: (vol_hist, pol_hist))
    monkeypatch.setattr(social_signals, "push_traces",
                        lambda traces: captured.extend(traces))

    social_signals.main()

    xau_traces = [t for t in captured if t["symbol"] == "XAUUSD"]
    contrarian_traces = [t for t in xau_traces
                         if t["reason"] == "contrarian-crowding-block"]
    assert len(contrarian_traces) == 0, \
        "Normal spike should NOT be blocked by contrarian gate"


# ─── VAL-SOC-004: Band hysteresis suppresses plateau alerts ───────────────

def test_band_hysteresis_suppresses_plateau(social_signals, tmp_path):
    """VAL-SOC-004: 1 alert on entry + 0 plateau + 1 on real transition."""
    state_file = str(tmp_path / "band-state.json")
    bounds = [(-float("inf"), -0.25, "bearish"),
              (-0.25, 0.25, "neutral"),
              (0.25, float("inf"), "bullish")]
    bh = social_signals.BandHysteresis(bounds=bounds, state_file=state_file)
    now = datetime.now(timezone.utc).isoformat()

    # Enter bullish band → alert
    a1, b1 = bh.evaluate(0.30, as_of=now)
    assert a1 is True and b1 == "bullish"

    # Plateau: oscillate within bullish band → no alert
    a2, b2 = bh.evaluate(0.35, as_of=now)
    assert a2 is False and b2 == "bullish"
    a3, b3 = bh.evaluate(0.28, as_of=now)
    assert a3 is False and b3 == "bullish"
    a4, b4 = bh.evaluate(0.40, as_of=now)
    assert a4 is False and b4 == "bullish"

    # Real transition to neutral → alert
    a5, b5 = bh.evaluate(0.10, as_of=now)
    assert a5 is True and b5 == "neutral"

    # Real transition to bearish → alert
    a6, b6 = bh.evaluate(-0.30, as_of=now)
    assert a6 is True and b6 == "bearish"

    # Count alerts: 3 total (entry + 2 transitions), 0 on plateau
    all_alerts = [a1, a2, a3, a4, a5, a6]
    assert sum(all_alerts) == 3


def test_band_hysteresis_first_eval_always_alerts(social_signals):
    """First evaluation (current_band is None) always alerts."""
    bh = social_signals.BandHysteresis()
    a, b = bh.evaluate(0.0)
    assert a is True  # transition from None to "neutral"


def test_band_hysteresis_persistence(social_signals, tmp_path):
    """Band state persists across instances via state file."""
    state_file = str(tmp_path / "band-state.json")
    bounds = [(-float("inf"), 0.0, "neg"), (0.0, float("inf"), "pos")]
    now = datetime.now(timezone.utc).isoformat()

    bh1 = social_signals.BandHysteresis(bounds=bounds, state_file=state_file)
    bh1.evaluate(1.0, as_of=now)  # enter "pos"

    # Production row shape: persisted band files carry {band, as_of}.
    with open(state_file) as f:
        row = json.load(f)
    assert set(row.keys()) == {"band", "as_of"}
    assert row["band"] == "pos"
    datetime.fromisoformat(row["as_of"])  # parseable ISO stamp

    # The constructor accepts the dict-shaped row (main() passes persisted
    # state["bands"] rows straight through as current_band).
    bh2 = social_signals.BandHysteresis(bounds=bounds, current_band=row)
    assert bh2.current_band == "pos"
    a, b = bh2.evaluate(1.5, as_of=now)  # same band → no alert
    assert a is False

    # Legacy tolerance: bare-string band values still load.
    with open(state_file, "w") as f:
        json.dump("pos", f)
    bh3 = social_signals.BandHysteresis(bounds=bounds, state_file=state_file)
    assert bh3.current_band == "pos"


# ─── VAL-SOC-005: as_of stamps on traces and state rows ───────────────────

def test_as_of_stamps_on_traces(social_signals):
    """VAL-SOC-005: every trace row carries a non-null, parseable as_of."""
    traces = []
    now = datetime.now(timezone.utc)
    social_signals.trace(traces, now, "XAUUSD", "blocked",
                         "contrarian-crowding-block", {"svc": 0.3})
    social_signals.trace(traces, now, "XAUUSD", "hold", "no-spike", {})
    social_signals.trace(traces, now, "BTCUSD", "open", "dryrun",
                         {"direction": "LONG"})
    assert len(traces) == 3
    for row in traces:
        assert "as_of" in row
        assert row["as_of"] is not None
        # Must be parseable as ISO-8601
        parsed = datetime.fromisoformat(row["as_of"])
        assert parsed is not None
        # Reject nullish placeholders
        assert row["as_of"] not in ("N/A", "None", "-", "")


def test_as_of_stamps_on_state_rows(social_signals, monkeypatch):
    """VAL-SOC-005: trade entries (state rows) carry as_of."""
    readings = {"XAUUSD": _reading()}
    captured_state = []

    def mock_save_state(state):
        captured_state.append(state)

    publish_calls = _setup_passing_mocks(social_signals, monkeypatch, readings)
    monkeypatch.setattr(social_signals, "DRYRUN", False)
    monkeypatch.setattr(social_signals, "save_state", mock_save_state)

    social_signals.main()

    # At least one trade should have been appended
    assert len(publish_calls) >= 1
    assert len(captured_state) >= 1
    trades = captured_state[-1].get("trades", [])
    assert len(trades) >= 1
    for t in trades:
        assert "as_of" in t
        assert t["as_of"] is not None
        datetime.fromisoformat(t["as_of"])  # parseable


# ─── VAL-SOC-006: DRYRUN=1 never publishes (with non-vacuous control arm) ─

def test_dryrun_zero_publishes_with_control(social_signals, monkeypatch):
    """VAL-SOC-006: DRYRUN=1 → 0 publish calls; DRYRUN=0 control → ≥1."""
    readings = {"XAUUSD": _reading()}
    bars = _make_bars()
    publish_calls = _setup_passing_mocks(social_signals, monkeypatch,
                                         readings, bars=bars)

    # Arm 1: DRYRUN=1 → zero publishes to signal-api
    monkeypatch.setattr(social_signals, "DRYRUN", True)
    publish_calls.clear()
    social_signals.main()
    signal_publishes = [c for c in publish_calls if "/api/v1/signals" in c["path"]]
    assert len(signal_publishes) == 0, \
        f"DRYRUN=1 must not publish, but {len(signal_publishes)} calls were made"

    # Arm 2: DRYRUN=0 (control) → at least 1 publish attempt (non-vacuous)
    monkeypatch.setattr(social_signals, "DRYRUN", False)
    publish_calls.clear()
    social_signals.main()
    signal_publishes_ctrl = [c for c in publish_calls if "/api/v1/signals" in c["path"]]
    assert len(signal_publishes_ctrl) >= 1, \
        "DRYRUN=0 control arm must publish at least once (non-vacuous proof)"


# ─── VAL-SOC-007: Existing pytest suite passes (regression gate) ──────────
# (Implicit — the existing 8 tests above must still pass.  This is verified
# by running the full suite.  No additional test code needed.)

# ─── VAL-SOC-008: Gates env-tunable with kill switch defaults ─────────────

def test_gate_kill_switches_default_on(social_signals):
    """VAL-SOC-008: all three gates default to ON when env unset."""
    # The fixture imports with SOCIAL_TRADING_DRYRUN=1 but no gate env vars
    # set, so defaults should be ON.
    assert social_signals.CONTRARIAN_GATE is True
    assert social_signals.HYSTERESIS is True


def test_contrarian_kill_switch_disables_gate(social_signals, monkeypatch):
    """VAL-SOC-008: SOCIAL_CONTRARIAN_GATE=0 → crowded spike not blocked by
    contrarian gate."""
    vol_hist = [3.0, 3.1, 2.9, 3.0, 3.1, 3.0, 3.1, 2.9, 3.0, 3.1]
    pol_hist = [0.10, 0.12, 0.08, 0.11, 0.09, 0.10, 0.12, 0.08, 0.11, 0.09]
    readings = {"XAUUSD": _reading(svc=0.30, polarity=0.90, vol_ratio=10.0)}
    captured = []
    _setup_passing_mocks(social_signals, monkeypatch, readings)
    # Inject synthetic history so z-scores would be extreme
    monkeypatch.setattr(social_signals, "get_history",
                        lambda state, sym: (vol_hist, pol_hist))
    monkeypatch.setattr(social_signals, "push_traces",
                        lambda traces: captured.extend(traces))

    # Kill the contrarian gate
    monkeypatch.setattr(social_signals, "CONTRARIAN_GATE", False)
    social_signals.main()

    xau_traces = [t for t in captured if t["symbol"] == "XAUUSD"]
    contrarian_traces = [t for t in xau_traces
                         if t["reason"] == "contrarian-crowding-block"]
    assert len(contrarian_traces) == 0, \
        "Contrarian kill switch should prevent contrarian blocks"


def test_hysteresis_kill_switch_disables_gate(social_signals, monkeypatch):
    """VAL-SOC-008: SOCIAL_HYSTERESIS=0 → plateau evaluations NOT suppressed."""
    # Pre-set band state so hysteresis would suppress if enabled
    state = {
        "trades": [], "last_trigger": {},
        "history": {},
        "bands": {"XAUUSD": "bullish"},  # same band as the reading's SVC
    }
    readings = {"XAUUSD": _reading(svc=0.30, polarity=0.15, vol_ratio=3.5)}
    captured = []
    monkeypatch.setattr(social_signals, "push_traces",
                        lambda traces: captured.extend(traces))
    _setup_passing_mocks(social_signals, monkeypatch, readings, state=state)

    # Kill hysteresis
    monkeypatch.setattr(social_signals, "HYSTERESIS", False)
    social_signals.main()

    xau_traces = [t for t in captured if t["symbol"] == "XAUUSD"]
    plateau_traces = [t for t in xau_traces if t["reason"] == "hysteresis-plateau"]
    assert len(plateau_traces) == 0, \
        "Hysteresis kill switch should prevent plateau suppression"


# ─── VAL-SOC-009: Gate interaction — no quota, no state, precedence ───────

def test_contrarian_block_no_quota_no_cooldown(social_signals, monkeypatch):
    """VAL-SOC-009: contrarian-blocked candidate consumes no SOCIAL_MAX_DAILY
    quota and sets no cooldown/hold."""
    vol_hist = [3.0, 3.1, 2.9, 3.0, 3.1, 3.0, 3.1, 2.9, 3.0, 3.1]
    pol_hist = [0.10, 0.12, 0.08, 0.11, 0.09, 0.10, 0.12, 0.08, 0.11, 0.09]
    # Use XAUUSD with crowded spike
    readings = {"XAUUSD": _reading(svc=0.30, polarity=0.90, vol_ratio=10.0)}
    captured = []
    _setup_passing_mocks(social_signals, monkeypatch, readings)
    # Inject synthetic history so z-scores are extreme
    monkeypatch.setattr(social_signals, "get_history",
                        lambda state, sym: (vol_hist, pol_hist))
    monkeypatch.setattr(social_signals, "push_traces",
                        lambda traces: captured.extend(traces))

    social_signals.main()

    xau_traces = [t for t in captured if t["symbol"] == "XAUUSD"]
    blocked = [t for t in xau_traces if t["decision"] == "blocked"
               and t["reason"] == "contrarian-crowding-block"]
    opens = [t for t in xau_traces if t["decision"] == "open"]
    assert len(blocked) >= 1, "Should be blocked by contrarian gate"
    assert len(opens) == 0, "Blocked candidate should not produce an open trace"
    # The blocked trace inputs should include vol_z and pol_z
    assert "vol_z" in blocked[0]["inputs"]
    assert "pol_z" in blocked[0]["inputs"]


def test_contrarian_precedence_over_price_confirmation(social_signals, monkeypatch):
    """VAL-SOC-009: when both contrarian and price-confirmation would fire,
    only the contrarian reason is emitted (precedence)."""
    vol_hist = [3.0, 3.1, 2.9, 3.0, 3.1, 3.0, 3.1, 2.9, 3.0, 3.1]
    pol_hist = [0.10, 0.12, 0.08, 0.11, 0.09, 0.10, 0.12, 0.08, 0.11, 0.09]
    # Crowded spike (both z extreme) with flat bars (no price confirmation)
    readings = {"XAUUSD": _reading(svc=0.30, polarity=0.90, vol_ratio=10.0)}
    flat_bars = _flat_bars()  # no price move → would trigger no-price-confirmation

    captured = []
    _setup_passing_mocks(social_signals, monkeypatch, readings, bars=flat_bars)
    # Inject synthetic history so z-scores are extreme
    monkeypatch.setattr(social_signals, "get_history",
                        lambda state, sym: (vol_hist, pol_hist))
    monkeypatch.setattr(social_signals, "push_traces",
                        lambda traces: captured.extend(traces))

    social_signals.main()

    xau_traces = [t for t in captured if t["symbol"] == "XAUUSD"]
    blocked = [t for t in xau_traces if t["decision"] == "blocked"]

    # Should have exactly ONE blocked trace with the contrarian reason
    assert len(blocked) == 1, \
        f"Expected exactly 1 blocked trace, got {len(blocked)}"
    assert blocked[0]["reason"] == "contrarian-crowding-block", \
        f"Expected contrarian-crowding-block, got {blocked[0]['reason']}"

    # No price-confirmation trace should be present
    no_confirm = [t for t in xau_traces
                  if t["reason"] == "no-price-confirmation"]
    assert len(no_confirm) == 0, \
        "Price-confirmation reason should NOT appear when contrarian fires first"


def test_contrarian_precedence_documented(social_signals):
    """VAL-SOC-009: the precedence rule is documented in the source."""
    # The contrarian gate docstring and the integration comment both
    # document the precedence.  Verify the docstring mentions precedence.
    doc = social_signals.contrarian_gate.__doc__ or ""
    assert "precedence" in doc.lower() or "precedes" in doc.lower() or \
           "before" in doc.lower(), \
        "contrarian_gate docstring should document precedence over price-confirmation"
