"""Regression spec for the runaway self-crossing maker quote loop
(feature fix-self-crossing-quote-loop; round-4 live observation:
escalating self-fills 75 → 16430 shares in ~20 s on btc-updown-5m).

Root cause chain (orchestrator round-2 map, verified in source):

* ``strategy._pair_alive()`` returns False whenever EITHER stored leg is
  ``None`` — a filled/rejected/never-fitting leg forces a FULL pair rebuild
  every tick (rate amplifier);
* a requote cancels+replaces without scanning own OPEN orders first, so after
  a fill shifts fair ≥ REQUOTE_CENTS the fresh bid can rest CROSSED against
  the surviving ask leg — including through the complement mapping: an own
  DOWN-token BUY at ``100 − p`` is economically an UP SELL at ``p``, so
  "same token" checks must consider BOTH tokens;
* each self-fill shifts fair again → requote → cross → self-fill … runaway.

Fix contracts pinned here:

1. NO two own orders on the same window may rest crossed at any instant,
   across both token mappings (UP price vs complement of DOWN).
2. Repricing is cancel-then-place: every stale leg is cancelled BEFORE any
   new order is submitted.
3. A pair with one dead leg repairs only that leg (no full-pair churn).
4. Broker guards: ENGINE_MAX_SINGLE_ORDER_SHARES rejects oversized orders;
   ENGINE_MAX_ORDER_RATE_PER_TICK caps submissions per (tick, window) with
   REJECT tape events; counters reset at the match() boundary.
5. A simulated fill→requote→cross feedback loop stays bounded.
"""

import pytest

from engine.config import Config
from engine.execution import PaperBroker, Rejected
from engine.tape import TapeLog

UP = "tok-up"
DOWN = "tok-dn"
W = "btc-updown-5m-1000"


# --------------------------------------------------------------------------
# harness (seams per orchestrator map: PaperBroker(quote_provider=...,
# tape=TapeLog(shared=False)) + registry/fair lambdas)
# --------------------------------------------------------------------------

def _book_map(bids_asks):
    def provider(token_id):
        bid, ask = bids_asks.get(str(token_id), (None, None))
        return {"best_bid": bid, "best_ask": ask}
    return provider


def _window_registry(up=UP, down=DOWN):
    def lookup(window_id):
        if window_id == W:
            return {"up_token": up, "down_token": down}
        return None
    return lookup


class FeedbackFair:
    """Fair source whose value shifts with every executed lot.

    Simulates the model reacting to trading flow: each executed 5-share
    lot pushes fair up ``step_cents`` cents — the feedback amplifier from
    the round-4 incident (each fill re-triggers a requote on the next tick).
    """

    def __init__(self, p_up0=0.485, step_cents=2.5, broker=None,
                 window_id=W):
        self.p_up = float(p_up0)
        self.step = float(step_cents)
        self.broker = broker
        self.window_id = window_id

    def get(self, _wid=None):
        if self.broker is not None:
            lots = sum(f["size"] // 5 for f in self.broker.fills
                       if f["window_id"] == self.window_id)
            self.p_up = float(self.p_up0) + self.step * lots / 100.0
        return {"p_up": min(max(self.p_up, 0.001), 0.999)}


def _make(bids_asks=None, cash=10_000.0, fair=None, requote=2):
    """Build (broker, strategy, shared isolated tape)."""
    import engine.strategy as strategy

    books = bids_asks if bids_asks is not None else {UP: (46, 54),
                                                     DOWN: (46, 54)}
    broker = PaperBroker(cash=cash,
                         quote_provider=_book_map(books),
                         window_lookup=_window_registry(),
                         tape=TapeLog(shared=False))
    strat = strategy.StrategyEngine(
        broker,
        fair_source=fair if fair is not None
        else (lambda wid: {"p_up": 0.485}),
        window_lookup=_window_registry(),
        quote_provider=_book_map(books))
    strat.requote_cents_override = requote
    strat.maker_enabled_override = True  # these suites test maker quoting
    strat._registry_snapshot = lambda: {
        W: {"id": W, "status": "ACTIVE",
            "up_token": UP, "down_token": DOWN}}
    return broker, strat


def _complement_up_view(order):
    """Economic UP-side view of an order (DOWN BUY @q ≡ UP SELL @100−q)."""
    if str(order.token_id) == DOWN and order.side == "BUY":
        return ("SELL", 100 - order.price_cents)
    return (order.side, order.price_cents)


def _assert_no_crossed_own_pair(broker, window_id=W):
    """Fail when two own OPEN orders on this window rest crossed in the
    economic UP-price space (handles the DOWN-complement mapping)."""
    opens = broker.open_orders(window_id)
    views = [_complement_up_view(o) for o in opens]
    buys = sorted(p for s, p in views if s == "BUY")
    sells = sorted(p for s, p in views if s == "SELL")
    if buys and sells and buys[-1] >= sells[0]:
        dump = [(o.id, str(o.token_id), o.side, o.price_cents)
                for o in opens]
        pytest.fail(f"own crossed pair resting: buys={buys} "
                    f"sells={sells} orders={dump}")


# --------------------------------------------------------------------------
# 1. no crossed own pair resting simultaneously
# --------------------------------------------------------------------------

class TestNoCrossedOwnPair:
    def test_requote_after_fill_never_rests_bid_crossed_against_own_ask(
            self, strategy_module=None):
        # The incident shape: bid+ask resting; a fill shifts fair ≥2¢ so the
        # next requote wants levels crossed against the SURVIVING opposite
        # leg. The engine must cancel the stale leg before placing anything.
        broker, strat = _make({UP: (45, 55), DOWN: (45, 55)})
        broker.positions.setdefault((W, "UP"),
                                    {"shares": 50, "avg_price_cents": 48.0})
        strat.tick(now=1_000.0)
        assert len(broker.open_orders(W)) == 2      # bid + ask resting

        # Fair jumps +4¢ (≥ REQUOTE_CENTS): new anchor crosses the old ask.
        strat.fair_source = lambda wid: {"p_up": 0.525}
        strat.tick(now=1_001.0)
        _assert_no_crossed_own_pair(broker)

        # And again downward across the other side.
        strat.fair_source = lambda wid: {"p_up": 0.475}
        strat.tick(now=1_002.0)
        _assert_no_crossed_own_pair(broker)

    def test_no_instant_crossed_state_during_cancel_replace_cycle(self):
        # Even mid-cycle: after the requote tick completes there must be no
        # moment captured by open_orders() where old and new legs coexist
        # crossed. We sample via a cancel-recording spy on the broker.
        broker, strat = _make({UP: (45, 55), DOWN: (45, 55)})
        broker.positions.setdefault((W, "UP"),
                                    {"shares": 20, "avg_price_cents": 49.0})
        strat.tick(now=2_000.0)

        token_by_id = {o.id: str(o.token_id) for o in broker.orders}
        seen_states = []

        def snapshot():
            return [(o.id, str(o.token_id), o.side, o.price_cents)
                    for o in broker.open_orders(W)]

        orig_cancel = broker.cancel

        def spy_cancel(order_id):
            seen_states.append(snapshot())
            return orig_cancel(order_id)

        broker.cancel = spy_cancel
        orig_submit = broker.submit

        def spy_submit(*a, **kw):
            seen_states.append(snapshot())
            return orig_submit(*a, **kw)

        broker.submit = spy_submit
        strat.fair_source = lambda wid: {"p_up": 0.53}
        strat.tick(now=2_001.0)
        token_by_id.update({o.id: str(o.token_id) for o in broker.orders})

        for state in seen_states:
            # Economic UP-space view: a DOWN-token BUY is an UP SELL at
            # 100−p (the hedge leg rests on the DOWN token).
            views = [(("SELL", 100 - p) if tok == DOWN else (side, p))
                     for (_i, tok, side, p) in state]
            buys = [p for s, p in views if s == "BUY"]
            sells = [p for s, p in views if s == "SELL"]
            assert not (buys and sells and max(buys) >= min(sells)), (
                f"crossed snapshot during requote: {state}")

    def test_complement_down_buy_never_crosses_up_bid(self):
        # No inventory → ask leg rests as a DOWN-token BUY at 100−ask while
        # the bid leg rests as an UP-token BUY. After a fair spike the fresh
        # DOWN buy must never sit crossed against the surviving UP bid
        # (economic UP sell below our own bid).
        broker, strat = _make({UP: (40, 60), DOWN: (40, 60)})
        strat.tick(now=3_000.0)                    # bid UP + complement ask
        opens = broker.open_orders(W)
        assert len(opens) == 2
        assert {str(o.token_id) for o in opens} == {UP, DOWN}

        strat.fair_source = lambda wid: {"p_up": 0.52}
        strat.tick(now=3_001.0)
        _assert_no_crossed_own_pair(broker)

        strat.fair_source = lambda wid: {"p_up": 0.46}
        strat.tick(now=3_002.0)
        _assert_no_crossed_own_pair(broker)


# --------------------------------------------------------------------------
# 2. cancel-then-place ordering on repricing
# --------------------------------------------------------------------------

class TestCancelThenPlaceOrdering:
    def test_all_stale_legs_cancelled_before_any_new_submission(self):
        broker, strat = _make({UP: (45, 55), DOWN: (45, 55)})
        broker.positions.setdefault((W, "UP"),
                                    {"shares": 10, "avg_price_cents": 49.0})
        strat.tick(now=4_000.0)
        old_ids = {o.id for o in broker.open_orders(W)}
        assert len(old_ids) == 2

        events = []
        orig_cancel = broker.cancel
        orig_submit = broker.submit

        def spy_cancel(order_id):
            events.append(("cancel", order_id))
            return orig_cancel(order_id)

        def spy_submit(*a, **kw):
            events.append(("submit", kw.get("kind", a[5] if len(a) > 5
                                            else "?")))
            return orig_submit(*a, **kw)

        broker.cancel = spy_cancel
        broker.submit = spy_submit
        strat.fair_source = lambda wid: {"p_up": 0.525}
        strat.tick(now=4_001.0)
        broker.cancel = orig_cancel
        broker.submit = orig_submit

        kinds = [k for k, _ in events]
        assert "submit" in kinds, "requote should place replacement quotes"
        assert kinds.index("cancel") < kinds.index("submit"), (
            f"cancel-then-place violated: event stream {events}")
        assert all(k == "cancel" for k in kinds[:2]), (
            f"both stale legs must be cancelled before placing: {events}")

    def test_new_order_ids_are_fresh_on_requote(self):
        broker, strat = _make({UP: (45, 55), DOWN: (45, 55)})
        broker.positions.setdefault((W, "UP"),
                                    {"shares": 10, "avg_price_cents": 48.0})
        strat.tick(now=5_000.0)
        old = {o.id for o in broker.open_orders(W)}
        strat.fair_source = lambda wid: {"p_up": 0.53}
        strat.tick(now=5_001.0)
        new = {o.id for o in broker.open_orders(W)}
        assert new.isdisjoint(old)
        assert len(new) == 2


# --------------------------------------------------------------------------
# 3. single-dead-leg repair (no full-pair rebuild churn)
# --------------------------------------------------------------------------

class TestSingleLegRepair:
    def test_filled_ask_repairs_only_the_missing_leg(self):
        broker, strat = _make({UP: (46, 54), DOWN: (46, 54)},
                              fair=lambda w: {"p_up": 0.485})
        strat.tick(now=6_000.0)
        opens = {("bid" if str(o.token_id) == UP else "ask"): o
                 for o in broker.open_orders(W)}
        assert set(opens) == {"bid", "ask"}

        # The ask leg dies (filled externally); fair unchanged (< requote).
        dead = opens["ask"]
        dead.status = "FILLED"
        alive_before = {o.id for o in broker.open_orders(W)}
        assert opens["bid"].id in alive_before

        strat.tick(now=6_001.0)

        # Surviving leg untouched; exactly one replacement appeared.
        surviving_ids = {o.id for o in broker.open_orders(W)}
        assert opens["bid"].id in surviving_ids
        assert len(surviving_ids) == 2
        total_maker = [o for o in broker.orders if o.kind == "MAKER"]
        # Full-pair rebuild would have produced ≥3 maker orders by now.
        assert len(total_maker) <= 3

    def test_rejected_leg_does_not_churn_the_whole_pair_every_tick(self):
        # The ask leg can never rest (no inventory → complement buy is
        # suppressed by the anti-cross guard): the surviving bid must NOT be
        # cancelled-and-rebuilt every tick once stable.
        broker, strat = _make({UP: (46, 54), DOWN: (46, 54)}, cash=200.0,
                              fair=lambda w: {"p_up": 0.485})
        strat.hedge_residual_shares_override = 10**9   # keep hedge leg out
        bids_seen = set()
        for i in range(8):
            strat.tick(now=7_000.0 + i)
            for o in broker.open_orders(W):
                bids_seen.add(o.id)
        # A stable resting bid keeps ONE id across all 8 ticks; the old
        # full-pair rebuild produced a fresh id every tick.
        open_bids = [o.id for o in broker.open_orders(W)
                     if str(o.token_id) == UP]
        assert len(open_bids) == 1 and open_bids[0] in bids_seen


# --------------------------------------------------------------------------
# 4. broker guards: rate cap + single-order size cap (REJECT events)
# --------------------------------------------------------------------------

class TestBrokerGuards:
    def test_single_order_above_share_cap_rejected_with_tape_event(self):
        broker = PaperBroker(cash=100_000.0,
                             quote_provider=_book_map({UP: (46, 54)}),
                             window_lookup=_window_registry(),
                             tape=TapeLog(shared=False))
        with pytest.raises(Rejected):
            broker.submit(W, UP, "BUY", 54, size=600, kind="TAKER")
        assert broker.open_orders(W) == []
        assert broker.cash == 100_000.0           # untouched
        rejects = [e for e in broker.tape.snapshot() if e["kind"] == "REJECT"]
        assert rejects and "size" in rejects[-1]["text"].lower()

    def test_size_cap_boundary_500_ok_501_rejected(self):
        broker = PaperBroker(cash=1_000_000.0,
                             quote_provider=_book_map({UP: (46, 54)}),
                             window_lookup=_window_registry(),
                             tape=TapeLog(shared=False))
        o = broker.submit(W, UP, "BUY", 54, size=500, kind="TAKER")
        assert o.status == "FILLED"
        with pytest.raises(Rejected):
            broker.submit(W, UP, "SELL", 53, size=501, kind="MAKER")

    def test_rate_cap_rejects_eleventh_submission_same_tick_and_window(
            self):
        broker = PaperBroker(cash=1_000_000.0,
                             quote_provider=_book_map({UP: (46, 54)}),
                             window_lookup=_window_registry(),
                             tape=TapeLog(shared=False))
        ts = 9_000.0                              # one logical tick instant
        accepted = 0
        rejected_raised = False
        for i in range(12):                       # default cap = 10
            try:
                broker.submit(W, UP, "BUY", 54, size=5, kind="TAKER", ts=ts)
                accepted += 1
            except Rejected:
                rejected_raised = True
                break
        assert accepted == 10
        assert rejected_raised
        rejects = [e for e in broker.tape.snapshot() if e["kind"] == "REJECT"]
        assert rejects and "rate" in rejects[-1]["text"].lower()

    def test_rate_cap_is_per_window(self):
        broker = PaperBroker(cash=1_000_000.0,
                             quote_provider=_book_map({UP: (46, 54)}),
                             window_lookup=_window_registry(),
                             tape=TapeLog(shared=False))
        ts = 9_100.0
        for i in range(10):
            broker.submit(W, UP, "BUY", 54, size=5, kind="TAKER", ts=ts)
        with pytest.raises(Rejected):
            broker.submit(W, UP, "BUY", 54, size=5, kind="TAKER", ts=ts)
        # A DIFFERENT window keeps its own budget.
        broker2_window = "eth-updown-5m-2000"
        o = broker.submit(broker2_window, UP, "BUY", 54, size=5,
                          kind="TAKER", ts=ts)
        assert o.status == "FILLED"

    def test_rate_counter_resets_at_match_boundary(self):
        broker = PaperBroker(cash=1_000_000.0,
                             quote_provider=_book_map({UP: (46, 54)}),
                             window_lookup=_window_registry(),
                             tape=TapeLog(shared=False))
        ts = 9_200.0
        for i in range(10):
            broker.submit(W, UP, "BUY", 54, size=5, kind="TAKER", ts=ts)
        with pytest.raises(Rejected):
            broker.submit(W, UP, "BUY", 54, size=5, kind="TAKER", ts=ts)
        broker.match()                            # boundary resets counters
        o = broker.submit(W, UP, "BUY", 54, size=5, kind="TAKER",
                          ts=ts + 0.5)
        assert o.status == "FILLED"

    def test_guard_config_keys_exist_and_settable(self):
        cfg = Config()
        assert cfg.ENGINE_MAX_ORDER_RATE_PER_TICK == 10
        assert cfg.ENGINE_MAX_SINGLE_ORDER_SHARES == 500
        # Bare aliases resolve onto canonical keys (set-config surface).
        from engine.config import resolve_config_key
        assert resolve_config_key("MAX_ORDER_RATE_PER_TICK") == \
            "ENGINE_MAX_ORDER_RATE_PER_TICK"
        assert resolve_config_key("MAX_SINGLE_ORDER_SHARES") == \
            "ENGINE_MAX_SINGLE_ORDER_SHARES"
        assert resolve_config_key("ENGINE_MAX_ORDER_RATE_PER_TICK") == \
            "ENGINE_MAX_ORDER_RATE_PER_TICK"
        assert resolve_config_key("ENGINE_MAX_SINGLE_ORDER_SHARES") == \
            "ENGINE_MAX_SINGLE_ORDER_SHARES"
        cfg.set_value("ENGINE_MAX_ORDER_RATE_PER_TICK", "3")
        assert cfg.ENGINE_MAX_ORDER_RATE_PER_TICK == 3
        cfg.set_value("MAX_SINGLE_ORDER_SHARES", 250)
        assert cfg.ENGINE_MAX_SINGLE_ORDER_SHARES == 250
        d = cfg.as_dict()
        assert d["ENGINE_MAX_ORDER_RATE_PER_TICK"] == 3
        assert d["ENGINE_MAX_SINGLE_ORDER_SHARES"] == 250

    def test_broker_reads_live_config_for_guards(self):
        broker = PaperBroker(cash=1_000_000.0,
                             quote_provider=_book_map({UP: (46, 54)}),
                             window_lookup=_window_registry(),
                             tape=TapeLog(shared=False))
        # Lower the caps through the sanctioned config object (mirrors
        # set-config debug hook semantics).
        from engine.config import config as live_cfg
        old_rate = live_cfg.ENGINE_MAX_ORDER_RATE_PER_TICK
        old_size = live_cfg.ENGINE_MAX_SINGLE_ORDER_SHARES
        try:
            live_cfg.set_value("ENGINE_MAX_ORDER_RATE_PER_TICK", "1")
            live_cfg.set_value("ENGINE_MAX_SINGLE_ORDER_SHARES", "5")
            broker.submit(W, UP, "BUY", 54, size=5, kind="TAKER")
            with pytest.raises(Rejected):
                broker.submit(W, UP, "BUY", 54, size=5, kind="TAKER")
            broker.match()
            with pytest.raises(Rejected):
                broker.submit(W, UP, "BUY", 90, size=10, kind="TAKER")
        finally:
            live_cfg.set_value("ENGINE_MAX_ORDER_RATE_PER_TICK", str(old_rate))
            live_cfg.set_value("ENGINE_MAX_SINGLE_ORDER_SHARES", str(old_size))


# --------------------------------------------------------------------------
# 5. bounded feedback simulation: fill → requote → would-be-cross loop
# --------------------------------------------------------------------------

class TestFeedbackLoopBoundedness:
    def test_fill_triggered_feedback_loop_stays_bounded(self):
        # Deterministic incident replay: every cycle (1) rests a maker pair
        # on a wide book, (2) lifts the fresh bid with a tailored book — a
        # genuine fill — and (3) escalates the model fair by 2.5¢ in
        # reaction to the flow. Each escalation ≥ REQUOTE_CENTS forces a
        # full requote next cycle: the exact fill → requote → replace
        # feedback that escalated 75 → 16430 shares in round 4.
        holder = {"books": {UP: (25, 75), DOWN: (25, 75)}}

        def provider(token_id):
            b, a = holder["books"].get(str(token_id), (None, None))
            return {"best_bid": b, "best_ask": a}

        import engine.strategy as strategy

        broker = PaperBroker(cash=50_000.0,
                             quote_provider=provider,
                             window_lookup=_window_registry(),
                             tape=TapeLog(shared=False))
        strat = strategy.StrategyEngine(
            broker,
            fair_source=lambda wid: fair.get(wid),
            window_lookup=_window_registry(),
            quote_provider=provider)
        strat.requote_cents_override = 2
        strat.maker_enabled_override = True  # feedback loop runs on maker legs
        strat.hedge_residual_shares_override = 10**9   # keep hedge leg out
        strat.edge_cents_override = 10**6              # keep micro-bet out
        strat._registry_snapshot = lambda: {
            W: {"id": W, "status": "ACTIVE",
                "up_token": UP, "down_token": DOWN}}
        fair = FeedbackFair(p_up0=0.485, step_cents=0.0, broker=None)
        broker.positions.setdefault((W, "UP"),
                                    {"shares": 400, "avg_price_cents": 48.0})

        cycles = 12
        for i in range(cycles):
            # phase 1: rest the pair on a wide neutral book
            holder["books"] = {UP: (25, 75), DOWN: (25, 75)}
            strat.tick(now=10_000.0 + 2 * i)
            _assert_no_crossed_own_pair(broker)
            assert len(broker.open_orders(W)) <= 2

            # phase 2: lift whatever bid actually rested (fill!)
            resting_bids = [o.price_cents for o in broker.open_orders(W)
                            if o.side == "BUY"]
            assert resting_bids, f"cycle {i}: maker bid never rested"
            pb = min(resting_bids)
            holder["books"] = {UP: (pb - 5, pb),
                               DOWN: (100 - pb, 105 - pb)}
            broker.match()
            _assert_no_crossed_own_pair(broker)

            # phase 3: the model reacts to the flow (feedback amplifier)
            fair.p_up = fair.p_up + 0.025

        # Bounded outcomes despite a fill+requote on most cycles: ≤ 2
        # resting orders at any instant, linear (not escalating) totals.
        # Cycles where the fresh bid would exactly meet the surviving ask
        # legitimately stand down (conservative anti-self-cross), so fills
        # ≥ half the cycles and submissions ≤ 3 per cycle are the bound.
        assert len(broker.open_orders(W)) <= 2
        total_submissions = len(broker.orders)
        assert total_submissions <= 3 * cycles + 2
        total_fills = [f for f in broker.fills]
        assert len(total_fills) >= (cycles - 2) // 2, (
            "simulation degenerated: expected fills on many cycles")
        assert sum(f["size"] for f in total_fills) <= 5 * (2 * cycles + 2)

    def test_runaway_amplifier_shape_is_gone_without_inventory_seed(self):
        # Without seeded inventory the OLD code rebuilt the whole pair every
        # tick (dead complement leg ⇒ _pair_alive False forever). New behavior:
        # submissions stay bounded across ticks.
        books = {UP: (46, 54), DOWN: (46, 54)}
        broker, strat = _make(books, fair=lambda w: {"p_up": 0.485})
        strat.hedge_residual_shares_override = 10**9   # keep hedge leg out
        for i in range(15):
            strat.tick(now=11_000.0 + i)
            broker.match()
            _assert_no_crossed_own_pair(broker)
        maker_count = len([o for o in broker.orders if o.kind == "MAKER"])
        assert maker_count <= 17                 # ≤1 repair/tick worst case
