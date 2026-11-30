"""
FundManager — Macro Event Layer (Phase C).

Watches upcoming high-impact macro events (CPI, FOMC, NFP, PCE, PPI) and
drives the daily brief + auto-hedge recommendations. The system is designed
to be *analysis-driven*, not auto-trading — events produce a Telegram
brief and (optionally) a pre-event hedge recommendation, but actual
execution is left to the human.

Two data sources, in order of preference:

1. **Forex Factory weekly JSON scrape** (best-effort, no key) — replaces the
   investing.com calendar endpoint, which returns HTTP 404 since 2026-08-04
2. **Static fallback** (hand-curated known dates: FOMC, BLS releases)

The FOMC schedule is hard-coded for 2026 + 2027 (FOMC publishes 18 months
ahead). Other events (CPI, NFP, PCE, PPI) are computed by rule:
- NFP: first Friday of month, 8:30 ET
- CPI: 2nd Tuesday of month (BLS standard), 8:30 ET
- PCE: last Friday of month, 8:30 ET
- PPI: 2nd Wednesday of month, 8:30 ET (approx)

The system caches the parsed calendar in MongoDB `macro_events_cache` for
4 hours (TTL).

Public API:

    from macro.events import (
        get_upcoming_events,        # list[MacroEvent] for the next N days
        daily_brief,                # format Telegram message for the day
        on_demand_event,            # analysis of a named event
        black_swan_scan,            # one-shot: scan news for crisis signatures
    )
"""

from __future__ import annotations

import calendar
import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta, timezone
from typing import Optional

from db.log_setup import get_logger, log_event, new_trace
from db.mongo import get_collection

log = get_logger(__name__)

# ── Config ──────────────────────────────────────────────────────────────

HIGH_IMPACT_EVENTS = [
    e.strip().upper() for e in
    os.environ.get("HIGH_IMPACT_EVENTS", "CPI,FOMC,NFP,PCE,PPI").split(",")
    if e.strip()
]
AUTO_HEDGE_BEFORE_EVENTS = os.environ.get("AUTO_HEDGE_BEFORE_EVENTS", "1") in ("1", "true", "yes")
AUTO_HEDGE_PCT = float(os.environ.get("AUTO_HEDGE_PCT", "0.5"))
EVENT_LOOKAHEAD_DAYS = int(os.environ.get("EVENT_LOOKAHEAD_DAYS", "7"))
EVENT_CACHE_TTL_HOURS = int(os.environ.get("EVENT_CACHE_TTL_HOURS", "4"))
PRE_EVENT_WINDOW_HOURS = int(os.environ.get("PRE_EVENT_WINDOW_HOURS", "4"))

# Black-swan keywords (used by black_swan_scan)
BLACK_SWAN_KEYWORDS = [
    "war", "invasion", "sanctions", "nuclear", "bank failure", "FDIC",
    "bankruptcy", "Chapter 11", "fraud", "SEC charges", "indictment",
    "coup", "martial law", "default", "sovereign downgrade",
    "embargo", "regime change", "assassination", "terrorist",
]

# FOMC meeting dates (announcement days, 2pm ET release).
# Sourced from federalreserve.gov; verified by day-of-week check (all Wednesdays).
FOMC_DATES: list[str] = [
    # 2026
    "2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17",
    "2026-07-29", "2026-09-16", "2026-10-28", "2026-12-16",
    # 2027
    "2027-01-27", "2027-03-17", "2027-04-28", "2027-06-16",
    "2027-07-28", "2027-09-15", "2027-10-27", "2027-12-15",
]

# MongoDB collections
EVENTS_CACHE_COLLECTION = "macro_events_cache"
EVENTS_HISTORY_COLLECTION = "macro_events_history"
BLACK_SWAN_COLLECTION = "black_swan_alerts"


# ── Data classes ───────────────────────────────────────────────────────


@dataclass
class MacroEvent:
    """A single upcoming macro event."""
    event_id: str                # e.g., "CPI-2026-06-13"
    name: str                    # e.g., "CPI"
    date: str                    # ISO date "2026-06-13"
    time: str                    # HH:MM ET, e.g., "08:30"
    country: str = "US"
    impact: str = "high"         # low | medium | high
    source: str = ""             # "forexfactory" | "static-fomc" | "rule-bls"
    forecast: str = ""
    previous: str = ""
    description: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def datetime_utc(self) -> datetime:
        """Return event datetime in UTC (approximate, assumes ET)."""
        # ET is UTC-4 (EDT) or UTC-5 (EST). Approximate as UTC-4.
        local = datetime.fromisoformat(f"{self.date}T{self.time}:00")
        return local.replace(tzinfo=timezone.utc) + timedelta(hours=4)

    @property
    def hours_until(self) -> float:
        return (self.datetime_utc - datetime.now(timezone.utc)).total_seconds() / 3600

    def format_telegram(self) -> str:
        hrs = self.hours_until
        if hrs < 0:
            when = f"{abs(hrs):.1f}h ago"
        elif hrs < 24:
            when = f"in {hrs:.1f}h"
        else:
            when = f"in {hrs / 24:.1f}d"
        return (
            f"• <b>{self.name}</b> — {self.date} {self.time} ET  "
            f"<i>({when})</i>\n"
            f"  {self.description or self.source}"
        )


# ── Static schedule generators ────────────────────────────────────────


def _n_dates(year: int, month: int, weekday: int, n: int = 1) -> list[datetime.date]:
    """Return first N dates in (year, month) that fall on `weekday` (0=Mon)."""
    cal = calendar.Calendar()
    matches = [
        d for d in cal.itermonthdates(year, month)
        if d.month == month and d.weekday() == weekday
    ]
    return [d for d in matches[:n]]


def _rule_based_events(lookahead_days: int) -> list[MacroEvent]:
    """Generate the rule-based BLS/Treasury event schedule.

    Used as a fallback when the Investing.com scrape fails. Covers:
    - NFP: first Friday, 8:30 ET
    - CPI: ~13th of month, 8:30 ET
    - PCE: last Friday, 8:30 ET
    - PPI: ~15th of month, 8:30 ET
    """
    today = datetime.now(timezone.utc).date()
    horizon = today + timedelta(days=lookahead_days)
    events: list[MacroEvent] = []
    seen: set[str] = set()

    # Walk every month that overlaps the lookahead window
    months: set[tuple[int, int]] = set()
    cur = today
    while cur <= horizon:
        months.add((cur.year, cur.month))
        cur += timedelta(days=1)
    if horizon.month != today.month:
        months.add((horizon.year, horizon.month))

    for year, month in sorted(months):
        # NFP — first Friday
        first_fridays = _n_dates(year, month, 4, 1)
        for d in first_fridays:
            if today <= d <= horizon and "NFP" in HIGH_IMPACT_EVENTS:
                key = f"NFP-{d.isoformat()}"
                if key not in seen:
                    seen.add(key)
                    events.append(MacroEvent(
                        event_id=key, name="NFP", date=d.isoformat(),
                        time="08:30", source="rule-bls",
                        description="Non-Farm Payrolls (BLS)",
                    ))

        # CPI — day 13 (or 14 if 13th is weekend)
        cpi_day = 13
        cpi_date = datetime(year, month, cpi_day).date()
        while cpi_date.weekday() >= 5:
            cpi_date += timedelta(days=1)
        if today <= cpi_date <= horizon and "CPI" in HIGH_IMPACT_EVENTS:
            key = f"CPI-{cpi_date.isoformat()}"
            if key not in seen:
                seen.add(key)
                events.append(MacroEvent(
                    event_id=key, name="CPI", date=cpi_date.isoformat(),
                    time="08:30", source="rule-bls",
                    description="Consumer Price Index (BLS)",
                ))

        # PCE — last Friday
        last_fridays = _n_dates(year, month, 4)
        if last_fridays and "PCE" in HIGH_IMPACT_EVENTS:
            d = last_fridays[-1]
            if today <= d <= horizon:
                key = f"PCE-{d.isoformat()}"
                if key not in seen:
                    seen.add(key)
                    events.append(MacroEvent(
                        event_id=key, name="PCE", date=d.isoformat(),
                        time="08:30", source="rule-bls",
                        description="Personal Consumption Expenditures (BEA)",
                    ))

        # PPI — 15th (or nearest weekday)
        ppi_date = datetime(year, month, 15).date()
        while ppi_date.weekday() >= 5:
            ppi_date -= timedelta(days=1)
        if today <= ppi_date <= horizon and "PPI" in HIGH_IMPACT_EVENTS:
            key = f"PPI-{ppi_date.isoformat()}"
            if key not in seen:
                seen.add(key)
                events.append(MacroEvent(
                    event_id=key, name="PPI", date=ppi_date.isoformat(),
                    time="08:30", source="rule-bls",
                    description="Producer Price Index (BLS)",
                ))

    return events


def _fomc_events(lookahead_days: int) -> list[MacroEvent]:
    """Generate FOMC announcement events from the hard-coded schedule."""
    if "FOMC" not in HIGH_IMPACT_EVENTS:
        return []
    today = datetime.now(timezone.utc).date()
    horizon = today + timedelta(days=lookahead_days)
    events: list[MacroEvent] = []
    for d_str in FOMC_DATES:
        d = datetime.fromisoformat(d_str).date()
        if today <= d <= horizon:
            events.append(MacroEvent(
                event_id=f"FOMC-{d_str}", name="FOMC", date=d_str,
                time="14:00", source="static-fomc",
                description="Federal Reserve rate decision + press conference",
            ))
    return events


# ── Macro-calendar scrape (primary source: Forex Factory JSON) ──────────
# investing.com's getCalendarFilteredData endpoint started returning HTTP 404
# (all daily runs since 2026-08-04), leaving the brief fallback-only. Replaced
# with the Forex Factory weekly JSON exports (free, no key, no anti-bot wall).
# ISO dates carry a real ET offset (e.g. NFP 2026-08-07T08:30:00-04:00).

FF_CALENDAR_URLS = [
    "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
    "https://nfs.faireconomy.media/ff_calendar_nextweek.json",
]

# Forex Factory titles do not match our event codes 1:1; map code → title
# substrings (matched case-insensitively, USD country + High impact only).
EVENT_TITLE_ALIASES: dict[str, tuple[str, ...]] = {
    "CPI":  ("cpi",),
    "FOMC": ("fed funds rate", "fomc statement", "interest rate decision"),
    "NFP":  ("non-farm employment", "nonfarm payrolls", "unemployment rate",
             "average hourly earnings"),
    "PCE":  ("pce",),
    "PPI":  ("ppi",),
}


def _scrape_macro_calendar(lookahead_days: int) -> list[MacroEvent]:
    """Fetch upcoming US high-impact events from Forex Factory weekly JSON.

    Returns [] on any failure (caller falls back to rule-based + FOMC).
    """
    events: list[MacroEvent] = []
    try:
        from zoneinfo import ZoneInfo
        for url in FF_CALENDAR_URLS:
            # Retry transient 429/5xx (Cloudflare rate limit) with backoff,
            # honoring Retry-After; only permanent failures (404 on the
            # nextweek export) are skipped. The 4h Mongo cache keeps real
            # runs to ~2-3 fetches/day, well under the limit.
            rows = None
            for attempt in range(3):
                try:
                    req = urllib.request.Request(url, headers={
                        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36",
                    })
                    with urllib.request.urlopen(req, timeout=15) as r:
                        raw = r.read()
                    rows = json.loads(raw.decode(errors="ignore"))
                    break
                except urllib.error.HTTPError as exc:
                    if exc.code == 404:
                        break
                    retry_after = float(exc.headers.get("Retry-After", 0) or 0) if exc.headers else 0
                    if attempt < 2:
                        time.sleep(min(max(retry_after, 2), 30) * (attempt + 1))
                except Exception:
                    if attempt < 2:
                        time.sleep(2 * (attempt + 1))
            if rows is None:
                continue
            for row in rows or []:
                try:
                    country = str(row.get("country") or "").upper()
                    impact = str(row.get("impact") or "").lower()
                    title = str(row.get("title") or "")
                    if country != "USD" or impact != "high":
                        continue
                    code = next(
                        (c for c, aliases in EVENT_TITLE_ALIASES.items()
                         if any(a in title.lower() for a in aliases)),
                        None,
                    )
                    if not code:
                        continue
                    iso = datetime.fromisoformat(str(row["date"]))
                    # ISO carries a real ET offset (e.g. 08:30-04:00); keep it
                    et = iso.astimezone(ZoneInfo("America/New_York"))
                    events.append(MacroEvent(
                        event_id=f"FF-{title.lower()[:40]}-{et.strftime('%Y%m%d-%H%M')}",
                        name=code,
                        date=et.strftime("%Y-%m-%d"),
                        time=et.strftime("%H:%M"),
                        country="US",
                        impact="high",
                        source="forexfactory",
                        forecast=str(row.get("forecast") or ""),
                        previous=str(row.get("previous") or ""),
                        description=title,
                    ))
                except Exception as exc:
                    log.debug(f"macro calendar row parse failed: {exc}")
        log_event(log, 20, "macro_calendar_scrape_ok", n_events=len(events))
        return events
    except Exception as exc:
        log.warning(f"macro calendar scrape failed: {exc}")
        return []


# ── Public API: get_upcoming_events ─────────────────────────────────────


def get_upcoming_events(lookahead_days: int = EVENT_LOOKAHEAD_DAYS,
                        use_cache: bool = True) -> list[MacroEvent]:
    """Return a deduplicated list of upcoming macro events.

    Strategy:
    1. Try MongoDB cache (TTL 4h).
    2. If stale or missing, scrape Investing.com (best-effort).
    3. Augment with FOMC + rule-based events.
    4. Dedupe (Investing.com and rule-based may overlap).
    5. Persist to cache.

    Returns events sorted by datetime ascending.
    """
    cache_key = "upcoming"
    coll = get_collection(EVENTS_CACHE_COLLECTION)

    # 1) Try cache
    if use_cache:
        try:
            cached = coll.find_one({"_id": cache_key})
            if cached:
                age_h = (datetime.now(timezone.utc) - cached["ts"]).total_seconds() / 3600
                if age_h < EVENT_CACHE_TTL_HOURS:
                    return [MacroEvent(**e) for e in cached["events"]]
        except Exception as exc:
            log.debug(f"event cache read failed: {exc}")

    # 2) Scrape + augment
    trace_id = new_trace("upcoming_events")
    scraped = _scrape_macro_calendar(lookahead_days)
    rule_based = _rule_based_events(lookahead_days)
    fomc = _fomc_events(lookahead_days)
    merged = scraped + rule_based + fomc

    # 3) Dedupe on (name, date)
    seen: set[tuple[str, str]] = set()
    deduped: list[MacroEvent] = []
    for e in merged:
        k = (e.name, e.date)
        if k in seen:
            continue
        seen.add(k)
        deduped.append(e)
    deduped.sort(key=lambda e: (e.date, e.time))

    # 4) Persist to cache
    try:
        coll.replace_one(
            {"_id": cache_key},
            {"_id": cache_key, "ts": datetime.now(timezone.utc), "events": [e.to_dict() for e in deduped]},
            upsert=True,
        )
    except Exception as exc:
        log.warning(f"event cache write failed: {exc}")

    log_event(log, 20, "upcoming_events",
              n_scraped=len(scraped), n_rule=len(rule_based), n_fomc=len(fomc),
              n_total=len(deduped))
    return deduped


# ── Daily brief ───────────────────────────────────────────────────────


def daily_brief(lookahead_days: int = 1) -> str:
    """Format the daily macro brief for Telegram.

    Includes:
    - All high-impact events in the next 24h
    - For each: hours-until, type, recommended action (pre-event hedge?)
    - Black-swan status (any open alerts from last 24h?)
    - Risk posture: drawdown + VIX
    """
    trace_id = new_trace("daily_brief")
    events = get_upcoming_events(lookahead_days=lookahead_days)
    now = datetime.now(timezone.utc)

    lines = [
        f"📅 <b>FundManager — Daily Macro Brief</b>",
        f"<i>{now.strftime('%Y-%m-%d %H:%M UTC')}</i>",
        "",
    ]

    if not events:
        lines.append("<i>No high-impact macro events in the next 24h.</i>")
    else:
        lines.append(f"<b>{len(events)} high-impact event(s) in next {lookahead_days * 24}h:</b>")
        for e in events:
            lines.append(e.format_telegram())

    # Pre-event hedge recommendations
    pre_event = [
        e for e in events
        if 0 < e.hours_until <= PRE_EVENT_WINDOW_HOURS * 3  # within 12h
        and e.name in ("FOMC", "CPI", "NFP", "PCE", "PPI")
    ]
    if pre_event and AUTO_HEDGE_BEFORE_EVENTS:
        lines.append("")
        lines.append(f"🛡 <b>Pre-event hedge recommended</b> ({AUTO_HEDGE_PCT:.0%} partial):")
        for e in pre_event:
            lines.append(f"  • {e.name} in {e.hours_until:.1f}h — consider <code>/hedge spy_short {int(AUTO_HEDGE_PCT*100)}</code>")
        # The pre-event alert block (executable recommendation) is a
        # separate message — don't include it in the daily brief; the
        # fundmanager-cron.sh wires both into the Telegram pipeline.

    # Drawdown / risk posture
    try:
        from risk.circuit_breakers import compute_drawdown, get_current_vix
        dd = compute_drawdown()
        vix = get_current_vix()
        lines.append("")
        lines.append("<b>Risk posture:</b>")
        lines.append(f"  Drawdown: <code>{dd:.2%}</code>")
        lines.append(f"  VIX: <code>{vix:.1f}</code>" if vix else "  VIX: <code>unknown</code>")
    except Exception as exc:
        log.debug(f"daily_brief risk posture failed: {exc}")

    return "\n".join(lines)


# ── Pre-event hedge alert (active trigger) ───────────────────────────


def pre_event_hedge_alert() -> str | None:
    """Compute and format a hedge recommendation when a high-impact event
    is in the pre-event window.

    Returns:
        - None if no qualifying event
        - Formatted Telegram-ready message otherwise, containing:
          * the event + countdown
          * book state
          * actual hedge computation (shares to short)
          * explicit execution prompt

    The user runs `/hedge buy` in the bot to actually place the shorts.
    """
    trace_id = new_trace("pre_event_alert")
    # Look ahead enough to cover the pre-event window + a small buffer
    lookahead = max(1, (PRE_EVENT_WINDOW_HOURS * 3) // 24 + 1)
    events = get_upcoming_events(lookahead_days=lookahead)
    pre_event = [
        e for e in events
        if 0 < e.hours_until <= PRE_EVENT_WINDOW_HOURS * 3
        and e.name in ("FOMC", "CPI", "NFP", "PCE", "PPI")
    ]
    if not pre_event:
        return None
    if not AUTO_HEDGE_BEFORE_EVENTS:
        log.info("pre_event_hedge_alert: AUTO_HEDGE disabled; skipping")
        return None

    # Pick the most-imminent event
    primary = min(pre_event, key=lambda e: e.hours_until)
    log_event(
        log, 20, "pre_event_alert_triggered",
        event_name=primary.name, hours_until=round(primary.hours_until, 1),
    )

    # Compute the actual hedge
    try:
        from risk.hedge import compute_hedge
        rec = compute_hedge(method="spy_short", hedge_pct=AUTO_HEDGE_PCT)
    except Exception as exc:
        log.warning(f"pre_event_hedge_alert: compute_hedge failed: {exc}")
        return None

    if not rec.legs:
        return None

    leg = rec.legs[0]
    msg = (
        f"⚠️ <b>Pre-Event Hedge Alert: {primary.name}</b>\n"
        f"<i>{primary.hours_until:.1f}h until release</i>\n\n"
        f"<b>Event:</b> {primary.name} at {primary.time} ET on {primary.date}\n"
        f"<b>Source:</b> {primary.source}\n\n"
        f"<b>Book state:</b>\n"
        f"  Market value: <code>${rec.book_market_value:,.2f}</code>\n"
        f"  Portfolio beta: <code>{rec.book_beta_weighted:.2f}</code>\n\n"
        f"<b>Recommended hedge ({AUTO_HEDGE_PCT:.0%} partial):</b>\n"
        f"  • Short <b>{leg.instrument}</b> — <code>{leg.shares}</code> shares "
        f"(<code>${leg.notional:,.2f}</code>)\n"
        f"  • Net book beta: <code>{rec.book_beta_weighted:.2f}</code> → "
        f"<code>{rec.net_book_beta_after:.2f}</code>\n"
        f"  • Est. borrow cost: <code>${rec.estimated_cost:,.2f}/yr</code>\n\n"
        f"<b>To execute:</b> place the recommended short order(s) on the\n"
        f"Alpaca paper account. The FundManager bot does not auto-execute.\n\n"
        f"<i>Reply with <code>/hedge buy</code> to acknowledge (logging only).\n"
        f"Or <code>/hedge skip</code> to dismiss this alert.</i>"
    )
    return msg


# ── On-demand event analysis ──────────────────────────────────────────


def on_demand_event(name: str) -> str:
    """One-shot analysis of a named event (e.g. 'CPI', 'FOMC', 'war').

    For macro events: look up the next scheduled date, summarize history,
    recommend action.
    For ad-hoc events (e.g., 'war'): scan recent news for keywords and
    return a quick severity assessment.
    """
    name = name.strip().upper()
    if name in ("CPI", "FOMC", "NFP", "PCE", "PPI", "GDP"):
        events = get_upcoming_events(lookahead_days=60)
        matches = [e for e in events if e.name.upper().startswith(name)]
        if not matches:
            return f"❓ No <b>{name}</b> scheduled in next 60 days."
        next_event = matches[0]
        # Optional: compare actual vs forecast from prior release
        # (not implemented — would require pulling FRED time series)
        msg = (
            f"📅 <b>{name} — Upcoming</b>\n\n"
            f"<b>Next release:</b> {next_event.date} at {next_event.time} ET\n"
            f"<b>Hours until:</b> {next_event.hours_until:.1f}\n"
            f"<b>Source:</b> {next_event.source}\n\n"
            f"<b>Recommended action:</b>\n"
        )
        if next_event.hours_until < PRE_EVENT_WINDOW_HOURS:
            msg += (
                f"  • Pre-event window! Consider <code>/hedge spy_short "
                f"{int(AUTO_HEDGE_PCT*100)}</code>.\n"
            )
        elif next_event.hours_until < 24:
            msg += "  • Alert: < 24h to release. Tighten stops, reduce gross.\n"
        else:
            msg += "  • No immediate action. Monitor for surprise shifts.\n"
        return msg
    # Ad-hoc: black-swan keyword scan
    return _keyword_scan(name)


def _keyword_scan(keyword: str) -> str:
    """Scan recent news headlines for the keyword; return severity assessment."""
    try:
        import yfinance as yf
        # Pull a broad market ticker just to get news feed
        t = yf.Ticker("SPY")
        news = t.news or []
        if isinstance(news, dict):
            news = news.get("items", [])
        hits = []
        for n in news[:30]:
            title = (n.get("title") or "").lower()
            if keyword.lower() in title:
                hits.append(n)
        if not hits:
            return f"🔍 No recent news matches for <b>{keyword}</b>."
        msg = f"🔍 <b>News scan: {keyword}</b> ({len(hits)} hit(s) in last 30)\n\n"
        for h in hits[:5]:
            pub = h.get("providerPublishTime", 0)
            when = datetime.fromtimestamp(pub, tz=timezone.utc).strftime("%Y-%m-%d %H:%M") if pub else "?"
            msg += f"  • <i>{when}</i> — {h.get('title', '?')[:150]}\n"
        # Severity (ad-hoc)
        severity = "high" if len(hits) >= 3 else "medium" if hits else "low"
        msg += f"\n<b>Severity:</b> <code>{severity}</code>"
        if severity == "high":
            msg += "\n<b>Recommended action:</b> Consider <code>/hedge spy_short 75</code>."
        elif severity == "medium":
            msg += "\n<b>Recommended action:</b> Monitor; consider <code>/hedge spy_short 50</code>."
        return msg
    except Exception as exc:
        return f"❌ News scan failed: {exc}"


# ── Black-swan scan ───────────────────────────────────────────────────


def black_swan_scan() -> list[str]:
    """Scan recent news for black-swan signatures; return alerts.

    Run daily at market close. On any keyword match with ≥ 2 hits, write
    an alert to the black_swan_alerts collection AND return the alert
    text (caller can push to Telegram).
    """
    trace_id = new_trace("black_swan_scan")
    try:
        import yfinance as yf
        t = yf.Ticker("SPY")
        news = t.news or []
        if isinstance(news, dict):
            news = news.get("items", [])
        alerts: list[str] = []
        for keyword in BLACK_SWAN_KEYWORDS:
            hits = [
                n for n in news[:50]
                if keyword.lower() in (n.get("title") or "").lower()
            ]
            if len(hits) >= 2:
                alert_text = (
                    f"⚠️ <b>BLACK SWAN SIGNAL: {keyword.upper()}</b>\n"
                    f"<i>{len(hits)} recent headline match(es)</i>\n\n"
                )
                for h in hits[:3]:
                    alert_text += f"  • {h.get('title', '?')[:200]}\n"
                alert_text += (
                    f"\n<b>Recommended action:</b> "
                    f"<code>/hedge spy_short 75</code>"
                )
                alerts.append(alert_text)
        # Persist
        if alerts:
            try:
                get_collection(BLACK_SWAN_COLLECTION).insert_one({
                    "ts": datetime.now(timezone.utc),
                    "alerts": alerts,
                    "news_count": len(news),
                })
            except Exception as exc:
                log.warning(f"black_swan persist failed: {exc}")
        log_event(log, 20, "black_swan_scan",
                  n_news=len(news), n_alerts=len(alerts))
        return alerts
    except Exception as exc:
        log.warning(f"black_swan_scan failed: {exc}")
        return []


# ── CLI ────────────────────────────────────────────────────────────────


if __name__ == "__main__":
    import argparse
    import json
    import sys

    parser = argparse.ArgumentParser(description="FundManager macro events")
    parser.add_argument("--upcoming", action="store_true", help="List upcoming events")
    parser.add_argument("--brief", action="store_true", help="Print daily brief")
    parser.add_argument("--event", help="On-demand analysis of a named event")
    parser.add_argument("--black-swan", action="store_true", help="Run black-swan scan")
    parser.add_argument("--pre-event-alert", action="store_true",
                        help="Print pre-event hedge alert (empty if no event in window)")
    parser.add_argument("--days", type=int, default=7, help="Lookahead days")
    parser.add_argument("--json", action="store_true", help="JSON output")
    args = parser.parse_args()

    if args.upcoming:
        events = get_upcoming_events(lookahead_days=args.days)
        if args.json:
            print(json.dumps([e.to_dict() for e in events], indent=2))
        else:
            for e in events:
                print(e.format_telegram())
    elif args.brief:
        print(daily_brief(lookahead_days=args.days))
    elif args.event:
        print(on_demand_event(args.event))
    elif args.black_swan:
        alerts = black_swan_scan()
        if not alerts:
            print("✅ No black-swan signatures detected.")
        else:
            for a in alerts:
                print(a)
                print()
    elif args.pre_event_alert:
        msg = pre_event_hedge_alert()
        print(msg if msg else "(no pre-event alert; no qualifying event in window)")
    else:
        parser.print_help()
        sys.exit(1)
