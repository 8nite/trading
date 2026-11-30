"""PAPER-only MiroFish strategy decisions and INFO provenance."""

from __future__ import annotations

import pytest

from engine.execution import PaperBroker
from engine.tape import TapeLog

UP = "tok-up"
DOWN = "tok-down"
W = "btc-updown-5m-1000"


@pytest.fixture()
def strategy_module():
    import engine.strategy as strategy
    return strategy


class FakeAdvisor:
    def __init__(self, adjusted_p_up, mode="apply"):
        self.adjusted_p_up = adjusted_p_up
        self.mode = mode
        self.decisions = []

    def advise(self, asset, baseline_p_up, now=None):
        return {
            "mode": self.mode,
            "run_id": "run-advisor",
            "seed_sha256": "b" * 64,
            "simulation_id": "sim-advisor",
            "forecast_p_up": self.adjusted_p_up,
            "confidence": 0.9,
            "baseline_p_up": baseline_p_up,
            "adjusted_p_up": self.adjusted_p_up,
            "delta_cents": (self.adjusted_p_up - baseline_p_up) * 100.0,
        }

    def record_decision(self, decision):
        self.decisions.append(decision)


def _book_map(up_ask=52, down_ask=52):
    books = {UP: (up_ask - 2, up_ask), DOWN: (down_ask - 2, down_ask)}

    def provider(token):
        bid, ask = books.get(token, (None, None))
        return {"best_bid": bid, "best_ask": ask}
    return provider


def _strategy(strategy_module, baseline, adjusted, *, threshold=10,
              mode="apply", up_ask=52, down_ask=52):
    quote_provider = _book_map(up_ask, down_ask)
    rec = {"id": W, "asset": "BTC", "status": "ACTIVE",
           "window_end": 2000.0, "up_token": UP, "down_token": DOWN}
    broker = PaperBroker(cash=100_000.0, quote_provider=quote_provider,
                         window_lookup=lambda _wid: rec)
    advisor = FakeAdvisor(adjusted, mode=mode)
    tape = TapeLog(shared=False)
    strategy = strategy_module.StrategyEngine(
        broker, fair_source=lambda _wid: {"p_up": baseline},
        window_lookup=lambda _wid: rec, quote_provider=quote_provider,
        registry_snapshot=lambda: {W: rec}, tape=tape,
        advisor_source=advisor)
    strategy.edge_cents_override = threshold
    strategy.taker_cutoff_override = 0.0
    strategy.taker_cap_override = 10
    return broker, strategy, advisor, tape


def _advisor_event(tape):
    events = [event for event in tape.snapshot()
              if (event.get("meta") or {}).get("technique") == "mirofish_advisor"]
    assert events
    return events[-1]["meta"]


def test_apply_can_add_baseline_rejected_trade(strategy_module):
    broker, strategy, advisor, tape = _strategy(
        strategy_module, baseline=0.56, adjusted=0.59, threshold=7)
    emitted = strategy.tick(now=1000.0)
    assert len(emitted[W]) == 1
    order = broker.orders[-1]
    assert order.token_id == UP and order.size == 5
    meta = _advisor_event(tape)
    assert meta["decision"] == "add"
    assert meta["baseline_size"] == 0 and meta["adjusted_size"] == 5
    assert advisor.decisions == ["add"]


def test_apply_can_suppress_baseline_trade(strategy_module):
    broker, strategy, advisor, tape = _strategy(
        strategy_module, baseline=0.62, adjusted=0.59, threshold=10)
    assert strategy.tick(now=1000.0) == {}
    assert [order for order in broker.orders if order.kind == "TAKER"] == []
    meta = _advisor_event(tape)
    assert meta["decision"] == "suppress"
    assert meta["baseline_size"] == 5 and meta["adjusted_size"] == 0
    assert advisor.decisions == ["suppress"]


def test_apply_can_flip_side(strategy_module):
    broker, strategy, advisor, tape = _strategy(
        strategy_module, baseline=0.51, adjusted=0.48, threshold=0,
        up_ask=50, down_ask=50)
    strategy.tick(now=1000.0)
    assert broker.orders[-1].token_id == DOWN
    meta = _advisor_event(tape)
    assert meta["decision"] == "flip"
    assert meta["baseline_side"] == "up_token"
    assert meta["adjusted_side"] == "down_token"
    assert advisor.decisions == ["flip"]


def test_apply_can_downsize_but_never_below_five(strategy_module):
    broker, strategy, advisor, tape = _strategy(
        strategy_module, baseline=0.75, adjusted=0.66, threshold=10,
        up_ask=50)
    strategy.tick(now=1000.0)
    assert broker.orders[-1].size == 5
    meta = _advisor_event(tape)
    assert meta["decision"] == "downsize"
    assert meta["baseline_size"] == 10 and meta["adjusted_size"] == 5
    assert advisor.decisions == ["downsize"]


def test_apply_never_upsizes_baseline(strategy_module):
    broker, strategy, advisor, tape = _strategy(
        strategy_module, baseline=0.62, adjusted=0.80, threshold=10)
    strategy.tick(now=1000.0)
    assert broker.orders[-1].size == 5
    meta = _advisor_event(tape)
    assert meta["decision"] == "no_upsize"
    assert meta["baseline_size"] == 5 and meta["adjusted_size"] == 5
    assert advisor.decisions == ["no_upsize"]


def test_shadow_submits_baseline_and_records_counterfactual_flip(strategy_module):
    broker, strategy, advisor, tape = _strategy(
        strategy_module, baseline=0.51, adjusted=0.48, threshold=0,
        mode="shadow", up_ask=50, down_ask=50)
    strategy.tick(now=1000.0)
    assert broker.orders[-1].token_id == UP
    meta = _advisor_event(tape)
    assert meta["decision"] == "flip"
    assert meta["counterfactual"] is True
    assert meta["submitted_side"] == "up_token"
    assert meta["adjusted_side"] == "down_token"


def test_shadow_add_is_recorded_but_not_submitted(strategy_module):
    broker, strategy, advisor, tape = _strategy(
        strategy_module, baseline=0.56, adjusted=0.59, threshold=7,
        mode="shadow")
    assert strategy.tick(now=1000.0) == {}
    assert [order for order in broker.orders if order.kind == "TAKER"] == []
    meta = _advisor_event(tape)
    assert meta["decision"] == "add"
    assert meta["counterfactual"] is True
    assert meta["submitted_size"] == 0


def test_advisor_cannot_bypass_existing_price_gate(strategy_module):
    broker, strategy, _advisor, _tape = _strategy(
        strategy_module, baseline=0.50, adjusted=0.85, threshold=0,
        up_ask=70, down_ask=70)
    assert strategy.tick(now=1000.0) == {}
    assert [order for order in broker.orders if order.kind == "TAKER"] == []


def test_provenance_contains_required_baseline_and_adjusted_fields(strategy_module):
    _broker, strategy, _advisor, tape = _strategy(
        strategy_module, baseline=0.62, adjusted=0.59, threshold=10)
    strategy.tick(now=1000.0)
    meta = _advisor_event(tape)
    assert {
        "run_id", "seed_sha256", "baseline_p_up", "adjusted_p_up",
        "baseline_edge_cents", "adjusted_edge_cents", "baseline_size",
        "adjusted_size", "decision",
    } <= set(meta)
