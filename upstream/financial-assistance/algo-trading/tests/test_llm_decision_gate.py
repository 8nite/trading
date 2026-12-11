"""FM LLM decision gate (mode B): gate/shadow/off behavior through process_candidate.

Gate mode: LLM verdict decides (HOLD->BUY promotion allowed), any LLM failure
falls back to the legacy score decision. Shadow mode: verdict logged only,
legacy decides (incl. today's fail-closed buy veto on LLM outage).
Off mode: legacy path untouched, no llm_decision attribution.
"""
import copy
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class SignalCollection:
    def __init__(self):
        self.docs = []

    def find_one(self, query):
        return None

    def insert_one(self, doc):
        doc = copy.deepcopy(doc)
        doc.setdefault("_id", f"sig-{len(self.docs) + 1}")
        self.docs.append(doc)
        return NS(inserted_id=doc["_id"])

    def update_one(self, query, update, **kwargs):
        for doc in self.docs:
            if doc.get("_id") == query.get("_id"):
                doc.update(copy.deepcopy(update.get("$set", {})))
                return NS(matched_count=1)
        return NS(matched_count=0)


class Workflow:
    def __init__(self, stop_after_signal=False):
        self.rows = []
        self.entry_block = "fixture-stop" if stop_after_signal else None

    def record(self, ticker, status, reason, **kwargs):
        self.rows.append({"ticker": ticker, "status": status, "reason": reason, **kwargs})

    def reserve_entry(self, ticker):
        return ("entry-fixture", None)

    def settle_entry(self, identity, result):
        pass


def _engine(monkeypatch, *, mode="gate", tech=0.5, fund=0.5, news=0.0,
            workflow=None):
    import signals.engine as engine
    import signals.social as social
    import research.promotion as promotion
    import observability.metrics as metrics
    import execution.orders as orders

    col = SignalCollection()
    workflow = workflow or Workflow()
    monkeypatch.setattr(engine, "get_collection", lambda name: col)
    monkeypatch.setattr(engine, "calc_technical_score", lambda ticker: {
        "score": tech, "regime": "up", "latest_close": 100.0, "atr": 2.0,
        "avg_volume": 1_000_000, "components": {}, "indicators": {}})
    monkeypatch.setattr(engine, "get_news_score", lambda ticker: {
        "score": news, "source": "fixture", "article_count": 1})
    monkeypatch.setattr(engine, "FM_LLM_DECISION", mode)
    monkeypatch.setattr(engine, "FM_LLM_MIN_CONF", 0.65)
    monkeypatch.setattr(engine, "FM_DECISION_JOURNAL", False)
    monkeypatch.setattr(engine, "FM_RISK_DEBATE_FLAG", False)
    monkeypatch.setattr(engine, "REGIME_TREND_GATE", False)
    monkeypatch.setattr(engine, "RANK_CONCENTRATION", False)
    monkeypatch.setattr(engine, "EARNINGS_BLACKOUT", False)
    monkeypatch.setattr(engine, "_load_thesis_sell_overlay", lambda: {})
    monkeypatch.setattr(social, "ENABLED", False)
    monkeypatch.setattr(social, "trace_line", lambda *a, **k: None)
    monkeypatch.setattr(promotion, "evaluate_tilt", lambda *a, **k: (0.0, {"status": "neutral"}))
    monkeypatch.setattr(metrics, "metric_inc", lambda *a, **k: None)
    monkeypatch.setattr(metrics, "metric_observe", lambda *a, **k: None)

    placed_buy, placed_sell = [], []

    def fake_place_order(signal):
        placed_buy.append(copy.deepcopy(signal))
        return {"status": "submitted", "order_id": "buy-1"}

    def fake_place_sell_order(signal):
        placed_sell.append(copy.deepcopy(signal))
        return {"status": "submitted", "order_id": "sell-1"}

    monkeypatch.setattr(orders, "place_order", fake_place_order)
    monkeypatch.setattr(orders, "place_sell_order", fake_place_sell_order)
    import execution.risk as risk_mod
    monkeypatch.setattr(risk_mod, "get_trading_client", lambda: NS(
        get_all_positions=lambda: [NS(symbol="FIXTURE", avg_entry_price=90.0, qty=10,
                                      unrealized_pl=100.0, unrealized_plpc=0.11)]))
    return engine, col, workflow, placed_buy, placed_sell


def _debate(monkeypatch, calls, consensus="BUY", conf=0.8):
    import signals.agents.debate as debate_mod

    def fake(ticker, signal, **kwargs):
        calls.append((ticker, signal))
        return NS(consensus=consensus, avg_confidence=conf, dissent_level="AGREEMENT",
                  votes={"Buffett": "BUY"}, confidences={"Buffett": conf},
                  reasonings={"Buffett": "fixture"}, risk_flags=[])

    monkeypatch.setattr(debate_mod, "run_debate", fake)
    return fake


def _process(engine, workflow, *, held=False, fund=0.5):
    return engine.process_candidate(
        candidate={"ticker": "FIXTURE", "fundamental_score": fund, "sector": "tech"},
        run_id="run-fixture", market_context={}, risk_on=False, held=held,
        trend_gate={"trend_allowed": True}, workflow=workflow)


# ── Pure mapper ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("consensus,conf,held,expected,reason", [
    ("BUY", 0.8, False, "BUY", "llm_buy"),
    ("STRONG_BUY", 0.9, False, "STRONG_BUY", "llm_buy"),
    ("BUY", 0.5, False, "HOLD", "llm_low_confidence"),
    ("SELL", 0.8, True, "SELL", "llm_sell"),
    ("SELL", 0.8, False, "HOLD", "llm_sell_not_held"),
    ("BUY", 0.8, True, "HOLD", "holding_no_rebuy"),
    ("HOLD", 0.9, False, "HOLD", "llm_hold"),
    ("", 0.8, False, "HOLD", "llm_hold"),
])
def test_mapper_clamps(consensus, conf, held, expected, reason):
    import signals.engine as engine
    decision, attr = engine.map_llm_decision(consensus, conf, held=held, min_conf=0.65)
    assert decision == expected
    assert attr["reason"] == reason


def test_mapper_nonfinite_confidence_abstains():
    import signals.engine as engine
    decision, attr = engine.map_llm_decision("BUY", float("nan"), min_conf=0.65)
    assert decision == "HOLD"
    assert attr["avg_confidence"] == 0.0


# ── Gate mode ────────────────────────────────────────────────────────────────

def test_gate_promotes_hold_to_buy(monkeypatch):
    engine, col, workflow, buys, sells = _engine(monkeypatch, mode="gate", tech=0.0, fund=0.0)
    calls = []
    _debate(monkeypatch, calls, "BUY", 0.8)
    signal = _process(engine, workflow, fund=0.0)  # final_score=0.0 -> legacy HOLD
    assert signal is not None
    assert signal["decision"] == "BUY"
    assert signal["side"] == "buy"          # decision-based, not score-sign-based
    assert signal["order_type"] == "limit"  # promoted BUY is never a market order
    assert signal["llm_decision"]["status"] == "ok"
    assert signal["llm_decision"]["legacy_decision"] == "HOLD"
    assert signal["llm_decision"]["mapped_decision"] == "BUY"
    assert signal["llm_decision"]["applied"] is True
    assert len(buys) == 1 and buys[0]["decision"] == "BUY"
    assert len(calls) == 1


def test_gate_demotes_buy_to_hold(monkeypatch):
    engine, col, workflow, buys, sells = _engine(monkeypatch, mode="gate", tech=0.5, fund=0.5)
    _debate(monkeypatch, [], "HOLD", 0.9)
    assert _process(engine, workflow) is None  # final=0.40 legacy BUY, LLM HOLD wins
    row = workflow.rows[-1]
    assert (row["status"], row["reason"]) == ("hold", "llm_hold")
    assert row["llm_decision"]["legacy_decision"] == "BUY"
    assert row["llm_decision"]["mapped_decision"] == "HOLD"
    assert buys == []


def test_gate_fallback_to_score_on_llm_failure(monkeypatch):
    engine, col, workflow, buys, sells = _engine(monkeypatch, mode="gate", tech=0.5, fund=0.5)
    import signals.agents.debate as debate_mod

    def boom(ticker, signal, **kwargs):
        raise RuntimeError("provider down")

    monkeypatch.setattr(debate_mod, "run_debate", boom)
    signal = _process(engine, workflow)  # legacy BUY (final=0.40)
    assert signal["decision"] == "BUY"
    assert signal["llm_decision"]["status"] == "fallback_score_gate"
    assert signal["llm_decision"]["reason"] == "llm_unavailable"
    assert "debate" not in signal  # no fabricated veto data on fallback
    assert len(buys) == 1


def test_gate_llm_sell_on_held_places_sell_with_position_context(monkeypatch):
    engine, col, workflow, buys, sells = _engine(monkeypatch, mode="gate", tech=0.5, fund=0.5)
    calls = []
    _debate(monkeypatch, calls, "SELL", 0.85)
    signal = _process(engine, workflow, held=True)  # legacy BUY, LLM SELL (positive score)
    assert signal["decision"] == "SELL"
    assert signal["side"] == "sell"  # decision-based side, not score sign
    assert len(sells) == 1 and sells[0]["side"] == "sell"
    assert buys == []
    assert calls[0][1]["position"]["entry_price"] == 90.0


def test_gate_llm_sell_not_held_is_no_trade(monkeypatch):
    engine, col, workflow, buys, sells = _engine(monkeypatch, mode="gate", tech=0.0, fund=0.0)
    _debate(monkeypatch, [], "SELL", 0.9)
    assert _process(engine, workflow, fund=0.0) is None
    assert workflow.rows[-1]["reason"] == "llm_sell_not_held"
    assert sells == []


def test_gate_strong_buy_is_market_order(monkeypatch):
    engine, col, workflow, buys, sells = _engine(monkeypatch, mode="gate", tech=0.0, fund=0.0)
    _debate(monkeypatch, [], "STRONG_BUY", 0.95)
    signal = _process(engine, workflow, fund=0.0)
    assert signal["decision"] == "STRONG_BUY"
    assert signal["order_type"] == "market"


def test_hard_news_abstain_beats_llm_buy(monkeypatch):
    engine, col, workflow, buys, sells = _engine(monkeypatch, mode="gate", tech=0.5, fund=0.5)
    monkeypatch.setattr(engine, "get_news_score", lambda ticker: {
        "score": 0.0, "source": "error", "article_count": 0})
    calls = []
    _debate(monkeypatch, calls, "BUY", 0.9)
    assert _process(engine, workflow) is None
    assert calls == []  # hard screen abstains before any LLM spend
    assert workflow.rows[-1]["reason"] == "news_unavailable"
    assert buys == []


# ── Shadow mode ──────────────────────────────────────────────────────────────

def test_shadow_never_promotes(monkeypatch):
    engine, col, workflow, buys, sells = _engine(monkeypatch, mode="shadow", tech=0.0, fund=0.0)
    _debate(monkeypatch, [], "BUY", 0.8)
    assert _process(engine, workflow, fund=0.0) is None  # legacy HOLD still trades nothing
    row = workflow.rows[-1]
    assert row["llm_decision"]["mapped_decision"] == "BUY"
    assert row["llm_decision"]["applied"] is False
    assert buys == []


def test_shadow_reuses_early_verdict_for_veto_single_call(monkeypatch):
    engine, col, workflow, buys, sells = _engine(monkeypatch, mode="shadow", tech=0.5, fund=0.5)
    calls = []
    _debate(monkeypatch, calls, "HOLD", 0.5)
    signal = _process(engine, workflow)  # legacy BUY vetoed by early verdict
    assert signal["status"] == "blocked_debate"
    assert signal["decision"] == "BUY"  # legacy decision unchanged in shadow
    assert len(calls) == 1              # no second LLM call at the veto stage
    assert buys == []


def test_shadow_llm_outage_preserves_fail_closed_buy(monkeypatch):
    engine, col, workflow, buys, sells = _engine(monkeypatch, mode="shadow", tech=0.5, fund=0.5)
    import signals.agents.debate as debate_mod

    def boom(ticker, signal, **kwargs):
        raise RuntimeError("provider down")

    monkeypatch.setattr(debate_mod, "run_debate", boom)
    signal = _process(engine, workflow)
    assert signal["status"] == "blocked_data"  # today's outage behavior, unchanged
    assert signal["llm_decision"]["status"] == "failed_shadow"
    assert buys == []


# ── Off mode ─────────────────────────────────────────────────────────────────

def test_off_mode_has_no_llm_attribution(monkeypatch):
    engine, col, workflow, buys, sells = _engine(
        monkeypatch, mode="off", tech=0.5, fund=0.5, workflow=Workflow(stop_after_signal=True))
    calls = []
    _debate(monkeypatch, calls, "BUY", 0.9)
    signal = _process(engine, workflow)  # entry_block stops before legacy debate
    assert signal["decision"] == "BUY"
    assert "llm_decision" not in signal
    assert calls == []
