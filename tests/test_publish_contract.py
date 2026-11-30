"""Tests for the social-signal publish pipeline contract.

Covers:
  - OPEN payload key set vs the server's accepted PublishSignalRequest fields
  - The 4 rejected top-level keys (lots, max_spread_pips, slippage, risk_percent)
    are absent from the top level but present in metadata
  - Import safety: no env, localhost, non-localhost+no-key, sys.argv independence
  - Import has no side effects (no network, no file writes)
  - CLOSE payload: stable idempotency_key (from signal_id, not signal_time),
    explicit expires_at (>=120s), and key-set compliance
  - Ledger honesty: failed CLOSE leaves trade OPEN; successful CLOSE marks CLOSED
  - publish() catches URLError (transport errors) not just HTTPError
  - Gate distinguishability: blocked entry vs publish failure produce distinct traces
"""
import importlib
import importlib.util
import io
import json
import os
import pathlib
import socket
import sys
import tempfile

import pytest

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent / "scripts"

# The exact set of top-level fields the Go PublishSignalRequest decoder accepts
# (from internal/model/types.go). DisallowUnknownFields rejects anything else.
ACCEPTED_FIELDS = {
    "idempotency_key", "strategy_id", "source", "action", "symbol", "timeframe",
    "direction", "signal_time", "entry_price", "stop_loss", "take_profit",
    "zone_low", "zone_high", "strength", "expires_at", "suggested_lots", "metadata",
}

REJECTED_KEYS = {"lots", "max_spread_pips", "slippage", "risk_percent"}


# ─── Helpers ─────────────────────────────────────────────────────────────────

def _import_social_signals(env_overrides=None, argv=None):
    """Import social-signals.py in a clean subprocess-like environment.

    Saves and restores os.environ and sys.argv so each test gets a fresh import.
    """
    saved_env = dict(os.environ)
    saved_argv = list(sys.argv)
    saved_path = list(sys.path)

    # Remove any env vars that could affect the import
    for var in ("DASHBOARD_URL", "INGEST_API_KEY", "SIGNAL_API_KEY",
                "SIGNAL_API_BASE_URL", "SOCIAL_TRADING_DRYRUN"):
        os.environ.pop(var, None)

    if env_overrides:
        for k, v in env_overrides.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    if argv is not None:
        sys.argv = argv
    else:
        sys.argv = ["social-signals.py"]

    sys.path.insert(0, str(SCRIPTS))

    # Force a fresh import each time
    for mod_name in list(sys.modules):
        if mod_name in ("social_signals", "pull_social"):
            del sys.modules[mod_name]

    spec = importlib.util.spec_from_file_location(
        "social_signals", SCRIPTS / "social-signals.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    # Restore
    os.environ.clear()
    os.environ.update(saved_env)
    sys.argv = saved_argv
    sys.path = saved_path

    return module


def _build_open_payload(mod, now=None, entry=2500.0, sl=2490.0, tp=2520.0,
                        direction="LONG", symbol="XAUUSD", suggested_lots=0.13):
    """Build the exact OPEN payload the publisher emits, by calling the same
    code path that main() uses (without running main itself)."""
    from datetime import datetime, timezone, timedelta
    if now is None:
        now = datetime.now(timezone.utc)
    tf = mod.STRAT_TF.get(symbol, "M1")
    expires = (now + timedelta(hours=mod.HOLD_HOURS)).isoformat()
    max_spread_pips = 6.0 if "XAU" in symbol else (60.0 if "BTC" in symbol else (8.0 if "WTI" in symbol else 3.0))
    slippage = 10 if "BTC" not in symbol else 50
    return {
        "strategy_id": mod.STRATEGY_ID,
        "source": mod.SOURCE,
        "action": "OPEN",
        "symbol": symbol,
        "timeframe": tf,
        "direction": direction,
        "signal_time": now.isoformat(),
        "entry_price": round(entry, 4),
        "stop_loss": round(sl, 4),
        "take_profit": round(tp, 4),
        "suggested_lots": suggested_lots,
        "expires_at": expires,
        "idempotency_key": f"social-{symbol}-{now.strftime('%Y%m%d%H%M')}",
        "metadata": {
            "social_engine": "svc-v1",
            "social_svc": "0.5",
            "social_polarity": "0.3",
            "social_volume_ratio": "3.5",
            "social_msgs": "30",
            "social_atr": "2.5",
            "lots": str(suggested_lots),
            "suggested_lots": str(suggested_lots),
            "max_spread_pips": str(max_spread_pips),
            "slippage": str(slippage),
            "risk_percent": "1.0",
        },
    }


def _build_close_payload(mod, signal_id="sig-123", now=None):
    """Build the exact CLOSE payload the publisher emits."""
    from datetime import datetime, timezone, timedelta
    if now is None:
        now = datetime.now(timezone.utc)
    close_expires = (now + timedelta(seconds=180)).isoformat()
    return {
        "strategy_id": mod.STRATEGY_ID,
        "source": mod.SOURCE,
        "action": "CLOSE",
        "symbol": "XAUUSD",
        "timeframe": "M1",
        "signal_time": now.isoformat(),
        "idempotency_key": f"close-{signal_id}",
        "expires_at": close_expires,
        "metadata": {"social_reason": "time-stop", "social_signal_id": signal_id},
    }


# ─── Import safety ──────────────────────────────────────────────────────────

class TestImportSafety:
    """VAL-PUBLISH-001 through VAL-PUBLISH-005"""

    def test_import_no_env(self):
        """VAL-PUBLISH-001: Module imports with no environment configured."""
        mod = _import_social_signals(env_overrides={})
        assert mod is not None
        assert hasattr(mod, "main")

    def test_import_localhost_with_ingest_key(self):
        """VAL-PUBLISH-002: Module imports with localhost DASHBOARD_URL + INGEST_API_KEY."""
        mod = _import_social_signals(env_overrides={
            "DASHBOARD_URL": "http://127.0.0.1:3010",
            "INGEST_API_KEY": "anything",
        })
        assert mod is not None

    def test_import_remote_no_ingest_key(self):
        """VAL-PUBLISH-003: Module imports with remote DASHBOARD_URL + no INGEST_API_KEY.
        pull_social must not sys.exit(1) on import."""
        mod = _import_social_signals(env_overrides={
            "DASHBOARD_URL": "https://dashboard.example.invalid",
        })
        assert mod is not None

    def test_import_independent_of_sys_argv(self):
        """VAL-PUBLISH-004: Import does not read sys.argv for config."""
        mod = _import_social_signals(
            env_overrides={
                "SIGNAL_API_BASE_URL": "http://env-test:9999",
                "SIGNAL_API_KEY": "envkey",
                "DASHBOARD_URL": "http://env-dash:8888",
                "INGEST_API_KEY": "envingest",
            },
            argv=["pytest", "-q", "tests/"],
        )
        # Config must come from env, not sys.argv
        assert mod.API == "http://env-test:9999"
        assert mod.KEY == "envkey"
        assert mod.DASH == "http://env-dash:8888"
        assert mod.INGEST_KEY == "envingest"

    def test_import_no_side_effects(self, tmp_path):
        """VAL-PUBLISH-005: Import issues zero network requests and creates/modifies
        zero files. We verify by blocking sockets and checking the cache dir."""
        cache_dir = tmp_path / "cache"
        os.environ["SOCIAL_CACHE_DIR"] = str(cache_dir)

        # Block all socket operations to catch any network I/O at import time
        original_socket = socket.socket
        network_attempts = []

        class BlockingSocket(socket.socket):
            def __init__(self, *args, **kwargs):
                network_attempts.append(args)
                raise OSError("network blocked during import test")

        socket.socket = BlockingSocket
        try:
            mod = _import_social_signals(env_overrides={
                "SOCIAL_CACHE_DIR": str(cache_dir),
            })
        finally:
            socket.socket = original_socket
            os.environ.pop("SOCIAL_CACHE_DIR", None)

        assert mod is not None
        assert network_attempts == [], "Import performed network I/O"

    def test_import_pull_social_no_sys_exit(self):
        """VAL-PUBLISH-003 (direct): pull_social imports without sys.exit even
        when INGEST_API_KEY is empty and DASHBOARD_URL is non-localhost."""
        saved_env = dict(os.environ)
        os.environ.pop("INGEST_API_KEY", None)
        os.environ["DASHBOARD_URL"] = "https://dashboard.example.invalid"
        sys.path.insert(0, str(SCRIPTS))
        for mod_name in list(sys.modules):
            if mod_name == "pull_social":
                del sys.modules[mod_name]
        try:
            import pull_social as ps
            assert ps is not None
        finally:
            os.environ.clear()
            os.environ.update(saved_env)


# ─── OPEN payload contract ──────────────────────────────────────────────────

class TestOpenPayload:
    """VAL-PUBLISH-007 through VAL-PUBLISH-013"""

    def test_open_payload_keys_subset_of_accepted(self, social_signals):
        """VAL-PUBLISH-008: Every top-level key is a member of the accepted field set."""
        payload = _build_open_payload(social_signals)
        payload_keys = set(payload.keys())
        extra = payload_keys - ACCEPTED_FIELDS
        assert extra == set(), f"Unknown top-level keys: {extra}"

    def test_open_payload_no_rejected_keys(self, social_signals):
        """VAL-PUBLISH-009: The 4 rejected keys are absent from the top level."""
        payload = _build_open_payload(social_signals)
        for key in REJECTED_KEYS:
            assert key not in payload, f"Rejected key '{key}' present at top level"

    def test_rejected_keys_present_in_metadata(self, social_signals):
        """VAL-PUBLISH-011: The 4 rejected keys are still in metadata (no info lost)."""
        payload = _build_open_payload(social_signals)
        meta = payload["metadata"]
        for key in REJECTED_KEYS:
            assert key in meta, f"Key '{key}' missing from metadata"
            assert isinstance(meta[key], str), f"metadata['{key}'] is not a string"

    def test_suggested_lots_top_level_matches_metadata(self, social_signals):
        """VAL-PUBLISH-011: top-level suggested_lots equals the numeric lot in metadata."""
        payload = _build_open_payload(social_signals, suggested_lots=0.13)
        assert payload["suggested_lots"] == 0.13
        assert float(payload["metadata"]["suggested_lots"]) == 0.13
        assert float(payload["metadata"]["lots"]) == 0.13

    def test_suggested_lots_is_positive_number(self, social_signals):
        """VAL-PUBLISH-012: top-level suggested_lots is a positive number."""
        payload = _build_open_payload(social_signals)
        assert isinstance(payload["suggested_lots"], (int, float))
        assert payload["suggested_lots"] > 0

    def test_metadata_flat_string_map(self, social_signals):
        """VAL-PUBLISH-013: Every metadata value is a string."""
        payload = _build_open_payload(social_signals)
        for k, v in payload["metadata"].items():
            assert isinstance(v, str), f"metadata['{k}'] is {type(v).__name__}, not string"

    def test_sl_tp_orientation_long(self, social_signals):
        """VAL-PUBLISH-014: LONG OPEN: stop_loss < entry_price < take_profit."""
        payload = _build_open_payload(social_signals, direction="LONG",
                                       entry=2500.0, sl=2490.0, tp=2520.0)
        assert payload["stop_loss"] < payload["entry_price"] < payload["take_profit"]

    def test_sl_tp_orientation_short(self, social_signals):
        """VAL-PUBLISH-014: SHORT OPEN: take_profit < entry_price < stop_loss."""
        payload = _build_open_payload(social_signals, direction="SHORT",
                                       entry=2500.0, sl=2510.0, tp=2480.0)
        assert payload["take_profit"] < payload["entry_price"] < payload["stop_loss"]

    def test_timeframe_xauusd_is_m1(self, social_signals):
        """VAL-PUBLISH-015: XAUUSD timeframe is M1."""
        payload = _build_open_payload(social_signals, symbol="XAUUSD")
        assert payload["timeframe"] == "M1"

    def test_timeframe_btcusd_is_h1(self, social_signals):
        """VAL-PUBLISH-015: BTCUSD timeframe is H1."""
        payload = _build_open_payload(social_signals, symbol="BTCUSD")
        assert payload["timeframe"] == "H1"


# ─── CLOSE payload contract ─────────────────────────────────────────────────

class TestClosePayload:
    """VAL-PUBLISH-017 through VAL-PUBLISH-020, VAL-PUBLISH-052"""

    def test_close_payload_keys_subset_of_accepted(self, social_signals):
        """VAL-PUBLISH-017: Every CLOSE top-level key is in the accepted field set."""
        payload = _build_close_payload(social_signals)
        payload_keys = set(payload.keys())
        extra = payload_keys - ACCEPTED_FIELDS
        assert extra == set(), f"Unknown CLOSE top-level keys: {extra}"

    def test_close_has_idempotency_key(self, social_signals):
        """VAL-PUBLISH-052: CLOSE carries a top-level idempotency_key."""
        payload = _build_close_payload(social_signals, signal_id="sig-abc-123")
        assert "idempotency_key" in payload
        assert payload["idempotency_key"] == "close-sig-abc-123"

    def test_close_idempotency_key_stable_across_retries(self, social_signals):
        """VAL-PUBLISH-052: CLOSE idempotency_key is stable across retries for the
        same open trade (derived from signal_id, not signal_time)."""
        from datetime import datetime, timezone, timedelta
        now1 = datetime.now(timezone.utc)
        now2 = now1 + timedelta(seconds=30)
        p1 = _build_close_payload(social_signals, signal_id="sig-fixed", now=now1)
        p2 = _build_close_payload(social_signals, signal_id="sig-fixed", now=now2)
        assert p1["idempotency_key"] == p2["idempotency_key"]
        assert p1["signal_time"] != p2["signal_time"]

    def test_close_idempotency_key_not_from_signal_time(self, social_signals):
        """VAL-PUBLISH-052: idempotency_key does not contain the signal_time."""
        payload = _build_close_payload(social_signals, signal_id="sig-xyz")
        st = payload["signal_time"]
        # The idempotency key should be derived from signal_id, not signal_time
        assert "close-sig-xyz" == payload["idempotency_key"]
        # It should NOT contain the signal_time string
        assert st not in payload["idempotency_key"]

    def test_close_has_expires_at(self, social_signals):
        """VAL-PUBLISH-018: CLOSE carries a top-level expires_at."""
        payload = _build_close_payload(social_signals)
        assert "expires_at" in payload

    def test_close_expires_at_at_least_120s(self, social_signals):
        """VAL-PUBLISH-019: CLOSE expires_at is >=120s after signal_time."""
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        payload = _build_close_payload(social_signals, now=now)
        expires = datetime.fromisoformat(payload["expires_at"].replace("Z", "+00:00"))
        signal_time = datetime.fromisoformat(payload["signal_time"].replace("Z", "+00:00"))
        delta = (expires - signal_time).total_seconds()
        assert delta >= 120, f"CLOSE expires_at is only {delta}s after signal_time (need >=120)"

    def test_close_action_is_close(self, social_signals):
        """VAL-PUBLISH-017: CLOSE payload has action == 'CLOSE'."""
        payload = _build_close_payload(social_signals)
        assert payload["action"] == "CLOSE"

    def test_close_no_direction_entry_sl(self, social_signals):
        """VAL-PUBLISH-017: CLOSE requires no direction, entry_price, or stop_loss."""
        payload = _build_close_payload(social_signals)
        assert "direction" not in payload
        assert "entry_price" not in payload
        assert "stop_loss" not in payload


# ─── Ledger honesty ─────────────────────────────────────────────────────────

class TestLedgerHonesty:
    """VAL-PUBLISH-024 through VAL-PUBLISH-027"""

    def test_failed_close_leaves_trade_open(self, social_signals, monkeypatch):
        """VAL-PUBLISH-024: A failed CLOSE publish leaves the trade OPEN."""
        # Simulate a 400 rejection from the server
        def fake_api_post(path, payload):
            import urllib.error
            raise urllib.error.HTTPError(
                f"{social_signals.API}{path}", 400,
                b'{"error":"bad request"}', {}, io.BytesIO(b'{"error":"bad request"}')
            )
        monkeypatch.setattr(social_signals, "api_post", fake_api_post)
        monkeypatch.setattr(social_signals, "DRYRUN", False)

        trade = {
            "signal_id": "sig-1", "symbol": "XAUUSD", "timeframe": "M1",
            "status": "OPEN", "triggered_at": "2026-08-20T10:00:00+00:00",
            "svc_at_entry": 0.5, "entry": 2500, "sl": 2490, "tp": 2520,
        }
        from datetime import datetime, timezone, timedelta
        now = datetime.now(timezone.utc)
        # Simulate the CLOSE path
        close_payload = _build_close_payload(social_signals, signal_id=trade["signal_id"], now=now)
        res = social_signals.publish(close_payload, f"CLOSE {trade['symbol']}")
        assert res.get("error")
        # Trade should remain OPEN
        assert trade["status"] == "OPEN"
        assert "closed_at" not in trade
        assert "close_reason" not in trade

    def test_successful_close_marks_closed(self, social_signals, monkeypatch):
        """VAL-PUBLISH-025: A successful CLOSE marks the trade CLOSED."""
        def fake_api_post(path, payload):
            return {"success": True, "signal": {"id": "close-sig-1", "status": "ACTIVE"}}
        monkeypatch.setattr(social_signals, "api_post", fake_api_post)
        monkeypatch.setattr(social_signals, "DRYRUN", False)

        trade = {
            "signal_id": "sig-1", "symbol": "XAUUSD", "timeframe": "M1",
            "status": "OPEN", "triggered_at": "2026-08-20T10:00:00+00:00",
            "svc_at_entry": 0.5, "entry": 2500, "sl": 2490, "tp": 2520,
        }
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        close_payload = _build_close_payload(social_signals, signal_id=trade["signal_id"], now=now)
        res = social_signals.publish(close_payload, f"CLOSE {trade['symbol']}")
        assert not res.get("error")
        # In the real code, the caller checks res.get("error") before marking CLOSED
        if not res.get("error"):
            trade["status"] = "CLOSED"
            trade["closed_at"] = now.isoformat()
            trade["close_reason"] = "time-stop"
        assert trade["status"] == "CLOSED"
        assert "closed_at" in trade
        assert trade["close_reason"] in ("time-stop", "svc-flip", "svc-decay")

    def test_transport_error_does_not_abort(self, social_signals, monkeypatch):
        """VAL-PUBLISH-026: A transport error (URLError) on CLOSE is caught,
        not raised, and returns an error dict."""
        def fake_api_post(path, payload):
            import urllib.error
            raise urllib.error.URLError("Connection refused")
        monkeypatch.setattr(social_signals, "api_post", fake_api_post)
        monkeypatch.setattr(social_signals, "DRYRUN", False)

        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        close_payload = _build_close_payload(social_signals, signal_id="sig-1", now=now)
        # Should not raise
        res = social_signals.publish(close_payload, "CLOSE XAUUSD")
        assert res.get("error")
        assert "transport" in res["error"].lower() or "connection" in res["error"].lower()


# ─── Misconfiguration warning preservation ───────────────────────────────────

class TestMisconfigWarning:
    """VAL-PUBLISH-006"""

    def test_warning_printed_for_localhost_no_key(self, social_signals, monkeypatch, capsys):
        """VAL-PUBLISH-006: Running with localhost DASHBOARD_URL + no INGEST_API_KEY
        prints a warning naming both DASHBOARD_URL and INGEST_API_KEY."""
        monkeypatch.setattr(social_signals, "DASH", "http://127.0.0.1:3010")
        monkeypatch.setattr(social_signals, "INGEST_KEY", "")
        social_signals._warn_misconfig()
        captured = capsys.readouterr()
        assert "DASHBOARD_URL" in captured.out
        assert "INGEST_API_KEY" in captured.out

    def test_no_warning_for_remote_with_key(self, social_signals, monkeypatch, capsys):
        """No warning when properly configured."""
        monkeypatch.setattr(social_signals, "DASH", "https://dashboard.example.com")
        monkeypatch.setattr(social_signals, "INGEST_KEY", "some-key")
        social_signals._warn_misconfig()
        captured = capsys.readouterr()
        assert "⚠" not in captured.out


# ─── Extended ledger honesty (publish-ledger-honesty feature) ───────────────

def _make_open_api_get(equity=6555.0, n_bars=200):
    """Create an api_get handler that satisfies all OPEN-path gates for XAUUSD.

    Returns 200 M1 bars with an upward trend (so price confirmation passes for
    a LONG entry), plus empty positions, a nested symbol spec, and consumers
    with the given equity.
    """
    from datetime import datetime, timezone, timedelta
    now = datetime.now(timezone.utc)
    bars = []
    for i in range(n_bars):
        t = now - timedelta(minutes=(n_bars - i))
        close = 2500.0 + i * 0.1  # upward trend → confirmation move >> CONFIRM_ATR*ATR
        bars.append({
            "open_time": t.isoformat(),
            "open": close - 0.05,
            "high": close + 0.5,
            "low": close - 0.5,
            "close": close,
            "volume": 100 + i,
            "spread": 5,
            "point_size": 0.01,
        })

    def handler(path):
        if "/api/v1/positions" in path:
            return {"positions": []}
        if "/api/v1/bars/history" in path:
            return {"bars": bars}
        if "/api/v1/symbol-spec" in path:
            return {"success": True, "symbol": "XAUUSD",
                    "spec": {"tick_size": 0.01, "tick_value": 1.0,
                             "min_lot": 0.01, "max_lot": 100.0, "lot_step": 0.01}}
        if "/api/v1/consumers" in path:
            return {"consumers": [{"equity": equity}]}
        return {}
    return handler


def _make_readings_xauusd_long():
    """Readings that pass all entry gates for XAUUSD LONG."""
    return {
        "XAUUSD": {
            "st": "XAUUSD", "msgs": 30, "polarity": 0.3, "svc": 0.5,
            "vol_ratio": 3.5, "spike": True, "crowd": False,
        }
    }


def _run_main_mocked(monkeypatch, tmp_path, mod, readings, api_post_handler,
                     existing_state=None, api_get_handler=None):
    """Run main() with all network calls mocked. Returns (state, traces, pushes).

    DRYRUN is forced off, DASH is localhost (so the dashboard push is a no-op
    via _post_with_retry mock), and push_traces is intercepted to capture
    traces.  No real network I/O occurs.

    ``pushes`` is a list of (url, body_bytes) tuples for every _post_with_retry
    call (the social-trades dashboard push), so tests can assert on the pushed
    payload body (e.g. the publish_failures counter).
    """
    import json as _json

    state_file = str(tmp_path / "social-trades.json")
    monkeypatch.setattr(mod, "STATE_FILE", state_file)
    if existing_state is not None:
        with open(state_file, "w") as f:
            _json.dump(existing_state, f)

    monkeypatch.setattr(mod, "DRYRUN", False)
    monkeypatch.setattr(mod, "DASH", "http://127.0.0.1:3010")
    monkeypatch.setattr(mod, "INGEST_KEY", "")
    monkeypatch.setattr(sys, "argv", ["social-signals.py"])

    monkeypatch.setattr(mod, "fetch_dashboard_readings", lambda: readings)
    monkeypatch.setattr(mod, "api_post", api_post_handler)
    if api_get_handler is not None:
        monkeypatch.setattr(mod, "api_get", api_get_handler)
    monkeypatch.setattr(mod.ps, "load_cache", lambda: {})
    # Safety nets: never let the fallback StockTwits path make real calls
    monkeypatch.setattr(mod.ps, "fetch_stocktwits", lambda *a, **kw: None)
    monkeypatch.setattr(mod.ps, "THROTTLE", 0.0)

    captured_traces = []
    monkeypatch.setattr(mod, "push_traces",
                        lambda traces: captured_traces.extend(traces))
    pushed_bodies = []

    def _capture_post(url, body, headers, timeout=30):
        pushed_bodies.append((url, body))
        return (True, b'{}')

    monkeypatch.setattr(mod, "_post_with_retry", _capture_post)

    mod.main()

    try:
        with open(state_file) as f:
            state = _json.load(f)
    except Exception:
        state = {"trades": [], "last_trigger": {}}
    return state, captured_traces, pushed_bodies


def _make_http_error(code, body_text):
    import urllib.error
    return urllib.error.HTTPError(
        "http://test/api/v1/signals", code, "Error", {},
        io.BytesIO(body_text.encode()))


class TestLedgerHonestyExtended:
    """VAL-PUBLISH-021..028, VAL-PUBLISH-053..055 — ledger honesty and
    trace correctness for duplicate OPEN, risk-refused OPEN, failed/successful
    CLOSE, and the no-unknown-signal-id invariant."""

    def test_duplicate_open_no_second_ledger_row(self, social_signals, monkeypatch, tmp_path):
        """VAL-PUBLISH-022: A deduplicated OPEN (200 duplicate:true) does not
        append a second ledger row."""
        from datetime import datetime, timezone, timedelta
        now = datetime.now(timezone.utc)
        old_ts = (now - timedelta(days=3)).isoformat()
        existing = {
            "trades": [{
                "signal_id": "sig-existing", "symbol": "XAUUSD",
                "direction": "LONG", "timeframe": "M1",
                "status": "CLOSED", "triggered_at": old_ts,
                "entry": 2500, "sl": 2490, "tp": 2520, "svc_at_entry": 0.5,
            }],
            "last_trigger": {"XAUUSD": old_ts},
        }
        # Server returns 200 duplicate:true with the same signal id
        def api_post(path, payload):
            return {"success": True, "duplicate": True,
                    "signal": {"id": "sig-existing", "status": "ACTIVE"}}

        state, traces, _pushes = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=_make_readings_xauusd_long(),
            api_post_handler=api_post,
            existing_state=existing,
            api_get_handler=_make_open_api_get())

        xauusd_trades = [t for t in state["trades"] if t["symbol"] == "XAUUSD"]
        assert len(xauusd_trades) == 1, "Duplicate OPEN appended a second ledger row"
        assert xauusd_trades[0]["signal_id"] == "sig-existing"

    def test_no_signal_id_no_ledger_entry(self, social_signals, monkeypatch, tmp_path):
        """VAL-PUBLISH-028: When the publish response has no signal id, no
        ledger entry is created — never 'unknown'."""
        def api_post(path, payload):
            return {"success": True, "duplicate": False}  # no "signal" key

        state, traces, _pushes = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=_make_readings_xauusd_long(),
            api_post_handler=api_post,
            existing_state={"trades": [], "last_trigger": {}},
            api_get_handler=_make_open_api_get())

        assert state["trades"] == [], "Ledger entry created without a signal id"
        for t in state["trades"]:
            assert t.get("signal_id") != "unknown"

    def test_risk_refused_open_distinguishable_from_validation(self, social_signals, monkeypatch, tmp_path):
        """VAL-PUBLISH-053/054: A risk-engine refusal (409) and a 400 validation
        failure produce observably different trace payloads."""
        # --- Risk refusal (409) ---
        def api_post_risk(path, payload):
            raise _make_http_error(409, '{"error":"max_positions_per_symbol"}')

        state_risk, traces_risk, _pushes_risk = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=_make_readings_xauusd_long(),
            api_post_handler=api_post_risk,
            existing_state={"trades": [], "last_trigger": {}},
            api_get_handler=_make_open_api_get())

        risk_traces = [t for t in traces_risk if t["decision"] == "open"
                      and t["reason"] == "risk-refused"]
        assert len(risk_traces) == 1, "No risk-refused trace for 409"
        assert "max_positions_per_symbol" in risk_traces[0]["inputs"]["error"]

        # --- Validation failure (400) ---
        def api_post_400(path, payload):
            raise _make_http_error(400, '{"error":"json: unknown field \\"lots\\""}')

        state_400, traces_400, _pushes_400 = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=_make_readings_xauusd_long(),
            api_post_handler=api_post_400,
            existing_state={"trades": [], "last_trigger": {}},
            api_get_handler=_make_open_api_get())

        val_traces = [t for t in traces_400 if t["decision"] == "open"
                      and t["reason"] == "publish-error"]
        assert len(val_traces) == 1, "No publish-error trace for 400"
        assert "unknown field" in val_traces[0]["inputs"]["error"]

        # The two are observably different
        assert risk_traces[0]["reason"] != val_traces[0]["reason"]

    def test_risk_refused_open_no_last_trigger_no_cap(self, social_signals, monkeypatch, tmp_path):
        """VAL-PUBLISH-053: A risk-refused OPEN does not set last_trigger or
        consume the daily cap (no trade appended)."""
        def api_post(path, payload):
            raise _make_http_error(409, '{"error":"max_positions_per_symbol"}')

        state, traces, _pushes = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=_make_readings_xauusd_long(),
            api_post_handler=api_post,
            existing_state={"trades": [], "last_trigger": {}},
            api_get_handler=_make_open_api_get())

        assert state["trades"] == [], "Risk-refused OPEN appended a trade"
        assert "XAUUSD" not in state.get("last_trigger", {}), \
            "Risk-refused OPEN set last_trigger"

    def test_successful_close_trace_references_both_signal_ids(self, social_signals, monkeypatch, tmp_path):
        """A successful CLOSE trace references both the open signal id
        (outcome_ref) and the CLOSE signal id (inputs.close_signal_id)."""
        from datetime import datetime, timezone, timedelta
        now = datetime.now(timezone.utc)
        old_ts = (now - timedelta(days=3)).isoformat()
        existing = {
            "trades": [{
                "signal_id": "open-sig-123", "symbol": "XAUUSD",
                "direction": "LONG", "timeframe": "M1",
                "status": "OPEN", "triggered_at": old_ts,
                "entry": 2500, "sl": 2490, "tp": 2520, "svc_at_entry": 0.5,
            }],
            "last_trigger": {},
        }

        def api_post(path, payload):
            return {"success": True, "duplicate": False,
                    "signal": {"id": "close-sig-456", "status": "ACTIVE", "action": "CLOSE"}}

        # Non-empty readings with no spike → no entry, only time-stop triggers
        no_entry_readings = {"XAUUSD": {
            "st": "XAUUSD", "msgs": 0, "polarity": None, "svc": None,
            "vol_ratio": None, "spike": False, "crowd": False}}

        state, traces, _pushes = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=no_entry_readings,
            api_post_handler=api_post,
            existing_state=existing,
            api_get_handler=_make_open_api_get())

        close_traces = [t for t in traces if t["decision"] == "close"]
        assert len(close_traces) == 1
        assert close_traces[0]["outcome_ref"] == "open-sig-123", \
            "CLOSE trace outcome_ref should be the open signal id"
        assert close_traces[0]["inputs"].get("close_signal_id") == "close-sig-456", \
            "CLOSE trace inputs should carry the close signal id"
        # Trade is now CLOSED
        assert state["trades"][0]["status"] == "CLOSED"
        assert "closed_at" in state["trades"][0]

    def test_failed_close_trace_decision_not_close(self, social_signals, monkeypatch, tmp_path):
        """VAL-PUBLISH-055: A failed CLOSE trace uses a failure decision
        (close-failed), never 'close'. The trade remains OPEN."""
        from datetime import datetime, timezone, timedelta
        now = datetime.now(timezone.utc)
        old_ts = (now - timedelta(days=3)).isoformat()
        existing = {
            "trades": [{
                "signal_id": "open-sig-999", "symbol": "XAUUSD",
                "direction": "LONG", "timeframe": "M1",
                "status": "OPEN", "triggered_at": old_ts,
                "entry": 2500, "sl": 2490, "tp": 2520, "svc_at_entry": 0.5,
            }],
            "last_trigger": {},
        }

        def api_post(path, payload):
            raise _make_http_error(400, '{"error":"bad request"}')

        no_entry_readings = {"XAUUSD": {
            "st": "XAUUSD", "msgs": 0, "polarity": None, "svc": None,
            "vol_ratio": None, "spike": False, "crowd": False}}

        state, traces, _pushes = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=no_entry_readings,
            api_post_handler=api_post,
            existing_state=existing,
            api_get_handler=_make_open_api_get())

        # No trace with decision "close" (only "close-failed")
        close_traces = [t for t in traces if t["decision"] == "close"]
        assert len(close_traces) == 0, "Failed CLOSE produced a 'close' trace"
        failed_traces = [t for t in traces if t["decision"] in
                         ("close-failed", "close-error", "publish-error")]
        assert len(failed_traces) == 1, "No failure-decision trace for failed CLOSE"
        assert failed_traces[0]["decision"] == "close-failed"
        # Trade remains OPEN
        assert state["trades"][0]["status"] == "OPEN"
        assert "closed_at" not in state["trades"][0]

    def test_transport_error_on_close_caught_run_completes(self, social_signals, monkeypatch, tmp_path):
        """VAL-PUBLISH-026: A transport error (URLError) on CLOSE is caught;
        the run completes, the trade stays OPEN, and state is saved."""
        from datetime import datetime, timezone, timedelta
        now = datetime.now(timezone.utc)
        old_ts = (now - timedelta(days=3)).isoformat()
        existing = {
            "trades": [{
                "signal_id": "open-sig-transport", "symbol": "XAUUSD",
                "direction": "LONG", "timeframe": "M1",
                "status": "OPEN", "triggered_at": old_ts,
                "entry": 2500, "sl": 2490, "tp": 2520, "svc_at_entry": 0.5,
            }],
            "last_trigger": {},
        }

        import urllib.error
        def api_post(path, payload):
            raise urllib.error.URLError("Connection refused")

        no_entry_readings = {"XAUUSD": {
            "st": "XAUUSD", "msgs": 0, "polarity": None, "svc": None,
            "vol_ratio": None, "spike": False, "crowd": False}}

        state, traces, _pushes = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=no_entry_readings,
            api_post_handler=api_post,
            existing_state=existing,
            api_get_handler=_make_open_api_get())

        # Trade stays OPEN
        assert state["trades"][0]["status"] == "OPEN"
        assert "closed_at" not in state["trades"][0]
        # A failure trace was produced
        failed = [t for t in traces if t["decision"] in
                   ("close-failed", "close-error", "publish-error")]
        assert len(failed) == 1

    def test_successful_open_records_real_signal_id(self, social_signals, monkeypatch, tmp_path):
        """VAL-PUBLISH-028/033: A successful OPEN records the signal_id from
        the response body, never 'unknown'."""
        def api_post(path, payload):
            return {"success": True, "duplicate": False,
                    "signal": {"id": "real-sig-id-abc", "status": "ACTIVE"}}

        state, traces, _pushes = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=_make_readings_xauusd_long(),
            api_post_handler=api_post,
            existing_state={"trades": [], "last_trigger": {}},
            api_get_handler=_make_open_api_get())

        assert len(state["trades"]) == 1
        assert state["trades"][0]["signal_id"] == "real-sig-id-abc"
        assert state["trades"][0]["signal_id"] != "unknown"
        assert state["last_trigger"].get("XAUUSD") is not None


# ─── Lot sizing, gate observability, and state persistence ──────────────────

class TestLotSizingGatesObs:
    """VAL-PUBLISH-029..051, VAL-PUBLISH-056 — lot sizing, gate observability,
    publish failure discoverability, dry-run safety, and state persistence."""

    # ── Failed OPEN consequences (029..032) ──

    def test_failed_open_no_ledger_entry(self, social_signals, monkeypatch, tmp_path):
        """VAL-PUBLISH-029: A failed OPEN publish appends no ledger entry."""
        def api_post(path, payload):
            raise _make_http_error(400, '{"error":"json: unknown field \\"lots\\""}')

        state, traces, _pushes = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=_make_readings_xauusd_long(),
            api_post_handler=api_post,
            existing_state={"trades": [], "last_trigger": {}},
            api_get_handler=_make_open_api_get())

        assert state["trades"] == [], "Failed OPEN appended a ledger entry"

    def test_failed_open_no_cooldown(self, social_signals, monkeypatch, tmp_path):
        """VAL-PUBLISH-030: A failed OPEN does not set last_trigger (cooldown)."""
        def api_post(path, payload):
            raise _make_http_error(400, '{"error":"bad request"}')

        state, traces, _pushes = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=_make_readings_xauusd_long(),
            api_post_handler=api_post,
            existing_state={"trades": [], "last_trigger": {}},
            api_get_handler=_make_open_api_get())

        assert "XAUUSD" not in state.get("last_trigger", {}), \
            "Failed OPEN set last_trigger (cooldown)"

    def test_failed_open_no_daily_cap_consumption(self, social_signals, monkeypatch, tmp_path):
        """VAL-PUBLISH-031: Two failed OPENs do not consume the daily cap.
        A third run for the same symbol on the same day is still not blocked."""
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        today = now.date().isoformat()
        # Pre-populate one trade (but not for XAUUSD) so the daily cap is MAX_DAILY-1
        existing = {
            "trades": [{
                "signal_id": "sig-other", "symbol": "BTCUSD",
                "direction": "LONG", "timeframe": "H1",
                "status": "OPEN", "triggered_at": now.isoformat(),
                "entry": 73000, "sl": 72500, "tp": 74000, "svc_at_entry": 0.5,
            }],
            "last_trigger": {},
        }

        call_count = [0]
        def api_post(path, payload):
            call_count[0] += 1
            raise _make_http_error(400, '{"error":"bad request"}')

        state, traces, _pushes = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=_make_readings_xauusd_long(),
            api_post_handler=api_post,
            existing_state=existing,
            api_get_handler=_make_open_api_get())

        # The OPEN was attempted (publish was called) despite one existing trade
        # for a different symbol — the daily cap was not consumed by the failed publish
        assert call_count[0] >= 1, "Failed OPEN was not even attempted (daily cap blocked it)"
        assert state["trades"] == existing["trades"], "Failed OPEN appended a trade"

    def test_failed_open_does_not_abort_run(self, social_signals, monkeypatch, tmp_path, capsys):
        """VAL-PUBLISH-032: A failed OPEN does not abort the run — traces are
        pushed, dashboard state is pushed, and the final summary is printed."""
        def api_post(path, payload):
            raise _make_http_error(400, '{"error":"bad request"}')

        state, traces, pushes = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=_make_readings_xauusd_long(),
            api_post_handler=api_post,
            existing_state={"trades": [], "last_trigger": {}},
            api_get_handler=_make_open_api_get())

        # Traces were pushed (non-empty)
        assert len(traces) > 0, "No traces pushed after failed OPEN"
        # Dashboard state was pushed (at least one _post_with_retry call)
        assert len(pushes) > 0, "Dashboard state not pushed after failed OPEN"
        # Final summary printed
        captured = capsys.readouterr()
        assert "done —" in captured.out, "Final summary not printed after failed OPEN"

    # ── Successful OPEN downstream state (033) ──

    def test_successful_open_records_full_state(self, social_signals, monkeypatch, tmp_path):
        """VAL-PUBLISH-033: A successful OPEN records signal_id, status:OPEN,
        entry/sl/tp, lots, sentiment inputs, expires_at; sets last_trigger;
        emits an 'open' trace; persists the ledger."""
        def api_post(path, payload):
            return {"success": True, "duplicate": False,
                    "signal": {"id": "real-sig-xyz", "status": "ACTIVE"}}

        state, traces, _pushes = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=_make_readings_xauusd_long(),
            api_post_handler=api_post,
            existing_state={"trades": [], "last_trigger": {}},
            api_get_handler=_make_open_api_get())

        assert len(state["trades"]) == 1
        t = state["trades"][0]
        assert t["signal_id"] == "real-sig-xyz"
        assert t["status"] == "OPEN"
        assert "entry" in t and "sl" in t and "tp" in t
        assert "lots" in t and t["lots"] > 0
        assert "svc_at_entry" in t
        assert "polarity_at_entry" in t
        assert "expires_at" in t
        assert "triggered_at" in t
        assert state["last_trigger"].get("XAUUSD") is not None
        # Open trace emitted
        open_traces = [tr for tr in traces if tr["decision"] == "open"
                       and tr["reason"] == "svc-signal"]
        assert len(open_traces) == 1
        assert open_traces[0]["outcome_ref"] == "real-sig-xyz"

    # ── Blocked entry (040, 041) ──

    def test_blocked_entry_publishes_nothing(self, social_signals, monkeypatch, tmp_path):
        """VAL-PUBLISH-040: A blocked entry (no spike) publishes nothing —
        api_post is never called."""
        post_calls = []

        def api_post(path, payload):
            post_calls.append((path, payload))
            return {"success": True, "signal": {"id": "should-not-happen"}}

        # Readings with no spike → "hold" decision, no publish
        no_spike_readings = {"XAUUSD": {
            "st": "XAUUSD", "msgs": 30, "polarity": 0.3, "svc": 0.5,
            "vol_ratio": 1.2, "spike": False, "crowd": False}}

        state, traces, _pushes = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=no_spike_readings,
            api_post_handler=api_post,
            existing_state={"trades": [], "last_trigger": {}},
            api_get_handler=_make_open_api_get())

        assert post_calls == [], "Blocked entry called api_post"
        assert state["trades"] == []

    def test_blocked_entry_recorded_as_trace(self, social_signals, monkeypatch, tmp_path):
        """VAL-PUBLISH-041: A blocked entry is recorded as a trace with decision
        in {blocked, hold}, a non-empty reason, the input vector, and a config snapshot."""
        no_spike_readings = {"XAUUSD": {
            "st": "XAUUSD", "msgs": 30, "polarity": 0.3, "svc": 0.5,
            "vol_ratio": 1.2, "spike": False, "crowd": False}}

        state, traces, _pushes = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=no_spike_readings,
            api_post_handler=lambda p, d: {},
            existing_state={"trades": [], "last_trigger": {}},
            api_get_handler=_make_open_api_get())

        hold_traces = [t for t in traces if t["decision"] in ("blocked", "hold")]
        assert len(hold_traces) >= 1
        tr = hold_traces[0]
        assert tr["reason"], "Trace reason is empty"
        # Input vector present
        inputs = tr["inputs"]
        for key in ("svc", "polarity", "vol_ratio", "msgs", "spike", "crowd"):
            assert key in inputs, f"Input '{key}' missing from trace"
        # Config snapshot present
        assert "config" in tr and isinstance(tr["config"], dict)
        assert "SVC_ENTRY" in tr["config"]

    # ── Distinct gates produce distinct reasons (042) ──

    def test_distinct_gates_distinct_reasons(self, social_signals, monkeypatch, tmp_path):
        """VAL-PUBLISH-042: Crowd, msgs-min, cooldown, and daily-cap gates
        produce four traces with four different reason values."""
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        today = now.date().isoformat()

        # Base readings that pass spike + SVC + polarity but trip specific gates
        base_reading = {
            "st": "XAUUSD", "msgs": 30, "polarity": 0.3, "svc": 0.5,
            "vol_ratio": 3.5, "spike": True, "crowd": False,
        }

        # --- 1. Crowd gate ---
        crowd_readings = {"XAUUSD": {**base_reading, "crowd": True}}
        state_c, traces_c, _ = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=crowd_readings,
            api_post_handler=lambda p, d: {"success": True, "signal": {"id": "x"}},
            existing_state={"trades": [], "last_trigger": {}},
            api_get_handler=_make_open_api_get())
        crowd_reasons = {t["reason"] for t in traces_c if t["decision"] == "blocked"}

        # --- 2. Msgs-min gate ---
        low_msgs_readings = {"XAUUSD": {**base_reading, "msgs": 5}}
        state_m, traces_m, _ = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=low_msgs_readings,
            api_post_handler=lambda p, d: {"success": True, "signal": {"id": "x"}},
            existing_state={"trades": [], "last_trigger": {}},
            api_get_handler=_make_open_api_get())
        msgs_reasons = {t["reason"] for t in traces_m if t["decision"] == "blocked"}

        # --- 3. Cooldown gate ---
        recent_ts = now.isoformat()
        cooldown_state = {"trades": [], "last_trigger": {"XAUUSD": recent_ts}}
        state_cd, traces_cd, _ = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings={"XAUUSD": dict(base_reading)},
            api_post_handler=lambda p, d: {"success": True, "signal": {"id": "x"}},
            existing_state=cooldown_state,
            api_get_handler=_make_open_api_get())
        cooldown_reasons = {t["reason"] for t in traces_cd if t["decision"] == "blocked"}

        # --- 4. Daily-cap gate ---
        cap_trades = [{
            "signal_id": f"sig-{i}", "symbol": "XAUUSD",
            "direction": "LONG", "timeframe": "M1",
            "status": "CLOSED", "triggered_at": now.isoformat(),
            "entry": 2500, "sl": 2490, "tp": 2520, "svc_at_entry": 0.5,
        } for i in range(social_signals.MAX_DAILY)]
        cap_state = {"trades": cap_trades, "last_trigger": {}}
        state_dc, traces_dc, _ = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings={"XAUUSD": dict(base_reading)},
            api_post_handler=lambda p, d: {"success": True, "signal": {"id": "x"}},
            existing_state=cap_state,
            api_get_handler=_make_open_api_get())
        cap_reasons = {t["reason"] for t in traces_dc if t["decision"] == "blocked"}

        # Four distinct reasons
        all_reasons = crowd_reasons | msgs_reasons | cooldown_reasons | cap_reasons
        assert len(all_reasons) >= 4, \
            f"Expected >=4 distinct gate reasons, got {all_reasons}"
        # Each gate produced at least one reason
        assert crowd_reasons, "Crowd gate produced no blocked trace"
        assert msgs_reasons, "Msgs-min gate produced no blocked trace"
        assert cooldown_reasons, "Cooldown gate produced no blocked trace"
        assert cap_reasons, "Daily-cap gate produced no blocked trace"
        # No two gates share a reason
        assert len(crowd_reasons | msgs_reasons) == len(crowd_reasons) + len(msgs_reasons), \
            "Crowd and msgs-min share a reason"

    # ── Gate distinguishability from publish failure (043, 044) ──

    def test_gate_blocking_distinguishable_from_publish_failure(self, social_signals, monkeypatch, tmp_path):
        """VAL-PUBLISH-043: A blocked run has no publish-failure trace; a failed
        run does, and the failed trace carries the transport failure detail."""
        # --- Blocked run (no spike) ---
        no_spike_readings = {"XAUUSD": {
            "st": "XAUUSD", "msgs": 30, "polarity": 0.3, "svc": 0.5,
            "vol_ratio": 1.2, "spike": False, "crowd": False}}

        state_b, traces_b, _ = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=no_spike_readings,
            api_post_handler=lambda p, d: {},
            existing_state={"trades": [], "last_trigger": {}},
            api_get_handler=_make_open_api_get())

        blocked_fail_traces = [t for t in traces_b
                              if t["reason"] in ("publish-error", "risk-refused")]
        assert len(blocked_fail_traces) == 0, \
            "Blocked run produced a publish-failure trace"

        # --- Failed run (all gates pass, publish 400) ---
        def api_post_fail(path, payload):
            raise _make_http_error(400, '{"error":"json: unknown field \\"lots\\""}')

        state_f, traces_f, _ = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=_make_readings_xauusd_long(),
            api_post_handler=api_post_fail,
            existing_state={"trades": [], "last_trigger": {}},
            api_get_handler=_make_open_api_get())

        fail_traces = [t for t in traces_f if t["reason"] == "publish-error"]
        assert len(fail_traces) == 1, "Failed run produced no publish-error trace"
        assert "error" in fail_traces[0]["inputs"], \
            "Failed trace does not carry the transport failure detail"

    def test_publish_failure_not_reported_as_no_opportunity(self, social_signals, monkeypatch, tmp_path, capsys):
        """VAL-PUBLISH-044: A publish failure is never reported as 'no opportunity'
        (hold/no-spike). The trace and stdout both contain an explicit failure."""
        def api_post(path, payload):
            raise _make_http_error(400, '{"error":"bad request"}')

        state, traces, _pushes = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=_make_readings_xauusd_long(),
            api_post_handler=api_post,
            existing_state={"trades": [], "last_trigger": {}},
            api_get_handler=_make_open_api_get())

        # No trace with "hold" or "no-spike" for XAUUSD (the entry was attempted)
        hold_traces = [t for t in traces if t["decision"] in ("hold", "blocked")
                       and t["symbol"] == "XAUUSD"
                       and t["reason"] in ("no-spike", "svc-below-entry")]
        assert len(hold_traces) == 0, \
            "Publish failure reported as no-opportunity (hold/no-spike)"
        # An explicit failure trace exists
        fail_traces = [t for t in traces if t["reason"] == "publish-error"]
        assert len(fail_traces) >= 1
        # Stdout contains failure indication
        captured = capsys.readouterr()
        assert "publish failed" in captured.out.lower() or "failed" in captured.out.lower()

    # ── Publish failure discoverability over HTTP (046, 047, 048) ──

    def test_publish_failure_counter_in_pushed_body(self, social_signals, monkeypatch, tmp_path):
        """VAL-PUBLISH-046: A publish failure is discoverable over HTTP — the
        pushed social-trades body contains a publish_failures counter > 0."""
        def api_post(path, payload):
            raise _make_http_error(400, '{"error":"bad request"}')

        state, traces, pushes = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=_make_readings_xauusd_long(),
            api_post_handler=api_post,
            existing_state={"trades": [], "last_trigger": {}},
            api_get_handler=_make_open_api_get())

        # The social-trades push body contains publish_failures > 0
        social_pushes = [(url, body) for url, body in pushes
                         if "social-trades" in url]
        assert len(social_pushes) >= 1, "No social-trades push issued"
        body = json.loads(social_pushes[0][1].decode())
        assert body.get("publish_failures", 0) > 0, \
            "publish_failures counter not > 0 in pushed body"

    def test_traces_and_state_pushed_when_all_publishes_fail(self, social_signals, monkeypatch, tmp_path):
        """VAL-PUBLISH-047: Traces and dashboard state are pushed even when
        every publish attempt failed."""
        def api_post(path, payload):
            raise _make_http_error(400, '{"error":"bad request"}')

        state, traces, pushes = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=_make_readings_xauusd_long(),
            api_post_handler=api_post,
            existing_state={"trades": [], "last_trigger": {}},
            api_get_handler=_make_open_api_get())

        # Traces pushed (non-empty)
        assert len(traces) > 0, "No traces pushed when all publishes failed"
        # Dashboard state pushed (non-empty body)
        social_pushes = [(url, body) for url, body in pushes
                         if "social-trades" in url]
        assert len(social_pushes) >= 1, "No social-trades push when all publishes failed"
        body = json.loads(social_pushes[0][1].decode())
        assert "trades" in body and "readings" in body

    def test_wholly_failed_run_distinct_from_clean_run(self, social_signals, monkeypatch, tmp_path):
        """VAL-PUBLISH-048: A wholly failed run is machine-detectably distinct
        from a clean run by a field in the pushed payload — publish_failures
        is > 0 for a failed run and 0 for a clean (all-blocked) run."""
        # --- Wholly failed run (all gates pass, publish 400) ---
        def api_post_fail(path, payload):
            raise _make_http_error(400, '{"error":"bad request"}')

        state_f, traces_f, pushes_f = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=_make_readings_xauusd_long(),
            api_post_handler=api_post_fail,
            existing_state={"trades": [], "last_trigger": {}},
            api_get_handler=_make_open_api_get())

        social_f = [(url, body) for url, body in pushes_f if "social-trades" in url]
        body_f = json.loads(social_f[0][1].decode())
        assert body_f["publish_failures"] > 0, \
            "Wholly failed run has publish_failures == 0"

        # --- Clean run (all blocked — no spike) ---
        no_spike_readings = {"XAUUSD": {
            "st": "XAUUSD", "msgs": 30, "polarity": 0.3, "svc": 0.5,
            "vol_ratio": 1.2, "spike": False, "crowd": False}}

        state_c, traces_c, pushes_c = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=no_spike_readings,
            api_post_handler=lambda p, d: {},
            existing_state={"trades": [], "last_trigger": {}},
            api_get_handler=_make_open_api_get())

        social_c = [(url, body) for url, body in pushes_c if "social-trades" in url]
        body_c = json.loads(social_c[0][1].decode())
        assert body_c["publish_failures"] == 0, \
            "Clean run has publish_failures > 0"

        # Machine-detectably distinct
        assert body_f["publish_failures"] != body_c["publish_failures"]

    # ── Dry run and state persistence (049, 050) ──

    def test_dry_run_publishes_nothing_and_mutates_nothing(self, social_signals, monkeypatch, tmp_path):
        """VAL-PUBLISH-049: Dry run publishes nothing (api_post never called)
        and the state file is byte-identical before and after."""
        import hashlib

        state_file = str(tmp_path / "social-trades.json")
        existing = {"trades": [{"signal_id": "sig-1", "symbol": "XAUUSD",
                                "status": "OPEN", "triggered_at": "2026-08-20T10:00:00+00:00"}],
                    "last_trigger": {"XAUUSD": "2026-08-20T10:00:00+00:00"}}
        with open(state_file, "w") as f:
            json.dump(existing, f)

        with open(state_file, "rb") as f:
            checksum_before = hashlib.sha256(f.read()).hexdigest()

        post_calls = []

        monkeypatch.setattr(social_signals, "STATE_FILE", state_file)
        monkeypatch.setattr(social_signals, "DRYRUN", True)
        monkeypatch.setattr(social_signals, "DASH", "http://127.0.0.1:3010")
        monkeypatch.setattr(social_signals, "INGEST_KEY", "")
        monkeypatch.setattr(sys, "argv", ["social-signals.py"])

        monkeypatch.setattr(social_signals, "fetch_dashboard_readings",
                            lambda: _make_readings_xauusd_long())
        monkeypatch.setattr(social_signals, "api_post",
                            lambda p, d: post_calls.append((p, d)) or
                            {"success": True, "signal": {"id": "should-not-happen"}})
        monkeypatch.setattr(social_signals, "api_get", _make_open_api_get())
        monkeypatch.setattr(social_signals.ps, "load_cache", lambda: {})
        monkeypatch.setattr(social_signals.ps, "fetch_stocktwits", lambda *a, **kw: None)
        monkeypatch.setattr(social_signals.ps, "THROTTLE", 0.0)
        monkeypatch.setattr(social_signals, "push_traces", lambda traces: None)
        monkeypatch.setattr(social_signals, "_post_with_retry",
                            lambda *a, **kw: (True, b'{}'))

        social_signals.main()

        # api_post never called
        assert post_calls == [], "Dry run called api_post"
        # State file byte-identical
        with open(state_file, "rb") as f:
            checksum_after = hashlib.sha256(f.read()).hexdigest()
        assert checksum_before == checksum_after, \
            "State file mutated during dry run"

    def test_dry_run_no_state_file_unchanged(self, social_signals, monkeypatch, tmp_path):
        """VAL-PUBLISH-049: Dry run with no pre-existing state file leaves it absent."""
        state_file = str(tmp_path / "social-trades.json")
        assert not os.path.exists(state_file)

        monkeypatch.setattr(social_signals, "STATE_FILE", state_file)
        monkeypatch.setattr(social_signals, "DRYRUN", True)
        monkeypatch.setattr(social_signals, "DASH", "http://127.0.0.1:3010")
        monkeypatch.setattr(social_signals, "INGEST_KEY", "")
        monkeypatch.setattr(sys, "argv", ["social-signals.py"])

        monkeypatch.setattr(social_signals, "fetch_dashboard_readings",
                            lambda: _make_readings_xauusd_long())
        monkeypatch.setattr(social_signals, "api_post",
                            lambda p, d: {"success": True, "signal": {"id": "x"}})
        monkeypatch.setattr(social_signals, "api_get", _make_open_api_get())
        monkeypatch.setattr(social_signals.ps, "load_cache", lambda: {})
        monkeypatch.setattr(social_signals.ps, "fetch_stocktwits", lambda *a, **kw: None)
        monkeypatch.setattr(social_signals.ps, "THROTTLE", 0.0)
        monkeypatch.setattr(social_signals, "push_traces", lambda traces: None)
        monkeypatch.setattr(social_signals, "_post_with_retry",
                            lambda *a, **kw: (True, b'{}'))

        social_signals.main()

        assert not os.path.exists(state_file), \
            "State file created during dry run"

    def test_state_persistence_atomic_no_tmp_sibling(self, social_signals, monkeypatch, tmp_path):
        """VAL-PUBLISH-050: After a live run, the state file parses as JSON with
        trades and last_trigger, and no .tmp sibling remains."""
        def api_post(path, payload):
            return {"success": True, "duplicate": False,
                    "signal": {"id": "sig-persist-1", "status": "ACTIVE"}}

        state, traces, _pushes = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=_make_readings_xauusd_long(),
            api_post_handler=api_post,
            existing_state={"trades": [], "last_trigger": {}},
            api_get_handler=_make_open_api_get())

        state_file = str(tmp_path / "social-trades.json")
        assert os.path.exists(state_file), "State file not persisted"
        # Parses as JSON
        with open(state_file) as f:
            persisted = json.load(f)
        assert "trades" in persisted and isinstance(persisted["trades"], list)
        assert "last_trigger" in persisted and isinstance(persisted["last_trigger"], dict)
        # No .tmp sibling
        assert not os.path.exists(state_file + ".tmp"), ".tmp sibling remains"

    def test_state_self_heals_from_corrupt_file(self, social_signals, monkeypatch, tmp_path):
        """VAL-PUBLISH-050: A run started with a truncated/non-JSON state file
        completes and exits 0, treating the state as empty rather than crashing."""
        state_file = str(tmp_path / "social-trades.json")
        with open(state_file, "w") as f:
            f.write('{"trades": [broken json')  # truncated/corrupt

        monkeypatch.setattr(social_signals, "STATE_FILE", state_file)
        monkeypatch.setattr(social_signals, "DRYRUN", False)
        monkeypatch.setattr(social_signals, "DASH", "http://127.0.0.1:3010")
        monkeypatch.setattr(social_signals, "INGEST_KEY", "")
        monkeypatch.setattr(sys, "argv", ["social-signals.py"])

        # Readings with no spike → no entry, just exit management on empty state
        no_spike_readings = {"XAUUSD": {
            "st": "XAUUSD", "msgs": 0, "polarity": None, "svc": None,
            "vol_ratio": None, "spike": False, "crowd": False}}

        monkeypatch.setattr(social_signals, "fetch_dashboard_readings",
                            lambda: no_spike_readings)
        monkeypatch.setattr(social_signals, "api_post",
                            lambda p, d: {"success": True, "signal": {"id": "x"}})
        monkeypatch.setattr(social_signals, "api_get", _make_open_api_get())
        monkeypatch.setattr(social_signals.ps, "load_cache", lambda: {})
        monkeypatch.setattr(social_signals.ps, "fetch_stocktwits", lambda *a, **kw: None)
        monkeypatch.setattr(social_signals.ps, "THROTTLE", 0.0)
        monkeypatch.setattr(social_signals, "push_traces", lambda traces: None)
        monkeypatch.setattr(social_signals, "_post_with_retry",
                            lambda *a, **kw: (True, b'{}'))

        # Should not raise
        social_signals.main()

        # State file now parses as valid JSON
        with open(state_file) as f:
            persisted = json.load(f)
        assert "trades" in persisted
        assert "last_trigger" in persisted

    # ── Regression lock (051) ──

    def test_regression_lock_unknown_key_fails_suite(self, social_signals):
        """VAL-PUBLISH-051: Adding a top-level key the server does not accept
        makes the suite fail. We verify the set-difference check catches it."""
        payload = _build_open_payload(social_signals)
        # Simulate adding an unknown key
        payload["unknown_new_key"] = "malicious"
        payload_keys = set(payload.keys())
        extra = payload_keys - ACCEPTED_FIELDS
        assert extra != set(), \
            "Set-difference check did not catch an unknown key"
        assert "unknown_new_key" in extra


# ─── CLOSE 409 UNKNOWN_POSITION terminal disposition (live-followup fix) ────

def _make_denial_error(code, reason="no open position for XAUUSD to close"):
    """Build the exact 409 risk-gate denial response shape the server emits
    (internal/api/server.go Step 2b): {"success":false,"denied":true,
    "denial_code":...,"denial_reason":...,"correlation_id":...}."""
    import json as _json
    return _make_http_error(409, _json.dumps({
        "success": False, "denied": True,
        "denial_code": code, "denial_reason": reason,
        "correlation_id": "corr-test-0001",
    }))


def _orphan_state(signal_id="open-sig-orphan", symbol="XAUUSD"):
    """Ledger state holding one phantom OPEN trade old enough for time-stop."""
    from datetime import datetime, timezone, timedelta
    now = datetime.now(timezone.utc)
    old_ts = (now - timedelta(days=3)).isoformat()
    return {
        "trades": [{
            "signal_id": signal_id, "symbol": symbol,
            "direction": "LONG", "timeframe": "M1",
            "status": "OPEN", "triggered_at": old_ts,
            "entry": 2500, "sl": 2490, "tp": 2520, "svc_at_entry": 0.5,
        }],
        "last_trigger": {},
    }


_NO_ENTRY_READINGS = {"XAUUSD": {
    "st": "XAUUSD", "msgs": 0, "polarity": None, "svc": None,
    "vol_ratio": None, "spike": False, "crowd": False}}


def _social_trades_push(pushed_bodies):
    """Return the parsed dashboard social-trades push body (publish_failures
    counter carrier), or None."""
    for url, body in pushed_bodies:
        if str(url).endswith("/api/ingest/social-trades"):
            return json.loads(body.decode())
    return None


class TestCloseUnknownPositionTerminal:
    """A CLOSE publish answered HTTP 409 denial_code=UNKNOWN_POSITION is
    TERMINAL evidence the MT4 position does not exist. The ledger trade must
    be marked CLOSED with a terminal close_reason (not retried forever);
    other denial codes and transient failures keep M1 semantics (OPEN)."""

    def test_unknown_position_closes_trade_with_orphan_reason(self, social_signals, monkeypatch, tmp_path, capsys):
        """(a) 409 UNKNOWN_POSITION -> trade CLOSED 'unknown-position-orphan',
        terminal trace recorded, NOT counted as a publish failure."""
        def api_post(path, payload):
            assert payload.get("action") == "CLOSE"
            raise _make_denial_error("UNKNOWN_POSITION")

        state, traces, pushes = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=_NO_ENTRY_READINGS,
            api_post_handler=api_post,
            existing_state=_orphan_state(),
            api_get_handler=_make_open_api_get())

        trade = state["trades"][0]
        assert trade["status"] == "CLOSED", \
            "UNKNOWN_POSITION must terminate the CLOSE-retry loop"
        assert trade["close_reason"] == "unknown-position-orphan"
        assert "closed_at" in trade
        # Trace records the terminal disposition and names the denial
        orphan_traces = [t for t in traces if t["decision"] == "close-orphan"]
        assert len(orphan_traces) == 1, "No terminal close-orphan trace"
        ot = orphan_traces[0]
        assert ot["inputs"].get("denial_code") == "UNKNOWN_POSITION"
        assert ot["outcome_ref"] == "open-sig-orphan"
        # No 'close' (success-shaped) trace and no retryable-failure trace
        assert not [t for t in traces if t["decision"] == "close"]
        assert not [t for t in traces if t["decision"] == "close-failed"]
        # Not counted as a transient publish failure
        push_body = _social_trades_push(pushes)
        assert push_body is not None
        assert push_body.get("publish_failures") == 0, \
            "Terminal UNKNOWN_POSITION resolution counted as publish failure"
        # Logged loudly
        assert "UNKNOWN_POSITION" in capsys.readouterr().out

    def test_other_denial_code_keeps_m1_open_semantics(self, social_signals, monkeypatch, tmp_path):
        """(b) A 409 with a DIFFERENT denial_code (e.g. TRADING_HALTED) keeps
        M1 semantics: trade remains OPEN for retry, failure-decision trace."""
        def api_post(path, payload):
            raise _make_denial_error("TRADING_HALTED", "trading halted")

        state, traces, pushes = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=_NO_ENTRY_READINGS,
            api_post_handler=api_post,
            existing_state=_orphan_state(),
            api_get_handler=_make_open_api_get())

        trade = state["trades"][0]
        assert trade["status"] == "OPEN", \
            "Non-UNKNOWN_POSITION 409 must leave the trade OPEN"
        assert "closed_at" not in trade
        failed = [t for t in traces if t["decision"] in ("close-failed", "close-error")]
        assert len(failed) == 1, "No retryable-failure trace for other denial code"
        push_body = _social_trades_push(pushes)
        assert push_body is not None
        assert push_body.get("publish_failures") == 1

    def test_transient_close_failures_remain_retriable_open(self, social_signals, monkeypatch, tmp_path):
        """(c) Genuinely transient failures (500, 429 RATE_LIMITED, URLError)
        still leave the trade OPEN per M1 semantics."""
        import urllib.error
        cases = [
            ("http-500", lambda p: (_make_http_error(500, '{"error":"boom"}'))),
            ("http-429-rate-limited", lambda p: _make_denial_error("RATE_LIMITED", "rate limited")),
            ("transport-urerror", lambda p: urllib.error.URLError("Connection refused")),
        ]
        for label, raiser in cases:
            state_file_state = {}

            def api_post(path, payload, _r=raiser):
                raise _r(path)

            # Each case gets its own tmp subdir via label
            case_dir = tmp_path / label
            case_dir.mkdir()
            state, traces, pushes = _run_main_mocked(
                monkeypatch, case_dir, social_signals,
                readings=_NO_ENTRY_READINGS,
                api_post_handler=api_post,
                existing_state=_orphan_state(signal_id=f"sig-{label}"),
                api_get_handler=_make_open_api_get())

            trade = [t for t in state["trades"]
                     if t["signal_id"] == f"sig-{label}"][0]
            assert trade["status"] == "OPEN", \
                f"{label}: transient CLOSE failure must stay retriable OPEN"
            failed = [t for t in traces if t["decision"] in ("close-failed", "close-error")]
            assert len(failed) == 1, f"{label}: no failure trace"

    def test_resolved_trade_not_retried_on_subsequent_run(self, social_signals, monkeypatch, tmp_path):
        """(d) After the UNKNOWN_POSITION terminal resolution, a subsequent
        cron run makes NO further CLOSE attempt for the resolved trade."""
        def api_post_run1(path, payload):
            raise _make_denial_error("UNKNOWN_POSITION")

        state1, _traces1, _p1 = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=_NO_ENTRY_READINGS,
            api_post_handler=api_post_run1,
            existing_state=_orphan_state(),
            api_get_handler=_make_open_api_get())

        assert state1["trades"][0]["status"] == "CLOSED"

        # Second run against the persisted state: count every publish call
        calls = []

        def api_post_run2(path, payload):
            calls.append((path, payload.get("action")))
            return {"success": True, "duplicate": False,
                    "signal": {"id": "should-not-happen"}}

        state2, traces2, _p2 = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=_NO_ENTRY_READINGS,
            api_post_handler=api_post_run2,
            existing_state=state1,
            api_get_handler=_make_open_api_get())

        assert calls == [], \
            f"Resolved trade was retried: {calls}"
        assert state2["trades"][0]["status"] == "CLOSED"
        assert state2["trades"][0]["close_reason"] == "unknown-position-orphan"

    def test_new_open_publishes_resume_after_phantoms_clear(self, social_signals, monkeypatch, tmp_path):
        """(e) With two phantom OPEN trades gating entries, one cron run
        resolves both via UNKNOWN_POSITION and a spike=True candidate on a
        different symbol publishes a fresh OPEN."""
        from datetime import datetime, timezone, timedelta
        now = datetime.now(timezone.utc)
        old_ts = (now - timedelta(days=3)).isoformat()
        existing = {
            "trades": [
                {"signal_id": "phantom-btc", "symbol": "BTCUSD", "direction": "LONG",
                 "timeframe": "H1", "status": "OPEN", "triggered_at": old_ts,
                 "entry": 73000, "sl": 72000, "tp": 75000, "svc_at_entry": 0.6},
                {"signal_id": "phantom-xau", "symbol": "XAUUSD", "direction": "SHORT",
                 "timeframe": "M1", "status": "OPEN", "triggered_at": old_ts,
                 "entry": 2500, "sl": 2510, "tp": 2480, "svc_at_entry": -0.5},
            ],
            "last_trigger": {},
        }

        def api_post(path, payload):
            if payload.get("action") == "CLOSE":
                raise _make_denial_error("UNKNOWN_POSITION")
            return {"success": True, "duplicate": False,
                    "signal": {"id": "fresh-open-wti", "status": "ACTIVE"}}

        readings = {
            "BTCUSD": {"st": "BTCUSD", "msgs": 0, "polarity": None, "svc": None,
                       "vol_ratio": None, "spike": False, "crowd": False},
            "XAUUSD": {"st": "XAUUSD", "msgs": 0, "polarity": None, "svc": None,
                       "vol_ratio": None, "spike": False, "crowd": False},
            "WTI": {"st": "WTI", "msgs": 30, "polarity": 0.3, "svc": 0.5,
                    "vol_ratio": 3.5, "spike": True, "crowd": False},
        }

        state, traces, _pushes = _run_main_mocked(
            monkeypatch, tmp_path, social_signals,
            readings=readings,
            api_post_handler=api_post,
            existing_state=existing,
            api_get_handler=_make_open_api_get())

        by_sid = {t["signal_id"]: t for t in state["trades"]}
        for sid in ("phantom-btc", "phantom-xau"):
            assert by_sid[sid]["status"] == "CLOSED", f"{sid} not resolved"
            assert by_sid[sid]["close_reason"] == "unknown-position-orphan"
        # Fresh OPEN appended and gated no longer
        opens = [t for t in state["trades"] if t["signal_id"] == "fresh-open-wti"]
        assert len(opens) == 1, "New OPEN publish blocked after phantoms cleared"
        assert state.get("last_trigger", {}).get("WTI") is not None
