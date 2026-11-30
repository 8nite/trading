#!/usr/bin/env python3
"""Offline tests for the FM MiroFish runner + snapshot fixes (no network).

Covers the 2026-09-04 audit repairs:
- deterministic forecast identity + one-valid-forecast dedupe
- runner_status polling contract
- final gateway call JSON-dict handling + HTTP error surfacing
- snapshot cache revalidation (schema / session / bar-date / checksum)
- historical-build rejection + --allow-stale test-dir isolation
"""
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request  # noqa: F401  (kept for parity with runner imports)
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fm_snapshot  # noqa: E402
import fm_mirofish_forecast as runner  # noqa: E402
import fm_mirofish_resolver as resolver  # noqa: E402
import fm_mirofish_evaluate as evaluate  # noqa: E402


# ── helpers ───────────────────────────────────────────────────────────────

def valid_forecast(session_date="2026-09-04", digest="d" * 8):
    return {"schema_version": runner.SCHEMA_VERSION, "forecast_id": "fid",
            "target": "SPY", "session_date": session_date,
            "input_snapshot_sha256": digest,
            "horizons": {k: {"expected_return_bps": 0, "prob_up": 0.5,
                             "p10_return_bps": -10, "p50_return_bps": 0,
                             "p90_return_bps": 10, "driver_ids": ["vix_level"],
                             "invalidation_conditions": []}
                         for k in runner.HORIZONS}}


def minimal_snap(session_date="2026-09-04"):
    return {"session_date": session_date, "target": "SPY",
            "derived": {"spy_close": 765.16, "returns_bps": {"d1": 10.0, "d5": 1.0,
                        "d20": 2.0, "d60": 3.0},
                        "realized_vol_20d_ann_pct": 7.4, "vix_level": 14.3,
                        "vix_change_5d": 0.2, "dxy_level": 98.1,
                        "us10y_level": 4.2, "dist_52w_high_pct": -1.0,
                        "dist_52w_low_pct": 12.0, "avg_volume_20d": 5,
                        "spy_last_bar_date": session_date},
            "scheduled_events": []}


def make_snap(session_date="2026-09-04", bar_date=None, schema=None):
    return {"schema_version": schema or fm_snapshot.SNAPSHOT_SCHEMA,
            "session_date": session_date,
            "derived": {"spy_last_bar_date": bar_date or session_date},
            "series": {}}


def write_snapshot_dir(tmp_path, snap, digest=None, name="snapshots"):
    d = tmp_path / name
    d.mkdir(exist_ok=True)
    p = d / f"{snap['session_date']}.json"
    p.write_text(fm_snapshot.canonical_bytes(snap).decode())
    (d / (p.name + ".sha256")).write_text((digest or fm_snapshot.sha256_of(snap)) + "\n")
    return str(d)


# ── forecast identity + dedupe ────────────────────────────────────────────

def test_forecast_id_deterministic_per_session():
    a = runner.forecast_id_for("SPY", "2026-09-04")
    assert a == runner.forecast_id_for("SPY", "2026-09-04")
    assert a != runner.forecast_id_for("SPY", "2026-09-05")
    assert a != runner.forecast_id_for("QQQ", "2026-09-04")


def test_existing_valid_forecast_detects_ok_only(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "FM_STATE", str(tmp_path))
    fc_id = runner.forecast_id_for("SPY", "2026-09-04")
    path = os.path.join(str(tmp_path), "forecasts.jsonl")

    rec = {"status": "ok",
           "forecast": {"forecast_id": fc_id, "session_date": "2026-09-04"}}
    with open(path, "w") as f:
        f.write(json.dumps(rec) + "\n")
    assert runner.existing_valid_forecast(fc_id, "2026-09-04")
    assert not runner.existing_valid_forecast(fc_id, "2026-09-05")

    # quarantined must NOT block a retry
    rec["status"] = "quarantined"
    with open(path, "w") as f:
        f.write(json.dumps(rec) + "\n")
    assert not runner.existing_valid_forecast(fc_id, "2026-09-04")


# ── poll contract ─────────────────────────────────────────────────────────

def test_poll_reads_runner_status_field(monkeypatch):
    monkeypatch.setattr(runner, "DEADLINE", time.monotonic() + 30)
    calls = {"n": 0}

    def fake_api(path, payload=None, timeout=30):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"data": {"runner_status": "running", "current_round": 2}}
        return {"data": {"runner_status": "completed", "current_round": 12}}

    monkeypatch.setattr(runner, "api", fake_api)
    monkeypatch.setattr(runner.time, "sleep", lambda s: None)
    data = runner.poll("/x", None, {"completed"}, {"failed"}, "run",
                       status_key="runner_status")
    assert data["runner_status"] == "completed"
    assert calls["n"] == 2


def test_poll_fail_state_raises_with_error_detail(monkeypatch):
    monkeypatch.setattr(runner, "DEADLINE", time.monotonic() + 30)
    monkeypatch.setattr(runner, "api",
                        lambda *a, **k: {"data": {"runner_status": "failed",
                                                  "error": "boom"}})
    with pytest.raises(RuntimeError, match="boom"):
        runner.poll("/x", None, {"completed"}, {"failed"}, "run",
                    status_key="runner_status")


# ── final gateway call ────────────────────────────────────────────────────

def test_final_forecast_accepts_json_dict_response(monkeypatch):
    content = json.dumps({
        "schema_version": runner.SCHEMA_VERSION,
        "horizons": {k: {"expected_return_bps": 0, "prob_up": 0.5,
                         "p10_return_bps": -10, "p50_return_bps": 0,
                         "p90_return_bps": 10, "driver_ids": ["vix_level"],
                         "invalidation_conditions": []}
                     for k in runner.HORIZONS}})

    def fake_http(url, payload=None, timeout=60, headers=None, method=None):
        return {"choices": [{"message": {"content": content}}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 7}}

    monkeypatch.setattr(runner, "http", fake_http)
    fc_raw, meta = runner.final_forecast(minimal_snap(), "digest", "report text")
    assert meta["usage"]["completion_tokens"] == 7
    fc = {"schema_version": runner.SCHEMA_VERSION, "forecast_id": "f", "run_id": "r",
          "target": "SPY", "session_date": "2026-09-04", "as_of": "now",
          "input_snapshot_sha256": "digest", "model": meta,
          "horizons": fc_raw["horizons"]}
    assert runner.validate_forecast(fc, "digest", "2026-09-04") == []


def test_final_forecast_http_error_surfaces_status_and_body(monkeypatch):
    def fake_http(url, payload=None, timeout=60, headers=None, method=None):
        raise urllib.error.HTTPError(url, 503, "Service Unavailable", hdrs=None,
                                     fp=io.BytesIO(b'{"error":{"message":"hard stop"}}'))

    monkeypatch.setattr(runner, "http", fake_http)
    with pytest.raises(RuntimeError, match="503"):
        runner.final_forecast(minimal_snap(), "digest", "report text")


def test_validate_forecast_binding_checks():
    fc = valid_forecast()
    assert runner.validate_forecast(fc, "d" * 8, "2026-09-04") == []

    bad = valid_forecast()
    bad["input_snapshot_sha256"] = "stale"
    errs = runner.validate_forecast(bad, "d" * 8, "2026-09-04")
    assert any("input_snapshot_sha256" in e for e in errs)

    bad2 = valid_forecast()
    bad2["session_date"] = "2026-09-03"
    errs2 = runner.validate_forecast(bad2, "d" * 8, "2026-09-04")
    assert any("session_date" in e for e in errs2)


# ── snapshot cache revalidation ───────────────────────────────────────────

def test_validate_cached_snapshot_ok(tmp_path):
    snap = make_snap()
    path = os.path.join(write_snapshot_dir(tmp_path, snap),
                        f"{snap['session_date']}.json")
    with open(path) as f:
        loaded = json.load(f)
    fm_snapshot.validate_cached_snapshot(loaded, snap["session_date"], path)


def test_validate_cached_snapshot_rejects_stale_bar_date(tmp_path):
    # the 2026-09-03 failure mode: session 09-03 but SPY bar from 09-02
    snap = make_snap("2026-09-03", bar_date="2026-09-02")
    d = write_snapshot_dir(tmp_path, snap)
    path = os.path.join(d, f"{snap['session_date']}.json")
    with open(path) as f:
        loaded = json.load(f)
    with pytest.raises(fm_snapshot.SnapshotError, match="last SPY bar"):
        fm_snapshot.validate_cached_snapshot(loaded, "2026-09-03", path)


def test_validate_cached_snapshot_rejects_schema_and_session(tmp_path):
    snap = make_snap(schema="fm-input-snapshot/v0")
    d = write_snapshot_dir(tmp_path, snap)
    path = os.path.join(d, f"{snap['session_date']}.json")
    with open(path) as f:
        loaded = json.load(f)
    with pytest.raises(fm_snapshot.SnapshotError, match="schema_version"):
        fm_snapshot.validate_cached_snapshot(loaded, "2026-09-04", path)

    snap2 = make_snap("2026-09-05")
    d2 = write_snapshot_dir(tmp_path, snap2, name="snapshots2")
    path2 = os.path.join(d2, f"{snap2['session_date']}.json")
    with open(path2) as f:
        loaded2 = json.load(f)
    with pytest.raises(fm_snapshot.SnapshotError, match="session_date"):
        fm_snapshot.validate_cached_snapshot(loaded2, "2026-09-04", path2)


def test_validate_cached_snapshot_rejects_checksum_mismatch(tmp_path):
    snap = make_snap()
    d = write_snapshot_dir(tmp_path, snap, digest="0" * 64)
    path = os.path.join(d, f"{snap['session_date']}.json")
    with open(path) as f:
        loaded = json.load(f)
    with pytest.raises(fm_snapshot.SnapshotError, match="sha256 mismatch"):
        fm_snapshot.validate_cached_snapshot(loaded, snap["session_date"], path)


def test_validate_cached_snapshot_rejects_missing_checksum(tmp_path):
    snap = make_snap()
    d = write_snapshot_dir(tmp_path, snap)
    path = os.path.join(d, f"{snap['session_date']}.json")
    os.remove(path + ".sha256")
    with open(path) as f:
        loaded = json.load(f)
    with pytest.raises(fm_snapshot.SnapshotError, match="checksum"):
        fm_snapshot.validate_cached_snapshot(loaded, snap["session_date"], path)


def test_load_or_build_rejects_stale_cached_snapshot(tmp_path, monkeypatch):
    snap = make_snap("2026-09-04", bar_date="2026-09-03")
    d = write_snapshot_dir(tmp_path, snap)
    monkeypatch.setattr(fm_snapshot, "SNAP_DIR", d)
    monkeypatch.setattr(fm_snapshot, "SNAP_TEST_DIR", str(tmp_path / "test"))
    with pytest.raises(fm_snapshot.SnapshotError, match="last SPY bar"):
        fm_snapshot.load_or_build("2026-09-04", allow_stale=False)


def test_load_or_build_rejects_historical_build(tmp_path, monkeypatch):
    monkeypatch.setattr(fm_snapshot, "SNAP_DIR", str(tmp_path / "snapshots"))
    monkeypatch.setattr(fm_snapshot, "SNAP_TEST_DIR", str(tmp_path / "test"))
    monkeypatch.setattr(fm_snapshot, "ny_now",
                        lambda: datetime(2026, 9, 4, 17, 0))
    with pytest.raises(fm_snapshot.SnapshotError, match="historical session"):
        fm_snapshot.load_or_build("2026-09-03", allow_stale=False)


def test_load_or_build_allow_stale_uses_test_dir(tmp_path, monkeypatch):
    main_dir = str(tmp_path / "snapshots")
    test_dir = str(tmp_path / "test")
    monkeypatch.setattr(fm_snapshot, "SNAP_DIR", main_dir)
    monkeypatch.setattr(fm_snapshot, "SNAP_TEST_DIR", test_dir)
    monkeypatch.setattr(fm_snapshot, "ny_now",
                        lambda: datetime(2026, 9, 4, 17, 0))

    def fake_build(session_date, allow_stale=False):
        return make_snap(session_date)

    monkeypatch.setattr(fm_snapshot, "build_snapshot", fake_build)
    snap, digest, path = fm_snapshot.load_or_build("2026-09-03", allow_stale=True)
    assert path.startswith(test_dir)
    assert os.path.exists(os.path.join(main_dir, "2026-09-03.json")) is False
    # production path must not build the historical session (nor see the test file)
    with pytest.raises(fm_snapshot.SnapshotError, match="historical session"):
        fm_snapshot.load_or_build("2026-09-03", allow_stale=False)


# ── resolver horizon baselines + evaluator CI + replay ────────────────────

def test_baselines_are_horizon_specific():
    closes = [100.0, 102.0, 101.0, 103.0, 102.0, 104.0, 105.0, 103.0, 106.0,
              105.0, 107.0, 108.0, 107.0, 109.0, 110.0, 108.0, 111.0, 112.0,
              110.0, 113.0, 115.0]  # 21 closes
    snap = {"series": {"SPY": {"closes": closes}}}
    b1 = resolver.baselines_from_snapshot(snap, 1)
    b5 = resolver.baselines_from_snapshot(snap, 5)
    up1 = sum(1 for i in range(1, len(closes)) if closes[i] > closes[i - 1]) / (len(closes) - 1)
    up5 = sum(1 for i in range(len(closes) - 5) if closes[i + 5] > closes[i]) / (len(closes) - 5)
    assert b1["zero"] == round(up1, 4)
    assert b5["zero"] == round(up5, 4)
    assert b5["zero"] != b1["zero"]  # this series separates the horizons
    assert b1["prev_dir"] == (0.99 if closes[-1] > closes[-2] else 0.01)
    assert b5["prev_dir"] == (0.99 if closes[-1] > closes[-6] else 0.01)
    assert b1["trend5"] == b5["trend5"]  # fixed 5-session signal for both


def test_baselines_none_when_history_short():
    snap = {"series": {"SPY": {"closes": [100.0, 101.0]}}}
    b = resolver.baselines_from_snapshot(snap, 5)
    assert b["zero"] is None and b["prev_dir"] is None


def test_block_bootstrap_ci_is_true_95pct():
    import random as _random
    rng = _random.Random(7)
    model_err = [rng.random() for _ in range(60)]
    base_err = [m + rng.uniform(0.0, 0.1) for m in model_err]
    ci = evaluate.block_bootstrap_skill(model_err, base_err, blocks=5, iters=400, seed=1)
    assert set(ci) == {"p025", "p50", "p975"}
    assert ci["p025"] <= ci["p50"] <= ci["p975"]
    assert ci["p025"] < ci["p975"]


def test_resolver_replays_all_outcomes(tmp_path, monkeypatch):
    monkeypatch.setattr(resolver, "FM_STATE", str(tmp_path))
    monkeypatch.setattr(resolver, "FORECASTS", str(tmp_path / "forecasts.jsonl"))
    out_path = str(tmp_path / "outcomes.jsonl")
    monkeypatch.setattr(resolver, "OUTCOMES", out_path)
    rows = [{"id": "f:t1", "forecast_id": "f", "horizon": "t1"},
            {"id": "f:t5", "forecast_id": "f", "horizon": "t5"}]
    with open(out_path, "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    monkeypatch.setattr(resolver, "KEY", "k")
    monkeypatch.setattr(resolver, "DASH", "http://dashboard.invalid")
    monkeypatch.setattr(resolver, "fetch_bars", lambda: (["2026-09-01"], [100.0]))
    captured = []

    class FakeResp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b"{}"

    def fake_urlopen(req, timeout=60):
        captured.append(json.loads(req.data.decode()))
        return FakeResp()

    import urllib.request as _ur
    monkeypatch.setattr(_ur, "urlopen", fake_urlopen)
    assert resolver.resolve_all() == 0  # nothing newly resolved
    assert len(captured) == 1
    assert len(captured[0]["outcomes"]) == 2  # all local rows replayed


# ── SPY same-day-close fallback (Alpaca IEX) ─────────────────────────────

def _yf_frame(dates, closes):
    """Real pandas frame shaped like a yfinance history() return."""
    import pandas as pd
    return pd.DataFrame({"Close": closes, "Volume": [1_000_000] * len(closes)},
                        index=pd.DatetimeIndex(dates))


class _FakeYFModule:
    def __init__(self, frames_by_symbol):
        self._frames = frames_by_symbol

    def Ticker(self, symbol):
        frame = self._frames[symbol]

        class _T:
            def history(self, period, interval, auto_adjust):
                return frame
        return _T()


def _alpaca_series(last_date):
    return {"symbol": "SPY", "dates": ["2026-08-31", last_date],
            "closes": [760.0, 770.18], "volumes": [1, 2],
            "source_meta": {"provider": "alpaca-iex", "adjustment": "split",
                            "last_raw_bar_date": last_date,
                            "last_close_is_nan": False}}


def test_spy_fallback_swaps_to_alpaca_when_yf_close_nan(monkeypatch):
    # Weekday 2026-09-04 18:00 ET, yfinance has today's bar with NaN close,
    # Alpaca has the published close -> whole SPY series swaps to alpaca-iex.
    et = datetime(2026, 9, 4, 18, 0)  # naive ET, matches fm_snapshot.ny_now use
    monkeypatch.setattr(fm_snapshot, "ny_now", lambda: et)
    monkeypatch.setitem(sys.modules, "yfinance", _FakeYFModule({
        "SPY": _yf_frame(["2026-09-01", "2026-09-02", "2026-09-03", "2026-09-04"],
                         [764.0, 765.0, 766.0, float("nan")]),
        "^VIX": _yf_frame(["2026-09-01", "2026-09-02", "2026-09-03"], [15.0, 15.1, 15.2]),
        "DX-Y.NYB": _yf_frame(["2026-09-01", "2026-09-02", "2026-09-03"], [98.0, 98.1, 98.2]),
        "^TNX": _yf_frame(["2026-09-01", "2026-09-02", "2026-09-03"], [42.0, 42.1, 42.2]),
    }))
    calls = []

    def fake_alpaca(lookback_days=400):
        calls.append(lookback_days)
        return _alpaca_series("2026-09-04")

    monkeypatch.setattr(fm_snapshot, "_spy_series_from_alpaca", fake_alpaca)
    out = fm_snapshot.fetch_series()
    assert len(calls) == 1
    assert out["SPY"]["source_meta"]["provider"] == "alpaca-iex"
    assert out["SPY"]["dates"][-1] == "2026-09-04"
    assert out["SPY"]["closes"][-1] == 770.18
    assert out["VIX"]["source_meta"]["last_close_is_nan"] is False  # context untouched


def test_spy_fallback_keeps_yf_series_when_alpaca_fails(monkeypatch):
    # Alpaca unavailable -> yf series kept; the caller's existing fail-closed
    # checks raise the original error. fetch_series itself must not raise.
    et = datetime(2026, 9, 4, 18, 0)
    monkeypatch.setattr(fm_snapshot, "ny_now", lambda: et)
    monkeypatch.setitem(sys.modules, "yfinance", _FakeYFModule({
        "SPY": _yf_frame(["2026-09-01", "2026-09-02", "2026-09-03", "2026-09-04"],
                         [764.0, 765.0, 766.0, float("nan")]),
        "^VIX": _yf_frame(["2026-09-01"], [15.0]),
        "DX-Y.NYB": _yf_frame(["2026-09-01"], [98.0]),
        "^TNX": _yf_frame(["2026-09-01"], [42.0]),
    }))

    def boom(lookback_days=400):
        raise fm_snapshot.SnapshotError("alpaca fallback failed: offline")

    monkeypatch.setattr(fm_snapshot, "_spy_series_from_alpaca", boom)
    out = fm_snapshot.fetch_series()
    assert out["SPY"]["source_meta"].get("provider", "yfinance") != "alpaca-iex"
    assert out["SPY"]["source_meta"]["last_close_is_nan"] is True


def test_spy_fallback_not_triggered_when_close_published(monkeypatch):
    # Same evening, but yfinance published today's close -> no Alpaca call.
    et = datetime(2026, 9, 4, 18, 0)
    monkeypatch.setattr(fm_snapshot, "ny_now", lambda: et)
    monkeypatch.setitem(sys.modules, "yfinance", _FakeYFModule({
        "SPY": _yf_frame(["2026-09-01", "2026-09-02", "2026-09-03", "2026-09-04"],
                         [764.0, 765.0, 766.0, 769.9]),
        "^VIX": _yf_frame(["2026-09-01"], [15.0]),
        "DX-Y.NYB": _yf_frame(["2026-09-01"], [98.0]),
        "^TNX": _yf_frame(["2026-09-01"], [42.0]),
    }))

    def unexpected(lookback_days=400):
        raise AssertionError("alpaca fallback must not run when yf close is published")

    monkeypatch.setattr(fm_snapshot, "_spy_series_from_alpaca", unexpected)
    out = fm_snapshot.fetch_series()
    assert out["SPY"]["closes"][-1] == 769.9


# ── Live pilot: NYSE calendar skip ─────────────────────────────────────────

def test_cutoff_check_skips_market_holiday(monkeypatch):
    # Labor Day 2026-09-07 is a Monday: weekday passes, exchange calendar rejects.
    et = datetime(2026, 9, 7, 17, 0)
    monkeypatch.setattr(fm_snapshot, "is_trading_session", lambda d: False)
    with pytest.raises(fm_snapshot.SnapshotError, match="market closed"):
        fm_snapshot.cutoff_check(et)


def test_build_snapshot_rejects_holiday_session_without_fetch(monkeypatch):
    monkeypatch.setattr(fm_snapshot, "ny_now", lambda: datetime(2026, 9, 7, 17, 0))
    monkeypatch.setattr(fm_snapshot, "is_trading_session", lambda d: d != "2026-09-07")

    def unexpected():
        raise AssertionError("fetch_series must not run for a closed market")

    monkeypatch.setattr(fm_snapshot, "fetch_series", unexpected)
    with pytest.raises(fm_snapshot.SnapshotError, match="market closed"):
        fm_snapshot.build_snapshot("2026-09-07")


def test_is_trading_session_fails_closed_when_calendar_offline(monkeypatch):
    monkeypatch.setattr(fm_snapshot, "exchange_open_dates", lambda *a, **k: None)
    assert fm_snapshot.is_trading_session("2026-09-07") is False
    assert fm_snapshot.is_trading_session("2026-09-06") is False


# ── Live pilot: gateway date rollover + readiness ─────────────────────────

def test_gateway_summary_rolls_ny_day_without_request(tmp_path, monkeypatch):
    import sys as _sys
    _sys.path.insert(0, "/home/herbert/mirofish/glm_gateway")
    from glm_gateway import State
    monkeypatch.setattr(State, "_today", lambda self: "2026-09-08")
    st = State(str(tmp_path / "gateway-state.json"),
               {"input": 1000000, "output": 1000000, "requests": 250})
    # Simulate a stale Sep-4 hard-stopped day persisted on disk.
    st.d = {"date": "2026-09-04", "input_tokens": 10, "output_tokens": 5,
            "requests": 3, "reserved_output_tokens": 0,
            "stopped": {"reason": "upstream HTTP 429", "until": "2026-09-04T23:59:59-05:00"}}
    st._save()
    s = st.summary()
    assert s["date"] == "2026-09-08"
    assert s["requests"] == 0 and s["stopped"] is None
    ready, _ = st.readiness()
    assert ready == (s.get("stopped") is None)


def test_usage_delta_clamps_negative_on_day_roll():
    before = {"date": "2026-09-04", "requests": 124, "input_tokens": 100, "output_tokens": 50}
    orig = runner.gateway_usage
    try:
        runner.gateway_usage = lambda: {"date": "2026-09-08", "requests": 2,
                                        "input_tokens": 20, "output_tokens": 10,
                                        "stopped": None}
        delta = runner.usage_delta_since(before)
        assert delta["requests"] == 2 and delta["input_tokens"] == 20
    finally:
        runner.gateway_usage = orig


# ── Live pilot: bounded BUY reduction ─────────────────────────────────────

def _sizing_orders(monkeypatch):
    import importlib.util as _ilu
    algo_root = "/home/herbert/financial-assistance/algo-trading"
    if algo_root not in sys.path:
        sys.path.insert(0, algo_root)
    spec = _ilu.spec_from_file_location(
        "fm_orders_under_test",
        "/home/herbert/financial-assistance/algo-trading/execution/orders.py")
    mod = _ilu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "_paper_mode", lambda: True)
    monkeypatch.setattr(mod, "_mirofish_exchange_open_dates",
                        lambda: {"2026-09-04", "2026-09-08", "2026-09-09"})
    return mod


def _bear_forecast_record(session="2026-09-04"):
    fc = valid_forecast(session, "d" * 64)
    fc["run_id"] = "fixture-run"
    fc["model"] = {"name": "glm-5.3", "final_reasoning_effort": "max"}
    fc["horizons"]["t1"].update(prob_up=0.42, expected_return_bps=-35)
    return {"status": "ok", "dashboard_delivered": True, "run_id": fc["run_id"],
            "snapshot": {"sha256": "d" * 64, "session_date": session},
            "validation_errors": [], "forecast": fc}


def test_mirofish_reduces_buy_at_most_10pct(monkeypatch):
    mod = _sizing_orders(monkeypatch)
    monkeypatch.setattr(mod, "FM_MIROFISH_SIZING_ENABLED", True)
    monkeypatch.setattr(mod, "_mirofish_latest_valid_forecast",
                        lambda: _bear_forecast_record("2026-09-04"))
    monkeypatch.setattr(mod, "_mirofish_next_session", lambda s, o=None: "2026-09-08")
    monkeypatch.setattr(mod, "_mirofish_et_now",
                        lambda: datetime(2026, 9, 8, 10, 0))
    sizing = {"shares": 100, "entry_price": 50.0, "position_value": 5000.0}
    signal = {"side": "buy", "decision": "BUY"}
    attr = mod.apply_mirofish_sizing("AAPL", sizing, signal)
    assert attr["applied"] is True
    assert sizing["shares"] == 90
    assert attr["reduction"] == 10
    assert attr["original_shares"] == 100


def test_mirofish_skips_small_orders_and_sells(monkeypatch):
    mod = _sizing_orders(monkeypatch)
    monkeypatch.setattr(mod, "FM_MIROFISH_SIZING_ENABLED", True)
    monkeypatch.setattr(mod, "_mirofish_latest_valid_forecast",
                        lambda: _bear_forecast_record("2026-09-04"))
    small = {"shares": 9, "entry_price": 10.0}
    assert mod.apply_mirofish_sizing("AAPL", small, {"side": "buy", "decision": "BUY"})["applied"] is False
    assert small["shares"] == 9
    sell = {"shares": 100, "entry_price": 10.0}
    assert mod.apply_mirofish_sizing("AAPL", sell, {"side": "sell", "decision": "SELL"})["applied"] is False
    assert sell["shares"] == 100


def test_mirofish_requires_fresh_next_session(monkeypatch):
    mod = _sizing_orders(monkeypatch)
    monkeypatch.setattr(mod, "FM_MIROFISH_SIZING_ENABLED", True)
    monkeypatch.setattr(mod, "_mirofish_latest_valid_forecast",
                        lambda: _bear_forecast_record("2026-09-04"))
    monkeypatch.setattr(mod, "_mirofish_next_session", lambda s, o=None: "2026-09-08")
    monkeypatch.setattr(mod, "_mirofish_et_now",
                        lambda: datetime(2026, 9, 9, 10, 0))
    sizing = {"shares": 100, "entry_price": 50.0}
    attr = mod.apply_mirofish_sizing("AAPL", sizing, {"side": "buy", "decision": "BUY"})
    assert attr["applied"] is False and attr["reason"] == "stale_forecast"
    assert sizing["shares"] == 100


@pytest.mark.parametrize("field,value", [
    ("prob_up", -0.1), ("prob_up", 1.1), ("prob_up", False),
    ("prob_up", "0.42"), ("prob_up", float("-inf")),
    ("expected_return_bps", float("-inf")),
    ("expected_return_bps", float("nan")), ("expected_return_bps", -1001),
])
def test_mirofish_rejects_invalid_t1(monkeypatch, field, value):
    mod = _sizing_orders(monkeypatch)
    rec = _bear_forecast_record()
    rec["forecast"]["horizons"]["t1"][field] = value
    monkeypatch.setattr(mod, "FM_MIROFISH_SIZING_ENABLED", True)
    monkeypatch.setattr(mod, "_mirofish_latest_valid_forecast", lambda: rec)
    monkeypatch.setattr(mod, "_mirofish_et_now", lambda: datetime(2026, 9, 8, 10))
    sizing = {"shares": 100, "entry_price": 50.0, "position_value": 5000.0}
    before = dict(sizing)
    attr = mod.apply_mirofish_sizing("AAPL", sizing, {"side": "buy", "decision": "BUY"})
    assert attr["applied"] is False and attr["reason"] == "invalid_t1"
    assert sizing == before


def test_mirofish_requires_paper_account(monkeypatch):
    mod = _sizing_orders(monkeypatch)
    monkeypatch.setattr(mod, "FM_MIROFISH_SIZING_ENABLED", True)
    monkeypatch.setattr(mod, "_paper_mode", lambda: False)
    monkeypatch.setattr(mod, "_mirofish_latest_valid_forecast", _bear_forecast_record)
    monkeypatch.setattr(mod, "_mirofish_et_now", lambda: datetime(2026, 9, 8, 10))
    sizing = {"shares": 100, "entry_price": 50.0}
    attr = mod.apply_mirofish_sizing("AAPL", sizing, {"side": "buy", "decision": "BUY"})
    assert attr["reason"] == "paper_only" and not attr["applied"]
    assert sizing["shares"] == 100


def test_mirofish_kill_switch_skips_all_forecast_work(monkeypatch):
    mod = _sizing_orders(monkeypatch)
    monkeypatch.setattr(mod, "FM_MIROFISH_SIZING_ENABLED", False)

    def unexpected():
        raise AssertionError("disabled pilot must not load forecasts")

    monkeypatch.setattr(mod, "_mirofish_latest_valid_forecast", unexpected)
    sizing = {"shares": 100, "entry_price": 50.0}
    assert mod.apply_mirofish_sizing("AAPL", sizing, {"side": "buy", "decision": "BUY"})["reason"] == "disabled"
    assert sizing["shares"] == 100


def test_mirofish_no_calendar_means_no_influence(monkeypatch):
    mod = _sizing_orders(monkeypatch)
    monkeypatch.setattr(mod, "FM_MIROFISH_SIZING_ENABLED", True)
    monkeypatch.setattr(mod, "_mirofish_latest_valid_forecast", _bear_forecast_record)
    monkeypatch.setattr(mod, "_mirofish_exchange_open_dates", lambda: None)
    monkeypatch.setattr(mod, "_mirofish_et_now", lambda: datetime(2026, 9, 7, 10))
    sizing = {"shares": 100, "entry_price": 50.0}
    attr = mod.apply_mirofish_sizing("AAPL", sizing, {"side": "buy", "decision": "BUY"})
    assert attr["reason"] == "calendar_unavailable" and not attr["applied"]
    assert sizing["shares"] == 100


@pytest.mark.parametrize("shares", [10, 11, 19, 99, 101, 1000])
def test_mirofish_rounding_never_exceeds_cap(monkeypatch, shares):
    import math
    mod = _sizing_orders(monkeypatch)
    monkeypatch.setattr(mod, "FM_MIROFISH_SIZING_ENABLED", True)
    monkeypatch.setattr(mod, "FM_MIROFISH_MAX_REDUCTION", 0.9)
    monkeypatch.setattr(mod, "_mirofish_latest_valid_forecast", _bear_forecast_record)
    monkeypatch.setattr(mod, "_mirofish_et_now", lambda: datetime(2026, 9, 8, 10))
    sizing = {"shares": shares, "entry_price": 50.0}
    attr = mod.apply_mirofish_sizing("AAPL", sizing, {"side": "buy", "decision": "STRONG_BUY"})
    assert attr["reduction"] == math.floor(shares * 0.1)
    assert sizing["shares"] >= shares * 0.9
    assert sizing["position_value"] == sizing["shares"] * 50


def test_mirofish_fractional_input_is_unchanged(monkeypatch):
    mod = _sizing_orders(monkeypatch)
    monkeypatch.setattr(mod, "FM_MIROFISH_SIZING_ENABLED", True)
    monkeypatch.setattr(mod, "_mirofish_latest_valid_forecast", _bear_forecast_record)
    monkeypatch.setattr(mod, "_mirofish_et_now", lambda: datetime(2026, 9, 8, 10))
    sizing = {"shares": 10.9, "entry_price": 50.0}
    attr = mod.apply_mirofish_sizing("AAPL", sizing, {"side": "buy", "decision": "BUY"})
    assert not attr["applied"] and sizing["shares"] == 10.9


@pytest.mark.parametrize("bad_field", [
    "dashboard_delivered", "target", "schema_version", "snapshot_hash",
    "validation_errors", "status",
])
def test_mirofish_loader_rejects_unconfirmed_or_invalid_records(tmp_path, monkeypatch, bad_field):
    mod = _sizing_orders(monkeypatch)
    rec = _bear_forecast_record()
    if bad_field == "dashboard_delivered":
        rec.pop("dashboard_delivered")
    elif bad_field == "snapshot_hash":
        rec["snapshot"]["sha256"] = "a" * 64
    elif bad_field == "validation_errors":
        rec["validation_errors"] = ["invalid"]
    elif bad_field == "status":
        rec["status"] = "dryrun"
    else:
        rec["forecast"][bad_field] = "wrong"
    path = tmp_path / "forecasts.jsonl"
    path.write_text(json.dumps(rec) + "\n")
    monkeypatch.setattr(mod, "FM_MIROFISH_FORECAST_PATH", str(path))
    assert mod._mirofish_latest_valid_forecast() is None


@pytest.mark.parametrize("delivered", [False, True])
def test_runner_delivery_gates_sizing_eligibility(tmp_path, monkeypatch, delivered):
    monkeypatch.setattr(runner, "FM_STATE", str(tmp_path))
    monkeypatch.setattr(runner, "ENABLED", True)
    monkeypatch.setattr(runner, "DRYRUN", False)
    monkeypatch.setattr(sys, "argv", ["runner", "--session-date", "2026-09-04"])
    monkeypatch.setattr(runner, "gateway_usage", lambda: {"date": "2026-09-04", "requests": 0})
    monkeypatch.setattr(fm_snapshot, "load_or_build",
                        lambda *a: (minimal_snap(), "d" * 64, str(tmp_path / "snapshot.json")))
    monkeypatch.setattr(runner, "canonical_seed", lambda s: b"unit-test-only")

    def simulate(seed, day, record):
        record["project_id"] = "fixture-project"
        return {"simulation_id": "fixture-sim", "rounds": 12, "actions": 48,
                "runner_status": "completed", "report_md": "unit-test-only"}

    monkeypatch.setattr(runner, "run_mirofish", simulate)
    monkeypatch.setattr(runner, "final_forecast",
                        lambda *a: (valid_forecast(), {"name": "glm-5.3", "final_reasoning_effort": "max"}))
    monkeypatch.setattr(runner, "push_dashboard", lambda r: delivered)
    monkeypatch.setattr(runner, "push_trace", lambda r: True)
    assert runner.main() == (0 if delivered else 1)
    rows = [json.loads(line) for line in (tmp_path / "forecasts.jsonl").read_text().splitlines()]
    assert rows[-1].get("dashboard_delivered") is delivered
    mod = _sizing_orders(monkeypatch)
    monkeypatch.setattr(mod, "FM_MIROFISH_FORECAST_PATH", str(tmp_path / "forecasts.jsonl"))
    assert (mod._mirofish_latest_valid_forecast() is not None) is delivered


def test_resolver_dedupes_delivery_confirmation_records(tmp_path, monkeypatch):
    rec = _bear_forecast_record("2026-09-04")
    forecasts = tmp_path / "forecasts.jsonl"
    forecasts.write_text((json.dumps(rec) + "\n") * 2)
    outcomes = tmp_path / "outcomes.jsonl"
    monkeypatch.setattr(resolver, "FORECASTS", str(forecasts))
    monkeypatch.setattr(resolver, "OUTCOMES", str(outcomes))
    monkeypatch.setattr(resolver, "KEY", "")
    monkeypatch.setattr(fm_snapshot, "SNAP_DIR", str(tmp_path / "snapshots"))
    dates = ["2026-09-04"] + [f"2026-10-{i:02d}" for i in range(1, 22)]
    monkeypatch.setattr(resolver, "fetch_bars", lambda: (dates, [100.0 + i for i in range(22)]))
    assert resolver.resolve_all() == 3
    rows = [json.loads(line) for line in outcomes.read_text().splitlines()]
    assert len(rows) == len({row["id"] for row in rows}) == 3
    assert resolver.resolve_all() == 0


@pytest.mark.parametrize("ready", [True, False, None])
def test_heartbeat_keeps_readiness_separate_from_reachability(monkeypatch, ready):
    import fm_mirofish_status as status
    health = {"caps": {"requests": 250, "input": 1000000, "output": 1000000},
              "requests": 0, "input_tokens": 0, "output_tokens": 0,
              "date": "2026-09-07", "ready": ready, "ready_detail": "quota check"}
    monkeypatch.setattr(status, "get_json", lambda url: health)
    service = status.probe("glm-gateway", status.check_gateway)
    assert service["up"] is True
    assert service["ready"] is ready
    assert ("NOT READY" in service["detail"]) is (ready is False)


@pytest.mark.parametrize("rounds,actions", [(12, 48), (0, 0), (12, 0), (None, 48)])
def test_simulation_handoff_requires_headless_mode_and_evidence(monkeypatch, rounds, actions):
    calls = []
    monkeypatch.setattr(runner, "api_multipart",
                        lambda *a, **k: {"success": True, "data": {"project_id": "project"}})
    monkeypatch.setattr(runner, "poll", lambda *a, **k: {})

    def api(path, payload=None, **kwargs):
        calls.append((path, payload))
        if path.endswith("/run-status"):
            return {"data": {"runner_status": "completed", "current_round": rounds,
                             "total_actions_count": actions}}
        if path.startswith("/api/report/by-simulation/"):
            return {"data": {"markdown_content": "Offline report fixture."}}
        return {"data": {"task_id": "task", "simulation_id": "sim"}}

    monkeypatch.setattr(runner, "api", api)
    if rounds and actions:
        assert runner.run_mirofish(b"fixture", "2026-09-08")["rounds"] == rounds
    else:
        with pytest.raises(RuntimeError, match="simulation evidence"):
            runner.run_mirofish(b"fixture", "2026-09-08")
        assert not any(path == "/api/report/generate" for path, _ in calls)
    start = next(payload for path, payload in calls if path == "/api/simulation/start")
    assert start["wait_for_commands"] is False


# ── final synthesis allowance + synthesis-only recovery (2026-09-08) ──────

def test_final_forecast_bounded_max_tokens(monkeypatch):
    """16k bounded allowance: the 4,096 cap was fully consumed by reasoning."""
    seen = {}

    def fake_http(url, payload=None, timeout=60, headers=None, method=None):
        seen.update(payload)
        return {"choices": [{"finish_reason": "stop",
                             "message": {"content": json.dumps(
                                 {"horizons": {k: {} for k in runner.HORIZONS}})}}]}

    monkeypatch.setattr(runner, "http", fake_http)
    runner.final_forecast(minimal_snap(), "digest", "report text")
    assert seen["max_tokens"] == runner.FINAL_MAX_TOKENS == 16384


@pytest.mark.parametrize("content", ["", "   ", '{"horizons": {"t1": {'])
def test_final_forecast_rejects_truncated_output(monkeypatch, content):
    """finish_reason=length is never parsed: empty or mid-token JSON is unsafe."""
    def fake_http(url, payload=None, timeout=60, headers=None, method=None):
        return {"choices": [{"finish_reason": "length", "message": {"content": content}}]}

    monkeypatch.setattr(runner, "http", fake_http)
    with pytest.raises(RuntimeError, match="truncated"):
        runner.final_forecast(minimal_snap(), "digest", "report text")


def test_final_forecast_empty_content_names_finish_reason(monkeypatch):
    """The 2026-09-08 failure surfaced as a bare 'no JSON'; keep finish visible."""
    def fake_http(url, payload=None, timeout=60, headers=None, method=None):
        return {"choices": [{"finish_reason": "stop", "message": {"content": ""}}]}

    monkeypatch.setattr(runner, "http", fake_http)
    with pytest.raises(ValueError, match="finish_reason=stop"):
        runner.final_forecast(minimal_snap(), "digest", "report text")


def _resume_api(sim_over=None, run_over=None, report_over=None):
    """Fake sidecar GETs for the synthesis-only resume path; any write fails."""
    def fake_api(path, payload=None, timeout=60, **kwargs):
        assert payload is None, f"resume must not write: {path}"
        if path == "/api/simulation/sim-x":
            data = {"simulation_id": "sim-x", "project_id": "proj-x",
                    "graph_id": "g-x", "status": "completed"}
            data.update(sim_over or {})
            return {"data": data}
        if path == "/api/simulation/sim-x/run-status":
            data = {"runner_status": "completed", "current_round": 12,
                    "total_actions_count": 5}
            data.update(run_over or {})
            return {"data": data}
        if path == "/api/report/by-simulation/sim-x":
            data = {"report_id": "rep-x", "graph_id": "g-x", "status": "completed",
                    "markdown_content": "# Offline report fixture"}
            data.update(report_over or {})
            return {"data": data}
        raise AssertionError(f"unexpected call: {path}")
    return fake_api


def test_resume_simulation_reuses_completed_artifacts(monkeypatch):
    monkeypatch.setattr(runner, "api", _resume_api())
    record = {}
    sim = runner.resume_simulation("sim-x", record)
    assert sim["project_id"] == "proj-x" and sim["resumed_from"] == "sim-x"
    assert (sim["rounds"], sim["actions"], sim["runner_status"]) == (12, 5, "completed")
    assert sim["report_md"] == "# Offline report fixture"
    assert record["project_id"] == "proj-x"


@pytest.mark.parametrize("run_over", [{"runner_status": "running"},
                                      {"total_actions_count": 0},
                                      {"current_round": 0},
                                      {"total_actions_count": "5"}])
def test_resume_simulation_requires_terminal_evidence(monkeypatch, run_over):
    monkeypatch.setattr(runner, "api", _resume_api(run_over=run_over))
    with pytest.raises(RuntimeError, match="simulation evidence"):
        runner.resume_simulation("sim-x")


def test_resume_simulation_rejects_incomplete_simulation(monkeypatch):
    monkeypatch.setattr(runner, "api", _resume_api(sim_over={"status": "ready"}))
    with pytest.raises(RuntimeError, match="not completed"):
        runner.resume_simulation("sim-x")


def test_resume_simulation_rejects_unfinished_or_empty_report(monkeypatch):
    monkeypatch.setattr(runner, "api", _resume_api(report_over={"status": "generating"}))
    with pytest.raises(RuntimeError, match="report .* not completed"):
        runner.resume_simulation("sim-x")
    monkeypatch.setattr(runner, "api",
                        _resume_api(report_over={"markdown_content": "   "}))
    with pytest.raises(RuntimeError, match="report .* not completed"):
        runner.resume_simulation("sim-x")


def test_resume_simulation_rejects_graph_mismatch(monkeypatch):
    monkeypatch.setattr(runner, "api", _resume_api(report_over={"graph_id": "g-other"}))
    with pytest.raises(RuntimeError, match="graph mismatch"):
        runner.resume_simulation("sim-x")


# ── cron-path safety: dedupe re-push, holiday skip, push diagnostics ──────

def _existing_delivered_record(tmp_path, session_date="2026-09-04", delivered=True):
    fc_id = runner.forecast_id_for("SPY", session_date)
    fc = valid_forecast(session_date, "d" * 64)
    fc["forecast_id"] = fc_id
    fc["run_id"] = "run-original"
    rec = {"date": session_date, "generated_at": "2026-09-04T21:00:00+00:00",
           "status": "ok", "run_id": "run-original", "simulation_id": "sim",
           "project_id": "proj", "forecast": fc, "validation_errors": [],
           "snapshot": {"sha256": "d" * 64, "session_date": session_date},
           "sim": {"rounds": 12, "actions": 5, "runner_status": "completed"},
           "usage_delta": None, "summary": "ok", "errors": []}
    if delivered:
        rec["dashboard_delivered"] = True
    (tmp_path / "forecasts.jsonl").write_text(json.dumps(rec) + "\n")
    return rec


@pytest.mark.parametrize("had_flag,push_ok,expected_rc,expected_rows", [
    (True, True, 0, 1),    # already confirmed: re-push only, no local write
    (False, True, 0, 2),   # unconfirmed: re-push + append confirmation
    (True, False, 1, 1),   # re-push failure: exit 1, never fabricate confirmation
])
def test_cron_rerun_repushes_without_inference(tmp_path, monkeypatch,
                                               had_flag, push_ok,
                                               expected_rc, expected_rows):
    """A second same-session run (cron overlap) must never spend tokens."""
    monkeypatch.setattr(runner, "FM_STATE", str(tmp_path))
    monkeypatch.setattr(runner, "ENABLED", True)
    monkeypatch.setattr(runner, "DRYRUN", False)
    monkeypatch.setattr(sys, "argv", ["runner", "--session-date", "2026-09-04"])
    monkeypatch.setattr(runner, "gateway_usage",
                        lambda: {"date": "2026-09-04", "requests": 7})
    existing = _existing_delivered_record(tmp_path, delivered=had_flag)

    def forbidden(*a, **k):
        raise AssertionError("dedupe re-push must not run inference")

    monkeypatch.setattr(runner, "run_mirofish", forbidden)
    monkeypatch.setattr(runner, "resume_simulation", forbidden)
    monkeypatch.setattr(runner, "final_forecast", forbidden)
    monkeypatch.setattr(fm_snapshot, "load_or_build", forbidden)
    pushed = []
    monkeypatch.setattr(runner, "push_dashboard",
                        lambda r: pushed.append(r) is None and push_ok)
    monkeypatch.setattr(runner, "push_trace", lambda r: True)
    assert runner.main() == expected_rc
    assert pushed and pushed[0]["run_id"] == "run-original"  # immutable record reused
    rows = [json.loads(l) for l in
            (tmp_path / "forecasts.jsonl").read_text().splitlines()]
    assert len(rows) == expected_rows
    if had_flag is False and push_ok:
        assert rows[-1]["dashboard_delivered"] is True
        assert (rows[-1]["forecast"]["forecast_id"]
                == existing["forecast"]["forecast_id"])


def test_main_market_closed_skips_cleanly(tmp_path, monkeypatch):
    """Holiday: audit record pushed, exit 0, inference never reached."""
    monkeypatch.setattr(runner, "FM_STATE", str(tmp_path))
    monkeypatch.setattr(runner, "ENABLED", True)
    monkeypatch.setattr(runner, "DRYRUN", False)
    monkeypatch.setattr(sys, "argv", ["runner", "--session-date", "2026-09-07"])
    monkeypatch.setattr(runner, "gateway_usage",
                        lambda: {"date": "2026-09-07", "requests": 0})

    def closed(*a, **k):
        raise fm_snapshot.SnapshotError("market closed on 2026-09-07 (holiday)")

    monkeypatch.setattr(fm_snapshot, "load_or_build", closed)

    def forbidden(*a, **k):
        raise AssertionError("holiday skip must not reach inference")

    monkeypatch.setattr(runner, "run_mirofish", forbidden)
    monkeypatch.setattr(runner, "resume_simulation", forbidden)
    monkeypatch.setattr(runner, "final_forecast", forbidden)
    pushed = []
    monkeypatch.setattr(runner, "push_dashboard",
                        lambda r: pushed.append(r) is None or True)
    assert runner.main() == 0
    assert pushed and pushed[0]["status"] == "error"
    assert "market closed" in pushed[0]["errors"][0]
    rows = [json.loads(l) for l in
            (tmp_path / "forecasts.jsonl").read_text().splitlines()]
    assert len(rows) == 1 and rows[0]["forecast"] is None


def test_push_failures_log_http_status_and_body(monkeypatch, capsys):
    """2026-09-08: two 500s were undiagnosable; the body must reach the log."""
    monkeypatch.setattr(runner, "KEY", "test-key")
    rec = {"date": "2026-09-08", "generated_at": "2026-09-08T00:00:00+00:00",
           "status": "ok", "run_id": "r",
           "forecast": valid_forecast("2026-09-08", "d" * 64), "summary": "s"}

    def raise_500(req, timeout=60):
        raise urllib.error.HTTPError(req.full_url, 500, "ISE", hdrs=None,
                                     fp=io.BytesIO(b'{"error":"mongo down"}'))

    monkeypatch.setattr("urllib.request.urlopen", raise_500)
    assert runner.push_dashboard(rec) is False
    assert runner.push_trace(rec) is False
    out = capsys.readouterr().out
    assert "HTTP 500" in out and "mongo down" in out
    assert "push failed" in out and "trace push failed" in out


def test_delivered_0908_forecast_applies_only_on_next_session(monkeypatch):
    """Mirrors the real 2026-09-08 delivery (0.48 / -8bps): active 09-09 only."""
    mod = _sizing_orders(monkeypatch)
    monkeypatch.setattr(mod, "FM_MIROFISH_SIZING_ENABLED", True)
    rec = _bear_forecast_record("2026-09-08")
    rec["forecast"]["horizons"]["t1"].update(prob_up=0.48, expected_return_bps=-8)
    monkeypatch.setattr(mod, "_mirofish_latest_valid_forecast", lambda: rec)
    monkeypatch.setattr(mod, "_mirofish_next_session", lambda s, o=None: "2026-09-09")
    signal = {"side": "buy", "decision": "BUY"}

    monkeypatch.setattr(mod, "_mirofish_et_now", lambda: datetime(2026, 9, 8, 20, 0))
    sizing = {"shares": 100, "entry_price": 50.0}
    attr = mod.apply_mirofish_sizing("AAPL", sizing, signal)
    assert attr["applied"] is False and sizing["shares"] == 100  # forecast day

    monkeypatch.setattr(mod, "_mirofish_et_now", lambda: datetime(2026, 9, 9, 10, 30))
    sizing = {"shares": 100, "entry_price": 50.0}
    attr = mod.apply_mirofish_sizing("AAPL", sizing, signal)
    assert attr["applied"] is True and sizing["shares"] == 90  # next session
    assert attr["reduction"] == 10

    monkeypatch.setattr(mod, "_mirofish_et_now", lambda: datetime(2026, 9, 10, 10, 30))
    sizing = {"shares": 100, "entry_price": 50.0}
    attr = mod.apply_mirofish_sizing("AAPL", sizing, signal)
    assert attr["applied"] is False and sizing["shares"] == 100  # stale again


def test_resume_synthesis_run_never_rebuilds_pipeline(tmp_path, monkeypatch):
    """--resume-synthesis: snapshot + GETs + one final call; delivery still gates."""
    monkeypatch.setattr(runner, "FM_STATE", str(tmp_path))
    monkeypatch.setattr(runner, "ENABLED", True)
    monkeypatch.setattr(runner, "DRYRUN", False)
    monkeypatch.setattr(sys, "argv", ["runner", "--session-date", "2026-09-04",
                                      "--resume-synthesis", "sim-x"])
    monkeypatch.setattr(runner, "gateway_usage", lambda: {"date": "2026-09-04", "requests": 0})
    monkeypatch.setattr(fm_snapshot, "load_or_build",
                        lambda *a: (minimal_snap(), "d" * 64, str(tmp_path / "snapshot.json")))
    monkeypatch.setattr(runner, "api", _resume_api())

    def forbidden(*a, **k):
        raise AssertionError("synthesis-only recovery must not rebuild the pipeline")

    monkeypatch.setattr(runner, "run_mirofish", forbidden)
    monkeypatch.setattr(runner, "api_multipart", forbidden)
    monkeypatch.setattr(runner, "final_forecast",
                        lambda *a: (valid_forecast(), {"name": "glm-5.3",
                                                       "final_reasoning_effort": "max"}))
    monkeypatch.setattr(runner, "push_dashboard", lambda r: True)
    monkeypatch.setattr(runner, "push_trace", lambda r: True)
    assert runner.main() == 0
    rows = [json.loads(line) for line in (tmp_path / "forecasts.jsonl").read_text().splitlines()]
    assert rows[-1]["dashboard_delivered"] is True
    run = next(r for r in rows if r.get("run_id"))
    assert run["status"] == "ok" and run["simulation_id"] == "sim-x"
    assert run["project_id"] == "proj-x"
    assert run["sim"] == {"rounds": 12, "actions": 5, "runner_status": "completed",
                          "resumed_from": "sim-x"}
    assert run["forecast"]["forecast_id"] == runner.forecast_id_for("SPY", "2026-09-04")


# ── one-shot repair loop (2026-11-07) ─────────────────────────────────────

def _repaired_horizons():
    return {k: {"expected_return_bps": 0, "prob_up": 0.5,
                "p10_return_bps": -10, "p50_return_bps": 0,
                "p90_return_bps": 10, "driver_ids": ["vix_level"],
                "invalidation_conditions": []}
            for k in runner.HORIZONS}


def test_repair_round_trip_fixes_percentile_violation(monkeypatch):
    bad = valid_forecast()
    bad["horizons"]["t1"]["p10_return_bps"] = 50  # violates p10 <= p50
    errs = runner.validate_forecast(bad, "d" * 8, "2026-09-04")
    assert any("percentile order" in e for e in errs)

    seen = {}
    content = json.dumps({"horizons": _repaired_horizons()})

    def fake_http(url, payload=None, timeout=60, headers=None, method=None):
        seen.update(payload)
        return {"choices": [{"message": {"content": content}}], "usage": {}}

    monkeypatch.setattr(runner, "http", fake_http)
    raw2, meta2 = runner.repair_forecast(bad, errs, "d" * 8, "2026-09-04", 120)
    prompt = seen["messages"][0]["content"]
    assert "Fix ONLY the listed errors" in prompt
    assert "percentile order" in prompt
    assert seen["response_format"] == {"type": "json_object"}
    assert meta2["name"] == "glm-5.3"
    fc2 = {"schema_version": runner.SCHEMA_VERSION, "forecast_id": "f", "run_id": "r",
           "target": "SPY", "session_date": "2026-09-04", "as_of": "now",
           "input_snapshot_sha256": "d" * 8, "model": meta2,
           "horizons": raw2.get("horizons", raw2)}
    assert runner.validate_forecast(fc2, "d" * 8, "2026-09-04") == []


def test_repair_forecast_http_error_raises(monkeypatch):
    def fake_http(url, payload=None, timeout=60, headers=None, method=None):
        raise urllib.error.HTTPError(url, 503, "Service Unavailable", hdrs=None,
                                     fp=io.BytesIO(b'{"error":"busy"}'))

    monkeypatch.setattr(runner, "http", fake_http)
    with pytest.raises(RuntimeError, match="503"):
        runner.repair_forecast({"horizons": {}}, ["t1: not an object"],
                               "d" * 8, "2026-09-04", 120)
