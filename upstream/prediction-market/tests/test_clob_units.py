"""Unit-contract regression: CLOB prices are INTEGER CENTS end-to-end.

Engine-core scrutiny round 1, blocking issue #1 (fix-clob-cents-conversion):

The CLOB wire format carries DECIMAL PROBABILITY strings ("0.99".."0.01").
``clobclient.parse_book`` is the SINGLE conversion layer — it emits integer
cents for best_bid/best_ask/mid and every depth level. Downstream consumers
(PaperBroker's default quote provider, StrategyEngine._default_quote_provider,
RiskManager._quote_for) therefore consume true cents directly:

* NO ``x100 if value <= 1.0`` masking heuristic may exist in strategy.py or
  risk.py (the heuristics silently "fixed" decimals at the consumer, which
  produced free-share taker fills at price_cents=0 in live paper trading);
* the default quote providers must pass integer-cent books through
  unchanged (no rounding of already-correct cents).

Network-free: books are injected into EngineState exactly as ClobClient
records them post-fix.
"""

import pytest

from engine.state import reset_state_for_tests


@pytest.fixture()
def state():
    """Fresh EngineState singleton per test."""
    reset_state_for_tests()
    from engine.state import get_state
    yield get_state()
    reset_state_for_tests()


def _cents_book(token="tok-up", best_bid=44, best_ask=56):
    """Book snapshot shaped like parse_book output AFTER the fix (cents)."""
    return {
        "token_id": token,
        "best_bid": best_bid,
        "best_ask": best_ask,
        "mid": (best_bid + best_ask) // 2,
        "bid_depth": 250.0,
        "ask_depth": 300.0,
        "imbalance": (250.0 - 300.0) / 550.0,
        "bids": [{"price": best_bid, "size": 250.0}],
        "asks": [{"price": best_ask, "size": 300.0}],
    }


class TestDefaultQuoteProvidersPassCentsThrough:
    """Default quote providers must not re-scale integer-cent books."""

    def test_broker_default_quote_provider_reads_true_cents(self, state):
        from engine.execution import PaperBroker
        from engine.state import get_state

        state.update_book("tok-up", _cents_book(best_bid=44, best_ask=56))
        broker = PaperBroker(cash=1000.0)
        quote = broker.quotes_for("tok-up")
        assert quote["best_bid"] == 44 and quote["best_ask"] == 56
        # depth rides along for the taker depth gate (touch sizes)
        assert quote.get("bid_size") == 250.0
        assert quote.get("ask_size") == 300.0

    def test_strategy_default_quote_provider_reads_true_cents(self, state):
        import engine.strategy as strategy
        from engine.state import get_state

        provider = strategy._default_quote_provider()
        get_state().update_book("tok-up",
                                _cents_book(best_bid=43, best_ask=57))
        quote = provider("tok-up")
        assert quote == {"best_bid": 43, "best_ask": 57}

    def test_risk_quote_helper_reads_true_cents_from_broker_seam(self, state):
        import engine.risk as risk
        from engine.execution import PaperBroker

        broker = PaperBroker(
            cash=1000.0,
            quote_provider=lambda tok: {"best_bid": 46, "best_ask": 54})
        quote = risk._quote_for("tok-up", broker=broker)
        assert quote == {"best_bid": 46, "best_ask": 54}

    def test_risk_quote_helper_falls_back_to_state_books(self, state):
        import engine.risk as risk
        from engine.state import get_state

        get_state().update_book("tok-up", _cents_book(best_bid=40,
                                                      best_ask=60))
        quote = risk._quote_for("tok-up", broker=None)
        assert quote == {"best_bid": 40, "best_ask": 60}

    def test_taker_buy_against_live_shaped_cents_book_pays_real_price(self,
                                                                      state):
        """The original failure mode: a taker buy used to fill ~free because
        decimal books were rounded to '1¢'. With cents end-to-end the fill
        lands at the quoted ask with a non-trivial fee."""
        from engine.execution import PaperBroker

        state.update_book("tok-up", _cents_book(best_bid=45, best_ask=55))
        broker = PaperBroker(cash=1000.0)
        order = broker.submit("w1", "tok-up", "BUY", 55, 5, kind="TAKER")
        fills = [f for f in broker.fills]
        assert len(fills) == 1
        fill = fills[-1]
        assert fill["price_cents"] == 55
        # 2026 curve: 0.25 × (0.55×0.45)² × 5 ≈ $0.0766
        assert fill["fee_usd"] == pytest.approx(0.0766, abs=1e-4)
        pos = broker.positions_snapshot()[("w1", "UP")]
        assert pos["avg_price_cents"] == 55.0
