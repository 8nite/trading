"""TDD spec for engine/execution.py PaperBroker (architecture §2.2, VAL-ENG-013).

Covers the broker contracts the validation contract pins:

* matching rules  — resting buy fills only when live best ask ≤ price;
  resting sell fills only when live best bid ≥ price; takers fill immediately
  at the quoted opposite level (no price improvement);
* atomicity       — a fill is all-or-nothing, never partial;
* fees            — taker fee_usd follows the 2026 curve
  (rate × 0.25 × (p(1−p))² × shares, ~1.56% peak at 50¢) to
  float precision (incl. boundary prices p=1 / p=50 / p=99), maker fee == 0,
  liquidity flag recorded per fill;
* validation      — integer cents 1..99, sizes ≥ MIN_SHARES integers; rejected
  orders leave positions and cash untouched and emit a rejection tape event;
* ledger          — cash never negative; exposure caps reject with events;
  invariant cash == deposited + realized − Σ(shares × avg_price_cents/100);
* kinds           — MAKER|TAKER|HEDGE|TRIM|MINT accepted;
* settlement      — cancel_all_for_window() cancels every OPEN order of a
  window (CANCEL tape event) and no fill can ever occur against it again.

Network-free: books are injected through a plain callable seam
(``quote_provider`` returning ``{"best_bid": int|None, "best_ask": int|None}``
in integer cents) so matching is deterministic.
"""

import pytest

from engine.execution import (
    Order,
    PaperBroker,
    Rejected,
    VALID_KINDS,
)


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _book(bid, ask):
    """Quote provider for one token: fixed best bid/ask in cents."""
    def provider(token_id):
        return {"best_bid": bid, "best_ask": ask}
    return provider


def _window_book(up_bid, up_ask):
    """Quote provider keyed by token id: Up token gets (up_bid, up_ask),
    any other token id gets the mirror book (complement prices)."""
    def provider(token_id):
        if token_id == UP:
            return {"best_bid": up_bid, "best_ask": up_ask}
        return {"best_bid": 100 - up_ask if up_ask is not None else None,
                "best_ask": 100 - up_bid if up_bid is not None else None}
    return provider


def _broker(book=None, cash=10_000.0, **kw):
    # Isolated tape by default: broker tape assertions are exact-count, and
    # the production default is now the process-wide shared log.
    from engine.tape import TapeLog
    kw.setdefault("tape", TapeLog(shared=False))
    return PaperBroker(cash=cash, quote_provider=book or _book(50, 52), **kw)


UP = "tok-up"
DOWN = "tok-dn"
W = "btc-updown-5m-1000"


def _mk_order(broker, side="BUY", price=51, size=10, kind="MAKER",
              token_id=None, window_id=W, **kw):
    if token_id is None:
        token_id = UP
    return broker.submit(window_id=window_id, token_id=token_id, side=side,
                         price_cents=price, size=size, kind=kind, **kw)


def _seed_up_inventory(b, shares=10, price=42, bid=None):
    """Give the broker UP inventory via a taker buy at *price* cents.

    ``bid`` optionally pins the book's bid level after seeding (defaults to
    price−2)."""
    b._quote_provider = _window_book(price - 2 if bid is None else bid, price)
    return _mk_order(b, side="BUY", price=price, size=shares,
                     kind="TAKER").match_now()


# --------------------------------------------------------------------------
# order placement & validation
# --------------------------------------------------------------------------

class TestPlacementValidation:
    def test_open_order_is_recorded(self):
        b = _broker()
        o = _mk_order(b)
        assert o.status == "OPEN"
        assert [x.id for x in b.open_orders()] == [o.id]

    @pytest.mark.parametrize("price", [0, -3, 100, 101])
    def test_price_outside_integer_cents_1_99_rejected(self, price):
        b = _broker()
        with pytest.raises(Rejected):
            _mk_order(b, price=price)
        assert b.open_orders() == []

    @pytest.mark.parametrize("price", [49.5, 50.25])
    def test_non_integer_price_rejected(self, price):
        b = _broker()
        with pytest.raises(Rejected):
            _mk_order(b, price=price)

    @pytest.mark.parametrize("size", [4, 0, -5])
    def test_size_below_5_rejected(self, size):
        b = _broker()
        with pytest.raises(Rejected):
            _mk_order(b, size=size)

    def test_fractional_size_rejected(self):
        b = _broker()
        with pytest.raises(Rejected):
            _mk_order(b, size=5.5)

    @pytest.mark.parametrize("kind", ["MAKER", "TAKER", "HEDGE", "TRIM", "MINT"])
    def test_all_five_kinds_accepted(self, kind):
        b = _broker()
        assert _mk_order(b, kind=kind, price=52).kind == kind
        assert set(VALID_KINDS) == {"MAKER", "TAKER", "HEDGE", "TRIM", "MINT"}

    def test_unknown_kind_rejected(self):
        b = _broker()
        with pytest.raises(Rejected):
            _mk_order(b, kind="YOLO")

    def test_min_size_order_accepted(self):
        b = _broker()
        assert _mk_order(b, size=5).size == 5

    def test_rejection_emits_tape_event(self):
        b = _broker()
        with pytest.raises(Rejected):
            _mk_order(b, size=1)
        rejections = [e for e in b.tape.snapshot() if e["kind"] == "REJECT"]
        assert len(rejections) == 1
        ev = rejections[0]
        assert ev["window_id"] == W
        assert "size" in ev["text"].lower()

    def test_rejection_leaves_positions_and_cash_unchanged(self):
        b = _broker()
        before_cash, before_pos = b.cash, dict(b.positions_snapshot())
        for bad in ({"size": 2}, {"price": 100}, {"kind": "X"}):
            with pytest.raises(Rejected):
                _mk_order(b, **bad)
        assert b.cash == before_cash
        assert b.positions_snapshot() == before_pos


# --------------------------------------------------------------------------
# resting-order matching
# --------------------------------------------------------------------------

class TestRestingMatching:
    def test_resting_buy_stays_open_while_ask_above_price(self):
        b = _broker(_book(50, 52))
        o = _mk_order(b, side="BUY", price=51)   # best ask 52 > 51
        b.match()
        assert o.status == "OPEN"
        assert b.fills == []

    def test_resting_buy_fills_once_ask_touches(self):
        b = _broker(_book(50, 52))
        o = _mk_order(b, side="BUY", price=53)
        b.match()
        assert o.status == "FILLED"
        assert len(b.fills) == 1

    def test_resting_buy_fills_at_own_limit_not_better_quote(self):
        # Conservative model: conservative fill at the resting limit price.
        b = _broker(_book(50, 47))               # ask crossed far below limit
        o = _mk_order(b, side="BUY", price=53)
        b.match()
        assert b.fills[0]["price_cents"] == 53

    def test_resting_sell_stays_open_while_bid_below_price(self):
        b = _broker(_window_book(48, 52))
        _seed_up_inventory(b, shares=6, price=50)
        b._quote_provider = _window_book(48, 52)
        o = _mk_order(b, side="SELL", price=55, size=6)
        b.match()
        assert o.status == "OPEN"

    def test_resting_sell_fills_when_bid_touches(self):
        b = _broker(_window_book(56, 58))
        _seed_up_inventory(b, shares=6, price=56, bid=56)
        o = _mk_order(b, side="SELL", price=55, size=6)   # bid 56 ≥ 55
        b.match()
        assert o.status == "FILLED"

    def test_fills_are_atomic_never_partial(self):
        # One match pass against an unchanged crossing book yields exactly one
        # full-size fill — never a partial slice of size < requested.
        b = _broker(_book(50, 45))
        o = _mk_order(b, side="BUY", price=50, size=25)
        b.match()
        b.match()
        assert len(b.fills) == 1
        assert b.fills[0]["size"] == 25

    def test_maker_fill_is_free_and_flagged(self):
        b = _broker(_book(50, 52))
        o = _mk_order(b, side="BUY", price=52)   # resting at the ask → fills
        b.match()
        f = b.fills[0]
        assert o.status == "FILLED"              # sanity: the fill happened
        assert f["liquidity"] == "MAKER"
        assert f["fee_usd"] == 0.0

    def test_buy_moves_cash_and_up_position(self):
        b = _broker(_book(50, 52))
        _mk_order(b, side="BUY", price=53, size=10)  # crosses ask 52
        b.match()
        pos = b.positions_snapshot()[(W, "UP")]
        assert pos["shares"] == 10
        assert pos["avg_price_cents"] == 53
        assert b.cash == pytest.approx(10_000.0 - 0.53 * 10)

    def test_sell_requires_inventory(self):
        # No shorting: selling without holdings is rejected outright.
        b = _broker(_window_book(60, 62))
        with pytest.raises(Rejected):
            _mk_order(b, side="SELL", price=61, size=5)

    def test_sell_oversize_beyond_holdings_rejected(self):
        b = _broker(_window_book(40, 42))
        _mk_order(b, side="BUY", price=42, size=5).match_now()
        with pytest.raises(Rejected):
            _mk_order(b, side="SELL", price=39, size=10)

    def test_no_double_fill_after_status_flips(self):
        b = _broker(_book(50, 52))
        o = _mk_order(b, side="BUY", price=53)
        b.match()
        b.match()
        assert len(b.fills) == 1


# --------------------------------------------------------------------------
# taker execution
# --------------------------------------------------------------------------

class TestTakerExecution:
    def test_taker_fills_immediately_at_quoted_level(self):
        b = _broker(_book(50, 52))
        o = _mk_order(b, side="BUY", price=54, kind="TAKER")
        assert o.status == "FILLED"          # immediate, no match() needed
        assert b.fills[0]["price_cents"] == 52   # the quoted ask level

    def test_taker_sell_hits_the_bid(self):
        b = _broker(_window_book(60, 62))
        _mk_order(b, side="BUY", price=62, kind="TAKER").match_now()
        o = _mk_order(b, side="SELL", price=58, kind="TAKER", size=5)
        assert o.status == "FILLED"
        assert b.fills[-1]["price_cents"] == 60   # quoted bid level

    def test_taker_with_empty_opposite_side_rejects(self):
        def empty_side(token_id):
            return {"best_bid": None, "best_ask": 55}
        b = _broker(empty_side)
        with pytest.raises(Rejected):
            _mk_order(b, side="SELL", price=50, kind="TAKER", size=5)

    def test_taker_fee_formula_exact_midpoint(self):
        # 2026 curve: 0.25 × (0.5×0.5)² × 20 == $0.3125 (was $0.70 flat)
        from engine.execution import taker_fee_usd

        b = _broker(_book(49, 50))
        _mk_order(b, side="BUY", price=51, kind="TAKER", size=20)
        f = b.fills[0]
        assert f["fee_usd"] == pytest.approx(taker_fee_usd(50, 20))
        assert f["fee_usd"] == pytest.approx(0.3125)
        assert f["liquidity"] == "TAKER"

    def test_fee_curve_shape_peaks_mid_decays_extreme(self):
        # Live-schedule shape pinned numerically: peak ~1.56%/share at 50¢,
        # symmetric, →0 at the extremes.
        from engine.execution import taker_fee_usd

        assert taker_fee_usd(50, 100) == pytest.approx(1.5625)
        assert taker_fee_usd(24, 100) == pytest.approx(
            0.25 * (0.24 * 0.76) ** 2 * 100)
        assert taker_fee_usd(1, 100) < taker_fee_usd(10, 100)
        assert taker_fee_usd(99, 100) == pytest.approx(taker_fee_usd(1, 100))
        assert taker_fee_usd(50, 100) > taker_fee_usd(90, 100)


# --------------------------------------------------------------------------
# fees incl boundary prices
# --------------------------------------------------------------------------

class TestFeeFormula:
    @pytest.mark.parametrize("price,size", [(1, 5), (2, 7), (50, 20), (98, 9),
                                            (99, 5)])
    def test_taker_fee_exact_at_boundary_prices(self, price, size):
        # Book straddles the intended fill price so the taker crosses it:
        # bid = price−1, ask = price.
        from engine.execution import taker_fee_usd

        bid = max(1, price - 1)
        b = _broker(_window_book(bid, price), cash=1e6)
        _mk_order(b, side="BUY", price=min(99, price + 1), kind="TAKER",
                  size=size)
        f = b.fills[0]
        assert f["price_cents"] == price
        assert f["fee_usd"] == pytest.approx(taker_fee_usd(price, size))

    def test_extreme_cent_price_fee_tiny_but_exact(self):
        # p=1: 0.25 × (0.01×0.99)² × 5
        b = _broker(_window_book(None, 1))
        _mk_order(b, side="BUY", price=2, kind="TAKER", size=5)
        assert b.fills[0]["fee_usd"] == pytest.approx(
            0.25 * (0.01 * 0.99) ** 2 * 5)

    def test_maker_fee_zero_across_price_range(self):
        for price in (1, 27, 50, 73, 99):
            ask = min(99, price + 1)
            b = _broker(_window_book(price, ask))
            _mk_order(b, side="BUY", price=ask, size=5)  # resting at the ask
            b.match()
            assert b.fills[0]["fee_usd"] == 0.0

    def test_fee_charged_to_buyer_on_buy_and_seller_on_sell(self):
        b = _broker(_window_book(60, 62))
        _mk_order(b, side="BUY", price=62, kind="TAKER", size=10).match_now()
        cash_after_buy = b.cash
        _mk_order(b, side="SELL", price=58, kind="TAKER", size=10)
        sell_fill = b.fills[-1]
        proceeds = 0.60 * 10
        assert b.cash == pytest.approx(
            cash_after_buy + proceeds - sell_fill["fee_usd"])
        assert sell_fill["fee_usd"] > 0

    def test_aggressive_exit_kinds_pay_taker_fees(self):
        # TRIM/MINT/HEDGE legs lift the touch to exit now — they are
        # aggressive fills, not passive maker quotes.
        from engine.execution import taker_fee_usd

        for kind in ("TRIM", "MINT", "HEDGE"):
            b = _broker(_window_book(48, 52))
            _seed_up_inventory(b, shares=10, price=52)
            n = len(b.fills)
            o = _mk_order(b, side="SELL", price=48, size=5, kind=kind)
            b.match()
            f = [x for x in b.fills[n:] if x["order_id"] == o.id][0]
            assert f["liquidity"] == "TAKER"
            assert f["price_cents"] == 50
            assert f["fee_usd"] == pytest.approx(taker_fee_usd(50, 5))


# --------------------------------------------------------------------------
# cash guard & exposure caps
# --------------------------------------------------------------------------

class TestCashAndExposureGuards:
    def test_order_costlier_than_cash_rejected(self):
        b = _broker(_book(50, 52), cash=2.0)     # 10 sh @ ~$0.51 ≈ $5.1 needed
        with pytest.raises(Rejected):
            _mk_order(b, side="BUY", price=51, size=10)

    def test_cash_never_goes_negative_after_fills(self):
        # Taker buy 10 sh fills at the quoted ask 52¢ = $5.20 notional;
        # fee = taker_fee_usd(52, 10) ≈ $0.1558 leaves cash AND flows
        # into realized_pnl (ledger identity), so
        # cash = 5.55 − 5.20 − 0.1558 ≈ $0.194 ≥ 0.
        from engine.execution import taker_fee_usd

        fee52 = taker_fee_usd(52, 10)
        b = _broker(_book(50, 52), cash=5.55)
        _mk_order(b, side="BUY", price=52, kind="TAKER", size=10)
        assert b.cash >= 0.0
        assert b.cash == pytest.approx(5.55 - 0.52 * 10 - fee52)
        assert b.realized_pnl == pytest.approx(-fee52)
        # the documented ledger identity still holds exactly
        assert b.ledger_invariant_error() < 1e-6

    def test_exposure_cap_rejects_with_event(self):
        b = _broker(_book(50, 52), max_gross_usd=4.0)
        with pytest.raises(Rejected):
            _mk_order(b, side="BUY", price=51, size=10)   # $5.10 notional
        kinds = {e["kind"] for e in b.tape.snapshot()}
        assert "REJECT" in kinds

    def test_cap_respects_existing_position_value(self):
        b = _broker(_window_book(40, 42), max_gross_usd=6.0, cash=1000.0)
        _mk_order(b, side="BUY", price=42, kind="TAKER", size=10).match_now()
        # position now worth $4.20; only $1.80 headroom under cap → next fails
        with pytest.raises(Rejected):
            _mk_order(b, side="BUY", price=43, size=5)

    def test_ledger_invariant_holds_through_mixed_activity(self):
        import random
        rng = random.Random(1337)
        b = _broker(_window_book(44, 46), cash=500.0)

        def flip_book():
            bid = rng.randint(35, 55)
            b._quote_provider = _window_book(bid, bid + 2)
            return bid

        deposited = b.deposited
        for _ in range(40):
            bid = flip_book()
            held = b.position_shares(W, "UP")
            try:
                if held >= 5 and rng.random() < 0.5:
                    _mk_order(b, side="SELL", price=max(1, bid - 1), size=5)
                elif rng.random() < 0.8:
                    _mk_order(b, side="BUY", price=bid + 2, size=5)
            except Rejected:
                pass
            b.match()
            realized = b.realized_pnl
            cost = sum(p["shares"] * p["avg_price_cents"] / 100.0
                       for p in b.positions_snapshot().values())
            assert b.cash == pytest.approx(deposited + realized - cost,
                                           abs=1e-6)
            assert b.cash >= 0.0


# --------------------------------------------------------------------------
# settled windows
# --------------------------------------------------------------------------

class TestSettledWindowHandling:
    def test_cancel_all_for_window_cancels_every_open_order(self):
        b = _broker(_book(50, 52))
        o1 = _mk_order(b, side="BUY", price=49, size=5)
        o2 = _mk_order(b, side="BUY", price=51, size=5, token_id=DOWN)
        n = b.cancel_all_for_window(W)
        assert n == 2
        assert all(o.status == "CANCELLED" for o in (o1, o2))
        assert b.open_orders() == []

    def test_cancel_emits_cancel_tape_events_per_order(self):
        b = _broker(_book(50, 52))
        _mk_order(b, side="BUY", price=49, size=5)
        b.cancel_all_for_window(W)
        cancels = [e for e in b.tape.snapshot() if e["kind"] == "CANCEL"]
        assert len(cancels) == 1
        assert cancels[0]["window_id"] == W

    def test_cancel_only_touches_target_window(self):
        b = _broker(_book(50, 52))
        keep = _mk_order(b, window_id="eth-updown-5m-2000")
        _mk_order(b, window_id=W)
        b.cancel_all_for_window(W)
        assert [o.id for o in b.open_orders()] == [keep.id]

    def test_no_fill_possible_against_settled_window(self):
        b = _broker(_book(50, 52))
        o = _mk_order(b, side="BUY", price=53, size=5)
        b.cancel_all_for_window(W)
        b.mark_settled(W)
        # Book crosses hard; still nothing may fill on the dead window.
        b._quote_provider = _window_book(80, 82)
        b.match()
        assert o.status == "CANCELLED"
        assert b.fills == []

    def test_new_orders_on_settled_window_rejected(self):
        b = _broker(_book(50, 52))
        b.mark_settled(W)
        with pytest.raises(Rejected):
            _mk_order(b, side="BUY", price=51, size=5)


# --------------------------------------------------------------------------
# state mirroring & misc
# --------------------------------------------------------------------------

class TestStateMirroringAndMisc:
    def test_publish_updates_engine_state_sections(self):
        from engine.state import EngineState

        st = EngineState()
        b = _broker(_book(50, 52))
        b.publish(st)
        snap = st.broker_snapshot()
        assert snap["deposited"] == 10_000.0
        assert snap["cash"] == 10_000.0
        b.publish(st)  # idempotent-ish repeat must not raise
        assert st.broker_snapshot()["open_orders"] == []

    def test_publish_scalars_tracks_live_money_without_ledger_copy(self):
        from engine.state import EngineState

        st = EngineState()
        b = _broker(_window_book(40, 42))
        _seed_up_inventory(b, shares=10, price=42)
        b.publish(st)
        before = st.broker_snapshot()
        assert len(before["fills"]) > 0  # full publish carries sections
        # Move the mark intraday (no settlement): mid 41 -> 45.
        b._quote_provider = _window_book(44, 46)
        b.publish_scalars(st)
        after = st.broker_snapshot()
        assert after["equity"] == pytest.approx(b.equity)
        assert after["equity"] > before["equity"]
        assert after["unrealized_pnl"] == pytest.approx(b.unrealized_pnl)
        # Scalars-only: heavy sections untouched by the light mirror.
        assert after["fills"] == before["fills"]
        assert after["positions"] == before["positions"]

    def test_deposits_are_idempotent_by_key(self):
        b1 = PaperBroker(cash=None, deposit_key="boot", quote_provider=_book(50, 52))
        b2 = PaperBroker(cash=None, deposit_key="boot", quote_provider=_book(50, 52))
        assert b1.deposited == b2.deposited

    def test_unrealized_marks_at_book_mid(self):
        b = _broker(_window_book(40, 42))
        _seed_up_inventory(b, shares=10, price=42)
        b._quote_provider = _window_book(40, 42)  # mid 41 vs avg 42
        assert b.unrealized_pnl == pytest.approx(-0.10)

    def test_equity_equals_cash_plus_mark_value(self):
        b = _broker(_window_book(40, 42))
        _seed_up_inventory(b, shares=10, price=42)
        mark = 10 * 41 / 100.0   # mid 41
        assert b.equity == pytest.approx(b.cash + mark)

    def test_realized_pnl_tracks_round_trip_net_of_fees(self):
        from engine.execution import taker_fee_usd

        b = _broker(_window_book(60, 62), cash=1000.0)
        _mk_order(b, side="BUY", price=62, kind="TAKER", size=10).match_now()
        _mk_order(b, side="SELL", price=58, kind="TAKER", size=10)
        buy_fee = taker_fee_usd(62, 10)
        sell_fee = taker_fee_usd(60, 10)
        expected = (0.60 - 0.62) * 10 - buy_fee - sell_fee
        assert b.realized_pnl == pytest.approx(expected)

    def test_avg_price_weighted_on_accumulation(self):
        b = _broker(_window_book(40, 42))
        _mk_order(b, side="BUY", price=42, kind="TAKER", size=5).match_now()
        _mk_order(b, side="BUY", price=42, kind="TAKER", size=5).match_now()
        pos = b.positions_snapshot()[(W, "UP")]
        assert pos["shares"] == 10
        assert pos["avg_price_cents"] == 42.0

    def test_down_token_maps_to_down_side(self):
        lookup = lambda wid: {"up_token": UP, "down_token": DOWN}
        b = _broker(_window_book(40, 42), window_lookup=lookup)
        _mk_order(b, side="BUY", price=60, kind="TAKER", size=5,
                  token_id=DOWN).match_now()
        assert (W, "DOWN") in b.positions_snapshot()

    def test_thread_safety_smoke_concurrent_submits_and_matches(self):
        import threading
        b = _broker(_book(50, 52))
        errors = []

        def submitter(i):
            try:
                for j in range(20):
                    try:
                        _mk_order(b, side="BUY", price=49 + (j % 2), size=5)
                    except Rejected:
                        pass
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=submitter, args=(i,))
                   for i in range(4)]
        for t in threads:
            t.start()
        for _ in range(50):
            b.match()
        for t in threads:
            t.join()
        assert not errors
        assert b.cash >= 0.0
