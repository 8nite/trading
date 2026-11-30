"""TDD spec for engine/settlement.py SettlementWorker (architecture §2.2,
VAL-ENG-014 / VAL-ENG-015 / VAL-ENG-023 / VAL-ENG-025).

Pinned contracts:

* scanning     — every ACTIVE/EXPIRING window whose ``window_end`` is past is
                 a settlement candidate on each scan; CREATED (not yet open)
                 and SETTLED windows are never touched; scans are idempotent
                 (a settled window never settles twice);
* winner logic — TWAP of cached spot ticks over the window's
                 ``twap_lookback_seconds`` (fallback 60 s) vs ``strike``:
                 twap ≥ strike → UP wins, else DOWN wins; synthetic ticks are
                 injected through the SpotFeed record seam so math stays
                 deterministic;
* credits      — winning side shares credit exactly $1.00/share into cash and
                 realized PnL; losing side expires worthless ($0); positions
                 for the window are consumed by settlement;
* lifecycle    — storage/status flips to SETTLED with settled_outcome
                 ('UP'/'DOWN'), a SETTLE tape event names the window id, and
                 the equity curve gains an appended sample;
* orders       — every still-OPEN order for the window is CANCELLED before
                 the freeze (CANCEL tape events) — no post-settlement fills;
* outage       — stale feed: settle from cached-tick TWAP with a WARN tape
                 event, or defer in EXPIRING with a degradation event and
                 settle within 120 s of recovery; empty cache + no live feed
                 must NEVER fabricate prices (window stays EXPIRING, retry
                 continues); nothing ever hangs silently;
* widening     — when NO cached tick exists inside [end−lookback, end] the
                 evaluation point widens to the scan time; such a settlement
                 rests entirely on post-endDate prints, so it MUST be flagged
                 (SETTLE meta.widened=True plus a stale-data WARN) or the
                 window defers instead — never a silent verdict;
* null-strike  — strike-less (TWAP-vs-open) windows compare the window-open
                 reference captured from the first tick at/after window start
                 against the closing TWAP.

Network-free: ticks are injected through SpotFeed.record_tick and time flows
through an injectable clock callable.
"""

import pytest

from engine.execution import PaperBroker
from engine.settlement import (
    DEFER_GRACE_S,
    SettlementWorker,
    closing_twap,
    resolve_open_reference,
    winner_for,
)
from engine.state import reset_state_for_tests
from engine.tape import TapeLog
from polymarket_fetcher.spotfeed import SpotFeed


# --------------------------------------------------------------------------
# fixtures / helpers
# --------------------------------------------------------------------------

UP = "tok-up"
DOWN = "tok-dn"


class _Clock:
    """Deterministic injectable clock starting just past the fixture window's
    endDate (999_900) so scans see an expired window without a huge artificial
    gap that would flag fresh fixtures as stale."""

    def __init__(self, t=999_905.0):
        self.t = float(t)

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += float(s)


@pytest.fixture(autouse=True)
def _clean_state():
    reset_state_for_tests()
    yield
    reset_state_for_tests()


def _feed(ticks_by_asset=None, stale_after=15.0):
    feed = SpotFeed(stale_after=stale_after)
    for asset, ticks in (ticks_by_asset or {}).items():
        for ts, price in ticks:
            feed.record_tick(asset, price, ts, source="test")
    return feed


def _window(wid="btc-updown-5m-999600", asset="BTC", tf="5m",
            start=999_600, end=999_900, lookback=60, strike=100.0,
            status="EXPIRING"):
    return {
        "id": wid,
        "asset": asset,
        "timeframe": tf,
        "window_start": start,
        "window_end": end,
        "up_token": UP,
        "down_token": DOWN,
        "strike": strike,
        "twap_lookback_seconds": lookback,
        "status": status,
        "settled_outcome": None,
        "question": "test window",
    }


class _Registry:
    """In-memory stand-in for ShortWindowSource (set_window_settled seam).

    Exposes both the mapping surface (``items``/``keys``) used by
    ``SettlementWorker._candidates`` and the ShortWindowSource-style
    accessors. Windows are keyed by their slug id (production shape).
    """

    def __init__(self, windows):
        self._windows = {w["id"]: w for w in windows.values()} \
            if all(isinstance(w, dict) and "id" in w for w in
                   windows.values()) else dict(windows)

    # mapping surface
    def items(self):
        return list(self._windows.items())

    def keys(self):
        return list(self._windows.keys())

    def __getitem__(self, wid):
        return self._windows[wid]

    def __contains__(self, wid):
        return wid in self._windows

    # ShortWindowSource-style surface
    def get_window(self, wid):
        rec = self._windows.get(wid)
        return dict(rec) if rec else None

    def set_window_settled(self, wid, outcome, now=None):
        rec = self._windows.get(wid)
        if rec is None:
            return
        rec["status"] = "SETTLED"
        rec["settled_outcome"] = str(outcome).upper()

    # mapping surface
    def items(self):
        return list(self._windows.items())

    def keys(self):
        return list(self._windows.keys())

    def __getitem__(self, wid):
        return self._windows[wid]

    def __contains__(self, wid):
        return wid in self._windows

    # ShortWindowSource-style surface
    def get_window(self, wid):
        rec = self._windows.get(wid)
        return dict(rec) if rec else None

    def set_window_settled(self, wid, outcome, now=None):
        rec = self._windows.get(wid)
        if rec is None:
            return
        rec["status"] = "SETTLED"
        rec["settled_outcome"] = str(outcome).upper()


def _worker(registry, feed, broker=None, clock=None, tape=None, **kw):
    clock = clock or _Clock()
    kwargs = dict(registry=registry, spot_feed=feed,
                  tape=tape if tape is not None else TapeLog(shared=False))
    if broker is not None:
        kwargs["broker"] = broker
    if kw.pop("state", None) is not None:
        from engine.state import get_state
        kwargs["state"] = get_state()
    kwargs.update(kw)
    return SettlementWorker(**kwargs), clock


def _seed_position(broker, side_token, price_cents, size, book_bid=None):
    """Give the broker inventory via a taker buy at *price_cents*."""
    bid = price_cents - 2 if book_bid is None else book_bid

    def provider(token_id):
        if token_id == side_token:
            return {"best_bid": bid, "best_ask": price_cents}
        return {"best_bid": None, "best_ask": None}

    broker._quote_provider = provider
    return broker.submit(window_id=_window()["id"], token_id=side_token,
                         side="BUY", price_cents=price_cents, size=size,
                         kind="TAKER").match_now()


# --------------------------------------------------------------------------
# pure TWAP / winner logic
# --------------------------------------------------------------------------

class TestClosingTwap:
    def test_mean_of_ticks_within_lookback_only(self):
        clock = _Clock()
        t0 = clock()  # window_end == t0 in these constructions
        ticks = [(t0 - 90, 90.0),   # older than any sane lookback → excluded
                 (t0 - 50, 100.0),
                 (t0 - 10, 110.0),
                 (t0 - 5, 120.0)]
        assert closing_twap(ticks, lookback_s=60, now=t0) == pytest.approx(
            (100.0 + 110.0 + 120.0) / 3.0)

    def test_empty_history_returns_none(self):
        assert closing_twap([], lookback_s=60, now=1_000.0) is None

    def test_none_when_all_ticks_outside_lookback(self):
        clock = _Clock()
        t0 = clock()
        ticks = [(t0 - 500, 100.0)]
        assert closing_twap(ticks, lookback_s=60, now=t0) is None

    def test_future_dated_ticks_ignored(self):
        clock = _Clock()
        t0 = clock()
        ticks = [(t0 + 30, 999.0), (t0 - 5, 100.0)]
        assert closing_twap(ticks, lookback_s=60, now=t0) == pytest.approx(
            100.0)


class TestWinnerFor:
    def test_twap_above_strike_up_wins(self):
        assert winner_for(twap=101.0, strike=100.0) == "UP"

    def test_twap_below_strike_down_wins(self):
        assert winner_for(twap=99.0, strike=100.0) == "DOWN"

    def test_exact_tie_goes_to_up(self):
        # boundary semantics: >= strike → UP (documented in module docstring)
        assert winner_for(twap=100.0, strike=100.0) == "UP"

    def test_null_strike_compares_twap_vs_open_reference(self):
        # TWAP-vs-open: open reference 100.0, closing TWAP above → UP
        assert winner_for(twap=101.0, strike=None, open_ref=100.0) == "UP"
        assert winner_for(twap=99.0, strike=None, open_ref=100.0) == "DOWN"
        assert winner_for(twap=100.0, strike=None, open_ref=100.0) == "UP"

    def test_null_strike_without_reference_is_unresolvable(self):
        assert winner_for(twap=101.0, strike=None, open_ref=None) is None


class TestOpenReference:
    def test_first_tick_at_or_after_window_start(self):
        ref, src = resolve_open_reference(
            [(999_500, 90.0), (999_600, 100.0), (999_700, 105.0)],
            window_start=999_600)
        assert ref == pytest.approx(100.0)
        assert src == "first_tick"

    def test_falls_back_to_last_tick_before_start(self):
        ref, src = resolve_open_reference(
            [(999_400, 88.0), (999_500, 92.0)],
            window_start=999_600)
        assert ref == pytest.approx(92.0)
        assert src == "pre_open"

    def test_no_usable_tick_returns_none(self):
        ref, src = resolve_open_reference([], window_start=999_600)
        assert ref is None and src is None


# --------------------------------------------------------------------------
# scan eligibility
# --------------------------------------------------------------------------

class TestScanning:
    def test_window_past_end_is_candidate(self):
        w = _window(status="ACTIVE")
        reg = _Registry({w["id"]: w})
        worker, clock = _worker(reg, _feed())
        clock.advance(1_000)  # now far past window_end (999_900 → ~1e6+1s)
        assert worker._candidates(reg, now=clock()) == [w["id"]]

    def test_created_and_settled_never_candidates(self):
        created = _window("wc", status="CREATED", start=999_600, end=999_900)
        settled = _window("ws", status="SETTLED")
        settled["settled_outcome"] = "UP"
        future_active = _window("wf", status="ACTIVE", start=999_600,
                                end=2_000_000)
        reg = _Registry({w["id"]: w for w in
                         (created, settled, future_active)})
        worker, clock = _worker(reg, _feed())
        clock.advance(1_000)
        assert worker._candidates(reg, now=clock()) == []

    def test_double_settle_is_idempotent(self):
        w = _window()
        reg = _Registry({w["id"]: w})
        worker, clock = _worker(reg, _feed(
            {"BTC": [(999_895, 110.0), (999_898, 111.0)]}))
        clock.advance(1_000)
        first = worker.scan_once(now=clock())
        second = worker.scan_once(now=clock())
        assert first and not second
        assert reg.get_window(w["id"])["status"] == "SETTLED"

    def test_scan_loop_survives_raising_settlement(self):
        w = _window()
        reg = _Registry({w["id"]: w})
        worker, clock = _worker(reg, _feed(
            {"BTC": [(999_895, 110.0)]}))

        calls = []

        def boom(*a, **k):
            calls.append(1)
            raise RuntimeError("boom")

        worker._settle_one = boom  # type: ignore[method-assign]
        clock.advance(1_000)
        for _ in range(3):
            worker.scan_once(now=clock())   # must not raise
        assert len(calls) == 3


# --------------------------------------------------------------------------
# synthetic settlements: winner / loser / credits / statuses
# --------------------------------------------------------------------------

class TestSyntheticSettlement:
    def test_up_winner_credits_dollar_per_share(self):
        w = _window(strike=100.0)
        reg = _Registry({w["id"]: w})
        broker = PaperBroker(cash=10_000.0,
                             quote_provider=lambda tok: {"best_bid": 40,
                                                         "best_ask": 42},
                             window_lookup=lambda wid: w)
        _seed_position(broker, UP, price_cents=42, size=10)
        cash_before = broker.cash
        realized_before = broker.realized_pnl

        feed = _feed({"BTC": [(999_850, 102.0), (999_880, 104.0),
                              (999_895, 106.0)]})
        worker, clock = _worker(reg, feed, broker=broker)
        clock.advance(1_000)
        outcome = worker.scan_once(now=clock())

        assert outcome == "UP"
        # 10 winning UP shares redeem at exactly $1.00/share into cash;
        # realized_pnl books the round-trip profit (redemption − 42¢ basis)
        # so cash == deposited + realized − Σcost stays exact.
        assert broker.cash == pytest.approx(cash_before + 10.0)
        assert broker.realized_pnl == pytest.approx(
            realized_before + (10.0 - 0.42 * 10))
        assert broker.position_shares(w["id"], "UP") == 0
        assert broker.position_shares(w["id"], "DOWN") == 0
        assert reg.get_window(w["id"])["status"] == "SETTLED"
        assert reg.get_window(w["id"])["settled_outcome"] == "UP"
        assert broker.ledger_invariant_error() < 1e-6

    def test_down_winner_when_twap_below_strike(self):
        w = _window(strike=200.0)  # ticks will sit far below this
        reg = _Registry({w["id"]: w})
        broker = PaperBroker(cash=10_000.0,
                             quote_provider=lambda tok: {"best_bid": 55,
                                                         "best_ask": 57},
                             window_lookup=lambda wid: w)
        _seed_position(broker, DOWN, price_cents=57, size=5)
        cash_before = broker.cash

        feed = _feed({"BTC": [(999_860, 150.0), (999_890, 152.0)]})
        worker, clock = _worker(reg, feed, broker=broker)
        clock.advance(1_000)
        assert worker.scan_once(now=clock()) == "DOWN"
        # 5 DOWN winners redeem $5.00 gross into cash
        assert broker.cash == pytest.approx(cash_before + 5.0)
        assert reg.get_window(w["id"])["settled_outcome"] == "DOWN"
        assert broker.ledger_invariant_error() < 1e-6

    def test_loser_side_expires_worthless(self):
        w = _window(strike=100.0)  # ticks above → UP wins, DOWN loses
        reg = _Registry({w["id"]: w})
        broker = PaperBroker(cash=10_000.0,
                             quote_provider=lambda tok: {"best_bid": 45,
                                                         "best_ask": 47},
                             window_lookup=lambda wid: w)
        _seed_position(broker, DOWN, price_cents=47, size=8)
        cash_before = broker.cash
        realized_before = broker.realized_pnl

        feed = _feed({"BTC": [(999_870, 108.0), (999_893, 109.0)]})
        worker, clock = _worker(reg, feed, broker=broker)
        clock.advance(1_000)
        assert worker.scan_once(now=clock()) == "UP"
        # losing DOWN position expires worthless: $0 redemption, cash is
        # untouched, the removed basis flows out through realized_pnl (the
        # round-trip loss) — ledger identity stays exact
        assert broker.cash == pytest.approx(cash_before)
        assert broker.realized_pnl == pytest.approx(realized_before - 0.47 * 8)
        assert broker.position_shares(w["id"], "DOWN") == 0
        assert broker.ledger_invariant_error() < 1e-6

    def test_mixed_book_pays_winners_and_zeroes_losers(self):
        w = _window(strike=100.0)
        reg = _Registry({w["id"]: w})

        def provider(token_id):
            if token_id == UP:
                return {"best_bid": 44, "best_ask": 46}
            return {"best_bid": 52, "best_ask": 54}  # DOWN book

        broker = PaperBroker(cash=10_000.0, quote_provider=provider,
                             window_lookup=lambda wid: w)
        _seed_position(broker, UP, price_cents=46, size=5)
        _seed_position(broker, DOWN, price_cents=54, size=7)
        cash_before = broker.cash
        realized_before = broker.realized_pnl

        feed = _feed({"BTC": [(999_875, 96.0), (999_890, 97.0)]})  # DOWN wins
        worker, clock = _worker(reg, feed, broker=broker)
        clock.advance(1_000)
        assert worker.scan_once(now=clock()) == "DOWN"
        # 7 DOWN winners redeem $7.00 gross into cash; 5 UP losers return
        # nothing (their basis leaves the book); realized books net PnL
        assert broker.cash == pytest.approx(cash_before + 7.0)
        assert broker.realized_pnl == pytest.approx(
            realized_before + 7.0 - 0.46 * 5 - 0.54 * 7)

    def test_settlement_without_positions_still_records(self):
        w = _window(strike=100.0)
        reg = _Registry({w["id"]: w})
        broker = PaperBroker(cash=10_000.0)
        cash_before = broker.cash
        feed = _feed({"BTC": [(999_880, 103.0)]})
        worker, clock = _worker(reg, feed, broker=broker)
        clock.advance(1_000)
        assert worker.scan_once(now=clock()) == "UP"
        assert broker.cash == pytest.approx(cash_before)  # nothing to credit
        assert reg.get_window(w["id"])["status"] == "SETTLED"


# --------------------------------------------------------------------------
# tape / equity / state mirroring
# --------------------------------------------------------------------------

class TestRecordsAndEvents:
    def test_settle_tape_event_names_window_and_outcome(self):
        w = _window()
        reg = _Registry({w["id"]: w})
        tape = TapeLog(shared=False)
        feed = _feed({"BTC": [(999_890, 107.0)]})
        worker, clock = _worker(reg, feed, tape=tape)
        clock.advance(1_000)
        worker.scan_once(now=clock())

        settles = [e for e in tape.snapshot() if e["kind"] == "SETTLE"]
        assert len(settles) == 1
        ev = settles[0]
        assert ev["window_id"] == w["id"]
        assert ev["text"].strip()
        assert ev["meta"]["outcome"] == "UP"
        assert ev["meta"]["twap"] == pytest.approx(107.0)

    def test_equity_curve_appended_on_settlement(self):
        w = _window()
        reg = _Registry({w["id"]: w})
        broker = PaperBroker(cash=2_500.0,
                             quote_provider=lambda tok: {"best_bid": 40,
                                                         "best_ask": 42},
                             window_lookup=lambda wid: w)
        _seed_position(broker, UP, price_cents=42, size=10)
        feed = _feed({"BTC": [(999_895, 105.0)]})
        worker, clock = _worker(reg, feed, broker=broker)
        clock.advance(1_000)
        # equity before settlement marks the position at mid (no book → avg
        # basis 42¢). After settlement winners redeem $1/share and the
        # position is gone: equity rises by redemption − basis = 10 − 4.20.
        equity_before = broker.equity
        worker.scan_once(now=clock())

        samples = worker._equity_curve
        assert samples
        assert samples[-1]["equity"] == pytest.approx(broker.equity)
        # equity gain = redemption ($10) − position mark removed. The mark
        # before settlement was book mid 41¢ (bid 40 / ask 42), so the gain
        # is 10 − 4.10; the seed taker fee was already sunk into cash.
        assert samples[-1]["equity"] == pytest.approx(
            equity_before + 10.0 - 0.41 * 10)
        assert samples[-1]["ts"] == pytest.approx(clock())

    def test_state_mirror_updates_windows_broker_risk(self):
        from engine.state import get_state

        w = _window()
        reg = _Registry({w["id"]: w})
        state = get_state()
        state.upsert_window(dict(w))
        broker = PaperBroker(cash=9_000.0,
                             quote_provider=lambda tok: {"best_bid": 41,
                                                         "best_ask": 43},
                             window_lookup=lambda wid: w)
        _seed_position(broker, UP, price_cents=43, size=10)
        feed = _feed({"BTC": [(999_885, 112.0), (999_898, 113.0)]})
        worker, clock = _worker(reg, feed, broker=broker, state=state)
        clock.advance(1_000)
        worker.scan_once(now=clock())

        mirrored = state.windows_snapshot()[w["id"]]
        assert mirrored["status"] == "SETTLED"
        assert mirrored["settled_outcome"] == "UP"
        bsnap = state.broker_snapshot()
        assert bsnap["realized_pnl"] == pytest.approx(
            broker.realized_pnl)
        risk = state.risk_snapshot()
        assert risk["wins"] == 1 and risk["losses"] == 0

    def test_wins_loss_counters_track_outcomes(self):
        w_up = _window("wa", strike=100.0)
        w_dn = _window("wb", strike=900.0)
        windows = {w_up["id"]: w_up, w_dn["id"]: w_dn}
        broker = PaperBroker(cash=5_000.0,
                             quote_provider=lambda tok: {"best_bid": 40,
                                                         "best_ask": 42},
                             window_lookup=lambda wid: windows.get(wid))
        # hold a winner in wa (UP vs strike 100) and a loser in wb (UP paper
        # while ticks ~105 « strike 900 resolve DOWN)
        broker.submit(window_id=w_up["id"], token_id=UP, side="BUY",
                      price_cents=42, size=5, kind="TAKER").match_now()
        broker.submit(window_id=w_dn["id"], token_id="tok-up-wb", side="BUY",
                      price_cents=42, size=5, kind="TAKER").match_now()
        feed = _feed({"BTC": [(999_890, 105.0)]})
        # scan wa alone first (registry holds one window), then wb
        worker, clock = _worker(_Registry({w_up["id"]: w_up}), feed,
                                broker=broker)
        clock.advance(1_000)
        assert worker.scan_once(now=clock()) == "UP"   # win
        assert worker._wins_losses() == (1, 0)

        worker._registry = _Registry({w_dn["id"]: w_dn})
        assert worker.scan_once(now=clock()) == "DOWN"  # loss
        assert worker._wins_losses() == (1, 1)


# --------------------------------------------------------------------------
# cancel-on-settle hook (VAL-ENG-023)
# --------------------------------------------------------------------------

class TestCancelOnSettle:
    def test_all_open_orders_cancelled_with_events_then_freeze(self):
        from engine.tape import TapeLog

        w = _window()
        reg = _Registry({w["id"]: w})
        tape = TapeLog(shared=False)     # isolated: exact-count assertions
        broker = PaperBroker(cash=20_000.0,
                             quote_provider=lambda tok: {"best_bid": 49,
                                                         "best_ask": 51},
                             window_lookup=lambda wid: w,
                             tape=tape)
        o1 = broker.submit(window_id=w["id"], token_id=UP, side="BUY",
                          price_cents=48, size=5, kind="MAKER")
        o2 = broker.submit(window_id=w["id"], token_id=DOWN, side="BUY",
                          price_cents=47, size=5, kind="MAKER")
        assert len(broker.open_orders(w["id"])) == 2

        feed = _feed({"BTC": [(999_895, 104.0)]})
        worker, clock = _worker(reg, feed, broker=broker, tape=tape)
        clock.advance(1_000)
        worker.scan_once(now=clock())

        assert broker.open_orders(w["id"]) == []
        statuses = {o.id: o.status for o in broker.orders}
        assert statuses[o1.id] == "CANCELLED"
        assert statuses[o2.id] == "CANCELLED"
        cancels = [e for e in broker.tape.snapshot() if e["kind"] == "CANCEL"]
        assert {c["meta"]["order_id"] for c in cancels} == {o1.id, o2.id}
        # frozen: nothing fills or trades after settlement
        with pytest.raises(Exception):
            broker.submit(window_id=w["id"], token_id=UP, side="BUY",
                          price_cents=50, size=5, kind="MAKER")

    def test_no_fill_occurs_against_settled_window(self):
        w = _window()
        reg = _Registry({w["id"]: w})
        quotes = {"bid": 49, "ask": 51}

        def provider(token_id):
            return {"best_bid": quotes["bid"], "best_ask": quotes["ask"]}

        broker = PaperBroker(cash=20_000.0, quote_provider=provider,
                             window_lookup=lambda wid: w)
        o = broker.submit(window_id=w["id"], token_id=UP, side="BUY",
                         price_cents=50, size=5, kind="MAKER")
        feed = _feed({"BTC": [(999_895, 104.0)]})
        worker, clock = _worker(reg, feed, broker=broker)
        clock.advance(1_000)
        worker.scan_once(now=clock())

        # even if the book crossed after settlement, match() must be inert
        quotes["ask"] = 40
        fills_before = len(broker.fills)
        broker.match()
        assert len(broker.fills) == fills_before
        assert o.status == "CANCELLED"


# --------------------------------------------------------------------------
# outage / staleness semantics (VAL-ENG-025)
# --------------------------------------------------------------------------

class TestOutageSemantics:
    def test_stale_feed_settles_from_cached_ticks_with_warn_event(self):
        w = _window(lookback=120)  # ticks sit inside the 120 s lookback
        reg = _Registry({w["id"]: w})
        feed = _feed({"BTC": [(999_800, 103.0), (999_830, 104.0)]},
                     stale_after=15.0)
        worker = SettlementWorker(registry=reg, spot_feed=feed)
        # scan clock runs 100 s ahead of the last tick → stale by any measure
        stale_now = 999_905.0 + 100
        assert feed.is_stale("BTC", now=stale_now) is True

        outcome = worker.scan_once(now=stale_now)
        assert outcome == "UP"                # cached TWAP still authoritative
        kinds = [e["kind"] for e in worker.tape.snapshot()]
        assert "WARN" in kinds
        warn = [e for e in worker.tape.snapshot() if e["kind"] == "WARN"][0]
        assert warn["window_id"] == w["id"]
        assert "stale" in warn["text"].lower()

    def test_empty_cache_defers_in_expiring_with_degradation_event(self):
        w = _window()
        reg = _Registry({w["id"]: w})
        feed = _feed({})                      # no ticks at all
        worker, clock = _worker(reg, feed)
        clock.advance(1_000)
        outcome = worker.scan_once(now=clock())

        assert outcome is None                # deferred, NOT fabricated
        assert reg.get_window(w["id"])["status"] == "EXPIRING"
        events = [e for e in worker.tape.snapshot()
                  if e["window_id"] == w["id"]]
        assert any(e["kind"] in ("WARN", "INFO") and "defer" in
                   e["text"].lower() for e in events)

    def test_deferred_window_settles_after_feed_recovery_within_grace(self):
        w = _window()
        reg = _Registry({w["id"]: w})
        feed = _feed({})
        worker, clock = _worker(reg, feed, stale_after=15.0)

        clock.advance(1_000)
        assert worker.scan_once(now=clock()) is None      # defer #1
        clock.advance(DEFER_GRACE_S + 5)                  # way past grace
        assert worker.scan_once(now=clock()) is None      # still defers

        # feed revives: late-but-valid window tick arrives
        feed.record_tick("BTC", 108.0, clock(), source="test")
        recovered_at = clock()
        outcome = worker.scan_once(now=clock())
        assert outcome == "UP"
        assert reg.get_window(w["id"])["status"] == "SETTLED"
        assert recovered_at - (999_900 + 1_000 + DEFER_GRACE_S + 5) \
            <= DEFER_GRACE_S + 1   # settled within grace of recovery

    def test_dead_forever_never_hangs_and_keeps_retrying(self):
        w = _window()
        reg = _Registry({w["id"]: w})
        feed = _feed({})
        worker, clock = _worker(reg, feed, max_defer_s=5.0)
        outcomes = []
        for i in range(6):                    # 30 s of dead feed
            clock.advance(5)
            outcomes.append(worker.scan_once(now=clock()))
        assert all(o is None for o in outcomes)
        assert reg.get_window(w["id"])["status"] == "EXPIRING"  # honest: unresolved
        warns = [e for e in worker.tape.snapshot() if e["kind"] == "WARN"]
        assert warns                           # degradation surfaced, not silent

    def test_null_strike_settles_vs_open_reference(self):
        w = _window(strike=None)
        reg = _Registry({w["id"]: w})
        # open reference = first tick at/after window_start (999_600) = 100.0;
        # closing TWAP ~106 → UP wins
        feed = _feed({"BTC": [(999_600, 100.0), (999_650, 103.0),
                              (999_890, 106.0)]})
        worker, clock = _worker(reg, feed)
        clock.advance(1_000)
        outcome = worker.scan_once(now=clock())
        assert outcome == "UP"
        settle = [e for e in worker.tape.snapshot()
                  if e["kind"] == "SETTLE"][0]
        assert settle["meta"].get("open_ref") == pytest.approx(100.0)

    def test_null_strike_unresolvable_defers(self):
        w = _window(strike=None)
        reg = _Registry({w["id"]: w})
        # only pre-window ticks exist AND they fall outside the closing
        # lookback: neither open reference nor closing TWAP exists
        feed = _feed({"BTC": [(999_300, 100.0)]})
        worker, clock = _worker(reg, feed)
        clock.advance(1_000)
        assert worker.scan_once(now=clock()) is None
        assert reg.get_window(w["id"])["status"] == "EXPIRING"


class TestPostBoundaryWidening:
    """Scrutiny blocking fix: the `now > end` widening in _resolve_outcome must
    never yield a SILENT verdict formed from exclusively post-endDate prints.

    Contract: whenever the widened evaluation fires (no cached tick within
    [end−lookback, end]), settlement either (a) proceeds WITH a stale-data
    WARN and meta.widened=True, or (b) defers in EXPIRING. A settle with no
    WARN is always wrong on this path."""

    def test_widened_settle_carries_stale_warn_and_meta(self):
        # Outage across endDate, feed revives AFTER it (fresh post-boundary
        # prints only): tick-vs-tick staleness looks healthy, so the widened
        # flag — not is_stale — must drive the degradation signal.
        w = _window(lookback=60)
        reg = _Registry({w["id"]: w})
        tape = TapeLog(shared=False)
        feed = _feed({"BTC": [(1_000_010, 103.0), (1_000_040, 105.0)]},
                     stale_after=15.0)   # fresh at scan time → stale=False
        worker = SettlementWorker(registry=reg, spot_feed=feed, tape=tape)

        outcome = worker.scan_once(now=1_000_050.0)   # now − end = 150 s

        assert outcome == "UP"                        # branch (a): settles…
        kinds = [e["kind"] for e in tape.snapshot()]
        assert "WARN" in kinds                        # …but never silently
        warns = [e for e in tape.snapshot() if e["kind"] == "WARN"]
        assert any(e["window_id"] == w["id"] for e in warns)
        assert any("stale" in e["text"].lower() for e in warns)
        settle = [e for e in tape.snapshot()
                  if e["kind"] == "SETTLE"][0]
        assert settle["meta"]["widened"] is True      # post-endDate-only data

    def test_widened_settle_warns_even_when_feed_reads_stale(self):
        # Widening fired AND the feed also reads stale: still exactly one
        # degraded-settlement story, WARN present either way.
        w = _window(lookback=60)
        reg = _Registry({w["id"]: w})
        tape = TapeLog(shared=False)
        # 999_700 predates the closing lookback (forces widening); the only
        # in-window print sits post-boundary at 999_960 and is 40 s old at
        # scan time → is_stale True on top of the widening.
        feed = _feed({"BTC": [(999_700, 103.0), (999_960, 105.0)]},
                     stale_after=15.0)
        worker = SettlementWorker(registry=reg, spot_feed=feed, tape=tape)

        outcome = worker.scan_once(now=1_000_000.0)   # 100 s past endDate

        assert outcome == "UP"
        warns = [e for e in tape.snapshot() if e["kind"] == "WARN"]
        assert any("stale" in e["text"].lower() for e in warns)
        settle = [e for e in tape.snapshot()
                  if e["kind"] == "SETTLE"][0]
        assert settle["meta"]["widened"] is True

    def test_in_window_settlement_does_not_claim_widened_or_warn(self):
        # Normal path (ticks inside [end−lookback, end], scan seconds after
        # endDate): no widening, no forced stale-data WARN — regression guard
        # against over-flagging healthy settlements.
        w = _window()
        reg = _Registry({w["id"]: w})
        tape = TapeLog(shared=False)
        feed = _feed({"BTC": [(999_895, 107.0)]}, stale_after=15.0)
        worker = SettlementWorker(registry=reg, spot_feed=feed, tape=tape)

        outcome = worker.scan_once(now=999_905.0)   # 5 s past endDate

        assert outcome == "UP"
        events = [e for e in tape.snapshot() if e["window_id"] == w["id"]]
        assert not [e for e in events if e["kind"] == "WARN"]
        settle = [e for e in tape.snapshot()
                  if e["kind"] == "SETTLE"][0]
        assert settle["meta"]["widened"] is False

    def test_post_boundary_only_ticks_must_not_settle_silently(self):
        # The exact scrutiny scenario: kill-poller(spot) through the boundary,
        # revive after; every cached print postdates endDate. Whatever this
        # path does, it may never produce a verdict without a WARN.
        w = _window(lookback=60)
        reg = _Registry({w["id"]: w})
        tape = TapeLog(shared=False)
        feed = _feed({}, stale_after=15.0)            # dead through endDate
        worker = SettlementWorker(registry=reg, spot_feed=feed, tape=tape)

        assert worker.scan_once(now=999_950.0) is None    # outage: defer+WARN
        feed.record_tick("BTC", 104.0, 1_000_030.0, source="revived")
        feed.record_tick("BTC", 106.0, 1_000_048.0, source="revived")

        outcome = worker.scan_once(now=1_000_050.0)       # revive after end
        if outcome is None:
            assert reg.get_window(w["id"])["status"] == "EXPIRING"  # branch b
            return
        kinds = [e["kind"] for e in tape.snapshot()]               # branch a
        assert "WARN" in kinds
        settle = [e for e in tape.snapshot()
                  if e["kind"] == "SETTLE"][0]
        assert settle["meta"]["widened"] is True


# --------------------------------------------------------------------------
# worker loop plumbing
# --------------------------------------------------------------------------

class TestWorkerLoop:
    def test_run_once_delegates_to_scan_once(self):
        w = _window()
        reg = _Registry({w["id"]: w})
        worker, clock = _worker(reg, _feed({"BTC": [(999_890, 106.0)]}))
        clock.advance(1_000)
        assert worker.run_once() == "UP"
        assert reg.get_window(w["id"])["status"] == "SETTLED"

    def test_poll_interval_default_five_seconds(self):
        worker, _ = _worker(_Registry({}), _feed({}))
        assert 0 < worker.poll_interval <= 5.0

    def test_stored_open_ref_survives_history_eviction(self):
        # Window whose opening tick has been evicted from the rolling
        # history still settles against the persisted open_ref, not a
        # re-derived mid-window print.
        w = _window(strike=None)
        w["open_ref"] = 100.0
        w["open_source"] = "stored"
        reg = _Registry({w["id"]: w})
        feed = _feed({"BTC": [(999_850, 102.0), (999_890, 101.0)]})
        worker, clock = _worker(reg, feed)
        assert worker.run_once() == "UP"
        assert reg.get_window(w["id"])["status"] == "SETTLED"

    def test_worker_thread_scans_until_stopped(self):
        import threading
        import time as _time

        w = _window(end=int(_time.time()) - 5, start=int(_time.time()) - 305)
        reg = _Registry({w["id"]: w})
        feed = _feed({"BTC": [(w["window_end"] - 10, 106.0)]})
        worker, _clock = _worker(reg, feed, poll_interval=0.05)
        worker.start()
        try:
            deadline = _time.time() + 5
            while _time.time() < deadline:
                if reg.get_window(w["id"])["status"] == "SETTLED":
                    break
                _time.sleep(0.05)
            assert reg.get_window(w["id"])["status"] == "SETTLED"
        finally:
            worker.stop()
        assert not worker.is_alive()
