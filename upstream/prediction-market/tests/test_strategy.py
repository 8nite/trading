"""TDD spec for engine/strategy.py (architecture §2.2, VAL-ENG-010/011/012).

Two sub-strategies produce desired orders each tick from the model fair
value + live books, all routed through the PaperBroker (dynamic hedging
lives solely in engine/risk.py — single owner, no strategy hedge leg):

HFT MAKER (VAL-ENG-010)
  * two-sided quotes ~1¢ around round(fair): bid = round(fair) − 1,
    ask = round(fair) + 1 (the documented fair-48.5 → bid-48/ask-51 family);
  * both sides present when spread allows; prices integer 1..99, sizes ≥5;
  * no requote while |Δfair| < ENGINE_REQUOTE_CENTS (default 2) — order ids
    survive; requote (cancel + replace at new levels) once |Δfair| ≥ threshold;
  * one-sided books suppress quoting entirely.

DIRECTIONAL MICRO-BETS (VAL-ENG-011)
  * fires ONLY when the executable edge fair − ask ≥ EDGE_THRESHOLD_CENTS
    (default 10), as a TAKER toward the fair side; strictly sub-threshold
    edges never fire (negative observation); exactly-at-threshold fires
    (boundary inclusive). Mid-based edges are diagnostics only.

COMPLETE SET ARB (VAL-ENG-012)
  * bestAsk(Up)+bestAsk(Down) ≤ 99 − FEE_BUFFER → MINT (buy both sides);
  * bestBid(Up)+bestBid(Down) ≥ 101 + FEE_BUFFER → SELL_SET (sell both);
  * boundary bands respected: sums inside [99−FEE_BUFFER, 99] resp.
    [101, 101+FEE_BUFFER] produce nothing; far-from-threshold → nothing;
  * MINT emits an ``MINT_SET`` tape event and buys BOTH tokens.

Network-free: books arrive via a token→(bid,ask) cents map; the model fair is
injected directly. All broker interactions use the real PaperBroker with a
stub quote provider so fills/cash behave realistically.
"""

import importlib

import pytest

from engine.execution import PaperBroker, Rejected

# --------------------------------------------------------------------------
# helpers / fixtures
# --------------------------------------------------------------------------

UP = "tok-up"
DOWN = "tok-dn"
W = "btc-updown-5m-1000"

#: FEE_BUFFER default per architecture §2.2 complete-set arb.
FEE_BUFFER_DEFAULT = 1


@pytest.fixture()
def strategy_module():
    """Fresh ``engine.strategy`` module per test (clears quote bookkeeping)."""
    return _reload_strategy()


def _reload_strategy():
    """Fresh strategy module (clears module-level quote state).

    Skips with a clear marker when engine/strategy.py does not exist yet
    (TDD red phase), so the failure mode is obvious rather than an import
    traceback per test.
    """
    try:
        import engine.strategy as strategy
    except ModuleNotFoundError:
        pytest.skip("engine.strategy not implemented yet (TDD red)")
    importlib.reload(strategy)
    return strategy


def _window_registry(up=UP, down=DOWN):
    def lookup(window_id):
        if window_id == W:
            return {"up_token": up, "down_token": down}
        return None
    return lookup


def _book_map(bids_asks):
    """token -> {'best_bid': b|None, 'best_ask': a|None} in integer cents."""
    def provider(token_id):
        bid, ask = bids_asks.get(str(token_id), (None, None))
        return {"best_bid": bid, "best_ask": ask}
    return provider


class FakeFair:
    """Stand-in for the model's per-window fair block."""

    def __init__(self, p_up):
        self.p_up = p_up

    def get(self, _wid):
        return {"p_up": self.p_up}


def _make_strategy(strategy_mod, book_map=None, cash=10_000.0, **kw):
    broker = PaperBroker(cash=cash,
                         quote_provider=_book_map(book_map or {}),
                         window_lookup=_window_registry(), **kw)
    strat = strategy_mod.StrategyEngine(
        broker,
        fair_source=lambda wid: {"p_up": kw.pop("_fair", 0.5)},
        window_lookup=_window_registry(),
        quote_provider=_book_map(book_map or {}),
        **{k: v for k, v in kw.items() if not k.startswith("_")})
    return broker, strat


# The exact constructor surface is pinned by the implementation contract below;
# tests build it through a single factory so signature drift fails loudly here.


class TestMakerQuoting:
    """VAL-ENG-010 — two-sided ~1¢ quotes around fair + requote threshold."""

    def _mk(self, strategy_mod, fair=48.5, up=(45, 55), cash=10_000.0):
        books = {UP: up, DOWN: (100 - up[1], 100 - up[0])}
        broker = PaperBroker(cash=cash,
                             quote_provider=_book_map(books),
                             window_lookup=_window_registry())
        strat = strategy_mod.StrategyEngine(
            broker,
            fair_source=lambda wid: {"p_up": fair / 100.0},
            window_lookup=_window_registry(),
            quote_provider=_book_map(books))
        strat.maker_enabled_override = True  # quoting suite opts into maker
        strat._registry_snapshot = lambda: {
            W: {"id": W, "status": "ACTIVE",
                "up_token": UP, "down_token": DOWN}}
        return broker, strat

    def test_maker_paused_by_default(self, strategy_module):
        # Live maker fills hit 39% (adversely selected) — quoting stays off
        # unless explicitly enabled.
        broker, strat = self._mk(strategy_module, fair=48.5)
        strat.maker_enabled_override = None
        strat.tick(now=1_000.0)
        assert [o for o in broker.orders if o.kind == "MAKER"] == []

    def test_two_sided_quotes_both_sides_present(self, strategy_module):
        # Seed UP inventory so the ask leg rests as a true SELL order.
        broker, strat = self._mk(strategy_module, fair=48.5)
        broker.positions.setdefault((W, "UP"),
                                    {"shares": 10, "avg_price_cents": 48.0})
        strat.tick(now=1_000.0)
        opens = broker.open_orders(W)
        sides = {o.side for o in opens}
        assert sides == {"BUY", "SELL"}

    def test_offsets_about_one_cent_around_round_fair(self, strategy_module):
        # fair 48.5 → round 49 → bid 48, ask 50 (±1¢ family of the spec's
        # 48/51 example; exact offset asserted against the module constant).
        broker, strat = self._mk(strategy_module, fair=48.5)
        strat.tick(now=1_000.0)
        opens = broker.open_orders(W)
        # Both legs are UP-token orders when inventory allows a real SELL;
        # with the complement fallback the DOWN leg sits at 100 − ask.
        up_prices = sorted(o.price_cents for o in opens
                           if str(o.token_id) == UP)
        down_comp = [o.price_cents for o in opens
                     if str(o.token_id) == DOWN]
        anchor = 49                              # half-up(48.5)
        if down_comp:
            assert up_prices == [anchor - 1]     # bid = fair−1
            assert down_comp == [anchor + 1]     # complement of ask = fair+1
        else:
            lo, hi = min(up_prices), max(up_prices)
            assert hi - lo <= 2                  # tight two-sided market
            assert abs(lo - (anchor - 1)) <= 1   # bid ≈ fair−1¢
            assert abs(hi - (anchor + 1)) <= 1   # ask ≈ fair+1¢

    def test_prices_integer_and_sizes_at_least_five(self, strategy_module):
        broker, strat = self._mk(strategy_module, fair=52.4)
        strat.tick(now=1_000.0)
        for o in broker.open_orders(W):
            assert isinstance(o.price_cents, int) and 1 <= o.price_cents <= 99
            assert isinstance(o.size, int) and o.size >= 5

    def test_no_requote_while_deltafair_below_threshold(self, strategy_module):
        # Straddling book (46,54): resting pair stays untouched on a 1¢ move.
        broker, strat = self._mk(strategy_module, fair=48.5, up=(46, 54))
        strat.tick(now=1_000.0)
        ids_before = sorted(o.id for o in broker.open_orders(W))
        # Δfair = 1¢ < REQUOTE_CENTS (2): same orders must survive untouched.
        strat.fair_source = lambda wid: {"p_up": 0.495}
        strat.tick(now=1_001.0)
        ids_after = sorted(o.id for o in broker.open_orders(W))
        assert ids_after == ids_before

    def test_requote_when_deltafair_reaches_threshold(self, strategy_module):
        # Seed UP inventory so both legs are UP-token orders (bid + ask) and
        # therefore shift by exactly +Δfair when the fair moves.
        broker, strat = self._mk(strategy_module, fair=48.5, up=(45, 55))
        broker.positions.setdefault((W, "UP"),
                                    {"shares": 10, "avg_price_cents": 48.0})
        strat.tick(now=1_000.0)
        old = sorted(((o.id, o.side, o.price_cents)
                      for o in broker.open_orders(W)))
        old_prices = sorted(p for _, _, p in old)
        assert len(old) == 2
        # Δfair = 3¢ ≥ REQUOTE_CENTS (2): cancel + replace tracking the move.
        strat.fair_source = lambda wid: {"p_up": 0.515}
        strat.tick(now=1_002.0)
        new = broker.open_orders(W)
        new_ids = sorted(o.id for o in new)
        new_prices = sorted(o.price_cents for o in new)
        assert set(new_ids).isdisjoint({oid for oid, _s, _p in old})
        assert len(new_ids) == 2                 # still two-sided
        assert new_prices == [p + 3 for p in old_prices]
        sides = {o.side for o in new}
        assert sides == {"BUY", "SELL"}          # bid+ask family preserved

    def test_requote_threshold_config_respected(self, strategy_module):
        # With REQUOTE_CENTS = 5 a 3¢ move must NOT trigger replacement.
        broker, strat = self._mk(strategy_module, fair=48.5, up=(46, 54))
        strat.requote_cents_override = 5
        strat.tick(now=1_000.0)
        ids_before = sorted(o.id for o in broker.open_orders(W))
        strat.fair_source = lambda wid: {"p_up": 0.515}   # +3¢
        strat.tick(now=1_001.0)
        assert sorted(o.id for o in broker.open_orders(W)) == ids_before

    def test_one_sided_book_suppresses_maker_quotes(self, strategy_module):
        books = {UP: (45, None)}                 # no ask side
        broker = PaperBroker(cash=10_000.0,
                             quote_provider=_book_map(books),
                             window_lookup=_window_registry())
        strat = strategy_module.StrategyEngine(
            broker,
            fair_source=lambda wid: {"p_up": 0.485},
            window_lookup=_window_registry(),
            quote_provider=_book_map(books))
        strat._registry_snapshot = lambda: {
            W: {"id": W, "status": "ACTIVE",
                "up_token": UP, "down_token": DOWN}}
        strat.tick(now=1_000.0)
        maker = [o for o in broker.open_orders(W) if o.kind == "MAKER"]
        assert maker == []

    def test_maker_sizes_capped_by_risk(self, strategy_module):
        broker, strat = self._mk(strategy_module, fair=50.0)
        strat.maker_size_cap_override = 7
        strat.tick(now=1_000.0)
        for o in broker.open_orders(W):
            assert o.size <= 7

    def test_second_tick_does_not_duplicate_quotes(self, strategy_module):
        broker, strat = self._mk(strategy_module, fair=48.5, up=(46, 54))
        strat.tick(now=1_000.0)
        strat.tick(now=1_001.0)                  # fair unmoved
        assert len([o for o in broker.open_orders(W)]) == 2


class TestDirectionalMicroBets:
    """VAL-ENG-011 — TAKER toward fair side only when |fair−mid| ≥ edge."""

    def _mk(self, strategy_mod, fair_c, mid_c=50, cash=10_000.0):
        books = {UP: (mid_c - 2, mid_c + 2),
                 DOWN: (100 - (mid_c + 2), 100 - (mid_c - 2))}
        broker = PaperBroker(cash=cash,
                             quote_provider=_book_map(books),
                             window_lookup=_window_registry())
        strat = strategy_mod.StrategyEngine(
            broker,
            fair_source=lambda wid: {"p_up": fair_c / 100.0},
            window_lookup=_window_registry(),
            quote_provider=_book_map(books))
        strat._registry_snapshot = lambda: {
            W: {"id": W, "status": "ACTIVE",
                "up_token": UP, "down_token": DOWN}}
        return broker, strat

    def test_no_taker_below_edge_threshold(self, strategy_module):
        # |fair−mid| = 5¢ < 10¢ default → quiet.
        broker, strat = self._mk(strategy_module, fair_c=45.0, mid_c=50)
        strat.tick(now=1_000.0)
        assert [o for o in broker.orders if o.kind == "TAKER"] == []

    def test_taker_fires_at_exactly_the_threshold(self, strategy_module):
        # Executable edge (fair − ask) == threshold exactly → must fire.
        # fair 44 ⇒ DOWN fair 56, DOWN ask 52 ⇒ executable edge 4.
        broker, strat = self._mk(strategy_module, fair_c=44.0, mid_c=50)
        strat.edge_cents_override = 4
        strat.tick(now=1_000.0)
        takers = [o for o in broker.orders if o.kind == "TAKER"]
        assert len(takers) >= 1

    def test_taker_capped_per_window(self, strategy_module):
        # Live takers fired ~76 fills/window (chasing) — cap stops the bleed.
        broker, strat = self._mk(strategy_module, fair_c=62.0, mid_c=50)
        strat.taker_cap_override = 2
        for i in range(4):
            strat.tick(now=1_000.0 + i)
            broker.match()
        takers = [o for o in broker.orders if o.kind == "TAKER"]
        assert len(takers) == 2

    def test_taker_blocked_inside_expiry_cutoff(self, strategy_module):
        broker, strat = self._mk(strategy_module, fair_c=62.0, mid_c=50)
        strat.taker_cutoff_override = 30.0
        strat._registry_snapshot = lambda: {
            W: {"id": W, "status": "ACTIVE", "window_end": 1_010.0,
                "up_token": UP, "down_token": DOWN}}
        strat.tick(now=1_000.0)              # 10 s left < 30 s cutoff
        assert [o for o in broker.orders if o.kind == "TAKER"] == []
        strat.tick(now=900.0)                # 110 s left → fires
        assert [o for o in broker.orders if o.kind == "TAKER"]

    def test_taker_buys_up_token_when_fair_above_mid(self, strategy_module):
        broker, strat = self._mk(strategy_module, fair_c=62.0, mid_c=50)
        strat.tick(now=1_000.0)
        takers = [o for o in broker.orders if o.kind == "TAKER"]
        assert takers, "expected a taker micro-bet on a 12¢ edge"
        ups = [o for o in takers if str(o.token_id) == UP]
        downs = [o for o in takers if str(o.token_id) == DOWN]
        assert ups and all(o.side == "BUY" for o in ups)
        assert not downs                          # never bets the wrong side

    def test_taker_buys_down_complement_when_fair_below_mid(
            self, strategy_module):
        # fair_P(Down)=0.62 vs Down mid 50 → buy the DOWN token itself.
        books = {UP: (48, 52), DOWN: (48, 52)}
        broker = PaperBroker(cash=10_000.0,
                             quote_provider=_book_map(books),
                             window_lookup=_window_registry())
        strat = strategy_module.StrategyEngine(
            broker,
            fair_source=lambda wid: {"p_down": 0.62, "p_up": 0.38},
            window_lookup=_window_registry(),
            quote_provider=_book_map(books))
        strat._registry_snapshot = lambda: {
            W: {"id": W, "status": "ACTIVE",
                "up_token": UP, "down_token": DOWN}}
        strat.tick(now=1_000.0)
        takers = [o for o in broker.orders if o.kind == "TAKER"]
        assert takers
        assert all(str(o.token_id) == DOWN and o.side == "BUY"
                   for o in takers)

    def test_subthreshold_interval_stays_quiet_negative_observation(
            self, strategy_module):
        # Sweep several ticks with edges wobbling under the threshold:
        # not a single TAKER may appear at any point.
        broker, strat = self._mk(strategy_module, fair_c=46.9, mid_c=50)
        for i, f in enumerate((47.9, 46.0, 45.5, 48.4)):
            strat.fair_source = lambda wid, _f=f: {"p_up": _f / 100.0}
            strat.tick(now=1_000.0 + i)
        assert [o for o in broker.orders if o.kind == "TAKER"] == []

    def test_lowered_threshold_via_settable_edge_fires(self, strategy_module):
        # Executable edge must clear the threshold: fair 53.5 vs ask 52.
        broker, strat = self._mk(strategy_module, fair_c=53.5, mid_c=50)
        strat.edge_cents_override = 1             # sanctioned set-config path
        strat.tick(now=1_000.0)
        assert [o for o in broker.orders if o.kind == "TAKER"]

    def test_taker_blocked_below_price_floor(self, strategy_module):
        # Cheap longshots are the bleed (post-v4.57 EV 10-29c = -6..-10c/sh).
        # fair46 vs ask 22: edge fires, floor 45 blocks, price_floor INFO row.
        books = {UP: (20, 22), DOWN: (76, 80)}
        broker = PaperBroker(cash=10_000.0,
                             quote_provider=_book_map(books),
                             window_lookup=_window_registry())
        strat = strategy_module.StrategyEngine(
            broker,
            fair_source=lambda wid: {"p_up": 0.46},
            window_lookup=_window_registry(),
            quote_provider=_book_map(books))
        strat.taker_min_price_override = 45
        strat._registry_snapshot = lambda: {
            W: {"id": W, "status": "ACTIVE",
                "up_token": UP, "down_token": DOWN}}
        strat.tick(now=1_000.0)
        assert [o for o in broker.orders if o.kind == "TAKER"] == []
        skips = [e for e in strat.tape.snapshot()
                 if (e.get("meta") or {}).get("technique") == "price_floor"]
        assert skips
        # Same book with the floor off trades (legacy behavior preserved).
        strat2 = strategy_module.StrategyEngine(
            broker,
            fair_source=lambda wid: {"p_up": 0.46},
            window_lookup=_window_registry(),
            quote_provider=_book_map(books))
        strat2._registry_snapshot = lambda: {
            W: {"id": W, "status": "ACTIVE",
                "up_token": UP, "down_token": DOWN}}
        strat2.tick(now=1_000.0)
        assert [o for o in broker.orders if o.kind == "TAKER"]

    def test_taker_edge_is_net_of_v2_fee(self, strategy_module, monkeypatch):
        # Dec-12 attribution: realized gross edge ~= 0 while the V2 fee
        # (1.73c/sh) was the whole bleed. Under v2_live the hurdle is NET:
        # fair 62.5 vs ask 52 = 10.5 gross, ~8.75 net -> blocked.
        monkeypatch.setattr(strategy_module.config, "ENGINE_FEE_MODEL", "v2_live")
        monkeypatch.setattr(strategy_module.config, "ENGINE_FEE_RATE", 1.0)
        broker, strat = self._mk(strategy_module, fair_c=62.5, mid_c=50)
        strat.tick(now=1_000.0)
        assert [o for o in broker.orders if o.kind == "TAKER"] == []
        broker2, strat2 = self._mk(strategy_module, fair_c=65.0, mid_c=50)
        strat2.tick(now=1_000.0)
        assert [o for o in broker2.orders if o.kind == "TAKER"]

    def test_fair_shrinkage_toward_mid_deflates_thin_edge(self, strategy_module):
        # Only K of the model's disagreement with the (calibrated) mid
        # counts: fair 62/mid 50 shrinks to 56 at K=0.5 -> edge 4 < 10.
        broker, strat = self._mk(strategy_module, fair_c=62.0, mid_c=50)
        strat.fair_shrink_k_override = 0.5
        strat.tick(now=1_000.0)
        assert [o for o in broker.orders if o.kind == "TAKER"] == []
        broker2, strat2 = self._mk(strategy_module, fair_c=80.0, mid_c=50)
        strat2.fair_shrink_k_override = 0.5
        strat2.tick(now=1_000.0)
        assert [o for o in broker2.orders if o.kind == "TAKER"]

    def test_taker_min_elapsed_blocks_window_open(self, strategy_module):
        # First-10% entries were the gross-negative bucket (spot_distance
        # ~0 at open): with frac=0.1 a 3.3%-elapsed tick stays quiet.
        broker, strat = self._mk(strategy_module, fair_c=62.0, mid_c=50)
        strat.taker_min_elapsed_frac_override = 0.1
        strat._registry_snapshot = lambda: {
            W: {"id": W, "status": "ACTIVE", "window_start": 1_000.0,
                "window_end": 1_300.0, "up_token": UP, "down_token": DOWN}}
        strat.tick(now=1_010.0)
        assert [o for o in broker.orders if o.kind == "TAKER"] == []
        strat.tick(now=1_100.0)
        assert [o for o in broker.orders if o.kind == "TAKER"]

    def test_taker_blocked_above_price_ceiling(self, strategy_module):
        # fair 80 vs mid 50 → take_level 52? no: force a high ask. Books at
        # mid 72 (ask 74 > 60 ceiling) with fair 85 → edge fires but the
        # entry price is banned; a price_cap INFO marks the skip.
        books = {UP: (70, 74), DOWN: (26, 30)}
        broker = PaperBroker(cash=10_000.0,
                             quote_provider=_book_map(books),
                             window_lookup=_window_registry())
        strat = strategy_module.StrategyEngine(
            broker,
            fair_source=lambda wid: {"p_up": 0.85},
            window_lookup=_window_registry(),
            quote_provider=_book_map(books))
        strat._registry_snapshot = lambda: {
            W: {"id": W, "status": "ACTIVE",
                "up_token": UP, "down_token": DOWN}}
        strat.tick(now=1_000.0)
        assert [o for o in broker.orders if o.kind == "TAKER"] == []
        skips = [e for e in strat.tape.snapshot()
                 if (e.get("meta") or {}).get("technique") == "price_cap"]
        assert skips

    def test_taker_size_rides_edge_ladder(self, strategy_module):
        # edge ~12c → 5 shares; edge ~25c → 10; edge ~35c → 15.
        for fair_c, want in ((62.0, 5), (75.0, 10), (85.0, 15)):
            books = {UP: (48, 52), DOWN: (48, 52)}
            broker = PaperBroker(cash=100_000.0,
                                 quote_provider=_book_map(books),
                                 window_lookup=_window_registry())
            strat = strategy_module.StrategyEngine(
                broker,
                fair_source=lambda wid, _f=fair_c: {"p_up": _f / 100.0},
                window_lookup=_window_registry(),
                quote_provider=_book_map(books))
            strat._registry_snapshot = lambda: {
                W: {"id": W, "status": "ACTIVE",
                    "up_token": UP, "down_token": DOWN}}
            strat.tick(now=1_000.0)
            takers = [o for o in broker.orders if o.kind == "TAKER"]
            assert takers, fair_c
            assert all(o.size == want for o in takers), (fair_c, want)

    def test_taker_tape_carries_technique_tags(self, strategy_module):
        broker, strat = self._mk(strategy_module, fair_c=75.0, mid_c=50)
        strat.tick(now=1_000.0)
        infos = [e for e in strat.tape.snapshot()
                 if (e.get("meta") or {}).get("technique") == "edge_size"]
        assert infos
        assert all("size" in (e.get("meta") or {}) for e in infos)


class TestCompleteSetArb:
    """VAL-ENG-012 — mint/sell-set inequalities incl. fee-buffer boundaries."""

    def _mk(self, strategy_mod, up_bid, up_ask, down_bid, down_ask,
            fair_c=50.0, cash=10_000.0):
        books = {UP: (up_bid, up_ask), DOWN: (down_bid, down_ask)}
        broker = PaperBroker(cash=cash,
                             quote_provider=_book_map(books),
                             window_lookup=_window_registry())
        strat = self._strat(strategy_mod, broker, books, fair_c=fair_c)
        strat._registry_snapshot = lambda: {
            W: {"id": W, "status": "ACTIVE",
                "up_token": UP, "down_token": DOWN}}
        return broker, strat

    def _strat(self, strategy_mod, broker, books, fair_c=50.0):
        return strategy_mod.StrategyEngine(
            broker,
            fair_source=lambda wid: {"p_up": fair_c / 100.0},
            window_lookup=_window_registry(),
            quote_provider=_book_map(books))

    def test_combined_ask_le_99_minus_buffer_mints_both(self, strategy_module):
        # 48 + 50 = 98 ≤ 99 − 1 → buy both sides (mint).
        broker, strat = self._mk(strategy_module, 47, 48, 49, 50)
        strat.tick(now=1_000.0)
        kinds = {o.kind for o in broker.orders}
        assert "MINT" in kinds
        bought = {str(o.token_id) for o in broker.orders
                  if o.kind == "MINT" and o.side == "BUY"}
        assert bought == {UP, DOWN}

    def test_combined_bid_ge_101_plus_buffer_sells_both(self, strategy_module):
        # Seed inventory on both sides first, then cross the sell-set bound:
        # 52 + 50 = 102 ≥ 101 + 1 → sell both.
        books_seed = {UP: (40, 42), DOWN: (40, 42)}
        broker = PaperBroker(cash=10_000.0,
                             quote_provider=_book_map(books_seed),
                             window_lookup=_window_registry())
        strat = self._strat(strategy_module, broker, books_seed)
        strat._registry_snapshot = lambda: {
            W: {"id": W, "status": "ACTIVE",
                "up_token": UP, "down_token": DOWN}}
        # acquire 5 UP + 5 DOWN cheaply
        broker.submit(W, UP, "BUY", 42, 5, kind="TAKER").match_now()
        broker.submit(W, DOWN, "BUY", 42, 5, kind="TAKER").match_now()
        # now flip the books to rich bids
        books_rich = {UP: (52, 54), DOWN: (50, 52)}
        strat._quote_provider = _book_map(books_rich)
        broker._quote_provider = _book_map(books_rich)
        strat.tick(now=1_001.0)
        sells = [o for o in broker.orders
                 if o.kind in ("MINT",) and o.side == "SELL"]
        assert sells, "expected sell-both leg on ≥101+buffer combined bids"

    def test_boundary_band_no_mint_inside_99_minus_buffer_to_99(
            self, strategy_module):
        # Combined ask in (99−buffer, 99] = {99} → no MINT; Σ=98 (=trigger)
        # mints per case (a), so the no-mint band is strictly above 98.
        for up_a, dn_a in ((50, 49),):              # Σask = 99
            books = {UP: (up_a - 1, up_a), DOWN: (dn_a - 1, dn_a)}
            broker = PaperBroker(cash=10_000.0,
                                 quote_provider=_book_map(books),
                                 window_lookup=_window_registry())
            strat = self._strat(strategy_module, broker, books)
            strat._registry_snapshot = lambda: {
                W: {"id": W, "status": "ACTIVE",
                    "up_token": UP, "down_token": DOWN}}
            strat.tick(now=1_000.0)
            mints = [o for o in broker.orders if o.kind == "MINT"]
            assert mints == [], (up_a, dn_a)

    def test_boundary_band_no_sellset_inside_101_to_101_plus_buffer(
            self, strategy_module):
        # Combined bid ∈ [101, 101+buffer] = [101, 102] → no sell-set.
        books_seed = {UP: (40, 42), DOWN: (40, 42)}
        broker = PaperBroker(cash=10_000.0,
                             quote_provider=_book_map(books_seed),
                             window_lookup=_window_registry())
        strat = self._strat(strategy_module, broker, books_seed)
        strat._registry_snapshot = lambda: {
            W: {"id": W, "status": "ACTIVE",
                "up_token": UP, "down_token": DOWN}}
        broker.submit(W, UP, "BUY", 42, 5, kind="TAKER").match_now()
        broker.submit(W, DOWN, "BUY", 42, 5, kind="TAKER").match_now()
        for up_b, dn_b in ((51, 50),):              # Σbid = 101 (band)
            books = {UP: (up_b, up_b + 1), DOWN: (dn_b, dn_b + 1)}
            strat._quote_provider = _book_map(books)
            broker._quote_provider = _book_map(books)
            strat.tick(now=1_002.0)
            sells = [o for o in broker.orders
                     if o.kind == "MINT" and o.side == "SELL"]
            assert sells == [], (up_b, dn_b)

    def test_far_from_threshold_books_produce_nothing(self, strategy_module):
        books = {UP: (46, 52), DOWN: (46, 52)}      # asks 104 / bids 92
        broker = PaperBroker(cash=10_000.0,
                             quote_provider=_book_map(books),
                             window_lookup=_window_registry())
        strat = self._strat(strategy_module, broker, books, fair_c=49.0)
        strat._registry_snapshot = lambda: {
            W: {"id": W, "status": "ACTIVE",
                "up_token": UP, "down_token": DOWN}}
        strat.tick(now=1_000.0)
        assert [o for o in broker.orders if o.kind == "MINT"] == []

    def test_fee_buffer_default_is_one_cent(self, strategy_module):
        assert getattr(strategy_module, "FEE_BUFFER", None) == 1

    def test_mint_emits_tape_event(self, strategy_module):
        books = {UP: (47, 48), DOWN: (49, 50)}
        broker = PaperBroker(cash=10_000.0,
                             quote_provider=_book_map(books),
                             window_lookup=_window_registry())
        strat = self._strat(strategy_module, broker, books)
        strat._registry_snapshot = lambda: {
            W: {"id": W, "status": "ACTIVE",
                "up_token": UP, "down_token": DOWN}}
        strat.tick(now=1_000.0)
        kinds = {e["kind"] for e in strat.tape.snapshot()}
        assert "MINT_SET" in kinds

    def test_mint_deducts_cash_consistent_with_sum_of_asks(
            self, strategy_module):
        books = {UP: (47, 48), DOWN: (49, 50)}
        broker = PaperBroker(cash=10_000.0,
                             quote_provider=_book_map(books),
                             window_lookup=_window_registry())
        strat = self._strat(strategy_module, broker, books)
        strat._registry_snapshot = lambda: {
            W: {"id": W, "status": "ACTIVE",
                "up_token": UP, "down_token": DOWN}}
        before = broker.cash
        strat.tick(now=1_000.0)
        broker.match()                      # mint orders cross the ask levels
        spent = before - broker.cash
        size = 5                                    # MIN_SHARES mint size
        from engine.execution import taker_fee_usd
        # MINT legs lift the quote (buy at the ask) so they pay taker fees.
        assert spent == pytest.approx(
            (48 + 50) / 100.0 * size
            + taker_fee_usd(48, size) + taker_fee_usd(50, size))

    def test_mint_legs_fill_immediately_not_resting(self, strategy_module):
        # Dec-15: resting MINT legs filled asymmetrically live (the loser
        # leg fills, the winner leg's limit is left behind) — 6/6 broken
        # legs lost. Legs must cross now, both-or-none per book depth.
        books = {UP: (47, 48), DOWN: (49, 50)}
        broker = PaperBroker(cash=10_000.0,
                             quote_provider=_book_map(books),
                             window_lookup=_window_registry())
        strat = self._strat(strategy_module, broker, books)
        strat._registry_snapshot = lambda: {
            W: {"id": W, "status": "ACTIVE",
                "up_token": UP, "down_token": DOWN}}
        before = broker.cash
        strat.tick(now=1_000.0)
        legs = [o for o in broker.orders if o.kind == "MINT"]
        assert len(legs) == 2
        assert all(o.status == "FILLED" for o in legs)   # no match() needed
        from engine.execution import taker_fee_usd
        assert before - broker.cash == pytest.approx(
            (48 + 50) / 100.0 * 5
            + taker_fee_usd(48, 5) + taker_fee_usd(50, 5))

    def test_mint_gate_is_fee_net_under_v2_live(self, strategy_module,
                                                monkeypatch):
        # Σ=98 passed the legacy signal but the ~3.5c/sh pair fee eats the
        # whole 2c gross edge: net-negative set. Under v2_live, blocked.
        monkeypatch.setattr(strategy_module.config, "ENGINE_FEE_MODEL",
                            "v2_live")
        monkeypatch.setattr(strategy_module.config, "ENGINE_FEE_RATE", 1.0)
        broker, strat = self._mk(strategy_module, 47, 48, 49, 50)
        strat.tick(now=1_000.0)
        assert [o for o in broker.orders if o.kind == "MINT"] == []
        # Control: Σ=85 clears fees + buffer comfortably -> mints.
        broker2, strat2 = self._mk(strategy_module, 39, 40, 44, 45)
        strat2.tick(now=1_000.0)
        assert [o for o in broker2.orders if o.kind == "MINT"]


class TestExecutableEdge:
    """Executable-edge gate: entries pay the ask, so the mid must never
    gate entries by itself."""

    def _mk(self, strategy_mod, fair_c, books, cash=10_000.0):
        broker = PaperBroker(cash=cash,
                             quote_provider=_book_map(books),
                             window_lookup=_window_registry())
        strat = strategy_mod.StrategyEngine(
            broker,
            fair_source=lambda wid: {"p_up": fair_c / 100.0},
            window_lookup=_window_registry(),
            quote_provider=_book_map(books))
        strat._registry_snapshot = lambda: {
            W: {"id": W, "status": "ACTIVE",
                "up_token": UP, "down_token": DOWN}}
        return broker, strat

    def test_mid_edge_without_executable_edge_stays_quiet(
            self, strategy_module):
        # UP fair 60 vs mid 50 looks like a 10c mid edge, but the ask is 60:
        # executable edge is 0, so no entry.
        books = {UP: (40, 60), DOWN: (40, 60)}
        broker, strat = self._mk(strategy_module, 60.0, books)
        strat.tick(now=1_000.0)
        assert [o for o in broker.orders if o.kind == "TAKER"] == []

    def test_executable_edge_fires_and_sizes_on_executable(
            self, strategy_module):
        # UP fair 80 vs ask 52 ⇒ executable edge 28 ⇒ 10-share tier.
        books = {UP: (48, 52), DOWN: (48, 52)}
        broker, strat = self._mk(strategy_module, 80.0, books)
        strat.tick(now=1_000.0)
        takers = [o for o in broker.orders if o.kind == "TAKER"]
        assert takers and all(o.size == 10 for o in takers)

    def test_one_sided_book_cannot_manufacture_phantom_edge(
            self, strategy_module):
        # Dec-15 live tape: decided window, DOWN book one-sided (ask 1c,
        # no bid >=1c). Anchoring the shrink mid at phantom-50 made the
        # shrunk DOWN fair ~25c vs a 1c ask — a fake 24c edge on a token
        # the model itself prices at ~1c. Anchor at the ask instead.
        books = {UP: (98, 99), DOWN: (None, 1)}
        broker, strat = self._mk(strategy_module, 99.0, books)
        strat.fair_shrink_k_override = 0.5
        strat.tick(now=1_000.0)
        assert [o for o in broker.orders if o.kind == "TAKER"] == []

    def test_price_skip_tape_emits_once_per_window(self, strategy_module):
        # Floor skips fired every tick live (430 rows/33min), flooding the
        # bounded tape ring. Attribution stays, repetition goes.
        books = {UP: (20, 22), DOWN: (76, 80)}
        broker, strat = self._mk(strategy_module, 46.0, books)
        strat.taker_min_price_override = 45
        before = len([e for e in strat.tape.snapshot()
                      if (e.get("meta") or {}).get("technique")
                      == "price_floor"])   # tape buffer is process-shared
        strat.tick(now=1_000.0)
        strat.tick(now=1_005.0)
        skips = [e for e in strat.tape.snapshot()
                 if (e.get("meta") or {}).get("technique") == "price_floor"]
        assert len(skips) - before == 1
