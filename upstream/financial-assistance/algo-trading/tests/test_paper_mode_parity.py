"""Paper-mode parity guard (2026-12-10).

execution.risk._paper_mode must mirror execution.orders._paper_mode.
Drift here = risk reads paper account while orders hit live (or vice versa).
Money-safety: fails closed on mismatch.
"""
import importlib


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
