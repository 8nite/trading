"""Paper-mode parity guard (2026-12-10).

execution.risk._paper_mode must mirror execution.orders._paper_mode.
Drift here = risk reads paper account while orders hit live (or vice versa).
Money-safety: fails closed on mismatch.
"""
import importlib
from types import SimpleNamespace
from unittest.mock import MagicMock, patch


def test_paper_mode_parity(monkeypatch):
    import execution.orders as orders
    import execution.risk as risk
    importlib.reload(orders)
    importlib.reload(risk)

    cases = [
        ({"ALPACA_BASE_URL": "https://paper-api.alpaca.markets", "ALPACA_PAPER": "false"}, True),
        ({"ALPACA_BASE_URL": "https://api.alpaca.markets", "ALPACA_PAPER": "true"}, False),
        ({"ALPACA_BASE_URL": "", "ALPACA_PAPER": "true"}, True),
        ({"ALPACA_BASE_URL": "", "ALPACA_PAPER": "false"}, False),
    ]
    for env, expected in cases:
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        assert orders._paper_mode() is expected, env
        assert risk._paper_mode() is expected, env
        assert risk._paper_mode() == orders._paper_mode(), env


def test_check_existing_position_fail_closed():
    """check_existing_position: not-found → True; broker error → False (fail closed)."""
    import execution.risk as risk

    # existing position → block
    client = MagicMock()
    client.get_open_position.return_value = SimpleNamespace(qty=10, market_value=1000.0)
    with patch.object(risk, "get_trading_client", return_value=client):
        ok, _ = risk.check_existing_position("AAPL")
        assert ok is False

    # no position (404-style) → pass
    for exc in (Exception("no position"), Exception("position does not exist"),
                Exception("404 not found")):
        client = MagicMock()
        client.get_open_position.side_effect = exc
        with patch.object(risk, "get_trading_client", return_value=client):
            ok, _ = risk.check_existing_position("AAPL")
            assert ok is True, exc

    # real broker error → fail closed (block)
    for exc in (Exception("auth failed"), Exception("connection reset"), Exception("500 internal")):
        client = MagicMock()
        client.get_open_position.side_effect = exc
        with patch.object(risk, "get_trading_client", return_value=client):
            ok, msg = risk.check_existing_position("AAPL")
            assert ok is False, exc
            assert "broker_state_unknown" in msg
