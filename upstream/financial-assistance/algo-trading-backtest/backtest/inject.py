"""Backtest injection layer — diverts the live pipeline onto the simulated broker.

When BACKTEST_MODE=1, call install() once at harness startup to:
  1. Build (or retrieve) the singleton SimulatedBroker.
  2. Monkeypatch execution.orders.get_trading_client + execution.risk.get_trading_client
     so every order / account / position query hits the simulator instead of Alpaca.
  3. Disable the mis-calibrated hold_suitability check (backtest-only).
  4. Expose set_sim_date(date) which advances the broker AND surgically freezes
     datetime.now() in the 8 app modules that read it — so the ~35 now()-based
     reads (bar fetch windows, cache TTLs, createdAt timestamps, cooldowns) see
     the correct point-in-time date. Network libs keep real time (no SSL crash).

No live order is ever placed. The real Alpaca paper account is untouched.
"""

import logging
import os
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from typing import Optional

from backtest.broker import SimulatedBroker, BarGetter
from backtest import clock

logger = logging.getLogger("backtest.inject")

_broker: Optional[SimulatedBroker] = None
_barstore = None    # DailyBarStore ref for weekly-bar cache (patches fetch_bars)
_installed = False


def _backtest_news_score(ticker: str, days: int = 7, force: bool = False) -> dict:
    """Return the deterministic no-news result used by historical replays.

    The live engine imports ``get_news_score`` by value, so replacing only
    ``signals.news.get_news_score`` is not sufficient once
    ``signals.engine`` has already been imported.  Keeping the stub as a
    named function lets ``install`` rebind both module attributes and assert
    that the engine calls this offline path.
    """
    return {
        "score": 0.0,
        "article_count": 0,
        "source": "backtest_no_historical_news",
        "quota_exceeded": False,
        "skipped": False,
        "articles": [],
    }


def install(
    initial_equity: float = 100_000.0,
    get_bar: Optional[BarGetter] = None,
    slippage_pct: float = 0.001,
    barstore=None,
    calendar=None,
) -> SimulatedBroker:
    """Build the broker and patch the live trading-client factories.

    Idempotent — safe to call multiple times (returns the existing broker).
    If barstore is provided, fetch_bars uses its cached weekly bars (no Alpaca).
    """
    global _broker, _installed, _barstore
    if _broker is not None:
        return _broker

    _barstore = barstore

    _broker = SimulatedBroker(
        initial_equity=initial_equity,
        get_bar=get_bar,
        slippage_pct=slippage_pct,
        calendar=calendar,
    )

    # Patch BOTH modules — each has its own get_trading_client() + module-global cache.
    import execution.orders as _orders
    import execution.risk as _risk

    _orders.get_trading_client = lambda: _broker
    _risk.get_trading_client = lambda: _broker

    # Reset their cached clients so the patched function is always used.
    _orders._trading_client = None
    _risk._trading_client = None

    # If signals.engine is ALREADY imported (sweep-flag reload flow), its top-level
    # `from execution.risk import get_trading_client` holds the REAL client factory —
    # the held-position check would then query the LIVE Alpaca paper account and
    # leak real positions into the sim (observed: RMD/CRS skipped as "held" on a
    # fresh sim book). Patch the engine's own reference too. (Lazy-import flow —
    # engine first imported inside harness.run AFTER install() — binds the patched
    # lambda above and is unaffected.)
    import sys as _sys
    _eng = _sys.modules.get("signals.engine")
    if _eng is not None:
        _eng.get_trading_client = lambda: _broker

    # Point-in-time price: the live get_live_entry_price hits Alpaca IEX for the
    # REAL current quote — with a frozen sim clock that is a lookahead leak (and
    # prices a past entry off today's market). Redirect to the sim's bar close
    # for the frozen date, or the held position's last mark for exits.
    if not hasattr(_orders, "_get_live_entry_price_original"):
        _orders._get_live_entry_price_original = _orders.get_live_entry_price

    def _sim_live_price(ticker: str) -> dict:
        b = _broker
        if b is None:
            return {"price": None, "source": "unavailable"}
        h = b.holdings.get(ticker)
        if h is not None:
            return {"price": round(float(h.last_price), 2), "source": "sim_last_mark"}
        if b.current_date is not None and b.get_bar is not None:
            bar = b.get_bar(ticker, b.current_date)
            if bar and bar.get("close"):
                return {"price": round(float(bar["close"]), 2), "source": "sim_close"}
        return {"price": None, "source": "unavailable"}

    _orders.get_live_entry_price = _sim_live_price

    # Backtest-only deviation: check_hold_suitability (risk.py:180) has a sqrt-time
    # unit mismatch — it scales daily vol by sqrt(30) but compares to a weekly-ATR
    # stop, so it mathematically blocks 100% of 30-day holds (ratio 2.74x, atr-
    # independent). Disabling it here lets the strategy actually take positions.
    # Live system is NOT affected — this patch only exists while the backtest runs.
    _risk.check_hold_suitability = lambda entry_price, atr, hold_days=30: (True, "ok")
    # run_all_checks builds its checks list by NAME lookup at call time, so it picks
    # up the patched function. Belt-and-suspenders: also neutralize the standalone ref.
    _risk.HOLD_DAYS_TARGET = 3

    # News sentiment cannot be replayed historically (yfinance returns current
    # articles that don't match the frozen sim-date window → always 0). Short-
    # circuit get_news_score to avoid ~20 wasted API calls/day. The live
    # aggregate formula (news*0.10) still applies — news just contributes 0.
    # Same call the existing backtest/ engine makes ("news excluded: lookahead").
    #
    # This must patch BOTH the source module and signals.engine's imported
    # alias.  The latter is a separate function binding when engine was
    # imported before install() (for example in a reload-based sweep).
    import signals.news as _news
    _news.get_news_score = _backtest_news_score

    # Renormalize signal weights (news excluded). Live: news=0.20 tech=0.30 fund=0.50.
    # Without replayable news, tech+fund=0.80 — scale to 1.0 so the strategy's
    # selectivity is preserved relative to the two replayable signals. This is the
    # same renormalization the existing backtest/engine.py applies.
    import signals.engine as _engine
    _engine.get_news_score = _backtest_news_score
    assert _engine.get_news_score is _backtest_news_score
    _news_probe = _engine.get_news_score("__backtest_news_probe__")
    assert _news_probe["score"] == 0.0
    assert _news_probe["article_count"] == 0
    assert _news_probe["source"] == "backtest_no_historical_news"
    _t, _f = _engine.WEIGHT_TECH, _engine.WEIGHT_FUND
    _s = _t + _f
    _engine.WEIGHT_NEWS = 0.0
    _engine.WEIGHT_TECH = round(_t / _s, 4)   # 0.30/0.80 = 0.375
    _engine.WEIGHT_FUND = round(_f / _s, 4)   # 0.50/0.80 = 0.625

    # Thesis-review overlay reads ../memory/market-signals/thesis_review_signals.json,
    # which resolves ABOVE the repo to financial-assistance/memory/ — the LIVE 2026
    # thesis file. That leaks today's thesis calls into past sim dates (lookahead:
    # DECK blocked in a 2023 run). Point it at a nonexistent path — overlay off in sim.
    from pathlib import Path as _P
    _engine.THESIS_SELL_OVERLAY_PATH = _P("/nonexistent-backtest-no-thesis-overlay.json")

    # Core decisions must use the replay broker's current SPY bar rather than
    # the live IEX client.  The timestamp is the frozen 13:00 ET decision
    # instant, so capture_decision_quote's one-call freshness check remains
    # meaningful while the value is deterministic.
    import execution.core_sleeve as _core

    def _sim_core_nbbo():
        if _broker is None or _broker.current_date is None:
            raise LookupError("SPY replay bar unavailable")
        bar = _broker.get_bar("SPY", _broker.current_date)
        if not bar or not bar.get("close"):
            raise LookupError("SPY replay bar unavailable")
        close = float(bar["close"])
        spread = max(close * slippage_pct, 0.01)
        quote_now = datetime.now(timezone.utc)
        return close - spread, close + spread, quote_now - timedelta(seconds=5)

    _core.fetch_spy_nbbo = _sim_core_nbbo
    _core.fetch_spy_price = lambda: (
        float(_broker.get_bar("SPY", _broker.current_date)["close"])
        if _broker is not None and _broker.current_date is not None
        and _broker.get_bar("SPY", _broker.current_date)
        else None
    )

    # Fast-mode (parameter sweeps): bypass the LLM debate to isolate cap effects.
    # Debate is a CONSTANT across cap configs, so skipping it preserves relative
    # comparisons while cutting per-day time from ~140s to ~2s.
    if os.getenv("BACKTEST_SKIP_DEBATE", "").lower() in ("1", "true", "yes"):
        import signals.agents.debate as _debate
        from dataclasses import dataclass

        @dataclass
        class _NeutralDebate:
            consensus: str = "BUY"
            dissent_level: str = "AGREEMENT"
            votes: dict = None
            confidences: dict = None
            avg_confidence: float = 0.5
            risk_flags: list = None
            reasonings: dict = None
        def _fast_debate(ticker, signal, market_context=None):
            return _NeutralDebate()
        _debate.run_debate = _fast_debate
        logger.info("BACKTEST_SKIP_DEBATE=1 — LLM debate bypassed (sweep/fast mode)")

    # Patch fetch_bars to use the barstore's cached weekly bars (instant — no Alpaca).
    # The barstore derives weekly bars from daily bars (resample to W-FRI).
    # Point-in-time filtering: bars <= frozen now() are returned.
    # This makes parameter sweeps run purely local (hours → minutes).
    if _barstore is not None:
        import pandas as pd
        import signals.technical as _tech
        # Only patch once (guard against install/reset cycles in sweeps)
        if not hasattr(_tech, "_fetch_bars_original"):
            _tech._fetch_bars_original = _tech.fetch_bars

        def _cached_fetch_bars(ticker: str, days: int = 365) -> "pd.DataFrame":
            w = _barstore.weekly_bars(ticker)
            if not w:
                return _tech._fetch_bars_original(ticker, days)
            now = datetime.now(timezone.utc).replace(tzinfo=None)  # naive for bar comparison
            cutoff = now - __import__("datetime").timedelta(days=days)
            w_filtered = []
            for b in w:
                d = b["date"]
                if hasattr(d, "to_pydatetime"): d = d.to_pydatetime()
                if hasattr(d, "tzinfo") and d.tzinfo: d = d.replace(tzinfo=None)
                if cutoff <= d <= now:
                    w_filtered.append(b)
            if not w_filtered:
                return __import__("pandas").DataFrame()
            import pandas as _pd
            df = _pd.DataFrame(w_filtered).set_index("date").sort_index()
            df.columns = [c.lower() for c in df.columns]
            return df

        _tech.fetch_bars = _cached_fetch_bars
        logger.info("fetch_bars patched → barstore weekly cache (no Alpaca calls)")

        # Daily bars for chandelier exits + vol scaling (Phase-2 flags) — the
        # barstore's NATIVE format is daily; just filter ≤ frozen now().
        def _cached_fetch_bars_daily(ticker: str, days: int = 60) -> "pd.DataFrame":
            tdict = _barstore._bars.get(ticker)
            if not tdict:
                return pd.DataFrame()
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            from datetime import timedelta as _td
            cutoff = now - _td(days=days)
            rows = []
            for d, b in sorted(tdict.items()):
                ts = datetime.fromisoformat(d)
                if cutoff <= ts <= now:
                    rows.append({"date": ts, **b})
            if not rows:
                return pd.DataFrame()
            df = pd.DataFrame(rows).set_index("date").sort_index()
            df.columns = [c.lower() for c in df.columns]
            return df

        _tech.fetch_bars_daily = _cached_fetch_bars_daily
        logger.info("fetch_bars_daily patched → barstore daily cache")

    _installed = True

    # Install the surgical datetime freeze on app modules.
    clock.install_clock()

    logger.info(
        f"backtest injection installed — broker equity=${initial_equity:,.0f}, "
        f"orders.get_trading_client + risk.get_trading_client patched, hold_suitability disabled"
    )
    return _broker


def get_broker() -> SimulatedBroker:
    if _broker is None:
        raise RuntimeError("backtest.inject.install() not called yet")
    return _broker


def reset() -> None:
    """Tear down the injected broker + patches so the next install() is fresh.

    Needed for parameter sweeps that run multiple configs in one process.
    """
    global _broker, _installed
    _broker = None
    _installed = False
    clock.unfreeze()


def set_sim_date(date: datetime) -> None:
    """Advance the broker to `date` and freeze app-module now() to that date.

    The signal pass sees `now() == date` (point-in-time reads) and the broker's
    books reflect the day's fills + close mark.
    """
    if _broker is None:
        raise RuntimeError("install() before set_sim_date()")

    # Advance broker books FIRST (fills + exits use today's bar)
    _broker.set_date(date)

    # Decisions happen at 13:00 ET.  Construct the instant with a real
    # America/New_York zone so EST/EDT transitions do not turn the replay into
    # a fixed-UTC local-time approximation.  The broker has already marked the
    # current bar; the core regime reader independently excludes that
    # incomplete session (except a genuinely completed half-day).
    session_day = date.date()
    frozen_utc = datetime(
        session_day.year, session_day.month, session_day.day, 13, 0,
        tzinfo=ZoneInfo("America/New_York"),
    ).astimezone(timezone.utc)
    clock.freeze(frozen_utc)
    logger.debug(
        f"sim clock set to {frozen_utc.isoformat()} "
        f"(13:00 ET decision, broker date {date.date()})"
    )


def unfreeze() -> None:
    clock.unfreeze()
