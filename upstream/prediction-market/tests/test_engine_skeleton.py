"""Engine skeleton smoke tests: config tunables, EngineState singleton, tape log, cli --once.

These are the initial (TDD) tests for feature engine-skeleton-config-state.
They capture the architecture §2.2-§2.3 / §2.7 contracts:
- engine/config.py exposes every documented ENGINE_* env tunable with defaults,
  plus the bare-alias map used by the sanctioned set-config debug hook.
- engine/state.py provides an EngineState singleton with lock-guarded sections
  windows/spots/books/fair/broker/risk/tape/equity/latency.
- engine/tape.py appends structured events capped at ~500, evicting oldest,
  enforcing required fields (ts + kind + symbol-or-window_id; INFO exempt).
- python -m engine.cli --once runs one strategy tick offline, prints a JSON
  summary, and exits 0 even with no services running (degraded empty state).
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


# --------------------------------------------------------------------------
# config
# --------------------------------------------------------------------------

class TestConfigDefaults:
    def test_defaults_match_architecture(self):
        import engine.config as cfg

        c = cfg.Config()
        assert c.PAPER_DEPOSIT_USD == 8600.0
        assert isinstance(c.ENGINE_TICK_MS, int) and c.ENGINE_TICK_MS > 0
        assert c.ENGINE_EDGE_THRESHOLD_CENTS == 10
        assert c.ENGINE_RISK_DRAWDOWN_TRIGGER == 0.8
        assert isinstance(c.ENGINE_MAX_GROSS_USD, (int, float))
        assert c.ENGINE_MAX_GROSS_USD > 0
        assert c.ENGINE_MAX_RESIDUAL_PCT == 0.39
        assert c.ENGINE_FEE_RATE == 1.0  # 1.0 = live 2026 fee curve scale
        assert c.ENGINE_REQUOTE_CENTS == 2
        assert c.ENGINE_ENABLE_MAKER is False  # paused until Phase-2 rebuild
        assert c.ENGINE_MAX_TAKER_PER_WINDOW == 8
        assert c.ENGINE_TAKER_CUTOFF_S == 30.0
        assert c.ENGINE_TAKER_MAX_PRICE_CENTS == 60
        assert c.ENGINE_BOOK_MAX_AGE_S == 2.0
        assert c.ENGINE_DB_PATH.endswith("polymarket.db")
        assert isinstance(c.ENGINE_TAPE_MAX_EVENTS, int)
        assert 400 <= c.ENGINE_TAPE_MAX_EVENTS <= 600  # "~500 events"

    def test_env_overrides_applied(self, monkeypatch):
        monkeypatch.setenv("PAPER_DEPOSIT_USD", "1234.5")
        monkeypatch.setenv("ENGINE_TICK_MS", "750")
        monkeypatch.setenv("ENGINE_EDGE_THRESHOLD_CENTS", "3")
        monkeypatch.setenv("ENGINE_REQUOTE_CENTS", "5")
        monkeypatch.setenv("ENGINE_DB_PATH", "/tmp/override.db")
        monkeypatch.setenv("ENGINE_FEE_RATE", "0.05")
        import engine.config as cfg

        c = cfg.Config()
        assert c.PAPER_DEPOSIT_USD == 1234.5
        assert c.ENGINE_TICK_MS == 750
        assert c.ENGINE_EDGE_THRESHOLD_CENTS == 3
        assert c.ENGINE_REQUOTE_CENTS == 5
        assert c.ENGINE_DB_PATH == "/tmp/override.db"
        assert c.ENGINE_FEE_RATE == 0.05

    def test_reads_env_once_at_boot(self, monkeypatch):
        """Config snapshot must not re-read os.environ on attribute access."""
        monkeypatch.setenv("ENGINE_EDGE_THRESHOLD_CENTS", "9")
        import engine.config as cfg

        c = cfg.Config()
        assert c.ENGINE_EDGE_THRESHOLD_CENTS == 9
        monkeypatch.setenv("ENGINE_EDGE_THRESHOLD_CENTS", "1")
        assert c.ENGINE_EDGE_THRESHOLD_CENTS == 9  # still boot-time value


class TestBareAliasMap:
    def test_every_documented_key_has_alias(self):
        import engine.config as cfg

        for key in cfg.DOCUMENTED_KEYS:
            assert cfg.BARE_ALIAS_TO_KEY.get(key[len("ENGINE_"):]) == key
            assert cfg.BARE_ALIAS_TO_KEY.get(key) == key

    def test_resolve_known_aliases(self):
        import engine.config as cfg

        cases = {
            "EDGE_THRESHOLD_CENTS": "ENGINE_EDGE_THRESHOLD_CENTS",
            "REQUOTE_CENTS": "ENGINE_REQUOTE_CENTS",
            "RISK_DRAWDOWN_TRIGGER": "ENGINE_RISK_DRAWDOWN_TRIGGER",
            "MAX_GROSS_USD": "ENGINE_MAX_GROSS_USD",
            "MAX_RESIDUAL_PCT": "ENGINE_MAX_RESIDUAL_PCT",
            "FEE_RATE": "ENGINE_FEE_RATE",
            "DB_PATH": "ENGINE_DB_PATH",
            "BOOK_MAX_AGE_S": "ENGINE_BOOK_MAX_AGE_S",
            "DEPOSIT_USD": "ENGINE_PAPER_DEPOSIT_USD",
            "TICK_MS": "ENGINE_TICK_MS",
            # full names pass through unchanged
            "ENGINE_EDGE_THRESHOLD_CENTS": "ENGINE_EDGE_THRESHOLD_CENTS",
        }
        for bare, full in cases.items():
            assert cfg.resolve_config_key(bare) == full

    def test_undocumented_key_unresolved(self):
        import engine.config as cfg

        assert cfg.resolve_config_key("NOT_A_REAL_TUNABLE") is None


# --------------------------------------------------------------------------
# tape
# --------------------------------------------------------------------------

def _event(kind="QUOTE", **overrides):
    ev = {"ts": 1720000000, "kind": kind, "symbol": "BTC-5m",
          "window_id": "w1", "text": "test event", "meta": {}}
    ev.update(overrides)
    return ev


class TestTapeLog:
    def _fresh_tape(self, max_events=500):
        import engine.tape as tp

        # shared=False → isolated backing buffer so each test starts empty
        t = tp.TapeLog(max_events=max_events, shared=False)
        return t

    def test_append_and_snapshot_ordering(self):
        t = self._fresh_tape()
        for i in range(3):
            t.append(_event(ts=i))
        snap = t.snapshot()
        assert [e["id"] for e in snap] == [1, 2, 3]
        assert snap[0]["kind"] == "QUOTE"

    def test_required_fields_enforced(self):
        t = self._fresh_tape()
        base = {"ts": 1720000000, "kind": "FILL"}
        # FILL requires symbol-or-window_id AND text
        with pytest.raises(Exception):
            t.append({"ts": 1720000000, "kind": "FILL", "text": "x"})  # no id fields
        with pytest.raises(Exception):
            t.append({"ts": 1720000000, "kind": "FILL",
                      "symbol": "BTC", "window_id": "w1"})  # no text
        with pytest.raises(Exception):
            t.append({"kind": "FILL", "symbol": "BTC", "window_id": "w1",
                      "text": "x"})  # no ts
        assert len(t.snapshot()) == 0

    def test_symbol_or_window_id_either_suffices(self):
        t = self._fresh_tape()
        t.append({"ts": 1, "kind": "SETTLE", "symbol": "ETH-5m", "text": "s"})
        t.append({"ts": 2, "kind": "SETTLE", "window_id": "w9", "text": "s"})
        assert len(t.snapshot()) == 2

    def test_info_exempt_from_identifier_and_text(self):
        t = self._fresh_tape()
        t.append({"ts": 1, "kind": "INFO"})
        snap = t.snapshot()
        assert len(snap) == 1 and snap[0]["kind"] == "INFO"

    def test_cap_evicts_oldest(self):
        t = self._fresh_tape(max_events=500)
        for i in range(620):
            t.append({"ts": i, "kind": "INFO"})
        snap = t.snapshot()
        assert len(snap) == 500
        ids = [e["id"] for e in snap]
        assert ids[0] == 121 and ids[-1] == 620
        assert ids == sorted(ids)

    def test_all_nine_kinds_accepted(self):
        kinds = ["FILL", "QUOTE", "CUT_UP_RISK", "CUT_DOWN_RISK", "HEDGE_ADD",
                 "MINT_SET", "SETTLE", "CANCEL", "INFO"]
        t = self._fresh_tape()
        for k in kinds:
            ev = {"ts": 1, "kind": k}
            if k != "INFO":
                ev.update({"symbol": "BTC-5m", "text": f"{k} event"})
            t.append(ev)
        assert {e["kind"] for e in t.snapshot()} == set(kinds)

    def test_unknown_kind_rejected(self):
        t = self._fresh_tape()
        with pytest.raises(ValueError):
            t.append({"ts": 1, "kind": "MYSTERY", "symbol": "X", "text": "y"})


# --------------------------------------------------------------------------
# state
# --------------------------------------------------------------------------

class TestEngineState:
    def test_singleton_identity(self):
        from engine.state import EngineState, get_state

        s1 = EngineState.instance()
        s2 = EngineState.instance()
        s3 = get_state()
        assert s1 is s2 is s3

    def test_lock_guarded_sections_present(self):
        from engine.state import get_state

        s = get_state()
        for section in ("windows", "spots", "books", "fair", "broker",
                        "risk", "tape", "equity", "latency"):
            lock = getattr(s, f"{section}_lock")
            data = getattr(s, section)
            assert hasattr(lock, "acquire"), section
            assert data is not None

    def test_copy_under_lock_isolation(self):
        from engine.state import get_state

        s = get_state()
        s.update_spot("BTC", {"price": 65000.0, "ts": 111})
        got = s.spots_snapshot()
        got["BTC"]["price"] = 1.0  # mutate the copy
        assert s.spots_snapshot()["BTC"]["price"] == 65000.0

    def test_window_upsert_roundtrip(self):
        from engine.state import get_state

        s = get_state()
        win = {"id": "btc-updown-5m-100", "asset": "BTC", "timeframe": "5m",
               "status": "ACTIVE"}
        s.upsert_window(win)
        assert s.windows_snapshot()["btc-updown-5m-100"]["status"] == "ACTIVE"

    def test_live_windows_snapshot_excludes_settled(self):
        from engine.state import EngineState

        s = EngineState()
        s.upsert_window({"id": "w-active", "status": "ACTIVE"})
        s.upsert_window({"id": "w-expiring", "status": "EXPIRING"})
        s.upsert_window({"id": "w-created", "status": "CREATED"})
        s.upsert_window({"id": "w-settled", "status": "SETTLED"})
        live = s.live_windows_snapshot()
        assert sorted(live) == ["w-active", "w-created", "w-expiring"]
        assert sorted(s.windows_snapshot()) == [
            "w-active", "w-created", "w-expiring", "w-settled"]

    def test_broker_positions_snapshot_carries_no_ledger(self):
        from engine.state import EngineState

        s = EngineState()
        s.broker_update(deposited=8600.0, cash=8500.0,
                        positions={"w|UP": {"shares": 10}},
                        fills=[{"id": 1}], open_orders=[{"id": "o1"}])
        pos = s.broker_positions_snapshot()
        assert pos == {"w|UP": {"shares": 10}}

    def test_latency_record_and_reduce(self):
        from engine.state import get_state

        s = get_state()
        for ms in (10, 20, 30, 40, 50):
            s.record_latency(ms)
        lat = s.latency_snapshot()
        assert lat["median_ms"] == 30
        assert lat["p95_ms"] >= lat["median_ms"]
        assert 0 < lat["median_ms"] < 5000


# --------------------------------------------------------------------------
# cli --once
# --------------------------------------------------------------------------

class TestCliOnce:
    def test_run_once_returns_summary_dict_offline(self, monkeypatch,
                                                   tmp_path):
        # NEVER touch the production polymarket.db: point the config at a
        # temp DB for the tick (pre-existing hazard — these CLI tests
        # boot-recovered the real DB on every suite run).
        monkeypatch.setenv("ENGINE_DB_PATH", str(tmp_path / "engine.db"))
        from engine import cli
        cli._SHARED.pop("engine_repo", None)
        cli._SHARED.pop("broker", None)

        summary = cli.run_once(offline=True)
        assert isinstance(summary, dict)
        assert summary["ok"] is True
        assert summary["mode"] == "degraded"
        assert isinstance(summary["windows"], int)
        assert isinstance(summary["spots"], dict)
        for key in ("deposited", "cash", "realized_pnl", "unrealized_pnl", "equity"):
            assert key in summary["broker"]
        assert "drawdown_index" in summary["risk"]
        assert "median_ms" in summary["latency"]
        assert isinstance(summary["tape_tail"], list)

    def test_main_once_exit_zero_prints_json(self, monkeypatch, capsys,
                                             tmp_path):
        monkeypatch.chdir(REPO_ROOT)
        monkeypatch.setenv("ENGINE_DB_PATH",
                           str(tmp_path / "engine.db"))   # never the prod DB
        from engine import cli
        cli._SHARED.pop("engine_repo", None)
        cli._SHARED.pop("broker", None)

        rc = cli.main(["--once"])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["ok"] is True

    def test_subprocess_module_invocation_from_repo_root(self, tmp_path):
        env = {**os.environ,
               "ENGINE_DB_PATH": str(tmp_path / "engine.db")}  # never prod
        proc = subprocess.run(
            [sys.executable, "-m", "engine.cli", "--once"],
            cwd=REPO_ROOT, capture_output=True, text=True, timeout=120,
            env=env,
        )
        assert proc.returncode == 0, proc.stderr
        payload = json.loads(proc.stdout.strip().splitlines()[-1])
        assert payload["ok"] is True

    def test_no_flask_inside_engine_package(self):
        """engine/ must be pure Python: importing it never pulls Flask."""
        code = (
            "import sys; import engine, engine.config, engine.state, "
            "engine.tape, engine.cli; "
            "assert not any(m.startswith('flask') for m in sys.modules), "
            "'flask leaked'"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code], cwd=REPO_ROOT,
            capture_output=True, text=True, timeout=60,
        )
        assert proc.returncode == 0, proc.stderr
