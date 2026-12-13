"""TDD spec for engine/risk.py (architecture §2.2, VAL-ENG-016/017/018).

RiskManager contracts pinned here:

* drawdown_index ∈ [0, 10] for any inputs, mapped **exponentially** from
  fractional drawdown (VAL-ENG-016);
* index strictly increases after a synthetic losing settlement (equity below
  peak) and decreases after a new equity peak; wins/losses counters track;
* CUT RISK: when drawdown_index > ENGINE_RISK_DRAWDOWN_TRIGGER (or residual >
  ENGINE_MAX_RESIDUAL_PCT) the manager emits ``CUT_UP_RISK``/``CUT_DOWN_RISK``
  tape events and submits TRIM orders against the heavy side;
* HEDGE_ADD events accompany the dynamic-hedge path when residual is above
  cap and the opposite side must be rebuilt;
* caps: gross / per-window notional caps reject beyond-cap orders with a
  rejection event, leaving cash and positions untouched (VAL-ENG-018).
"""

import pytest

from engine.execution import PaperBroker, Rejected
from engine.tape import TapeLog

UP = "tok-up"
DOWN = "tok-dn"
W = "btc-updown-5m-1000"


def _book(bid=48, ask=52):
    def provider(token_id):
        return {"best_bid": bid, "best_ask": ask}
    return provider


def _registry():
    def lookup(window_id):
        if window_id == W:
            return {"up_token": UP, "down_token": DOWN}
        return None
    return lookup


def _broker(cash=10_000.0, bid=48, ask=52):
    # Isolated tape by default: broker tape assertions are exact-count, and
    # the production default is now the process-wide shared log.
    from engine.tape import TapeLog
    return PaperBroker(cash=cash, quote_provider=_book(bid, ask),
                       window_lookup=_registry(),
                       tape=TapeLog(shared=False))


def strat_tape(rm):
    """Kinds present on the manager's (shared) tape."""
    return {e["kind"] for e in rm.tape.snapshot()}


@pytest.fixture()
def risk_module():
    """Fresh ``engine.risk`` module per test; skips during TDD red phase."""
    try:
        import engine.risk as risk
    except ModuleNotFoundError:
        pytest.skip("engine.risk not implemented yet (TDD red)")
    import importlib
    return importlib.reload(risk)


class FakeEquity:
    """Deterministic equity source for drawdown tests."""

    def __init__(self, series):
        self._series = list(series)
        self._i = 0

    def __call__(self):
        val = self._series[min(self._i, len(self._series) - 1)]
        self._i += 1
        return val


# --------------------------------------------------------------------------
# VAL-ENG-016 — drawdown index mapping + loss/recovery dynamics
# --------------------------------------------------------------------------

class TestDrawdownIndex:
    def test_zero_drawdown_maps_to_zero(self, risk_module):
        from engine.risk import RiskManager

        rm = RiskManager(equity_source=lambda: 100.0)
        assert rm.compute_drawdown_index() == pytest.approx(0.0)

    def test_index_bounded_0_10_for_representative_losses(self, risk_module):
        from engine.risk import RiskManager

        for dd_frac in (0.05, 0.15, 0.3, 0.5, 0.8):
            eq_peak = {"v": 100.0}

            def eq(dd_frac=dd_frac, peak=eq_peak):
                return peak["v"] * (1.0 - dd_frac)

            rm = RiskManager(equity_source=eq)
            idx = rm.compute_drawdown_index()
            assert 0.0 <= idx <= 10.0, dd_frac

    def test_extreme_drawdown_capped_at_ten(self, risk_module):
        from engine.risk import RiskManager, drawdown_index_from

        rm = RiskManager(equity_source=lambda: 1.0)   # −99% from peak
        rm.update_peak(100.0)
        idx = rm.update()
        assert idx <= 10.0
        assert idx == pytest.approx(drawdown_index_from(0.99))
        # full wipeout pins the index at exactly 10
        assert drawdown_index_from(1.0) == pytest.approx(10.0)

    def test_mapping_is_exponential_shape(self, risk_module):
        # Doubling the fractional drawdown should far more than double the
        # index (exponential map), distinguishing it from a linear map.
        from engine.risk import drawdown_index_from

        small = drawdown_index_from(0.05)
        big = drawdown_index_from(0.40)
        assert big > small * 2.5          # superlinear growth

    def test_index_increases_after_synthetic_losing_settlement(
            self, risk_module):
        from engine.risk import RiskManager

        equity = {"v": 100.0}
        rm = RiskManager(equity_source=lambda: equity["v"])
        before = rm.update()
        equity["v"] = 92.0                 # a losing settlement hit the book
        after = rm.update()
        assert after > before
        assert after <= 10.0

    def test_index_decreases_after_recovery_to_new_peak(self, risk_module):
        from engine.risk import RiskManager

        equity = {"v": 100.0}
        rm = RiskManager(equity_source=lambda: equity["v"])
        equity["v"] = 90.0
        rm.update()
        equity["v"] = 105.0                # fresh high-water mark
        assert rm.update() == pytest.approx(0.0)

    def test_wins_losses_counters_track_settlements(self, risk_module):
        from engine.risk import RiskManager

        rm = RiskManager(equity_source=lambda: 100.0)
        rm.record_settlement(won=True)
        rm.record_settlement(won=True)
        rm.record_settlement(won=False)
        wins, losses = rm.wins_losses()
        assert (wins, losses) == (2, 1)


# --------------------------------------------------------------------------
# VAL-ENG-017 — CUT RISK trims fire on trigger and reduce residual
# --------------------------------------------------------------------------

class TestCutRiskTrims:
    def _rm_with_inventory(self, risk_module, up=30, down=0, cash=10_000.0,
                           trigger=0.01, max_residual_pct=None):
        broker = _broker(cash=cash)
        if up:
            broker.positions.setdefault((W, "UP"),
                                        {"shares": up,
                                         "avg_price_cents": 50.0})
        if down:
            broker.positions.setdefault((W, "DOWN"),
                                        {"shares": down,
                                         "avg_price_cents": 50.0})
        kw = {}
        if trigger is not None:
            kw["drawdown_trigger_override"] = trigger
        if max_residual_pct is not None:
            kw["max_residual_pct_override"] = max_residual_pct
        rm = risk_module.RiskManager(broker=broker,
                                     equity_source=lambda: cash, **kw)
        # registry stub so evaluate() sees the window with token ids
        rm._registry_snapshot = lambda: {
            W: {"id": W, "status": "ACTIVE",
                "up_token": UP, "down_token": DOWN}}
        return rm, broker

    def test_cut_event_fires_when_trigger_tripped(self, risk_module):
        rm, broker = self._rm_with_inventory(risk_module, up=30, down=0,
                                             trigger=0.01)
        rm.evaluate(now=1_000.0)
        kinds = {e["kind"] for e in broker.tape.snapshot()} | strat_tape(rm)
        assert kinds & {"CUT_UP_RISK", "CUT_DOWN_RISK"}

    def test_trim_order_submitted_against_heavy_side(self, risk_module):
        rm, broker = self._rm_with_inventory(risk_module, up=30, down=0,
                                             trigger=0.01)
        rm.evaluate(now=1_000.0)
        trims = [o for o in broker.orders if o.kind == "TRIM"]
        assert trims
        assert all(o.side == "SELL" for o in trims)     # shedding UP excess

    def test_trim_size_bounded_by_held_shares(self, risk_module):
        rm, broker = self._rm_with_inventory(risk_module, up=30, down=0,
                                             trigger=0.01)
        rm.evaluate(now=1_000.0)
        for o in broker.orders:
            if o.kind == "TRIM" and str(o.token_id) == UP:
                assert o.size <= 30

    def test_trim_skipped_when_heavy_side_is_model_favoured(
            self, risk_module):
        # UP-heavy inventory + fair P(Up)=0.70 → CUT fires with trim_skipped
        # but NO trim order touches the model's own side (trim_ban).
        rm, broker = self._rm_with_inventory(risk_module, up=30, down=0,
                                             trigger=0.01)
        rm._fair_source = lambda wid: {"p_up": 0.70}
        rm.tape = broker.tape  # isolate: shared tape carries prior CUTs
        rm.evaluate(now=1_000.0)
        assert not [o for o in broker.orders if o.kind == "TRIM"]
        cuts = [e for e in broker.tape.snapshot()
                if e["kind"] in ("CUT_UP_RISK", "CUT_DOWN_RISK")]
        assert cuts
        assert all((e.get("meta") or {}).get("trim_skipped") is True
                   for e in cuts)
        assert all((e.get("meta") or {}).get("technique") == "trim_ban"
                   for e in cuts)

    def test_trim_fires_when_heavy_side_is_unfavoured(self, risk_module):
        # UP-heavy inventory + fair P(Up)=0.30 → the heavy side is NOT the
        # model's side: trim proceeds as before (technique "trim").
        rm, broker = self._rm_with_inventory(risk_module, up=30, down=0,
                                             trigger=0.01)
        rm._fair_source = lambda wid: {"p_up": 0.30}
        rm.tape = broker.tape  # isolate: shared tape carries prior CUTs
        rm.evaluate(now=1_000.0)
        assert [o for o in broker.orders if o.kind == "TRIM"]
        cuts = [e for e in broker.tape.snapshot()
                if e["kind"] in ("CUT_UP_RISK", "CUT_DOWN_RISK")]
        assert cuts
        assert all((e.get("meta") or {}).get("technique") == "trim"
                   for e in cuts)

    def test_trim_ban_is_fee_aware_under_v2_live(self, risk_module, monkeypatch):
        # Book bid 48; V2 fee@48 = 1.75c -> net exit 46.25. Fair 47 < bid
        # (legacy trims) but >= net exit (v2_live bans: selling nets less
        # than holding is worth). Dec-12 trims were gross-neutral fee burn.
        rm, broker = self._rm_with_inventory(risk_module, up=30, down=0,
                                             trigger=0.01)
        rm._fair_source = lambda wid: {"p_up": 0.47}
        rm.tape = broker.tape
        rm.evaluate(now=1_000.0)
        assert [o for o in broker.orders if o.kind == "TRIM"]
        monkeypatch.setattr(risk_module.config, "ENGINE_FEE_MODEL", "v2_live")
        monkeypatch.setattr(risk_module.config, "ENGINE_FEE_RATE", 1.0)
        rm2, broker2 = self._rm_with_inventory(risk_module, up=30, down=0,
                                               trigger=0.01)
        rm2._fair_source = lambda wid: {"p_up": 0.47}
        rm2.tape = broker2.tape
        rm2.evaluate(now=1_000.0)
        assert not [o for o in broker2.orders if o.kind == "TRIM"]

    def test_trim_fires_when_no_fair_signal(self, risk_module):
        # No fair source at all → degrade to trimming as before.
        rm, broker = self._rm_with_inventory(risk_module, up=30, down=0,
                                             trigger=0.01)
        assert rm._fair_source is None
        rm.evaluate(now=1_000.0)
        assert [o for o in broker.orders if o.kind == "TRIM"]

    def test_no_cut_when_below_trigger(self, risk_module):
        from engine.risk import RiskManager

        broker = _broker()
        rm = RiskManager(broker=broker, equity_source=lambda: 10_000.0,
                         drawdown_trigger_override=4.0,
                         max_residual_pct_override=0.39,
                         tape=broker.tape)   # same isolated stream as broker
        rm._registry_snapshot = lambda: {
            W: {"id": W, "status": "ACTIVE",
                "up_token": UP, "down_token": DOWN}}
        rm.evaluate(now=1_000.0)             # no inventory, no losses
        kinds = {e["kind"] for e in broker.tape.snapshot()}
        assert not (kinds & {"CUT_UP_RISK", "CUT_DOWN_RISK"})

    def test_residual_over_cap_trips_even_with_zero_drawdown(self, risk_module):
        rm, broker = self._rm_with_inventory(risk_module, up=50, down=0,
                                             max_residual_pct=0.10)
        rm.evaluate(now=1_000.0)             # residual 100% > 10% cap
        kinds = {e["kind"] for e in broker.tape.snapshot()} | strat_tape(rm)
        assert kinds & {"CUT_UP_RISK", "CUT_DOWN_RISK"}

    def test_sub_min_lot_pinned_residual_does_not_cut(self, risk_module):
        # one-sided 5-share lot pins residual at 100% > any cap but can
        # never converge — CUT/TRIM/HEDGE must stand down, not churn.
        rm, broker = self._rm_with_inventory(risk_module, up=5, down=0,
                                             max_residual_pct=0.39)
        rm.tape = broker.tape  # isolate: shared tape carries prior tests' CUTs
        rm.evaluate(now=1_000.0)
        kinds = {e["kind"] for e in broker.tape.snapshot()} | strat_tape(rm)
        assert not (kinds & {"CUT_UP_RISK", "CUT_DOWN_RISK", "HEDGE_ADD"})
        assert not [o for o in broker.orders if o.kind in ("TRIM", "HEDGE")]

    def test_halt_trips_near_ruin_and_auto_resumes(self, risk_module):
        # −86% drawdown (index ≈6.4 ≥ halt 1.5): trading halts 15 min, then
        # auto-resumes; HALT/RESUME tape events mark both transitions.
        rm, broker = self._rm_with_inventory(risk_module, up=0, down=0,
                                             cash=1_400.0, trigger=99.0,
                                             max_residual_pct=1.0)
        rm.tape = broker.tape  # isolate: shared tape carries prior CUTs
        rm.update_peak(10_000.0)
        rm.evaluate(now=1_000.0)
        assert rm.halted(now=1_000.0)
        assert rm.halted(now=1_899.0)
        assert not rm.halted(now=1_900.0)
        kinds = {e["kind"] for e in broker.tape.snapshot()}
        assert "HALT" in kinds
        rm.evaluate(now=1_901.0)             # past halt → clears + RESUME
        assert not rm.halted(now=1_901.0)
        kinds = {e["kind"] for e in broker.tape.snapshot()}
        assert "RESUME" in kinds

    def test_no_halt_when_healthy(self, risk_module):
        rm, broker = self._rm_with_inventory(risk_module, up=30, down=0,
                                             trigger=0.01)
        rm.tape = broker.tape
        rm.evaluate(now=1_000.0)
        assert not rm.halted(now=1_000.0)

    def test_repeated_evaluate_does_not_spam_duplicate_trims(
            self, risk_module):
        rm, broker = self._rm_with_inventory(risk_module, up=30, down=0,
                                             trigger=0.01)
        rm.evaluate(now=1_000.0)
        n_first = len([o for o in broker.orders if o.kind == "TRIM"])
        assert n_first >= 1
        rm.evaluate(now=1_000.5)             # inside the 20 s cooldown
        n_second = len([o for o in broker.orders if o.kind == "TRIM"])
        assert n_second == n_first           # cooldown honored

    def test_trim_only_never_buys_hedge(self, risk_module):
        # Trim-only discipline: de-risking sheds the heavy side and never
        # buys the light side (live hedge-buying cost −$35k).
        rm, broker = self._rm_with_inventory(risk_module, up=30, down=0,
                                             trigger=0.01)
        rm.tape = broker.tape  # isolate: shared tape carries prior CUTs
        rm.evaluate(now=1_000.0)
        assert [o for o in broker.orders if o.kind == "HEDGE"] == []
        assert [o for o in broker.orders if o.kind == "TRIM"]
        kinds = {e["kind"] for e in broker.tape.snapshot()}
        assert "HEDGE_ADD" not in kinds

    def test_evaluate_snapshots_positions_once_per_pass(self, risk_module):
        # Gate-1 tick-diet: _positions() copies the whole book, so one
        # snapshot per evaluate() — never one per ACTIVE window.
        from engine.risk import RiskManager

        nws = 25
        reg = {f"w-{i}": {"id": f"w-{i}", "status": "ACTIVE",
                          "up_token": f"u{i}", "down_token": f"d{i}"}
               for i in range(nws)}
        book = {(f"w-{i}", "UP"): {"shares": 3, "avg_price_cents": 50.0}
                for i in range(nws)}
        calls = {"n": 0}

        def counting_source():
            calls["n"] += 1
            return {k: dict(v) for k, v in book.items()}

        rm = RiskManager(equity_source=lambda: 10_000.0,
                         positions_source=counting_source,
                         registry_snapshot=lambda: dict(reg),
                         drawdown_trigger_override=99.0,
                         max_residual_pct_override=1.0)
        rm.evaluate(now=1_000.0)
        assert calls["n"] == 1


# --------------------------------------------------------------------------
# VAL-ENG-018 — exposure caps reject with events, cash untouched
# --------------------------------------------------------------------------

class TestExposureCaps:
    def _rm(self, risk_module, cash=10_000.0, gross=None, per_window=None):
        from engine.risk import RiskManager

        broker = _broker(cash=cash)
        kw = {}
        if gross is not None:
            kw["max_gross_usd_override"] = gross
        if per_window is not None:
            kw["max_window_usd_override"] = per_window
        rm = RiskManager(broker=broker, equity_source=lambda: cash, **kw)
        return rm, broker

    def test_gross_cap_rejects_beyond_cap_order(self, risk_module):
        rm, broker = self._rm(risk_module, gross=4.0)
        before_cash, before_pos = broker.cash, broker.positions_snapshot()
        allowed, reason = rm.order_allowed(side="BUY", price_cents=51,
                                           size=10, window_id=W)
        assert not allowed and reason        # manager cap gate blocks $5.10
        # broker's own guard (default cap $50k) doesn't fire here, but the
        # cash/position invariants must hold regardless; the REJECT event
        # path is proven by the broker suite — here we prove the gate.
        assert broker.cash == before_cash
        assert broker.positions_snapshot() == before_pos

    def test_per_window_cap_rejects_beyond_cap_order(self, risk_module):
        rm, broker = self._rm(risk_module, per_window=3.0)
        allowed, reason = rm.order_allowed(side="BUY", price_cents=51,
                                           size=10, window_id=W)
        assert not allowed
        assert "window" in (reason or "").lower()   # per-window reason text
        assert broker.cash == 10_000.0

    def test_within_cap_orders_pass(self, risk_module):
        rm, broker = self._rm(risk_module, gross=100.0, per_window=100.0)
        o = broker.submit(W, UP, "BUY", 49, 5, kind="MAKER")
        assert o.status == "OPEN"

    def test_cap_check_via_manager_gate(self, risk_module):
        rm, broker = self._rm(risk_module, gross=2.0)
        allowed, reason = rm.order_allowed(side="BUY", price_cents=51,
                                           size=10, window_id=W)
        assert not allowed and reason

    def test_rejection_leaves_cash_and_positions_unchanged_through_manager(
            self, risk_module):
        rm, broker = self._rm(risk_module, gross=2.0)
        before_cash, before_pos = broker.cash, broker.positions_snapshot()
        ok, _reason = rm.order_allowed(side="BUY", price_cents=51, size=20,
                                       window_id=W)
        assert not ok
        assert broker.cash == before_cash
        assert broker.positions_snapshot() == before_pos

    def test_risk_telemetry_published_to_state(self, risk_module):
        from engine.state import EngineState

        rm, broker = self._rm(risk_module)
        st = EngineState()
        rm.publish(st)
        snap = st.risk_snapshot()
        assert "drawdown_index" in snap
        assert 0.0 <= snap["drawdown_index"] <= 10.0


class TestValueBasedTrimBan:
    """Trims must not destroy model value, even on the underdog side."""

    def _rm(self, risk_module, bid, ask, p_up, up=30, down=0):
        from engine.tape import TapeLog

        broker = PaperBroker(cash=10_000.0,
                             quote_provider=_book(bid, ask),
                             window_lookup=_registry(),
                             tape=TapeLog(shared=False))
        if up:
            broker.positions.setdefault((W, "UP"),
                                        {"shares": up,
                                         "avg_price_cents": 50.0})
        if down:
            broker.positions.setdefault((W, "DOWN"),
                                        {"shares": down,
                                         "avg_price_cents": 50.0})
        rm = risk_module.RiskManager(
            broker=broker, equity_source=lambda: 10_000.0,
            drawdown_trigger_override=0.01,
            fair_source=lambda wid: {"p_up": p_up})
        rm._registry_snapshot = lambda: {
            W: {"id": W, "status": "ACTIVE",
                "up_token": UP, "down_token": DOWN}}
        rm.tape = broker.tape
        return rm, broker

    def test_underdog_value_hold_is_not_trimmed(self, risk_module):
        # Live loss shape: UP fair 46 (underdog) bought at 13, exit bid 9.
        # Holding (46c fair) dominates selling (9c), so no TRIM may fire.
        rm, broker = self._rm(risk_module, bid=9, ask=13, p_up=0.46)
        rm.evaluate(now=1_000.0)
        assert not [o for o in broker.orders if o.kind == "TRIM"]
        cuts = [e for e in broker.tape.snapshot()
                if e["kind"] in ("CUT_UP_RISK", "CUT_DOWN_RISK")]
        assert cuts
        assert all((e.get("meta") or {}).get("trim_skipped") is True
                   for e in cuts)

    def test_overvalued_heavy_side_still_trims(self, risk_module):
        # UP fair 20 vs exit bid 40: selling beats holding, trim proceeds.
        rm, broker = self._rm(risk_module, bid=40, ask=44, p_up=0.20)
        rm.evaluate(now=1_000.0)
        assert [o for o in broker.orders if o.kind == "TRIM"]
