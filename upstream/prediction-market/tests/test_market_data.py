"""TDD tests for the market_data layer (feature market-data-shortwindow-clob-spot).

Covers architecture §2.1 contracts:
- polymarket_fetcher/shortwindow.py — ShortWindowSource: slug probe
  ``{asset}-updown-{tf}-{epoch}``, tag_id=21 sweep fallback with prefix
  filtering, JSON-string-encoded field parsing ([Up, Down] token order),
  bestBid/bestAsk ×100 cents, strike extraction, ContractWindow lifecycle
  CREATED/ACTIVE/EXPIRING(<30s)/SETTLED, ≤2 s cadence (500 ms in final 30 s),
  dedup across discovery paths (unique ids).
- polymarket_fetcher/clobclient.py — ClobClient: POST /books batch preferred,
  ascending-bids / descending-asks parsing, best bid/ask/mid, depth imbalance.
- polymarket_fetcher/spotfeed.py — SpotFeed: Coinbase REST primary 1–2 s,
  Binance failover after persistent primary failure, source/staleness
  tracking, rolling ≥10 min deque of (ts, price).

All tests are network-free: a FakeHTTP object is injected in place of the real
requests-based transport.
"""

import threading
import time
from collections import deque

import pytest


# ---------------------------------------------------------------------------
# fakes / builders
# ---------------------------------------------------------------------------

class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload = payload
        self.status_code = status

    def json(self):
        return self.payload

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.exceptions.HTTPError(f"{self.status_code}",
                                                response=self)


class FakeHTTP:
    """Records (method, url) calls; resolves payloads by substring match."""

    def __init__(self):
        self.calls = []
        self.routes = []  # list of (substring, payload_or_exc)
        self.lock = threading.Lock()

    def add(self, substring, payload):
        self.routes.append((substring, payload))

    def get(self, url, **kw):
        with self.lock:
            self.calls.append(("GET", url))
        for sub, payload in self.routes:
            if sub in url:
                if isinstance(payload, Exception):
                    raise payload
                return FakeResponse(payload)
        raise AssertionError(f"no route for GET {url}")

    def post(self, url, json=None, **kw):
        with self.lock:
            self.calls.append(("POST", url, json))
        for sub, payload in self.routes:
            if sub in url:
                if isinstance(payload, Exception):
                    raise payload
                return FakeResponse(payload)
        raise AssertionError(f"no route for POST {url}")


UP_TOKEN = "1111111111111111111111111111111111111111111111111111111111111111"
DOWN_TOKEN = "2222222222222222222222222222222222222222222222222222222222222222"

#: Realistic window-start epoch (2026-08-22T02:15:00Z grid-aligned) used by
#: fixtures so parsed epochs pass the implausible-epoch plausibility guard.
EPOCH0 = 1787359200


def plausible_epoch(tf=300, offset_windows=0):
    """A real-looking epoch near the fixture reference, on the tf grid."""
    return EPOCH0 + int(tf) * int(offset_windows)


def gamma_market(slug="btc-updown-5m-1787360100", start=1787360100, tf=300,
                 best_bid=0.48, best_ask=0.51, desc="", tokens=(UP_TOKEN, DOWN_TOKEN)):
    """Gamma event payload shaped like the verified live responses."""
    return {
        "id": "883320",
        "slug": slug,
        "title": "Bitcoin Up or Down",
        "markets": [{
            "id": "3755010",
            "question": "Bitcoin Up or Down",
            "slug": slug,
            "conditionId": "0xabc",
            "eventStartTime": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(start)),
            "endDate": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(start + tf)),
            "outcomes": '["Up", "Down"]',
            "outcomePrices": '["0.505", "0.495"]',
            "clobTokenIds": f'["{tokens[0]}", "{tokens[1]}"]',
            "bestBid": best_bid,
            "bestAsk": best_ask,
            "lastTradePrice": 0.51,
            "orderPriceMinTickSize": 0.01,
            "orderMinSize": 5,
            "feeType": "crypto_fees_v2",
            "description": desc,
            "acceptingOrders": True,
            "cryptoMarketConfig": {"id": "btc-5m-twap-60", "asset": "btc",
                                   "duration": "5m", "twapEnabled": True,
                                   "twapLookbackSeconds": 60},
        }],
    }


def gamma_sweep_row(slug, start, tf=300):
    """Flat gamma market row as returned by /markets sweep."""
    return {
        "id": "9" + str(start % 100000),
        "slug": slug,
        "question": "q " + slug,
        "conditionId": "0xsweep",
        "eventStartTime": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(start)),
        "endDate": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(start + tf)),
        "outcomes": '["Up", "Down"]',
        "outcomePrices": '["0.52", "0.48"]',
        "clobTokenIds": f'["{UP_TOKEN}", "{DOWN_TOKEN}"]',
        "bestBid": 0.49,
        "bestAsk": 0.53,
        "orderPriceMinTickSize": 0.01,
        "orderMinSize": 5,
        "description": "",
        "cryptoMarketConfig": {"twapLookbackSeconds": 60},
    }


@pytest.fixture()
def state():
    from engine.state import EngineState
    return EngineState()


# ---------------------------------------------------------------------------
# shortwindow — slug math & strike extraction (pure functions)
# ---------------------------------------------------------------------------

class TestSlugMath:
    def test_window_epoch_aligns_to_boundary(self):
        from polymarket_fetcher.shortwindow import window_epoch

        assert window_epoch(1787360265, 300) == 1787360100
        assert window_epoch(1787360100, 300) == 1787360100
        assert window_epoch(1787365745, 900) == 1787364900
        assert window_epoch(1787360101, 900) == 1787359500

    def test_current_slug_format(self):
        from polymarket_fetcher.shortwindow import current_slug

        assert current_slug("btc", "5m", 1787360265) == "btc-updown-5m-1787360100"
        assert current_slug("eth", "15m", 1787360265) == "eth-updown-15m-1787359500"

    def test_probe_epochs_include_previous_window(self):
        from polymarket_fetcher.shortwindow import probe_epochs

        eps = probe_epochs(300, now=1787360100)
        assert eps == [1787360100, 1787359800]


class TestStrikeExtraction:
    def test_strike_parsed_from_description(self):
        from polymarket_fetcher.shortwindow import extract_strike

        assert extract_strike('resolves Up if TWAP >= $63,000 at close') == 63000.0
        assert extract_strike('strike price of $2,518.45 per ETH') == 2518.45

    def test_no_strike_returns_none(self):
        from polymarket_fetcher.shortwindow import extract_strike

        assert extract_strike("TWAP greater than or equal to the price at "
                              "the beginning of that range.") is None
        assert extract_strike("") is None
        assert extract_strike(None) is None


# ---------------------------------------------------------------------------
# shortwindow — gamma market parsing
# ---------------------------------------------------------------------------

class TestParseGammaMarket:
    def test_parses_full_contract_window(self):
        from polymarket_fetcher.shortwindow import parse_gamma_market

        ev = gamma_market(desc="Up if TWAP >= $77,000")
        w = parse_gamma_market(ev["markets"][0], fetched_at=1787360100 + 60)
        assert w is not None
        assert w.id == "btc-updown-5m-1787360100"
        assert w.asset == "BTC"
        assert w.timeframe == "5m"
        assert w.window_start == 1787360100
        assert w.window_end == 1787360400
        assert w.up_token == UP_TOKEN
        assert w.down_token == DOWN_TOKEN
        assert w.best_bid_cents == 48
        assert w.best_ask_cents == 51
        assert w.tick_size_cents == 1
        assert w.order_min_size == 5
        assert w.condition_id == "0xabc"
        assert w.strike == 77000.0
        assert w.twap_lookback_seconds == 60
        assert w.status == "ACTIVE"

    def test_token_order_up_down_from_json_strings(self):
        from polymarket_fetcher.shortwindow import parse_gamma_market

        w = parse_gamma_market(gamma_market()["markets"][0],
                               fetched_at=1787360100 + 10)
        assert w.up_token == UP_TOKEN and w.down_token == DOWN_TOKEN

    def test_expiring_status_within_final_30s(self):
        from polymarket_fetcher.shortwindow import parse_gamma_market

        w = parse_gamma_market(gamma_market()["markets"][0],
                               fetched_at=1787360400 - 29)
        assert w.status == "EXPIRING"

    def test_created_status_before_window_start(self):
        from polymarket_fetcher.shortwindow import parse_gamma_market

        w = parse_gamma_market(gamma_market()["markets"][0],
                               fetched_at=1787360100 - 5)
        assert w.status == "CREATED"

    def test_missing_strike_is_none(self):
        from polymarket_fetcher.shortwindow import parse_gamma_market

        w = parse_gamma_market(gamma_market(desc="")[ "markets"][0],
                               fetched_at=1787360100 + 10)
        assert w.strike is None

    def test_malformed_encoded_fields_rejected(self):
        from polymarket_fetcher.shortwindow import parse_gamma_market

        m = gamma_market()["markets"][0]
        m["clobTokenIds"] = 'not-json'
        assert parse_gamma_market(m, fetched_at=1787360150) is None
        m2 = gamma_market()["markets"][0]
        m2["outcomePrices"] = None
        assert parse_gamma_market(m2, fetched_at=1787360150) is None

    def test_duration_matches_timeframe(self):
        from polymarket_fetcher.shortwindow import parse_gamma_market

        ev = gamma_market(slug="btc-updown-15m-1787359500", tf=900)
        w = parse_gamma_market(ev["markets"][0],
                               fetched_at=1787360100 + 10)
        assert w.timeframe == "15m"
        assert w.window_end - w.window_start == 900


class TestImplausibleEpochGuard:
    """Regression (flaky-kill9-test handoff): the tag sweep surfaced rows
    like ``btc-updown-5m-100`` — slug-grammar-valid but with an epoch far in
    the past (1970). Such windows were half-parsed into state, then failed
    feature computation every strategy tick ('features failed for
    btc-updown-5m-100' log noise). Malformed slugs must be dropped at parse
    time: an epoch whose window ended implausibly long ago (or lies in the
    far future) is rejected exactly like an off-grammar slug."""

    def test_epoch_100_rejected(self):
        from polymarket_fetcher.shortwindow import parse_gamma_market

        assert parse_gamma_market(
            gamma_market(slug="btc-updown-5m-100")["markets"][0],
            fetched_at=1787360100) is None

    def test_epoch_0_rejected(self):
        from polymarket_fetcher.shortwindow import parse_gamma_market

        assert parse_gamma_market(
            gamma_sweep_row("eth-updown-15m-0", 0, tf=900),
            fetched_at=1787360100) is None

    def test_recent_past_window_still_accepted(self):
        from polymarket_fetcher.shortwindow import parse_gamma_market

        # previous 5m window relative to fetched_at → within the guard
        start = plausible_epoch(300)
        w = parse_gamma_market(
            gamma_market(slug=f"btc-updown-5m-{start}",
                         start=start)["markets"][0],
            fetched_at=start + 310)
        assert w is not None and w.window_start == start

    def test_current_window_accepted(self):
        from polymarket_fetcher.shortwindow import parse_gamma_market

        start = plausible_epoch(900)
        w = parse_gamma_market(
            gamma_market(slug=f"eth-updown-15m-{start}", start=start,
                         tf=900)["markets"][0],
            fetched_at=start + 60)
        assert w is not None and w.timeframe == "15m"

    def test_far_future_epoch_rejected(self):
        from polymarket_fetcher.shortwindow import parse_gamma_market

        future = 1787360100 + 400 * 86400 * 365      # ~400 years ahead
        assert parse_gamma_market(
            gamma_market(slug=f"btc-updown-5m-{future}",
                         start=future)["markets"][0],
            fetched_at=1787360100) is None

    def test_guard_boundary_one_year_old_window_kept(self):
        from polymarket_fetcher.shortwindow import parse_gamma_market

        # ~1 year old: inside MAX_EPOCH_AGE_S (365 d), still parses.
        start = 1787360100 - 365 * 86400 + 120
        w = parse_gamma_market(
            gamma_market(slug=f"btc-updown-5m-{start}",
                         start=start)["markets"][0],
            fetched_at=1787360100)
        assert w is not None

    def test_guard_boundary_just_beyond_one_year_dropped(self):
        from polymarket_fetcher.shortwindow import parse_gamma_market

        start = 1787360100 - 366 * 86400
        assert parse_gamma_market(
            gamma_market(slug=f"btc-updown-5m-{start}",
                         start=start)["markets"][0],
            fetched_at=1787360100) is None


# ---------------------------------------------------------------------------
# shortwindow — dedup across discovery paths
# ---------------------------------------------------------------------------

class TestDiscoveryDedup:
    def test_same_window_via_both_paths_single_entry(self, state):
        from polymarket_fetcher.shortwindow import ShortWindowSource

        http = FakeHTTP()
        src = ShortWindowSource(state=state, http=http)
        slug = "btc-updown-5m-1787360100"
        event = gamma_market(slug=slug)
        row = gamma_sweep_row(slug, 1787360100)
        # path 1: slug probe
        src._absorb_gamma_market(event["markets"][0])
        # path 2: sweep row for the same window
        src._absorb_gamma_market(row)
        snap = src.windows_snapshot()
        assert len(snap) == 1
        assert slug in snap

    def test_unique_ids_across_paths_and_assets(self, state):
        from polymarket_fetcher.shortwindow import ShortWindowSource

        src = ShortWindowSource(state=state, http=FakeHTTP())
        start5 = plausible_epoch(300)
        src._absorb_gamma_market(
            gamma_market(slug=f"btc-updown-5m-{start5}", start=start5)["markets"][0])
        src._absorb_gamma_market(
            gamma_market(slug=f"eth-updown-5m-{start5}", start=start5)["markets"][0])
        start15 = plausible_epoch(900)
        src._absorb_gamma_market(
            gamma_sweep_row(f"btc-updown-15m-{start15}", start15, tf=900))
        ids = list(src.windows_snapshot().keys())
        assert len(ids) == len(set(ids)) == 3

    def test_state_mirror_deduplicated(self, state):
        from polymarket_fetcher.shortwindow import ShortWindowSource

        src = ShortWindowSource(state=state, http=FakeHTTP())
        slug = "btc-updown-5m-1787360100"
        src._absorb_gamma_market(gamma_market(slug=slug)["markets"][0])
        src._absorb_gamma_market(gamma_market(slug=slug)["markets"][0])
        assert len(state.windows_snapshot()) == 1


# ---------------------------------------------------------------------------
# shortwindow — sweep filtering
# ---------------------------------------------------------------------------

class TestSweepFiltering:
    def test_non_btc_eth_rows_filtered_out(self, state):
        from polymarket_fetcher.shortwindow import ShortWindowSource

        rows = [
            gamma_sweep_row("doge-updown-5m-100", 100),
            gamma_sweep_row("hype-updown-15m-0", 0, tf=900),
            gamma_sweep_row(f"btc-updown-5m-{plausible_epoch(300)}",
                            plausible_epoch(300)),
            gamma_sweep_row("will-some-politics-market", 200),
            gamma_sweep_row(f"eth-updown-15m-{plausible_epoch(900)}",
                            plausible_epoch(900), tf=900),
        ]
        kept = [r for r in rows if ShortWindowSource.keep_sweep_row(r)]
        slugs = {r["slug"] for r in kept}
        assert slugs == {f"btc-updown-5m-{plausible_epoch(300)}",
                         f"eth-updown-15m-{plausible_epoch(900)}"}

    def test_poll_once_runs_probe_then_sweep_fallback(self, state):
        from polymarket_fetcher.shortwindow import ShortWindowSource

        now = 1787360130
        http = FakeHTTP()
        missing_slug = "eth-updown-5m-1787360100"
        http.add("/events?slug=btc-updown-5m-1787360100",
                 gamma_market(slug="btc-updown-5m-1787360100"))
        # eth probe returns empty (simulates probe miss)…
        for ep in (1787360100, 1787359800):
            http.add(f"/events?slug=eth-updown-5m-{ep}", [])
        http.add("/markets?", [gamma_sweep_row(missing_slug, 1787360100)])
        src = ShortWindowSource(state=state, http=http)
        src.poll_once(now=now)
        assert "btc-updown-5m-1787360100" in src.windows_snapshot()
        assert "eth-updown-5m-1787360100" in src.windows_snapshot()
        # both discovery transports were exercised
        assert any(c[0] == "GET" and "/events?slug=" in c[1] for c in http.calls)
        assert any(c[0] == "GET" and "/markets?" in c[1] for c in http.calls)


# ---------------------------------------------------------------------------
# shortwindow — lifecycle transitions & cadence
# ---------------------------------------------------------------------------

class TestLifecycleAndCadence:
    def _src_with_window(self, state, start, tf=300):
        from polymarket_fetcher.shortwindow import ShortWindowSource

        src = ShortWindowSource(state=state, http=FakeHTTP())
        src._absorb_gamma_market(
            gamma_market(slug=f"btc-updown-5m-{start}", start=start, tf=tf)["markets"][0])
        return src

    def test_status_progression_created_active_expiring(self, state):
        src = self._src_with_window(state, 1787360100)
        wid = "btc-updown-5m-1787360100"
        assert src.refresh_statuses(now=1787360090)[wid] == "CREATED"
        assert src.refresh_statuses(now=1787360100 + 5)[wid] == "ACTIVE"
        assert src.refresh_statuses(now=1787360400 - 20)[wid] == "EXPIRING"

    def test_settled_marking(self, state):
        src = self._src_with_window(state, 1787360100)
        wid = "btc-updown-5m-1787360100"
        src.set_window_settled(wid, "UP", now=1787360410)
        win = src.get_window(wid)
        assert win["status"] == "SETTLED"
        assert win["settled_outcome"] == "UP"
        mirrored = state.windows_snapshot()[wid]
        assert mirrored["status"] == "SETTLED"

    def test_next_poll_delay_fast_in_final_30s(self, state):
        src = self._src_with_window(state, 1787360100)
        slow = src.next_poll_delay(now=1787360200)
        fast = src.next_poll_delay(now=1787360390)
        assert 0 < slow <= 2.0
        assert fast <= 0.5

    def test_start_stop_worker_thread_discovers_windows(self, state):
        from polymarket_fetcher.shortwindow import ShortWindowSource

        http = FakeHTTP()
        http.add("/events?slug=", [])  # all probes miss
        start = plausible_epoch(300)
        http.add("/markets?", [gamma_sweep_row(f"btc-updown-5m-{start}", start)])
        src = ShortWindowSource(state=state, http=http, poll_interval=0.05)
        src.start()
        deadline = time.time() + 5
        while time.time() < deadline:
            if src.windows_snapshot():
                break
            time.sleep(0.05)
        try:
            assert f"btc-updown-5m-{start}" in src.windows_snapshot()
        finally:
            src.stop()
        assert not src.is_alive()


# ---------------------------------------------------------------------------
# clobclient
# ---------------------------------------------------------------------------

def book_payload(bids, asks, token=UP_TOKEN):
    """bids given ascending (best LAST), asks descending (best FIRST) — live shape."""
    return {
        "market": "0xabc",
        "asset_id": token,
        "timestamp": "1787360342489",
        "hash": "f4d7",
        "bids": [{"price": str(p), "size": str(s)} for p, s in bids],
        "asks": [{"price": str(p), "size": str(s)} for p, s in asks],
        "min_order_size": "5",
        "tick_size": "0.01",
        "neg_risk": False,
        "last_trade_price": "0.55",
    }


class TestClobClient:
    def test_parse_book_best_quotes_mid_imbalance(self):
        from polymarket_fetcher.clobclient import ClobClient

        raw = book_payload([(0.40, 100), (0.47, 200), (0.48, 300)],
                           [(0.52, 150), (0.51, 250), (0.50, 350)])
        b = ClobClient.parse_book(raw)
        # Wire prices are decimal probabilities; parse_book converts ONCE to
        # integer cents (scrutiny round-1 blocking fix).
        assert b["best_bid"] == 48
        assert b["best_ask"] == 50
        assert b["mid"] == 49
        # top-2 levels: bid depth 300+200=500, ask depth 350+250=600
        assert b["imbalance"] == pytest.approx((500 - 600) / 1100)
        assert b["bid_depth"] == pytest.approx(500)
        assert b["ask_depth"] == pytest.approx(600)
        assert b["best_bid"] <= b["mid"] <= b["best_ask"]

    def test_parse_book_empty_side_guards(self):
        from polymarket_fetcher.clobclient import ClobClient

        b = ClobClient.parse_book(book_payload([(0.90, 100)], []))
        assert b["best_ask"] is None
        assert b["mid"] is None
        assert b["ask_depth"] == 0.0
        assert b["imbalance"] == 1.0  # all depth on bid side

    def test_batch_books_preferred_single_post(self, state):
        from polymarket_fetcher.clobclient import ClobClient

        http = FakeHTTP()
        http.add("/books", [book_payload(token=UP_TOKEN, bids=[(0.48, 10)], asks=[(0.52, 10)]),
                            book_payload(token=DOWN_TOKEN, bids=[(0.46, 20)], asks=[(0.54, 20)])])
        c = ClobClient(state=state, http=http)
        out = c.fetch_books([UP_TOKEN, DOWN_TOKEN])
        assert len(out) == 2
        posts = [call for call in http.calls if call[0] == "POST"]
        assert len(posts) == 1  # batch endpoint used, one call
        assert posts[0][2] == [{"token_id": UP_TOKEN}, {"token_id": DOWN_TOKEN}]
        books = state.books_snapshot()
        assert books[UP_TOKEN]["best_bid"] == 48
        assert books[DOWN_TOKEN]["best_bid"] == 46
        assert out[UP_TOKEN]["received_ts"] == pytest.approx(time.time(), abs=5)
        assert books[DOWN_TOKEN]["received_ts"] == out[UP_TOKEN]["received_ts"]

    def test_price_history_parse(self):
        from polymarket_fetcher.clobclient import ClobClient

        http = FakeHTTP()
        http.add("/prices-history", {"history": [{"t": 1787356512, "p": 0.505},
                                                 {"t": 1787356575, "p": 0.61}]})
        c = ClobClient(http=http)
        pts = c.get_price_history(UP_TOKEN)
        assert pts == [(1787356512, 0.505), (1787356575, 0.61)]


class TestClobBookIntegerCents:
    """Regression (engine-core scrutiny round 1, blocking issue #1).

    CLOB wire prices are DECIMAL PROBABILITY strings ("0.99".."0.01").
    parse_book must convert ONCE, at the data layer, emitting INTEGER CENTS
    for best_bid/best_ask/mid and every depth level — consumers downstream
    (PaperBroker default quote provider, strategy, risk) then see true cents
    with no per-consumer x100 heuristics.
    """

    def test_quotes_mid_and_levels_are_integer_cents_live_shape(self):
        from polymarket_fetcher.clobclient import ClobClient

        # Live-shaped payload: stringly-typed decimal probabilities, bids
        # ascending (best last), asks descending (best first).
        raw = book_payload([(0.40, 100), (0.47, 200), (0.48, 300)],
                           [(0.52, 150), (0.51, 250), (0.50, 350)])
        b = ClobClient.parse_book(raw)
        assert b["best_bid"] == 48
        assert b["best_ask"] == 50
        assert b["mid"] == 49
        assert isinstance(b["best_bid"], int)
        assert isinstance(b["best_ask"], int)
        # depth levels converted too (nearest the touch)
        assert b["bids"][-1]["price"] == 48
        assert b["asks"][0]["price"] == 50
        assert all(isinstance(lvl["price"], int) for lvl in b["bids"])
        assert all(isinstance(lvl["price"], int) for lvl in b["asks"])
        assert all(1 <= lvl["price"] <= 99 for lvl in b["bids"] + b["asks"])

    def test_extreme_decimal_prices_round_to_true_cents(self):
        from polymarket_fetcher.clobclient import ClobClient

        raw = book_payload([(0.01, 10), (0.155, 20)],
                           [(0.995, 30), (0.99, 40)])
        b = ClobClient.parse_book(raw)
        assert b["best_bid"] == round(0.155 * 100)      # 16 (bankers → 16? no: 15.5 → 16)
        assert b["best_ask"] == 99                       # round(0.99*100)
        assert b["asks"][0]["price"] == 99
        # 0.995 rounds to 100¢ — off-tick, no executable quote → dropped
        assert len(b["asks"]) == 1
        assert b["bids"][0]["price"] == 1                # the 1¢ bid survives
        assert b["mid"] == (b["best_bid"] + b["best_ask"]) // 2

    def test_empty_side_still_none_after_conversion(self):
        from polymarket_fetcher.clobclient import ClobClient

        b = ClobClient.parse_book(book_payload([(0.90, 100)], []))
        assert b["best_bid"] == 90
        assert b["best_ask"] is None
        assert b["mid"] is None
        assert b["imbalance"] == 1.0

    def test_batch_books_state_mirror_is_integer_cents(self, state):
        from polymarket_fetcher.clobclient import ClobClient

        http = FakeHTTP()
        http.add("/books", [book_payload(token=UP_TOKEN,
                                         bids=[(0.48, 10)],
                                         asks=[(0.52, 10)]),
                            book_payload(token=DOWN_TOKEN,
                                         bids=[(0.46, 20)],
                                         asks=[(0.54, 20)])])
        c = ClobClient(state=state, http=http)
        c.fetch_books([UP_TOKEN, DOWN_TOKEN])
        books = state.books_snapshot()
        assert books[UP_TOKEN]["best_bid"] == 48
        assert books[UP_TOKEN]["best_ask"] == 52
        assert books[UP_TOKEN]["mid"] == 50
        assert books[DOWN_TOKEN]["best_bid"] == 46
        assert isinstance(books[DOWN_TOKEN]["mid"], int)

    def test_engine_books_integer_cents_for_live_shaped_payload(self, state):
        """End-to-end: EngineState.books hold integer cents after one live-
        shaped batch ingest through ClobClient."""
        from polymarket_fetcher.clobclient import ClobClient

        http = FakeHTTP()
        http.add("/books", [book_payload(token=UP_TOKEN,
                                         bids=[(0.01, 100), (0.44, 250)],
                                         asks=[(0.56, 300), (0.98, 120)]),
                            book_payload(token=DOWN_TOKEN,
                                         bids=[(0.42, 90), (0.43, 110)],
                                         asks=[(0.57, 130), (0.58, 140)])])
        ClobClient(state=state, http=http).fetch_books([UP_TOKEN, DOWN_TOKEN])
        for tok in (UP_TOKEN, DOWN_TOKEN):
            book = state.books_snapshot()[tok]
            for key in ("best_bid", "best_ask"):
                val = book[key]
                assert isinstance(val, int), (tok, key, val)
                assert 1 <= val <= 99, (tok, key, val)
            mid = book["mid"]
            assert mid is not None and isinstance(mid, int)
            for side in ("bids", "asks"):
                for lvl in book[side]:
                    assert isinstance(lvl["price"], int), (tok, side, lvl)


# ---------------------------------------------------------------------------
# spotfeed
# ---------------------------------------------------------------------------

COINBASE_URL = "products/BTC-USD/ticker"


class TestSpotFeed:
    def _feed(self, state, http, **kw):
        from polymarket_fetcher.spotfeed import SpotFeed

        return SpotFeed(state=state, http=http, poll_interval=0.05, **kw)

    def test_coinbase_tick_recorded_with_source_and_ts(self, state):
        http = FakeHTTP()
        http.add(COINBASE_URL, {"price": "78379.84", "bid": "78379.83",
                                "ask": "78379.84",
                                "time": "2026-08-22T02:30:12.57Z"})
        feed = self._feed(state, http)
        tick = feed.poll_once("BTC", now=1787365812.0)
        assert tick["source"] == "coinbase"
        assert tick["price"] == pytest.approx(78379.84)
        snap = feed.snapshot()["BTC"]
        assert snap["price"] == pytest.approx(78379.84)
        assert snap["stale"] is False
        hist = feed.history_snapshot("BTC")
        assert hist[-1] == (1787365812.0, pytest.approx(78379.84))

    def test_binance_failover_on_persistent_primary_failure(self, state):
        import requests

        http = FakeHTTP()
        http.add(COINBASE_URL, requests.exceptions.ConnectionError("coinbase down"))
        http.add("binance.com", {"symbol": "BTCUSDT", "price": "78412.00"})
        feed = self._feed(state, http, failover_after=3)
        # first two polls: primary still trying (failover threshold not reached)
        t1 = feed.poll_once("BTC", now=1000.0)
        t2 = feed.poll_once("BTC", now=1001.0)
        assert feed.primary_healthy is True
        # third consecutive failure trips failover to Binance
        t3 = feed.poll_once("BTC", now=1002.0)
        assert t3 is not None and t3["source"] == "binance"
        assert t3["price"] == pytest.approx(78412.00)
        assert feed.primary_healthy is False
        # stays on Binance while primary remains down
        t4 = feed.poll_once("BTC", now=1003.0)
        assert t4["source"] == "binance"

    def test_recovery_back_to_primary(self, state):
        import requests

        http = FakeHTTP()
        http.add(COINBASE_URL, requests.exceptions.ConnectionError("down"))
        http.add("binance.com", {"symbol": "BTCUSDT", "price": "78412.00"})
        feed = self._feed(state, http, failover_after=1)
        assert feed.poll_once("BTC", now=1000.0)["source"] == "binance"
        # primary comes back
        http.routes[0] = (COINBASE_URL, {"price": "78380.00", "time": "2026-08-22T02:30:12Z"})
        t = feed.poll_once("BTC", now=1005.0)
        assert t["source"] == "coinbase"
        assert feed.primary_healthy is True

    def test_staleness_flag_when_ticks_stop(self, state):
        http = FakeHTTP()
        http.add(COINBASE_URL, {"price": "78379.84", "time": "2026-08-22T02:30:12Z"})
        feed = self._feed(state, http, stale_after=5.0)
        feed.poll_once("BTC", now=1000.0)
        assert feed.is_stale("BTC", now=1002.0) is False
        assert feed.is_stale("BTC", now=1006.0) is True
        snap = feed.snapshot()["BTC"]
        assert feed.is_stale("BTC", now=1006.0)
        assert "stale" in snap

    def test_rolling_history_keeps_at_least_10_minutes(self, state):
        http = FakeHTTP()
        http.add(COINBASE_URL, {"price": "78000.00", "time": "2026-08-22T02:30:12Z"})
        feed = self._feed(state, http)
        # simulate 12 minutes of 1-minute ticks through the recording seam
        base = 1787360000
        for i in range(13):
            feed.record_tick("BTC", 78000.0 + i, base + i * 60, "coinbase")
        hist = feed.history_snapshot("BTC")
        # Retention covers the longest tradable window (15 m) + TWAP/margin.
        from polymarket_fetcher.spotfeed import HISTORY_RETENTION_S
        assert HISTORY_RETENTION_S >= 15 * 60 + 60
        assert hist[0][0] >= base + 12 * 60 - HISTORY_RETENTION_S
        assert len(hist) >= 10  # still well over 10 minutes of samples
        assert hist[-1][0] == base + 12 * 60

    def test_twap_over_lookback(self, state):
        http = FakeHTTP()
        http.add(COINBASE_URL, {"price": "78000.00", "time": "2026-08-22T02:30:12Z"})
        feed = self._feed(state, http)
        base = 1787360000
        for i, p in enumerate((100.0, 200.0)):
            feed.record_tick("BTC", p, base + i * 10, "coinbase")
        # window covering only the second tick
        assert feed.twap("BTC", lookback_s=15, now=base + 25) == pytest.approx(200.0)
        # window covering both → simple mean approximation
        assert feed.twap("BTC", lookback_s=30, now=base + 25) == pytest.approx(150.0)
        assert feed.twap("BTC", lookback_s=30, now=base + 99999) is None

    def test_kill_and_revive_poller_seam(self, state):
        http = FakeHTTP()
        http.add(COINBASE_URL, {"price": "78379.84", "time": "2026-08-22T02:30:12Z"})
        feed = self._feed(state, http)
        feed.start()
        deadline = time.time() + 5
        while time.time() < deadline and not feed.snapshot().get("BTC"):
            time.sleep(0.05)
        assert feed.snapshot().get("BTC"), "worker never produced a first tick"
        feed.kill_loop()          # sanctioned debug seam (kill-poller target=spot)
        assert feed.loop_killed is True
        assert feed.snapshot()["BTC"]["loop_stopped"] is True
        ts_before = feed.snapshot()["BTC"]["ts"]
        time.sleep(0.2)
        assert feed.snapshot()["BTC"]["ts"] == ts_before  # frozen while killed
        feed.revive_loop()
        deadline = time.time() + 5
        while time.time() < deadline:
            if feed.snapshot()["BTC"]["ts"] != ts_before:
                break
            time.sleep(0.05)
        assert feed.snapshot()["BTC"]["ts"] != ts_before  # advancing again
        feed.stop()

    def test_spot_plausibility_ballpark_check(self, state):
        from polymarket_fetcher.spotfeed import SpotFeed

        assert SpotFeed.price_in_ballpark("BTC", 78000.0) is True
        assert SpotFeed.price_in_ballpark("BTC", 10.0) is False
        assert SpotFeed.price_in_ballpark("ETH", 2500.0) is True
        assert SpotFeed.price_in_ballpark("ETH", 90000.0) is False
