"""Shadow spread verdict logic — pure core, no sim run."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from shadow_spreads import summarize, verdict_for_sleeve  # noqa: E402


def test_promote_candidate_requires_all_seeds_and_n():
    v, _ = verdict_for_sleeve([2.0, 1.5, 3.0], [30, 25, 40], [100.0, 50.0, 200.0])
    assert v == "promote_candidate"


def test_small_n_never_promotes_even_at_high_pf():
    # The S4 trap: PF 8-11 at n=7-8 must stay shadow, not promote.
    v, reasons = verdict_for_sleeve([11.2, 8.4, 9.5], [8, 7, 8], [400.0, 360.0, 440.0])
    assert v == "shadow_continue"
    assert any("sample too small" in r for r in reasons)


def test_reject_when_pf_fails_at_sufficient_n():
    v, _ = verdict_for_sleeve([0.3, 0.2, 0.4], [69, 60, 55], [-100.0, -50.0, -80.0])
    assert v == "reject"


def test_summarize_groups_by_sleeve_and_seed():
    rows = [
        {"seed": 42, "sleeve": "s2_spread", "pf": 0.33, "n": 14, "net": -947.2},
        {"seed": 43, "sleeve": "s2_spread", "pf": 0.30, "n": 14, "net": -900.0},
        {"seed": 42, "sleeve": "s4_ivsell", "pf": 11.25, "n": 8, "net": 438.9},
        {"seed": 43, "sleeve": "s4_ivsell", "pf": 8.36, "n": 7, "net": 363.0},
    ]
    out = summarize(rows)
    assert out["s2_spread"]["pf_by_seed"] == {"42": 0.33, "43": 0.30}
    assert out["s2_spread"]["verdict"] == "shadow_continue"  # n=14 < 24
    assert out["s4_ivsell"]["verdict"] == "shadow_continue"
