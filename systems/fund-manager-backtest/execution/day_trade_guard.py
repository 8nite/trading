"""Minimal backtest implementation of the FM day-trade guard.

The live guard is an account/ledger policy.  The replay broker has no
same-day external lots, so the harness supplies the conservative, explicit
allow result here.  Core's whole-sleeve T+1 check still runs independently
from fill-confirmed order documents.
"""


def assert_not_day_trade(_ticker: str, _now=None) -> tuple[bool, str]:
    return True, "ok"
