"""TDD spec for the oversell clamp (VAL-ENG-020 rounds 4-5 fix).

User-testing round 5 proved, with cent-exact fill attribution, that the
PaperBroker misbooks SELL fills whose ordered size exceeds the inventory
actually held at match time:

* ``_fill()`` booked notional/basis/realized on the ORDERED size while the
  position share count was floored via ``max(0, ...)`` — every oversold
  share injected phantom cash+realized into the ledger;
* the submit-time "no naked shorts" guard is point-in-time only: aggregate
  resting SELL exposure across multiple orders, or inventory shrinking
  between submit and match, escapes it (round-5 evidence: TRIM SELL 10@44¢
  vs held 5, SELL 15@55¢ vs held 5, SELL 30@58¢ vs held 25 — together they
  reproduce the +$12.35 residual exactly).

Required behavior pinned here:

* MATCH-TIME ENFORCEMENT — every SELL fill moves exactly
  ``min(ordered, currently_held)`` shares; ALL ledger bookings (cash,
  basis, realized PnL, fees) ride on the actually-moved shares only. After
  any match pass the ledger identity
  ``cash == deposited + realized_pnl − Σ(shares × avg_price_cents/100)``
  moves by ≤ 1e-9, for every oversell shape including the three attributed
  real-world ones and the empty-position case.
* EMPTY-POSITION SELL — clamps to ZERO movement: no fill row, no ledger
  motion, order reaches a terminal accounted-for status, and a WARN tape
  event documents the voided sell.
* EMISSION CAPS (strategy/risk layer complement) — desired SELL orders are
  capped at ``min(size, held)`` at emission so the strategy layer stops
  manufacturing oversell candidates (round-5 showed TRIM/maker sells sized
  above eventual holdings).

Network-free: books arrive through the standard integer-cent seam.
"""

import pytest

from engine.execution import PaperBroker
from engine.tape import TapeLog

UP = "tok-up"
DOWN = "tok-dn"
W = "btc-updown-5m-1000"


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _book_map(books):
    """Token -> (best_bid, best_ask) cents map as a quote provider."""
    def provider(token_id):
        bid, ask = books.get(str(token_id), (None, None))
        return {"best_bid": bid, "best_ask": ask}
    return provider


def _window_lookup(window_id=None):
    def lookup(wid):
        return {"id": wid, "status": "ACTIVE",
                "up_token": UP, "down_token": DOWN}
    return lookup


def _broker(books, cash=10_000.0):
    return PaperBroker(cash=cash,
                       quote_provider=_book_map(books),
                       window_lookup=_window_lookup(),
                       tape=TapeLog(shared=False))


def _sum_cost(broker):
    return sum(p["shares"] * p["avg_price_cents"] / 100.0
               for p in broker.positions_snapshot().values())


def _identity_error(broker):
    """|cash − (deposited + realized − Σcost)| — the VAL-ENG-020 identity."""
    return abs(broker.cash - (broker.deposited + broker.realized_pnl
                              - _sum_cost(broker)))


def _held(broker, side="UP"):
    pos = broker.positions_snapshot().get((W, side))
    return int(pos["shares"]) if pos else 0


def _seed_inventory(broker, shares, price=40):
    """Acquire *shares* of UP via a taker buy at *price*, then park the
    book with a dead bid (no accidental fills afterwards)."""
    broker._quote_provider = _book_map(
        {UP: (price - 2, price), DOWN: (100 - price, 102 - price)})
    broker.submit(W, UP, "BUY", price, shares, kind="TAKER").match_now()
    assert _held(broker) == shares
    return broker


def _seed_fee(shares, price):
    """Taker fee paid seeding inventory (2026 curve helper)."""
    from engine.execution import taker_fee_usd
    return taker_fee_usd(price, shares)


# --------------------------------------------------------------------------
# match-time enforcement: the broker-side guarantee
# --------------------------------------------------------------------------

def _fills_since(broker, n_before):
    return broker.fills[n_before:]


class TestMatchTimeClamp:
    def test_resting_sell_larger_than_held_moves_identity_within_1e9(self):
        """THE validator-specified regression: resting maker sells whose
        AGGREGATE size exceeds held inventory must move the ledger identity
        by ≤ 1e-9 (round-5 failure mode: aggregate resting exposure)."""
        seed_px = 42
        b = _seed_inventory(_broker({}), 5, price=seed_px)
        n_fills_before = len(b.fills)

        # Two resting sells, 10 total vs 5 held (aggregate oversell). FIFO
        # matching: the 44¢ leg drains all 5, the 45¢ TRIM clamps to zero.
        b._quote_provider = _book_map({UP: (46, 48)})
        b.submit(W, UP, "SELL", 44, 5, kind="MAKER")
        b.submit(W, UP, "SELL", 45, 5, kind="TRIM")
        b.match()

        err = _identity_error(b)
        assert err <= 1e-9, f"ledger identity moved by {err!r}"
        assert _held(b) == 0                    # never negative
        # Only the actually-held 5 shares may appear across both fills.
        new_fills = _fills_since(b, n_fills_before)
        assert sum(f["size"] for f in new_fills) == 5
        # Cash: −cost +fee(5@44¢ maker=0) +proceeds(5×44¢); the oversold
        # tail books nothing.
        assert b.cash == pytest.approx(
            10_000.0 - 5 * seed_px / 100.0 - _seed_fee(5, seed_px)
            + 5 * 0.44, abs=1e-9)

    def test_single_resting_sell_after_post_submit_shrink(self):
        """A resting sell valid at submit (held 10) whose inventory shrinks
        to 5 before its own match pass must move only 5 shares."""
        seed_px = 40
        b = _seed_inventory(_broker({}), 10, price=seed_px)
        n_before = len(b.fills)

        # First pass at bid 44: the big 45¢ sell cannot trigger yet; the
        # cheaper 43¢ leg legitimately drains 5 shares (post-submit shrink,
        # the exact round-4/5 sequence).
        b._quote_provider = _book_map({UP: (44, 48)})
        big = b.submit(W, UP, "SELL", 45, 10, kind="MAKER")
        b.submit(W, UP, "SELL", 43, 5, kind="MAKER")
        b.match()
        # Second pass at bid 46: the big leg triggers facing only 5 held.
        b._quote_provider = _book_map({UP: (46, 48)})
        b.match()

        assert _identity_error(b) <= 1e-9
        assert big.status == "FILLED"
        clamp_fill = _fills_since(b, n_before)[-1]
        assert clamp_fill["order_id"] == big.id
        assert clamp_fill["size"] == 5
        assert clamp_fill.get("ordered_size") == 10
        assert clamp_fill.get("clamped_shares") == 5
        assert _held(b) == 0

    @pytest.mark.parametrize("ordered,held_final", [
        (10, 5),    # fill 97365: TRIM SELL 10@44¢ vs held 5
        (15, 5),    # fill 98386: SELL 15@55¢ vs held 5
        (30, 25),   # fill 98465: SELL 30@58¢ vs held 25
    ])
    def test_attributed_round5_shapes_synthetic(self, ordered, held_final):
        """The three cent-exact attributed oversell shapes from user-testing
        round 5, reproduced as synthetic fixtures."""
        basis_px = 40
        px_drain, px_big = 44, 45               # big-leg prices per evidence
        drain = ordered - held_final            # shares sold away beforehand

        b = _broker({})
        _seed_inventory(b, ordered, price=basis_px)
        n_before = len(b.fills)

        # First pass at bid = px_drain: the big px_big sell cannot trigger
        # yet; the cheaper drain leg legitimately fills first (FIFO shrink).
        b._quote_provider = _book_map({UP: (px_drain, 48)})
        big = b.submit(W, UP, "SELL", px_big, ordered, kind="MAKER")
        b.submit(W, UP, "SELL", px_drain, drain, kind="MAKER")
        b.match()
        # Second pass at bid = px_big: the big leg triggers facing only
        # held_final shares — the attributed oversell shape.
        b._quote_provider = _book_map({UP: (px_big, 48)})
        b.match()

        assert _identity_error(b) <= 1e-9, "attributed shape broke identity"
        assert _held(b) == 0
        assert big.status == "FILLED"
        big_fill = [f for f in _fills_since(b, n_before)
                    if f["order_id"] == big.id][0]
        assert big_fill["size"] == held_final
        assert big_fill["ordered_size"] == ordered
        assert big_fill["clamped_shares"] == drain
        # Realized PnL must equal the pure-price algebra of the MOVED shares
        # only — Σ (exit − basis) × moved / 100 (maker fills carry no fee)
        # minus the seed taker's fee booked at inventory acquisition.
        expected_realized = (
            (px_drain - basis_px) * drain + (px_big - basis_px)
            * held_final) / 100.0 - _seed_fee(ordered, basis_px)
        assert b.realized_pnl == pytest.approx(expected_realized, abs=1e-9)

    def test_empty_position_sell_voids_via_legitimate_drain_with_warn(self):
        """A sell whose inventory is gone by its own match pass moves
        NOTHING: no fill row, no ledger motion beyond the legitimate drain,
        terminal order status, WARN tape event."""
        seed_px = 42
        b = _seed_inventory(_broker({}), 10, price=seed_px)
        n_before = len(b.fills)
        cash_after_seed = b.cash

        b._quote_provider = _book_map({UP: (46, 48)})
        voided = b.submit(W, UP, "SELL", 47, 5, kind="MAKER")
        drainer = b.submit(W, UP, "SELL", 44, 10, kind="MAKER")
        b.match()          # drainer fills all 10; 47¢ leg not yet triggered
        b._quote_provider = _book_map({UP: (48, 50)})
        b.match()          # 47¢ leg triggers against an EMPTY position

        assert drainer.status == "FILLED"
        assert voided.status == "CANCELLED"     # zero movement → voided
        void_fills = [f for f in _fills_since(b, n_before)
                      if f["order_id"] == voided.id]
        assert void_fills == []                 # no fill row for the void
        assert b.cash > cash_after_seed         # only drainer proceeds moved
        assert _identity_error(b) <= 1e-9
        assert b.open_orders() == []             # terminal, accounted-for
        warn_events = [e for e in b.tape.snapshot()
                       if e["kind"] == "WARN"
                       and e.get("meta", {}).get("order_id") == voided.id]
        assert warn_events, "expected a WARN tape event for the voided sell"
        assert any("clamp" in e["text"].lower()
                   for e in warn_events)

    def test_positions_never_go_negative_across_churn(self):
        """Defense-in-depth assertion: share counts stay ≥ 0 throughout a
        mixed buy/sell/clamp scenario."""
        b = _seed_inventory(_broker({}), 20, price=40)
        b._quote_provider = _book_map({UP: (46, 48)})
        for price, size, kind in ((44, 10, "MAKER"), (45, 15, "TRIM"),
                                  (46, 5, "MAKER"), (47, 20, "MAKER")):
            try:
                b.submit(W, UP, "SELL", price, size, kind=kind)
            except Exception:
                pass                              # submit-guard rejects are fine
            b.match()
            for pos in b.positions_snapshot().values():
                assert pos["shares"] >= 0
        assert _identity_error(b) <= 1e-9

    def test_recorded_fills_replay_exactly_to_final_ledger(self):
        """Validator-methodology mirror: replaying every recorded fill
        (which now carries MOVED shares only) through the documented _fill
        algebra reproduces the final cash/realized to float precision."""
        b = _seed_inventory(_broker({}), 25, price=40)
        b._quote_provider = _book_map({UP: (46, 48)})
        for price, size, kind in ((43, 10, "MAKER"), (45, 30, "TRIM"),
                                  (47, 5, "MAKER")):
            try:
                b.submit(W, UP, "SELL", price, size, kind=kind)
                b.match()
            except Exception:
                pass

        cash, realized = b.deposited, 0.0
        positions = {}
        for f in b.fills:
            key = (f["window_id"], "UP")
            px = f["price_cents"] / 100.0
            notional = px * f["size"]
            if f["side"] == "BUY":
                total = positions.get(key, (0, 0.0))[0] * \
                    positions.get(key, (0, 0.0))[1] + f["size"] * px * 100
                shares = positions.get(key, (0, 0.0))[0] + f["size"]
                avg = (total / shares / 100.0) if shares else 0.0
                positions[key] = (shares, avg)
                cash -= notional + f["fee_usd"]
                realized -= f["fee_usd"]
            else:
                basis = positions.get(key, (0, 0.0))[1] * f["size"]
                cash += notional - f["fee_usd"]
                realized += (notional - basis) - f["fee_usd"]
                left = positions.get(key, (0, 0.0))[0] - f["size"]
                if left > 0:
                    positions[key] = (left,
                                      positions.get(key, (0, 0.0))[1])
                else:
                    positions.pop(key, None)
        cost = sum(sh * avg for sh, avg in positions.values())
        assert abs(cash - (b.deposited + realized - cost)) <= 1e-9
        assert cash == pytest.approx(b.cash, abs=1e-9)
        assert realized == pytest.approx(b.realized_pnl, abs=1e-9)

    def test_taker_sells_never_become_stale_resting_oversells(self):
        """A TAKER-kind SELL executes immediately at submit (level +
        inventory validated together under the lock, fee on the full moved
        size); it never lingers as a resting order that a later, shrunken
        inventory could oversell — TAKER kinds are excluded from every
        subsequent match pass. This closes the 'resting taker oversell'
        shape by construction."""
        seed_px = 42
        b = _seed_inventory(_broker({}), 10, price=seed_px)
        n_before = len(b.fills)

        b._quote_provider = _book_map({UP: (46, 48)})
        t = b.submit(W, UP, "SELL", 46, 5, kind="TAKER")   # fills NOW @46
        assert t.status == "FILLED"
        t_fills = [f for f in _fills_since(b, n_before)
                   if f["order_id"] == t.id]
        assert len(t_fills) == 1
        from engine.execution import taker_fee_usd
        expected_fee = taker_fee_usd(46, 5)
        assert t_fills[0]["fee_usd"] == pytest.approx(expected_fee, abs=1e-9)
        assert _identity_error(b) <= 1e-9

        # Even after the book collapses below its level, a TAKER-kind
        # order never re-matches from the resting pool.
        b._quote_provider = _book_map({UP: (99, None)})
        b.match()
        assert len([f for f in _fills_since(b, n_before)
                    if f["order_id"] == t.id]) == 1
        assert _identity_error(b) <= 1e-9


# --------------------------------------------------------------------------
# emission caps: the strategy/risk-layer complement
# --------------------------------------------------------------------------

def _strategy(broker, books, fair=0.485):
    from engine.strategy import StrategyEngine
    strat = StrategyEngine(
        broker,
        fair_source=lambda wid: {"p_up": fair},
        window_lookup=_window_lookup(),
        quote_provider=_book_map(books),
        tape=TapeLog(shared=False))
    strat.maker_enabled_override = True  # emission caps tested on maker legs
    strat._registry_snapshot = lambda: {
        W: {"id": W, "status": "ACTIVE",
            "up_token": UP, "down_token": DOWN}}
    return strat


class TestEmissionCaps:
    def test_maker_ask_leg_capped_at_min_size_held(self):
        """Round-5 origin: maker/TRIM sells sized above eventual holdings.
        The ask leg must rest min(desired, held) shares — never more than
        the inventory it stands against."""
        books = {UP: (46, 54), DOWN: (46, 54)}
        b = _broker(books)
        b.positions[(W, "UP")] = {"shares": 7, "avg_price_cents": 48.0}
        strat = _strategy(b, books)
        strat.maker_size_cap_override = 20       # desired 20 > held 7

        strat.tick(now=1_000.0)

        sells = [o for o in b.open_orders(W) if o.side == "SELL"]
        assert sells, "held 7 ≥ min lot: a real SELL must rest"
        for o in sells:
            assert o.size == 7                    # capped at holdings
        buys = [o for o in b.open_orders(W) if o.side == "BUY"
                and str(o.token_id) == UP]
        assert buys and buys[0].size == 20        # bid leg uncapped

    def test_maker_below_min_lot_falls_back_to_complement_buy(self):
        books = {UP: (46, 54), DOWN: (46, 54)}
        b = _broker(books)
        b.positions[(W, "UP")] = {"shares": 4, "avg_price_cents": 48.0}
        strat = _strategy(b, books)
        strat.maker_size_cap_override = 20

        strat.tick(now=1_000.0)

        assert [o for o in b.open_orders(W) if o.side == "SELL"] == []
        comps = [o for o in b.open_orders(W)
                 if str(o.token_id) == DOWN and o.side == "BUY"]
        assert comps, "sub-lot holdings express the ask as a complement BUY"

    def test_arb_sell_set_skips_sides_below_min_lot(self):
        """Sell-set legs are individually capped; a side holding less than
        the minimum lot cannot host a sell leg (no oversell candidates)."""
        books_seed = {UP: (38, 42), DOWN: (38, 42)}
        b = _broker(books_seed)
        b.submit(W, UP, "BUY", 42, 5, kind="TAKER").match_now()
        b.submit(W, DOWN, "BUY", 42, 5, kind="TAKER").match_now()
        b.positions[(W, "DOWN")] = {"shares": 3,
                                    "avg_price_cents": 42.0}  # shrink DOWN
        books_rich = {UP: (52, 54), DOWN: (50, 52)}
        strat = _strategy(b, books_rich)
        b._quote_provider = _book_map(books_rich)

        strat.tick(now=1_001.0)

        sells = [o for o in b.orders
                 if o.kind == "MINT" and o.side == "SELL"]
        assert sells == [], "DOWN holds 3 < 5: sell-set must not emit"

    def test_risk_trim_size_bounded_by_freshly_read_holdings(self):
        """TRIM re-reads held shares immediately before submission so a
        stale snapshot cannot emit more than the window actually holds."""
        from engine.risk import RiskManager
        books = {UP: (46, 54), DOWN: (46, 54)}
        b = _broker(books)
        b.positions[(W, "UP")] = {"shares": 12, "avg_price_cents": 48.0}
        rm = RiskManager(
            broker=b,
            registry_snapshot=lambda: {
                W: {"id": W, "status": "ACTIVE",
                    "up_token": UP, "down_token": DOWN}},
            drawdown_trigger_override=0.01,
            tape=TapeLog(shared=False))

        rm.evaluate(now=1_000.0)

        trims = [o for o in b.orders if o.kind == "TRIM"]
        assert trims, "residual breach must fire a TRIM"
        for o in trims:
            assert o.size <= 12
            assert o.size >= 5
