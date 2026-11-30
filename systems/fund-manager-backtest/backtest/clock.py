"""Surgical datetime freeze — patches ONLY our app modules' `datetime` class.

freezegun was tried first but it also freezes time.time(), which makes C-level
SSL certificate validation segfault when the clock jumps years back. This module
replaces the `datetime` name in the 8 app modules that read now() (all use
`from datetime import datetime`) with a subclass whose now()/utcnow() return the
frozen moment. Network libraries (urllib3/ssl/yfinance/alpaca) keep the real
class + real time.time(), so HTTPS works normally.

When unfrozen, the subclass delegates to the real datetime.now() — so the patch
is harmless to leave installed; we just toggle the frozen value.
"""

import datetime as _dt
import logging
import sys

logger = logging.getLogger("backtest.clock")

# Exactly the modules that read datetime.now()/utcnow() for date logic.
_TARGET_MODULES = [
    "signals.technical",
    "signals.macro",
    "signals.cross_asset",
    "signals.news",
    "signals.engine",
    "execution.orders",
    "execution.risk",
    "backtest.candle_provider",
    "backtest.inject",
    "etl.candidates",
    # The core sleeve is imported after injection in the normal replay path.
    # Include it explicitly so its ET date/session calculations see the same
    # frozen decision instant as the rest of the pipeline.
    "execution.core_sleeve",
]


class _FrozenDateTimeMeta(type):
    """Keep real datetime values valid after the module-level patch.

    Mongo, Alpaca-shaped fixtures, and stdlib callers continue to construct
    the real ``datetime.datetime`` class.  A plain subclass replacement makes
    ``isinstance(real_datetime, datetime)`` false inside patched modules,
    which silently drops authoritative timestamps during reconciliation.
    """

    def __instancecheck__(cls, instance):
        return isinstance(instance, _dt.datetime)


class _FrozenDateTime(_dt.datetime, metaclass=_FrozenDateTimeMeta):
    """datetime subclass that returns the frozen moment from now()/utcnow()."""
    _frozen_utc: "_dt.datetime | None" = None  # tz-aware UTC, or None = real time

    @classmethod
    def now(cls, tz=None):
        f = cls._frozen_utc
        if f is None:
            return _dt.datetime.now(tz)
        if tz is not None:
            return f.astimezone(tz)
        return f.replace(tzinfo=None)

    @classmethod
    def utcnow(cls):
        f = cls._frozen_utc
        if f is None:
            return _dt.datetime.utcnow()
        return f.replace(tzinfo=None)


_installed = False


def install_clock() -> None:
    """Patch the target modules' `datetime` name with the freezeable subclass.

    Idempotent. Safe to leave installed — unfrozen == real time.
    """
    global _installed
    if _installed:
        return
    for name in _TARGET_MODULES:
        mod = sys.modules.get(name)
        if mod is None:
            # Not imported yet; skip (it will use real datetime, which is correct
            # until we freeze — and freeze is only called after import in the harness)
            continue
        # Only swap if the module bound `datetime` to the real class
        if getattr(mod, "datetime", None) is _dt.datetime:
            mod.datetime = _FrozenDateTime
    _installed = True
    logger.debug(f"clock installed — patched {len(_TARGET_MODULES)} target modules")


def _ensure_patched() -> None:
    """Patch any target modules imported since install_clock() ran."""
    for name in _TARGET_MODULES:
        mod = sys.modules.get(name)
        if mod is not None and getattr(mod, "datetime", None) is _dt.datetime:
            mod.datetime = _FrozenDateTime


def freeze(utc_dt: _dt.datetime) -> None:
    """Freeze now()/utcnow() in app modules to `utc_dt` (tz-aware UTC expected)."""
    if utc_dt.tzinfo is None:
        utc_dt = utc_dt.replace(tzinfo=_dt.timezone.utc)
    _ensure_patched()
    _FrozenDateTime._frozen_utc = utc_dt


def unfreeze() -> None:
    _FrozenDateTime._frozen_utc = None
