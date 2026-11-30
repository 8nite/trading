"""MiroFish decision impact + journal attribution (entry path only)."""
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hsi.decision import apply_mirofish_gate, decide  # noqa: E402
from hsi.journal import (  # noqa: E402
    SKIP_MIROFISH_BLOCK,
    SKIP_TAXONOMY,
    journal_decision,
    journal_skip,
)
from hsi.mirofish_gate import MirofishGateResult  # noqa: E402


def _gate(factor=0.5, *, applied=True, bypassed=False):
    return MirofishGateResult(
        factor=factor, applied=applied, bypassed=bypassed, detail="test gate",
        run_id="run-1", project_id="project-1", simulation_id="sim-1",
        seed_sha256="a" * 64, run_session="2026-11-26", target_session="2026-11-26",
        generated_at="2026-11-25T22:00:00+00:00",
    )


def test_quantity_one_blocks_without_changing_direction():
    decision = decide(model_prob=0.8)
    assert decision.direction == "CALL"
    apply_mirofish_gate(decision, _gate(), max_contracts=1)
    assert decision.direction == "CALL"
    assert decision.trade_blocked is True
    assert decision.block_reason == "MIROFISH_BLOCK"
    assert decision.size_multiplier == 0.5
    assert decision.mirofish["projected_contracts"] == 0
    assert decision.mirofish["blocked"] is True


def test_larger_sleeve_keeps_fractional_shrink():
    decision = decide(model_prob=0.8)
    apply_mirofish_gate(decision, _gate(), max_contracts=5)
    assert decision.direction == "CALL"
    assert decision.trade_blocked is False
    assert decision.size_multiplier == 0.5
    assert decision.mirofish["projected_contracts"] == 2


def test_two_contract_boundary_is_not_blocked():
    decision = decide(model_prob=0.8)
    apply_mirofish_gate(decision, _gate(), max_contracts=2)
    assert not decision.trade_blocked
    assert decision.mirofish["projected_contracts"] == 1


def test_quantity_one_explore_path_blocks_even_on_hold():
    decision = decide(model_prob=0.5)
    assert decision.direction == "HOLD"
    apply_mirofish_gate(decision, _gate(0.7), max_contracts=5, quantity_one_entry=True)
    assert decision.direction == "HOLD"
    assert decision.trade_blocked is True
    assert decision.block_reason == "MIROFISH_BLOCK"
    assert decision.mirofish["projected_contracts"] == 0


def test_force_bypass_does_not_block_or_shrink():
    decision = decide(model_prob=0.8)
    apply_mirofish_gate(decision, _gate(1.0, applied=False, bypassed=True), max_contracts=1)
    assert not decision.trade_blocked
    assert decision.size_multiplier == 1.0
    assert decision.mirofish["status"] == "bypassed"
    assert decision.mirofish["run_id"] == "run-1"


def test_journal_preserves_decision_and_skip_attribution(tmp_path):
    decision = decide(model_prob=0.8)
    apply_mirofish_gate(decision, _gate(), max_contracts=1)
    journal_decision(tmp_path, variant="v07y", decision=decision, today=date(2026, 11, 26))
    journal_skip(
        tmp_path, variant="v07y", reason_code=SKIP_MIROFISH_BLOCK,
        direction=decision.direction, detail=decision.mirofish["detail"],
        mirofish=decision.mirofish, today=date(2026, 11, 26),
    )
    rows = [json.loads(line) for line in (tmp_path / "trades-2026-11-26.jsonl").read_text().splitlines()]
    assert SKIP_MIROFISH_BLOCK in SKIP_TAXONOMY
    assert rows[0]["kind"] == "decision"
    assert rows[0]["direction"] == "CALL"
    assert rows[0]["trade_blocked"] is True
    assert rows[0]["block_reason"] == "MIROFISH_BLOCK"
    assert rows[0]["mirofish"]["simulation_id"] == "sim-1"
    assert rows[0]["mirofish"]["seed_sha256"] == "a" * 64
    assert rows[1]["kind"] == "skip"
    assert rows[1]["reason_code"] == "MIROFISH_BLOCK"
    assert rows[1]["mirofish"]["run_id"] == "run-1"
