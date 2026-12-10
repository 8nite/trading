"""TDD spec for the streaming-api milestone (feature api-streaming-layer-debug-hooks).

Covers the upgraded ``api.py`` surface per architecture §2.5 + §2.7:

* legacy preservation — ``/classic`` renders the baseline dashboard, every
  legacy ``/api/*`` route keeps its baseline shape;
* the pinned ``/api/engine/*`` REST surface (state / windows / tape /
  orders / fills / positions / telemetry) with malformed-param safety and
  JSON 404s for unknown engine routes;
* the gated debug hooks (kill-poller / revive-poller / set-config) behind
  ``ENGINE_DEBUG=1``;
* Socket.IO namespace ``/terminal`` emitting ``state_tick`` ~1 Hz plus
  event-driven ``tape_event`` / ``fill_event`` / ``lifecycle_event``.

All network seams are faked (same pattern as tests/test_appwiring.py) so the
suite is hermetic; live-network proof happens in the manual verification step.
"""

from __future__ import annotations

import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from engine.config import config
from engine.execution import PaperBroker
from engine.state import get_state, reset_state_for_tests
from engine.storage import EngineRepository
from engine.tape import TapeLog
from polymarket_fetcher.clobclient import ClobClient


# ---------------------------------------------------------------------------
# fakes / fixtures (mirrors tests/test_appwiring.py patterns)
# ---------------------------------------------------------------------------

UP_TOKEN = "111"
DOWN_TOKEN = "222"
NOW = 1_787_361_000


def _gamma_market(slug, tf_s, asset="btc"):
    return {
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


class FakeGamma:
    """ShortWindowSource transport serving active windows without network."""

    def __init__(self):
        self.calls = 0
        self._last_probe = []

    def _rows(self):
        epoch = int(int(time.time()) // 300 * 300)
        rows = []
        for asset in ("btc", "eth"):
            for tf, span in (("5m", 300), ("15m", 900)):
                slug = f"{asset}-updown-{tf}-{epoch}"
                rows.append(_gamma_market(slug, span, asset))
        return rows

    def get(self, url, timeout=None):
        import re as _re
        import time as _t

        class Resp:
            status_code = 200
            _payload = []

            def __init__(self, payload):
                self._payload = payload

            def raise_for_status(self):
                if self.status_code >= 400:
                    import requests as _rq

                    raise _rq.exceptions.HTTPError(
                        f"{self.status_code}", response=self)

            def json(self):
                return self._payload

        self.calls += 1
        current_epoch = int(int(_t.time()) // 300 * 300)
        if "/events?" in url:
            slug = url.split("slug=")[-1]
            m = _re.match(r"^(btc|eth)-updown-(5m|15m)-(\d+)$", slug)
            if not m:
                return []
            asset, tf, ep_s = m.groups()
            # only the CURRENT epoch is discoverable (live gamma behavior):
            # stale probes answer empty so old windows roll over naturally.
            if int(ep_s) != (current_epoch if tf == "5m"
                             else int(current_epoch // 900 * 900)):
                self._last_probe = []
                return Resp([])
            self._last_probe = [{
                "markets": [_gamma_market(slug, 300 if tf == "5m" else 900,
                                          asset)]}]
            return Resp(self._last_probe)          # probe path → event objects
        return Resp(self._rows())                  # sweep path → flat rows


def _clear_seed_cache() -> None:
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
    aw.reset_runtime_for_tests()
    reset_state_for_tests()
    TapeLog._shared_instance = None
    _clear_seed_cache()


@pytest.fixture()
def api_mod():
    """Import api.py fresh (no side effects: importing never boots engine)."""
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import api

    yield api


def make_runtime(db, tick_ms=200):
    """Runtime bound to the fixture DB with faked network seams."""
    from engine.appwiring import EngineRuntime

    rt = EngineRuntime(tick_seconds=max(tick_ms, 50) / 1000.0)
    rt.repo = EngineRepository(str(db))
    rt.spot_feed._fetch_tick = lambda asset: {          # noqa: SLF001
        "price": 63000.0 if asset == "BTC" else 3100.0,
        "ts": time.time(),
        "source": "fake",
    }
    rt.shortwindow.http = FakeGamma()                   # noqa: SLF001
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


def _seed_db_rows(db: Path) -> None:
    """Insert deterministic orders/fills/positions into the fixture DB."""
    EngineRepository(str(db)).ensure_schema()
    con = sqlite3.connect(str(db))
    t = time.time()
    rows = [
        ("o-seed-1", "btc-updown-5m-1787361000", UP_TOKEN, "BUY", 48, 25,
         "MAKER", "OPEN", t, None),
        ("o-seed-2", "btc-updown-5m-1787361000", DOWN_TOKEN, "SELL", 55, 10,
         "HEDGE", "FILLED", t, t),
        ("o-seed-3", "eth-updown-5m-1787361000", "333", "BUY", 51, 5,
         "TAKER", "CANCELLED", t, None),
    ]
    con.executemany(
        "INSERT INTO engine_orders (id, window_id, token_id, side, "
        "price_cents, size, kind, status, created_at, filled_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
    con.execute(
        "INSERT INTO engine_fills (order_id, window_id, side, price_cents, "
        "size, fee_usd, liquidity, ts) VALUES (?,?,?,?,?,?,?,?)",
        ("o-seed-2", "btc-updown-5m-1787361000", "SELL", 55, 10, 0.0,
         "MAKER", t))
    con.execute(
        "INSERT INTO engine_fills (order_id, window_id, side, price_cents, "
        "size, fee_usd, liquidity, ts) VALUES (?,?,?,?,?,?,?,?)",
        ("o-seed-x", "eth-updown-5m-1787361000", "BUY", 40, 5, 0.021,
         "TAKER", t - 1))
    con.execute(
        "INSERT INTO engine_positions (window_id, side, shares, "
        "avg_price_cents) VALUES (?,?,?,?)",
        ("btc-updown-5m-1787361000", "UP", 25, 48.0))
    con.commit()
    con.close()


# ---------------------------------------------------------------------------
# legacy preservation (VAL-API-001 / VAL-API-002)
# ---------------------------------------------------------------------------

def test_classic_serves_baseline_dashboard(api_mod):
    client = api_mod.app.test_client()
    resp = client.get("/classic")
    assert resp.status_code == 200
    assert resp.content_type.startswith("text/html")
    html = resp.data.decode("utf-8", "replace")
    assert "/static/js/dashboard.js" in html          # baseline script tag
    assert 'id="status-badge"' in html                # baseline container id
    assert "POLYMARKET BOT V4.2" not in html          # no terminal markers
    assert "terminal.js" not in html


def test_legacy_api_routes_unchanged(api_mod):
    client = api_mod.app.test_client()
    resp = client.get("/api/markets")
    assert resp.status_code == 200
    assert resp.content_type.startswith("application/json")
    assert isinstance(json.loads(resp.data), list)

    resp = client.get("/api/predictions")
    assert resp.status_code == 200
    assert isinstance(json.loads(resp.data), list)

    resp = client.get("/api/graph-status")
    assert resp.status_code == 200
    body = json.loads(resp.data)
    assert "prediction_docs" in body and "graph_built" in body

    resp = client.get("/api/markets/does-not-exist")
    assert resp.status_code == 404
    assert json.loads(resp.data).get("error") == "Market not found"

    rules = {r.rule for r in api_mod.app.url_map.iter_rules()}
    for legacy in ("/api/markets", "/api/markets/<string:market_id>",
                   "/api/markets/<string:market_id>/history", "/api/status",
                   "/api/predictions", "/api/predictions/<string:market_id>",
                   "/api/predictions/trigger/<string:market_id>",
                   "/api/graph-status", "/market/<string:market_id>",
                   "/classic"):
        assert legacy in rules, legacy


def test_terminal_route_serves_html(api_mod):
    """Serves templates/terminal.html when present; graceful HTML fallback
    (classic dashboard) until the terminal-ui milestone lands."""
    client = api_mod.app.test_client()
    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.content_type.startswith("text/html")


def test_root_serves_terminal_not_legacy_dashboard(api_mod):
    """'/' must serve the V4.2 terminal UI (architecture §2.5).

    Regression guard: api.py once registered '/' TWICE (legacy index() first,
    terminal() second) and Werkzeug resolved '/' to the FIRST registration,
    making the terminal route dead code. Exactly ONE rule may map '/', it
    must dispatch to the terminal view, and /classic keeps the legacy page.
    """
    rules = [r for r in api_mod.app.url_map.iter_rules() if r.rule == "/"]
    assert len(rules) == 1, f"expected exactly one '/' rule, got {rules}"
    assert rules[0].endpoint == "terminal_root"

    client = api_mod.app.test_client()
    body = client.get("/").get_data(as_text=True)
    assert 'class="term"' in body, "'/' must render terminal.html shell"
    assert "hot-garbage // POLYMARKET BOT" in body
    assert "/static/js/terminal/bus.js" in body
    assert "/static/js/dashboard.js" not in body, \
        "'/' leaked the legacy dashboard"

    classic = client.get("/classic")
    assert classic.status_code == 200
    assert "/static/js/dashboard.js" in classic.get_data(as_text=True)



def test_importing_api_module_has_no_engine_side_effects(api_mod):
    assert api_mod._engine_started is False


# ---------------------------------------------------------------------------
# REST surface (VAL-API-003 .. 008)
# ---------------------------------------------------------------------------

def test_state_snapshot_pinned_shape(clean_engine, api_mod):
    rt = make_runtime(clean_engine)
    try:
        rt.start()
        assert wait_until(lambda: len(rt.state.windows_snapshot()) >= 4)
        rt.broker.publish(rt.state)
        client = api_mod.app.test_client()
        resp = client.get("/api/engine/state")
        assert resp.status_code == 200
        assert resp.content_type.startswith("application/json")
        body = json.loads(resp.data)
        for key in ("windows", "spots", "fair_values", "broker", "risk",
                    "latency", "ts"):
            assert key in body, key
        assert isinstance(body["windows"], list) and body["windows"]
        win = body["windows"][0]
        for key in ("id", "asset", "timeframe", "window_start", "window_end",
                    "status"):
            assert key in win, key
        for asset in ("BTC", "ETH"):
            assert asset in body["spots"]
            price = body["spots"][asset].get("price")
            assert isinstance(price, (int, float)) or price is None
        assert isinstance(body["fair_values"], dict)
        for key in ("deposited", "cash", "realized_pnl", "unrealized_pnl",
                    "equity"):
            assert isinstance(body["broker"][key], (int, float)), key
        dd = body["risk"]["drawdown_index"]
        assert isinstance(dd, (int, float)) and 0.0 <= dd <= 10.0
        for key in ("median_ms", "p95_ms"):
            assert isinstance(body["latency"][key], (int, float)), key
        # two consecutive fetches both parse (VAL-API-003)
        resp2 = client.get("/api/engine/state")
        assert resp2.status_code == 200
        body2 = json.loads(resp2.data)
        assert body2["ts"] >= body["ts"]
    finally:
        rt.stop()


def test_state_degraded_boot_still_valid_json(clean_engine, api_mod):
    """No running runtime: endpoints must stay 200 JSON with pinned keys."""
    client = api_mod.app.test_client()
    resp = client.get("/api/engine/state")
    assert resp.status_code == 200
    body = json.loads(resp.data)
    for key in ("windows", "spots", "fair_values", "broker", "risk",
                "latency"):
        assert key in body
    assert body["windows"] == []


def test_windows_countdown_consistency(clean_engine, api_mod):
    rt = make_runtime(clean_engine)
    try:
        rt.start()
        assert wait_until(lambda: len(rt.state.windows_snapshot()) >= 4)
        client = api_mod.app.test_client()

        def fetch():
            body = json.loads(client.get("/api/engine/windows").data)
            return sorted(body["windows"], key=lambda w: w["id"])

        first = fetch()
        assert first, "expected discovered windows"
        now = time.time()
        for w in first:
            assert w["status"] in ("CREATED", "ACTIVE", "EXPIRING", "SETTLED")
            span = w["window_end"] - w["window_start"]
            expected = 900.0 if w["timeframe"] == "15m" else 300.0
            assert abs(span - expected) <= 5.0, (w["id"], span)
            if w["status"] in ("ACTIVE", "EXPIRING"):
                assert w["window_end"] > now - 5.0
        time.sleep(1.2)
        second = {w["id"]: w for w in fetch()}
        for w in first:
            if w["status"] == "ACTIVE":
                rem_before = w["window_end"] - now
                rem_after = second[w["id"]]["window_end"] - time.time()
                assert rem_after < rem_before      # monotonic countdown
    finally:
        rt.stop()


def test_equity_curve_newest_window_with_limit(clean_engine, api_mod):
    repo = EngineRepository(str(clean_engine))
    repo.append_equity(1000.0, 8600.0)
    repo.append_equity(2000.0, 8612.5)
    repo.append_equity(3000.0, 8590.0)
    client = api_mod.app.test_client()
    resp = client.get("/api/engine/equity?limit=2")
    assert resp.status_code == 200
    pts = json.loads(resp.data)
    assert len(pts) == 2                              # newest window, oldest-first wire order
    assert [p["ts"] for p in pts] == [2000.0, 3000.0]
    assert pts[-1]["equity"] == 8590.0                # last point == latest equity
    resp = client.get("/api/engine/equity")
    assert resp.status_code == 200                     # default limit works
    assert len(json.loads(resp.data)) == 3
    resp = client.get("/api/engine/equity?limit=abc")
    assert resp.status_code == 400


def test_equity_daily_last_point_per_day(clean_engine, api_mod):
    repo = EngineRepository(str(clean_engine))
    now = time.time()
    repo.append_equity(now - 3 * 86400 - 3600, 8000.0)   # earlier same day → superseded below
    repo.append_equity(now - 3 * 86400 + 3600, 8100.0)   # last point of day-3 (unless day boundary crossed)
    repo.append_equity(now - 86400, 8150.0)
    repo.append_equity(now, 8200.0)
    repo.append_equity(now - 40 * 86400, 7000.0)          # outside the trailing window
    client = api_mod.app.test_client()
    resp = client.get("/api/engine/equity?daily=1&days=32")
    assert resp.status_code == 200
    pts = json.loads(resp.data)
    assert pts[-1]["equity"] == 8200.0                    # newest day's last point ships
    assert all(p["equity"] != 7000.0 for p in pts)        # 40d-old point excluded
    days = {time.strftime("%Y-%m-%d", time.gmtime(p["ts"])) for p in pts}
    assert len(days) == len(pts)                          # exactly one point per UTC day
    assert [p["ts"] for p in pts] == sorted(p["ts"] for p in pts)
    assert client.get("/api/engine/equity?daily=1&days=abc").status_code == 400
    assert client.get("/api/engine/equity?daily=1&days=999").status_code == 400


def test_engine_summary_light_shape_without_runtime(clean_engine, api_mod):
    """GET /api/engine/summary: scalars + counts, no runtime required."""
    from engine.state import get_state

    st = get_state()
    st.update_spot("BTC", {"price": 63000.0, "ts": 111.0})
    st.broker_update(deposited=8600.0, cash=8500.0, realized_pnl=-50.0,
                     unrealized_pnl=10.0, equity=8510.0,
                     fills=[{"id": 1}], positions={"w|UP": {}})
    client = api_mod.app.test_client()
    resp = client.get("/api/engine/summary")
    assert resp.status_code == 200
    body = json.loads(resp.data)
    assert body["ok"] is True and body["running"] is False
    assert body["broker"]["equity"] == 8510.0
    assert body["broker"]["cash"] == 8500.0
    # scalars only: heavy sections never ride along
    assert "fills" not in body["broker"] and "positions" not in body["broker"]
    assert body["spots"]["BTC"]["price"] == 63000.0
    assert body["windows"] == 0 and body["active_windows"] == 0
    assert "ts" in body  # stamped like the other engine endpoints


def test_tape_newest_first_with_limit(clean_engine, api_mod):
    tape = TapeLog()
    base = time.time() - 10
    for i in range(5):
        tape.append({"kind": "INFO", "text": f"evt-{i}", "ts": base + i})
    client = api_mod.app.test_client()
    resp = client.get("/api/engine/tape?limit=3")
    assert resp.status_code == 200
    events = json.loads(resp.data)
    assert len(events) == 3
    texts = [e["text"] for e in events]
    assert texts == ["evt-4", "evt-3", "evt-2"]        # newest-first
    resp = client.get("/api/engine/tape?limit=50")
    events = json.loads(resp.data)
    assert len(events) == 5                            # fewer than limit: all
    resp = client.get("/api/engine/tape")
    assert resp.status_code == 200                     # default limit works


def test_orders_filter_by_status(clean_engine, api_mod):
    _seed_db_rows(clean_engine)
    client = api_mod.app.test_client()
    resp = client.get("/api/engine/orders?status=OPEN")
    assert resp.status_code == 200
    orders = json.loads(resp.data)
    assert len(orders) == 1
    o = orders[0]
    assert o["id"] == "o-seed-1"
    assert o["status"] == "OPEN"
    for key in ("id", "window_id", "side", "price_cents", "size", "kind"):
        assert key in o, key
    assert o["kind"] in ("MAKER", "TAKER", "HEDGE", "TRIM", "MINT")

    resp = client.get("/api/engine/orders")
    assert resp.status_code == 200
    all_orders = json.loads(resp.data)
    assert {o["id"] for o in all_orders} == {"o-seed-1", "o-seed-2",
                                             "o-seed-3"}
    assert {o["status"] for o in all_orders} == {"OPEN", "FILLED",
                                                 "CANCELLED"}


def test_fills_well_formed(clean_engine, api_mod):
    _seed_db_rows(clean_engine)
    client = api_mod.app.test_client()
    resp = client.get("/api/engine/fills?limit=1")
    assert resp.status_code == 200
    fills = json.loads(resp.data)
    assert len(fills) == 1                             # newest-first limit
    f = fills[0]
    for key in ("window_id", "side", "price_cents", "size", "fee_usd",
                "gas_usd", "liquidity", "ts", "kind", "token_id"):
        assert key in f, key
    resp = client.get("/api/engine/fills")
    fills = json.loads(resp.data)
    assert len(fills) == 2
    for f in fills:
        assert 1 <= f["price_cents"] <= 99
        assert f["size"] >= 5
        assert f["fee_usd"] >= 0.0
        assert f["gas_usd"] >= 0.0
        assert f["liquidity"] in ("MAKER", "TAKER")
        assert isinstance(f["ts"], (int, float))
    from engine.storage import EngineRepository
    EngineRepository(str(clean_engine)).record_fill({
        "order_id": "o-float", "window_id": "w1", "side": "BUY",
        "price_cents": 51.2, "size": 5, "fee_usd": 0.0,
        "gas_usd": 0.0, "liquidity": "TAKER", "ts": time.time() + 1})
    newest = json.loads(client.get("/api/engine/fills?limit=1").data)[0]
    assert newest["price_cents"] == pytest.approx(51.2)


def test_positions_well_formed(clean_engine, api_mod):
    _seed_db_rows(clean_engine)
    client = api_mod.app.test_client()
    resp = client.get("/api/engine/positions")
    assert resp.status_code == 200
    positions = json.loads(resp.data)
    assert len(positions) == 1
    p = positions[0]
    for key in ("window_id", "side", "shares", "avg_price_cents",
                "cost_basis_usd", "mark_mid_cents"):
        assert key in p, key
    assert p["side"] == "UP" and p["shares"] == 25
    assert p["avg_price_cents"] == 48.0
    # no runtime booted in this fixture: marks degrade to None, never fail
    assert p["mark_mid_cents"] is None


def test_telemetry_numeric_fields(clean_engine, api_mod):
    rt = make_runtime(clean_engine)
    try:
        rt.start()
        assert wait_until(lambda: rt.is_running and rt.started_at)
        _seed_db_rows(clean_engine)
        client = api_mod.app.test_client()
        resp = client.get("/api/engine/telemetry")
        assert resp.status_code == 200
        body = json.loads(resp.data)
        for key in ("median_size", "avg_size", "vwap_sum", "deposits",
                    "volume", "fill_count"):
            assert key in body, key
            assert isinstance(body[key], (int, float)), key
        assert body["deposits"] >= 8600.0              # fresh-boot seed
        assert body["fill_count"] == 2                 # from seeded fills
        assert body["vwap_sum"] == pytest.approx(
            (10 * 55 + 5 * 40) / 100.0)
    finally:
        rt.stop()


# ---------------------------------------------------------------------------
# error contracts (VAL-API-013 / VAL-API-014)
# ---------------------------------------------------------------------------

def test_unknown_engine_route_json_404(clean_engine, api_mod):
    client = api_mod.app.test_client()
    resp = client.get("/api/engine/nonexistent")
    assert resp.status_code == 404
    assert resp.content_type.startswith("application/json")
    body = json.loads(resp.data)                       # parseable, no HTML
    assert "error" in body
    resp = client.get("/api/also-bogus")
    assert resp.status_code == 404
    assert resp.content_type.startswith("application/json")


def test_malformed_params_never_500(clean_engine, api_mod):
    _seed_db_rows(clean_engine)
    client = api_mod.app.test_client()
    cases = [
        ("/api/engine/tape?limit=abc", (400,)),
        ("/api/engine/tape?limit=", (400,)),
        ("/api/engine/fills?limit=-5", (400,)),
        ("/api/engine/fills?limit=999999999", (200,)),   # clamped
        ("/api/engine/orders?status=GARBAGE", (400,)),
        ("/api/engine/tape?limit=1e400", (400,)),
    ]
    for url, expected in cases:
        resp = client.get(url)
        assert resp.status_code in expected, (url, resp.status_code,
                                              resp.data[:120])
        assert resp.status_code != 500, url
        json.loads(resp.data)                          # always parseable JSON
    # clamped huge limit returns valid data
    resp = client.get("/api/engine/fills?limit=999999999")
    assert resp.status_code == 200
    assert len(json.loads(resp.data)) == 2             # clamped to available


# ---------------------------------------------------------------------------
# debug hooks (VAL-API-015)
# ---------------------------------------------------------------------------

DEBUG_BODY_CASES = (
    ("/api/engine/debug/kill-poller", {"target": "spot"}),
    ("/api/engine/debug/revive-poller", {"target": "spot"}),
    ("/api/engine/debug/set-config", {"key": "EDGE_THRESHOLD_CENTS",
                                      "value": 7}),
)


def test_debug_gated_when_env_unset(clean_engine, api_mod, monkeypatch):
    monkeypatch.setattr(config, "ENGINE_DEBUG", False)
    client = api_mod.app.test_client()
    for url, payload in DEBUG_BODY_CASES:
        resp = client.post(url, data=json.dumps(payload),
                           content_type="application/json")
        assert resp.status_code in (403, 404), (url, resp.status_code)
        assert resp.content_type.startswith("application/json")


def test_debug_reset_never_exists(clean_engine, api_mod, monkeypatch):
    monkeypatch.setattr(config, "ENGINE_DEBUG", True)
    client = api_mod.app.test_client()
    resp = client.post("/api/engine/debug/reset")
    assert resp.status_code in (403, 404)
    assert resp.content_type.startswith("application/json")


def test_debug_set_config_roundtrip(clean_engine, api_mod, monkeypatch):
    monkeypatch.setattr(config, "ENGINE_DEBUG", True)
    client = api_mod.app.test_client()
    url = "/api/engine/debug/set-config"
    original = config.ENGINE_EDGE_THRESHOLD_CENTS
    try:
        resp = client.post(url, data=json.dumps(
            {"key": "ENGINE_EDGE_THRESHOLD_CENTS", "value": 9}),
            content_type="application/json")
        assert resp.status_code == 200
        body = json.loads(resp.data)
        assert body["ok"] is True
        assert body["key"] == "ENGINE_EDGE_THRESHOLD_CENTS"
        assert body["value"] == 9                      # echo visible
        assert config.ENGINE_EDGE_THRESHOLD_CENTS == 9  # effect visible
        # bare alias form works too
        resp = client.post(url, data=json.dumps(
            {"key": "REQUOTE_CENTS", "value": 4}),
            content_type="application/json")
        assert resp.status_code == 200
        assert config.ENGINE_REQUOTE_CENTS == 4
        # undocumented key → 400
        resp = client.post(url, data=json.dumps(
            {"key": "NOT_A_REAL_KEY", "value": 1}),
            content_type="application/json")
        assert resp.status_code == 400
        # malformed bodies → 400
        for bad in ('{"nope": 1}', 'not-json'):
            resp = client.post(url, data=bad,
                               content_type="application/json")
            assert resp.status_code == 400
        resp = client.post(url, data=json.dumps({"key": ""}),
                           content_type="application/json")
        assert resp.status_code == 400
    finally:
        config.set_value("ENGINE_EDGE_THRESHOLD_CENTS", original)
        config.set_value("ENGINE_REQUOTE_CENTS", 2)


def test_debug_kill_revive_poller_seams(clean_engine, api_mod, monkeypatch):
    monkeypatch.setattr(config, "ENGINE_DEBUG", True)
    rt = make_runtime(clean_engine)
    tc = None
    try:
        # register as THE process runtime exactly like api.start_engine_once
        from engine import appwiring as aw
        aw._RUNTIME = rt
        rt.start()
        assert wait_until(lambda: rt.is_running)
        client = api_mod.app.test_client()

        # spot: freezes the feed loop, snapshot flags loop_stopped
        resp = client.post("/api/engine/debug/kill-poller",
                           data=json.dumps({"target": "spot"}),
                           content_type="application/json")
        assert resp.status_code == 200
        assert json.loads(resp.data)["ok"] is True
        assert rt.spot_feed.loop_killed is True
        snap = rt.spot_feed.snapshot()
        if snap.get("BTC"):
            assert snap["BTC"]["loop_stopped"] is True
        resp = client.post("/api/engine/debug/revive-poller",
                           data=json.dumps({"target": "spot"}),
                           content_type="application/json")
        assert resp.status_code == 200
        assert rt.spot_feed.loop_killed is False

        # gamma: discovery loop parks (statuses/discoveries freeze)
        resp = client.post("/api/engine/debug/kill-poller",
                           data=json.dumps({"target": "gamma"}),
                           content_type="application/json")
        assert resp.status_code == 200
        assert rt.shortwindow.loop_killed is True
        resp = client.post("/api/engine/debug/revive-poller",
                           data=json.dumps({"target": "gamma"}),
                           content_type="application/json")
        assert resp.status_code == 200
        assert rt.shortwindow.loop_killed is False

        # clob: book refresh becomes a no-op while killed. Restore the REAL
        # fetch_books first (make_runtime faked it; the seam guard lives in
        # the real method).
        rt.clob_client.fetch_books = ClobClient.fetch_books.__get__(  # noqa: SLF001
            rt.clob_client)
        resp = client.post("/api/engine/debug/kill-poller",
                           data=json.dumps({"target": "clob"}),
                           content_type="application/json")
        assert resp.status_code == 200
        assert rt.clob_client.loop_killed is True
        assert rt.clob_client.fetch_books([UP_TOKEN]) == {}
        resp = client.post("/api/engine/debug/revive-poller",
                           data=json.dumps({"target": "clob"}),
                           content_type="application/json")
        assert resp.status_code == 200
        assert rt.clob_client.loop_killed is False

        # bogus target → 400
        resp = client.post("/api/engine/debug/kill-poller",
                           data=json.dumps({"target": "wat"}),
                           content_type="application/json")
        assert resp.status_code == 400

        # telemetry exposes the seam states
        body = json.loads(client.get("/api/engine/telemetry").data)
        assert set(body["pollers"]) == {"spot", "gamma", "clob"}
    finally:
        try:
            from engine import appwiring as aw
            aw.reset_runtime_for_tests()
        except Exception:
            pass


def test_debug_requires_json_body(clean_engine, api_mod, monkeypatch):
    monkeypatch.setattr(config, "ENGINE_DEBUG", True)
    client = api_mod.app.test_client()
    resp = client.post("/api/engine/debug/kill-poller", data="")
    assert resp.status_code == 400
    resp = client.post("/api/engine/debug/revive-poller",
                       data=json.dumps({}),
                       content_type="application/json")
    assert resp.status_code == 400


# ---------------------------------------------------------------------------
# Socket.IO streaming (VAL-API-009 / VAL-API-010)
# ---------------------------------------------------------------------------

def _recv_names(tc, namespace="/terminal"):
    return [msg["name"] for msg in tc.get_received(namespace=namespace)]


def test_socketio_state_tick_cadence(clean_engine, api_mod):
    rt = make_runtime(clean_engine)
    tc = None
    try:
        # register as THE process runtime BEFORE wiring the bridge, exactly
        # like api.start_engine_once() does for the real app boot.
        from engine import appwiring as aw
        aw._RUNTIME = rt
        rt.start()
        api_mod.wire_broadcaster_for_tests()
        tc = api_mod.socketio.test_client(api_mod.app,
                                          namespace="/terminal")
        assert tc.is_connected(namespace="/terminal")
        deadline = time.monotonic() + 12.0
        ticks = []
        while time.monotonic() < deadline and len(ticks) < 3:
            for msg in tc.get_received(namespace="/terminal"):
                if msg["name"] == "state_tick":
                    args = msg["args"]
                    payload = args[0] if args else {}
                    ticks.append(payload)
        assert len(ticks) >= 2, "expected ~1Hz state_tick within 12s"
        stamps = [t["ts"] for t in ticks]
        assert stamps == sorted(stamps)                # strictly increasing
        assert len(set(stamps)) == len(stamps)
        payload = ticks[-1]
        for key in ("windows", "spots", "fair_values", "broker", "risk",
                    "latency"):
            assert key in payload, key
    finally:
        try:
            if tc is not None:
                tc.disconnect(namespace="/terminal")
        except Exception:
            pass
        rt.stop()


def test_socketio_event_driven_emissions(clean_engine, api_mod):
    rt = make_runtime(clean_engine)
    tc = None
    try:
        # register as THE process runtime BEFORE wiring the bridge
        from engine import appwiring as aw
        aw._RUNTIME = rt
        rt.start()
        api_mod.wire_broadcaster_for_tests()
        tc = api_mod.socketio.test_client(api_mod.app,
                                          namespace="/terminal")

        def fresh_events():
            """Drain the socket queue and return received event names."""
            return [m["name"] for m in tc.get_received(namespace="/terminal")]

        bc = rt.broadcaster

        tape = TapeLog()
        tape.append({"kind": "INFO", "text": "hello-tape",
                     "ts": time.time()})
        bc.emit_events_once()
        assert wait_until(lambda: "tape_event" in fresh_events())

        tape.append({"kind": "FILL", "symbol": "BTC-5M",
                     "window_id": "btc-updown-5m-1787361000",
                     "text": "TAKER BUY 5@50¢ fee=$0.02",
                     "meta": {}, "ts": time.time()})
        bc.emit_events_once()

        def got_fill():
            names = fresh_events()
            return "tape_event" in names and "fill_event" in names

        assert wait_until(got_fill)

        # lifecycle transition: register baseline then flip status
        st = get_state()
        st.upsert_window({"id": "btc-updown-5m-1787361000", "asset": "BTC",
                          "timeframe": "5m", "window_start": NOW,
                          "window_end": NOW + 300, "status": "ACTIVE"})
        bc.emit_events_once()                          # baseline poll
        time.sleep(0.2)
        fresh_events()
        st.upsert_window({"id": "btc-updown-5m-1787361000", "status":
                          "EXPIRING"})
        bc.emit_events_once()

        msgs = []
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not msgs:
            msgs = [m for m in tc.get_received(namespace="/terminal")
                    if m["name"] == "lifecycle_event"]
            if not msgs:
                time.sleep(0.05)
        assert msgs, "expected lifecycle_event on status transition"
        payload = msgs[0]["args"][0]
        assert payload["from"] == "ACTIVE" and payload["to"] == "EXPIRING"
    finally:
        try:
            if tc is not None:
                tc.disconnect(namespace="/terminal")
        except Exception:
            pass
        rt.stop()


# ---------------------------------------------------------------------------
# concurrency smoke (VAL-API-016)
# ---------------------------------------------------------------------------

def test_parallel_state_requests_all_200(clean_engine, api_mod):
    rt = make_runtime(clean_engine)
    try:
        rt.start()
        assert wait_until(lambda: rt.is_running)

        def hit(_):
            client = api_mod.app.test_client()
            resp = client.get("/api/engine/state")
            ok = resp.status_code == 200
            body = json.loads(resp.data) if ok else None
            return ok and isinstance(body, dict) and "windows" in body

        with ThreadPoolExecutor(max_workers=20) as pool:
            results = list(pool.map(hit, range(20)))
        assert all(results), results
    finally:
        rt.stop()


# ---------------------------------------------------------------------------
# boot determinism
# ---------------------------------------------------------------------------

def test_main_boots_engine_and_disables_reloader(api_mod):
    src = (Path(__file__).resolve().parents[1] / "api.py").read_text()
    main_block = src[src.index("if __name__ == '__main__':"):]
    assert "use_reloader=False" in main_block
    assert "start_engine_once()" in main_block
    assert "socketio.run(" in main_block               # ws-capable serving
