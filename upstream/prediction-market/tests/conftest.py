"""Shared pytest fixtures for the engine test suite.

The engine components now all append to ONE process-wide shared TapeLog
(tape-mirror fix). A module-scoped autouse fixture resets that shared
buffer between test modules so exact-count tape assertions in one module
can never be contaminated by events emitted in another (in-module order is
deliberately untouched — several tests rely on it).
"""

import pytest

from engine.tape import TapeLog


@pytest.fixture(scope="module", autouse=True)
def _fresh_shared_tape_per_module():
    TapeLog._shared_instance = None
    yield
    TapeLog._shared_instance = None


@pytest.fixture(autouse=True)
def _fresh_feature_degradation_memo():
    """The null-strike INFO memo is once-per-window-id per process; tests
    reuse fixture window ids across modules, so clear it per test."""
    from engine.features import reset_null_strike_notes_for_tests
    reset_null_strike_notes_for_tests()
    yield
    reset_null_strike_notes_for_tests()


@pytest.fixture()
def advisor_artifact():
    """Strict polymarket-mirofish/v1 artifact factory."""
    from datetime import datetime, timedelta, timezone

    def make(now=None, *, btc=(0.7, 0.9), eth=(0.3, 0.8), run_id="run-1",
             simulation_id="sim-1"):
        current = datetime.now(timezone.utc) if now is None else datetime.fromtimestamp(
            float(now), timezone.utc)
        as_of = current - timedelta(seconds=60)
        generated = current - timedelta(seconds=30)
        return {
            "schema_version": "polymarket-mirofish/v1",
            "run_id": run_id,
            "horizon": "4h",
            "as_of": as_of.isoformat(),
            "generated_at": generated.isoformat(),
            "expires_at": (as_of + timedelta(hours=4)).isoformat(),
            "seed_sha256": "a" * 64,
            "simulation_id": simulation_id,
            "rounds": 1,
            "actions": 2,
            "forecasts": {
                "BTC": {"p_up": btc[0], "confidence": btc[1]},
                "ETH": {"p_up": eth[0], "confidence": eth[1]},
            },
        }
    return make
