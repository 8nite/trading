"""TDD spec for app↔engine process wiring (feature app-engine-wiring).

The Flask app must run the whole engine inside its own process: background
threads started exactly once, boot recovery from the ``engine_*`` tables,
windows persisted to sqlite while the app runs, and a minimal internal
snapshot accessor + health probe the streaming-API feature builds on.

All network seams are faked (canned gamma payloads / spot ticks / books) so
the suite is hermetic; live-network proof happens in the manual verification
step instead.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from engine.config import config
from engine.execution import PaperBroker
from engine.state import get_state, reset_state_for_tests
from engine.storage import EngineRepository
from engine.tape import TapeLog


# ---------------------------------------------------------------------------
# fakes / fixtures
# ---------------------------------------------------------------------------

NOW = 1_787_361_000          # unix grid second (matches live-slug research)
UP_TOKEN = "111"
DOWN_TOKEN = "222"


def _gamma_event(slug, epoch, tf_s, asset="btc"):
    """Minimal gamma /events payload shaped like the live wire format.

    /events returns an EVENT object wrapping the market row in ``markets[]``
    (the probe path), while /markets sweep returns flat market rows.
    """
    market = {
        "slug": slug,
        "question": f"Will {asset.upper()} be Up or Down?",
        "outcomes": '["Up", "Down"]',
        "outcomePrices": '["0.5", "0.5"]',
        "clobTokenIds": json.dumps([UP_TOKEN, DOWN_TOKEN]),
        "bestBid": 0.48,
        "bestAsk": 0.52,
        "orderPriceMinTickSize": 0.01,
        "orderMinSize": 5,
        "conditionId": f"cond-{slug}",
        "description": f"Will {asset.upper()} be Up or Down ({tf_s}s)?",
        "cryptoMarketConfig": {"twapLookbackSeconds": 60},
    }
    return [{"markets": [market]}]


class FakeGamma:
    """ShortWindowSource transport serving active windows without network.

    ``epoch=None`` (dynamic): every probed epoch is answered with an ACTIVE-
    spanning window (mirrors live discovery of current + previous epochs).
    A fixed epoch serves exactly that (already-expired) generation via both
    probe and sweep paths — for settlement tests.
    """

    def __init__(self, epoch=None):
        self.epoch = epoch
        self.calls = 0
        self._last_probe = []

    def _market(self, slug, ep, tf):
        return {
            "slug": slug,
            "question": f"Will {slug.split('-')[0].upper()} be Up or Down?",
            "outcomes": '["Up", "Down"]',
            "outcomePrices": '["0.5", "0.5"]',
            "clobTokenIds": json.dumps([UP_TOKEN, DOWN_TOKEN]),
            "bestBid": 0.48,
            "bestAsk": 0.52,
            "orderPriceMinTickSize": 0.01,
            "orderMinSize": 5,
            "conditionId": f"cond-{slug}",
            "description": f"Will BTC be Up or Down ({tf}s)?",
            "cryptoMarketConfig": {"twapLookbackSeconds": 60},
        }

    def _event(self, slug, ep, tf_s):
        return [{"markets": [self._market(slug, ep, tf_s)]}]

    def get(self, url, timeout=None):
        import re as _re

        self.calls += 1
        if "/events?" in url:
            slug = url.split("slug=")[-1]
            m = _re.match(r"^(btc|eth)-updown-(5m|15m)-(\d+)$", slug)
            if not m:
                return []
            _, tf, ep_s = m.groups()
            ep = int(ep_s)
            if self.epoch is not None and ep != self.epoch:
                return []
            self._last_probe = self._event(
                slug, ep, 300 if tf == "5m" else 900)
            return self._last_probe

        class Resp:
            status_code = 200
            _payload = None

            def raise_for_status(self):
                if self.status_code >= 400:
                    import requests as _rq

                    raise _rq.exceptions.HTTPError(
                        f"{self.status_code}", response=self)

            def json(self):
                return self._payload

        resp = Resp()
        # /events → event objects; sweep (/markets) → flat rows
        if "/events?" in url:
            resp._payload = self._last_probe
        else:
            target = self.epoch
            if target is None:
                target = int(int(time.time()) // 300 * 300)
            rows = []
            for asset in ("btc", "eth"):
                for tf, span in (("5m", 300), ("15m", 900)):
                    slug = f"{asset}-updown-{tf}-{target}"
                    rows.append(self._market(slug, target, span))
            resp._payload = rows
        return resp


def _clear_seed_cache() -> None:
    """Drop the broker's class-level seed cache if it exists (lazy attr)."""
    cache = getattr(PaperBroker, "_seed_cache", None)
    if cache is not None:
        cache.clear()


@pytest.fixture()
def clean_engine(tmp_path, monkeypatch):
    """Fresh state/tape/config-DB per test; restores globals afterwards."""
    from engine import appwiring as aw

    reset_state_for_tests()
    TapeLog._shared_instance = None
    _clear_seed_cache()
    aw.reset_runtime_for_tests()
    db = tmp_path / "engine.db"
    monkeypatch.setattr(config, "ENGINE_DB_PATH", str(db))
    yield db
    aw.reset_runtime_for_tests()          # stop any runtime started by api.py
    reset_state_for_tests()
    TapeLog._shared_instance = None
    _clear_seed_cache()


def make_runtime(db, epoch=None, tick_ms=200, **kw):
    """Runtime bound to the fixture DB (fakes wired before threads start)."""
    from engine.appwiring import EngineRuntime

    rt = EngineRuntime(tick_seconds=max(tick_ms, 50) / 1000.0, **kw)
    rt.repo = EngineRepository(str(db))   # bind to THIS test's database
    # swap network seams for fakes before threads spin up
    rt.spot_feed._fetch_tick = lambda asset: {          # noqa: SLF001
        "price": 63000.0 if asset == "BTC" else 3100.0,
        "ts": time.time(),
        "source": "fake",
    }
    rt.shortwindow.http = FakeGamma(epoch)              # noqa: SLF001
    rt.clob_client.fetch_books = lambda tokens: [       # noqa: SLF001
        rt.state.update_book(tok, {
            "token_id": tok, "best_bid": 47 + i, "best_ask": 53 + i,
            "mid": 50 + i, "bids": [[47 + i, 100]], "asks": [[53 + i, 100]],
            "ts": time.time()})
        for i, tok in enumerate(tokens)
    ] or None
    return rt


def wait_until(pred, timeout=8.0, interval=0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(interval)
    return False


def test_settled_windows_mirrored_once(clean_engine):
    """Incremental window mirror: SETTLED rows written once, live always."""
    rt = make_runtime(clean_engine)
    try:
        rt.state.upsert_window({"id": "w-live", "status": "ACTIVE"})
        rt.state.upsert_window({"id": "w-done", "status": "SETTLED"})
        calls = []
        rt.repo.upsert_windows_bulk = lambda rows: calls.append(  # noqa: SLF001
            [r["id"] for r in rows])
        rt._mirror_windows_to_storage()                            # noqa: SLF001
        rt._mirror_windows_to_storage()                            # noqa: SLF001
        assert calls[0] == ["w-live", "w-done"] or sorted(calls[0]) == [
            "w-done", "w-live"]
        assert calls[1] == ["w-live"]      # settled skipped on 2nd drain
        rt._mirror_windows_to_storage(full=True)                   # noqa: SLF001
        assert sorted(calls[2]) == ["w-done", "w-live"]
    finally:
        rt.stop()


# ---------------------------------------------------------------------------
# exactly-once start + thread roster
# ---------------------------------------------------------------------------

def test_start_twice_starts_each_worker_exactly_once(clean_engine):
    rt = make_runtime(clean_engine)
    try:
        assert rt.start() is True
        first = {t["name"]: t["alive"] for t in rt.thread_status()}
        assert rt.start() is True                     # idempotent, no dupes
        second = {t["name"]: t["alive"] for t in rt.thread_status()}
        assert first == second
        names = set(first)
        assert {"spot-poller", "shortwindow-poller", "strategy-loop",
                "settlement-worker", "engine-broadcaster"} <= names
        assert all(first.values())
    finally:
        rt.stop()


def test_stop_leaves_no_live_threads(clean_engine):
    rt = make_runtime(clean_engine)
    rt.start()
    assert rt.is_running
    rt.stop()
    assert not rt.is_running
    assert not any(t["alive"] for t in rt.thread_status())


def test_get_runtime_is_process_singleton(clean_engine):
    from engine.appwiring import get_runtime
    assert get_runtime() is get_runtime()


# ---------------------------------------------------------------------------
# health accessor (placeholder route payload)
# ---------------------------------------------------------------------------

def test_health_reports_ok_and_live_windows(clean_engine):
    rt = make_runtime(clean_engine)
    try:
        rt.start()
        # Gate on BOTH windows and spots: the spot worker sleeps one
        # poll_interval before its first poll while window discovery can
        # complete sooner, so waiting only for windows raced the first
        # spot tick and flaked the spots assertion below (full-suite
        # ordering). Assertions themselves are unchanged.
        ok = wait_until(
            lambda: rt.health()["windows"] > 0 and bool(rt.health()["spots"]),
            timeout=10)
        assert ok, "no live windows/spots within timeout"
        h = rt.health()
        assert h["ok"] is True
        assert h["windows"] > 0
        assert set(h["spots"]) >= {"BTC", "ETH"}
        assert h["spots"]["BTC"]["price"] > 0
        assert h["uptime_s"] >= 0
        assert all(h["threads"].values())
    finally:
        rt.stop()


# ---------------------------------------------------------------------------
# persistence while the app runs
# ---------------------------------------------------------------------------

def test_windows_rows_written_to_sqlite_while_running(clean_engine):
    rt = make_runtime(clean_engine)
    try:
        rt.start()
        assert wait_until(lambda: rt.health()["windows"] > 0, timeout=10)
        # health() only flags the writer thread (never sync sqlite on the
        # probe path), so poll until the async flush lands the rows.
        rows = []
        def _rows():
            con = sqlite3.connect(str(clean_engine))
            try:
                return con.execute(
                    "SELECT id, status, up_token, down_token FROM engine_windows"
                ).fetchall()
            finally:
                con.close()
        assert wait_until(lambda: bool(_rows()), timeout=15), \
            "engine_windows table empty while app runs"
        rows = _rows()
        # dynamic fake serves windows on the CURRENT epoch grid
        cur_5m = int(int(time.time()) // 300 * 300)
        by_slug = {r[0]: r for r in rows}
        slug = f"btc-updown-5m-{cur_5m}"
        assert slug in by_slug, f"{slug} not in {sorted(by_slug)[:6]}..."
        assert by_slug[slug][1] in ("ACTIVE", "CREATED", "EXPIRING")
        assert by_slug[slug][2] == UP_TOKEN and by_slug[slug][3] == DOWN_TOKEN


        # fresh rows keep flowing: updated_at advances on subsequent ticks
        con = sqlite3.connect(str(clean_engine))
        ts1 = con.execute(
            "SELECT updated_at FROM engine_windows WHERE id=?",
            (slug,)).fetchone()[0]
        con.close()
        assert wait_until(lambda: _updated_at(clean_engine, slug) > ts1,
                          timeout=10), "window row never refreshed"
    finally:
        rt.stop()


def _updated_at(db, slug):
    con = sqlite3.connect(str(db))
    row = con.execute("SELECT updated_at FROM engine_windows WHERE id=?",
                      (slug,)).fetchone()
    con.close()
    return row[0] if row else -1.0


def _cash_row(db):
    try:
        con = sqlite3.connect(str(db))
        row = con.execute(
            "SELECT deposited, cash FROM engine_cash WHERE id=1").fetchone()
        con.close()
        return tuple(row) if row else None
    except sqlite3.OperationalError:
        return None


def test_settlement_verdict_persisted_and_credited(clean_engine):
    """An expired window settles in-process: row flips SETTLED with outcome."""
    rt = make_runtime(clean_engine, epoch=NOW - 400, tick_ms=150,
                      enable_features=False, enable_strategy=False)
    try:
        rt.start()
        slug = f"btc-updown-5m-{NOW - 400}"
        # seed a winning-side position straight through the recovered broker
        got = wait_until(lambda: rt.broker is not None
                         and rt.state.windows_snapshot().get(slug),
                         timeout=10)
        assert got, "expired window never discovered"
        b = rt.broker
        # seed a book so the TAKER has a quoted opposite side, then cross it
        rt.state.update_book(UP_TOKEN, {"best_bid": 39, "best_ask": 41,
                                        "mid": 40})
        b.submit(slug, UP_TOKEN, side="BUY", price_cents=41, size=5,
                 kind="TAKER")
        b.match()
        basis_cost = 5 * 41 / 100.0
        pre_credit_cash = b.cash
        # taker BUY fills at the quoted ask (41) + 2026-curve taker fee
        from engine.execution import taker_fee_usd
        expected_pre = config.PAPER_DEPOSIT_USD - basis_cost \
            - taker_fee_usd(41, 5)
        assert abs(expected_pre - pre_credit_cash) < 0.01, \
            f"setup fill cash mismatch: {b.cash} vs {expected_pre}"
        # give the settlement worker a tick to resolve from fake ticks
        assert wait_until(
            lambda: _window_status(clean_engine, slug) == "SETTLED",
            timeout=15), "settled verdict never reached engine_windows"
        con = sqlite3.connect(str(clean_engine))
        outcome = con.execute(
            "SELECT settled_outcome FROM engine_windows WHERE id=?",
            (slug,)).fetchone()[0]
        con.close()
        assert outcome in ("UP", "DOWN")
        credited = b.cash - pre_credit_cash
        assert abs(credited - 5.0) < 1e-6     # winner redeemed $1 × 5 shares
        # losing side (if any was held) is gone; positions for the window
        # consumed entirely by settlement
        assert all(wid != slug for (wid, _s) in b.positions_snapshot())
    finally:
        rt.stop()


def _window_status(db, slug):
    con = sqlite3.connect(str(db))
    row = con.execute("SELECT status FROM engine_windows WHERE id=?",
                      (slug,)).fetchone()
    con.close()
    return row[0] if row else None


# ---------------------------------------------------------------------------
# boot recovery — app and CLI share one DB truth
# ---------------------------------------------------------------------------

def test_restart_restores_ledger_without_double_deposit(clean_engine):
    rt1 = make_runtime(clean_engine, tick_ms=60, enable_features=False,
                       enable_strategy=False)
    rt1.start()
    assert wait_until(lambda: rt1.broker is not None, timeout=8)
    b1 = rt1.broker
    # resting BUY @47 with live ask 48 → stays OPEN (bestAsk > price)
    b1.submit("w-a", UP_TOKEN, side="BUY", price_cents=47, size=10,
              kind="MAKER")
    rt1.state.update_book(UP_TOKEN, {"best_bid": 44, "best_ask": 48,
                                     "mid": 46})
    b1.match()
    assert b1.open_orders(), "setup order should stay OPEN"
    snap_cash = b1.cash
    snap_orders = [(o.id, o.window_id) for o in b1.open_orders()]
    # allow one strategy-loop tick to flush the ledger to sqlite before stop
    assert wait_until(lambda: _cash_row(clean_engine) is not None
                      and abs(_cash_row(clean_engine)[1] - snap_cash) < 0.01,
                      timeout=5), "ledger never flushed before stop"
    rt1.stop()

    rt2 = make_runtime(clean_engine, tick_ms=60, enable_features=False,
                       enable_strategy=False)
    rt2.start()
    try:
        assert wait_until(lambda: rt2.broker is not None, timeout=8)
        b2 = rt2.broker
        assert b2.deposited == b1.deposited            # exactly one lifetime
        assert b2.deposited == pytest.approx(config.PAPER_DEPOSIT_USD)
        assert b2.cash == pytest.approx(snap_cash)
        assert not b2.positions_snapshot()             # nothing filled yet
        restored = [(o.id, o.window_id) for o in b2.open_orders()]
        assert set(snap_orders) <= set(restored), \
            f"open orders lost: {snap_orders} vs {restored}"
        # the restored order can still fill against a live book (token kept)
        rt2.state.update_book(UP_TOKEN, {"best_bid": 44, "best_ask": 46,
                                         "mid": 45})
        fills = b2.match()
        assert fills and fills[0]["window_id"] == "w-a"
    finally:
        rt2.stop()


# ---------------------------------------------------------------------------
# snapshot accessor (pinned shape for the streaming-api feature)
# ---------------------------------------------------------------------------

def test_build_state_payload_pinned_shape(clean_engine):
    rt = make_runtime(clean_engine)
    try:
        rt.start()
        assert wait_until(lambda: rt.health()["windows"] > 0, timeout=10)
        payload = rt.snapshot()
        for key in ("windows", "spots", "fair_values", "broker", "risk",
                    "latency"):
            assert key in payload, f"pinned key {key} missing"
        assert isinstance(payload["windows"], list) and payload["windows"]
        win = payload["windows"][0]
        for key in ("id", "asset", "timeframe", "window_start", "window_end",
                    "status", "up_token", "down_token"):
            assert key in win
        assert set(payload["spots"]) >= {"BTC", "ETH"}
        broker = payload["broker"]
        for key in ("deposited", "cash", "realized_pnl", "unrealized_pnl",
                    "equity"):
            assert isinstance(broker[key], (int, float))
        assert isinstance(payload["risk"].get("drawdown_index"), (int, float))
        assert 0.0 <= payload["risk"]["drawdown_index"] <= 10.0
        assert isinstance(payload["latency"].get("median_ms"), (int, float))
        assert isinstance(json.dumps(payload), str)   # JSON-serializable
    finally:
        rt.stop()


# ---------------------------------------------------------------------------
# Broadcaster — 1 Hz consolidated ticks + event-driven emissions
# ---------------------------------------------------------------------------

def test_broadcaster_emits_state_tick_with_payload(clean_engine):
    from engine.appwiring import Broadcaster

    bc = Broadcaster(interval_s=0.1, state=get_state())
    seen = []
    bc.subscribe(lambda name, payload: seen.append((name, payload)))
    bc.start()
    try:
        assert wait_until(
            lambda: sum(1 for n, _ in seen if n == "state_tick") >= 3,
            timeout=5), "no 1Hz state_tick stream"
        name, payload = seen[-1]
        assert name == "state_tick"
        for key in ("ts", "windows", "spots", "fair_values", "broker",
                    "risk", "latency"):
            assert key in payload
    finally:
        bc.stop()


def test_broadcaster_event_driven_tape_fill_lifecycle(clean_engine):
    from engine.appwiring import Broadcaster

    state = get_state()
    state.upsert_window({"id": "w-x", "status": "ACTIVE"})
    bc = Broadcaster(interval_s=0.05, state=state)
    seen = []
    bc.subscribe(lambda name, payload: seen.append((name, payload)))
    bc.start()
    try:
        TapeLog().append({"ts": time.time(), "kind": "FILL",
                          "symbol": "BTC-5m", "window_id": "w-x",
                          "text": "BUY 5 @ 45",
                          "meta": {"price_cents": 45, "size": 5}})
        state.upsert_window({"id": "w-x", "status": "SETTLED",
                             "settled_outcome": "UP"})
        kinds = set()
        assert wait_until(lambda: (
            kinds.update({n for n, _ in seen}) or
            kinds >= {"tape_event", "lifecycle_event", "fill_event"}),
            timeout=5), f"events missing, got {kinds}"
        assert "fill_event" in kinds                   # FILL tape → fill_event
        life = [p for n, p in seen if n == "lifecycle_event"][-1]
        assert life["window_id"] == "w-x"
        assert life["to"] == "SETTLED"
        tape_ev = [p for n, p in seen if n == "tape_event"][-1]
        assert tape_ev["kind"] == "FILL"
    finally:
        bc.stop()


def test_broadcaster_lifecycle_scan_skips_full_snapshot(clean_engine):
    """emit_events_once must not deep-copy the whole registry per cycle.

    Regression: the ~4Hz scan called windows_snapshot() (O(n) deepcopy
    incl. settled history), competing with the tick for the GIL. The scan
    only needs statuses; transition detail comes per-wid on demand.
    """
    from engine.appwiring import Broadcaster

    state = get_state()
    state.upsert_window({"id": "w-scan", "status": "ACTIVE",
                         "asset": "BTC", "timeframe": "5m"})
    bc = Broadcaster(interval_s=3600, state=state)
    seen = []
    bc.subscribe(lambda name, payload: seen.append((name, payload)))
    bc.emit_events_once()  # baseline
    seen.clear()

    def _boom():
        raise AssertionError("full windows_snapshot on hot cycle")
    state.windows_snapshot = _boom  # type: ignore[method-assign]

    state.upsert_window({"id": "w-scan", "status": "EXPIRING"})
    assert bc.emit_events_once() >= 0
    life = [p for n, p in seen if n == "lifecycle_event"]
    assert life and life[-1]["window_id"] == "w-scan"
    assert life[-1]["to"] == "EXPIRING"
    assert life[-1]["asset"] == "BTC"


def test_strategy_loop_records_latency_and_ticks(clean_engine):
    rt = make_runtime(clean_engine, tick_ms=150)
    try:
        rt.start()
        assert wait_until(lambda: rt.latency_samples() >= 3, timeout=10)
        lat = rt.state.latency_snapshot()
        assert 0.0 < lat["median_ms"] < 5000.0
    finally:
        rt.stop()


def test_tick_records_per_stage_ms(clean_engine):
    rt = make_runtime(clean_engine, tick_ms=150)
    try:
        rt.start()
        assert wait_until(lambda: rt.latency_samples() >= 2, timeout=10)
        stages = dict(rt._stage_ms)
        assert set(stages) >= {"model_ms", "strategy_risk_ms",
                               "persist_mark_ms"}
        assert all(v >= 0.0 for v in stages.values())
        assert "stage_ms" in rt.health()
    finally:
        rt.stop()


def test_tick_shares_one_registry_snapshot(clean_engine):
    # Slow-tick regression: one _tick_once must not deep-copy the ~2k
    # registry or the fair section per window (that cost ~10s/tick live).
    rt = make_runtime(clean_engine, tick_ms=10_000)
    state = rt.state
    windows_calls = 0
    fair_calls = 0
    orig_windows = state.windows_snapshot
    orig_fair = state.fair_snapshot

    def counting_windows():
        nonlocal windows_calls
        windows_calls += 1
        return orig_windows()

    def counting_fair():
        nonlocal fair_calls
        fair_calls += 1
        return orig_fair()

    state.windows_snapshot = counting_windows      # noqa: SLF001
    state.fair_snapshot = counting_fair            # noqa: SLF001
    try:
        rt._boot_recovery()                        # noqa: SLF001 — broker
        rt._tick_once()                            # noqa: SLF001
    finally:
        state.windows_snapshot = orig_windows      # noqa: SLF001
        state.fair_snapshot = orig_fair            # noqa: SLF001
    # 1 shared registry + bounded fair copies (features/model/fair_all),
    # not one per window per stage.
    assert windows_calls <= 2, windows_calls
    assert fair_calls <= 4, fair_calls
    # managers read the shared tick snapshots through their seams
    assert callable(rt.strategy_engine._registry_snapshot)  # noqa: SLF001
    assert rt.strategy_engine.fair_source is not None
    assert rt.risk_manager._fair_source is not None  # noqa: SLF001


# ---------------------------------------------------------------------------
# engine stays framework-free; api.py keeps legacy routes + placeholder
# ---------------------------------------------------------------------------

def test_appwiring_never_imports_flask():
    code = ("import sys; import engine.appwiring; "
            "bad=[m for m in sys.modules if m.split('.')[0]=='flask']; "
            "print(bad); assert not bad, bad")
    proc = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__)
                          .resolve().parents[1], capture_output=True,
                          text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr


def test_api_placeholder_health_route_and_legacy_routes(clean_engine):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import api                                          # no side effects
    assert not api._engine_started, "importing api.py must not boot engine"
    client = api.app.test_client()
    # placeholder engine health endpoint: JSON even before the engine boots
    resp = client.get("/api/engine/health")
    assert resp.status_code == 200
    body = json.loads(resp.data)
    assert body["ok"] is True and body["windows"] == 0 and \
        body["running"] is False
    # starting the hook flips the probe into live-engine mode (idempotent)
    assert api.start_engine_once() is True
    assert api.start_engine_once() is True
    assert api._engine_started is True
    from engine.appwiring import get_runtime
    rt = get_runtime(create=False)
    assert rt is not None and rt.is_running
    resp = client.get("/api/engine/health")
    body = json.loads(resp.data)
    assert body["ok"] is True and body["running"] is True
    for name in ("spot-poller", "shortwindow-poller", "strategy-loop",
                 "settlement-worker", "engine-broadcaster"):
        assert body["threads"].get(name) is True
    # legacy routes still routed (shapes themselves covered by baseline tests)
    rules = {r.rule for r in api.app.url_map.iter_rules()}
    assert "/" in rules and "/classic" in rules
    for legacy in ("/api/markets", "/api/status", "/api/predictions",
                   "/api/graph-status"):
        assert legacy in rules


def test_api_main_uses_reloader_false_and_boots_engine():
    src = (Path(__file__).resolve().parents[1] / "api.py").read_text()
    assert "use_reloader=False" in src, \
        "architecture §2.5: app must boot single-process (use_reloader=False)"
    main_block = src[src.index("if __name__ == '__main__':"):]
    assert "start_engine_once()" in main_block, \
        "engine threads must start inside the app process before serving"
