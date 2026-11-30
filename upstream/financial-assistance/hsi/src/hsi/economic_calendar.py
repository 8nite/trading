"""Economic event calendar — pre/post-event trade gating for HSI options.

Hardcoded recurring high-impact economic events that affect Hang Seng Index.
No external API dependency — uses recurrence rules + official 2025-2027 dates.

Events are tiered by importance:
  CRITICAL: block all new entries during window (e.g. FOMC, NFP)
  HIGH:     reduce size by 50% or block within immediate window (e.g. US CPI, PBOC LPR, China PMI, HSI Expiry)
  MEDIUM:   reduce size by 30%, log warning (e.g. HK CPI/Retail/GDP, China Caixin PMI/Trade/IP, US PPI/Retail)
  LOW:      log only, no action (e.g. US Jobless Claims, Holiday notices)
"""
from __future__ import annotations

import calendar as cal_mod
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from enum import IntEnum
from zoneinfo import ZoneInfo

try:
    from .logging_setup import get_logger
except ImportError:
    from hsi.logging_setup import get_logger

log = get_logger(__name__)

HKT = ZoneInfo("Asia/Hong_Kong")
ET = ZoneInfo("America/New_York")
CN = ZoneInfo("Asia/Shanghai")


class Importance(IntEnum):
    LOW = 1
    MEDIUM = 2
    HIGH = 3
    CRITICAL = 4


@dataclass
class CalendarEvent:
    name: str
    importance: Importance
    dt: datetime           # event datetime (timezone-aware)
    country: str
    pre_hours: float = 0.0  # hours before to start blackout
    post_hours: float = 0.0  # hours after to lift blackout
    size_reduce_pct: float = 0.0  # reduce position size by this % (0=block)
    notes: str = ""


# ── HK and China Public Holidays (2025 - 2027) ───────────────────────────
HK_PUBLIC_HOLIDAYS: dict[int, set[date]] = {
    2025: {
        date(2025, 1, 1),    # New Year's Day
        date(2025, 1, 29),   # Lunar New Year Day 1
        date(2025, 1, 30),   # Lunar New Year Day 2
        date(2025, 1, 31),   # Lunar New Year Day 3
        date(2025, 4, 4),    # Ching Ming Festival
        date(2025, 4, 18),   # Good Friday
        date(2025, 4, 19),   # Holy Saturday
        date(2025, 4, 21),   # Easter Monday
        date(2025, 5, 1),    # Labour Day
        date(2025, 5, 5),    # Buddha's Birthday
        date(2025, 5, 31),   # Tuen Ng Festival
        date(2025, 7, 1),    # HKSAR Establishment Day
        date(2025, 10, 1),   # National Day
        date(2025, 10, 7),   # Mid-Autumn Festival day following
        date(2025, 10, 29),  # Chung Yeung Festival
        date(2025, 12, 25),  # Christmas Day
        date(2025, 12, 26),  # Boxing Day
    },
    2026: {
        date(2026, 1, 1),    # New Year's Day
        date(2026, 2, 17),   # Lunar New Year Day 1
        date(2026, 2, 18),   # Lunar New Year Day 2
        date(2026, 2, 19),   # Lunar New Year Day 3
        date(2026, 4, 3),    # Good Friday
        date(2026, 4, 4),    # Holy Saturday
        date(2026, 4, 6),    # Easter Monday / Ching Ming (Observed)
        date(2026, 5, 1),    # Labour Day
        date(2026, 5, 25),   # Buddha's Birthday (Observed)
        date(2026, 6, 19),   # Tuen Ng (Dragon Boat) Festival
        date(2026, 7, 1),    # HKSAR Establishment Day
        date(2026, 10, 1),   # National Day
        date(2026, 9, 26),   # Mid-Autumn Festival day following
        date(2026, 10, 19),  # Chung Yeung Festival
        date(2026, 12, 25),  # Christmas Day
        date(2026, 12, 26),  # Boxing Day
    },
    2027: {
        date(2027, 1, 1),    # New Year's Day
        date(2027, 2, 6),    # Lunar New Year Day 1
        date(2027, 2, 8),    # Lunar New Year Day 2
        date(2027, 2, 9),    # Lunar New Year Day 3
        date(2027, 3, 26),   # Good Friday
        date(2027, 3, 29),   # Easter Monday
        date(2027, 4, 5),    # Ching Ming Festival
        date(2027, 5, 1),    # Labour Day
        date(2027, 5, 13),   # Buddha's Birthday
        date(2027, 6, 9),    # Tuen Ng Festival
        date(2027, 7, 1),    # HKSAR Establishment Day
        date(2027, 9, 16),   # Mid-Autumn Festival day following
        date(2027, 10, 1),   # National Day
        date(2027, 10, 8),   # Chung Yeung Festival
        date(2027, 12, 25),  # Christmas Day
        date(2027, 12, 27),  # Boxing Day (Observed)
    },
}

CN_PUBLIC_HOLIDAYS: dict[int, set[date]] = {
    2025: {
        date(2025, 1, 1),
        date(2025, 1, 28), date(2025, 1, 29), date(2025, 1, 30), date(2025, 1, 31),
        date(2025, 2, 3), date(2025, 2, 4),
        date(2025, 4, 4),
        date(2025, 5, 1), date(2025, 5, 2), date(2025, 5, 5),
        date(2025, 5, 31),
        date(2025, 10, 1), date(2025, 10, 2), date(2025, 10, 3),
        date(2025, 10, 6), date(2025, 10, 7), date(2025, 10, 8),
    },
    2026: {
        date(2026, 1, 1), date(2026, 1, 2),
        date(2026, 2, 16), date(2026, 2, 17), date(2026, 2, 18), date(2026, 2, 19),
        date(2026, 2, 20), date(2026, 2, 23),
        date(2026, 4, 6),
        date(2026, 5, 1), date(2026, 5, 4), date(2026, 5, 5),
        date(2026, 6, 19),
        date(2026, 10, 1), date(2026, 10, 2), date(2026, 10, 5),
        date(2026, 10, 6), date(2026, 10, 7),
    },
    2027: {
        date(2027, 1, 1),
        date(2027, 2, 5), date(2027, 2, 8), date(2027, 2, 9), date(2027, 2, 10),
        date(2027, 2, 11), date(2027, 2, 12),
        date(2027, 4, 5),
        date(2027, 5, 3), date(2027, 5, 4), date(2027, 5, 5),
        date(2027, 6, 9),
        date(2027, 10, 1), date(2027, 10, 4), date(2027, 10, 5),
        date(2027, 10, 6), date(2027, 10, 7),
    },
}


def is_hk_trading_day(d: date) -> bool:
    """Check if date d is an HKEX trading day (Monday-Friday and not an HK holiday)."""
    if d.weekday() >= 5:
        return False
    hols = HK_PUBLIC_HOLIDAYS.get(d.year, set())
    return d not in hols


def is_cn_trading_day(d: date) -> bool:
    """Check if date d is a Mainland China trading day."""
    if d.weekday() >= 5:
        return False
    hols = CN_PUBLIC_HOLIDAYS.get(d.year, set())
    return d not in hols


def get_hsi_expiry_date(year: int, month: int) -> date:
    """Compute the HSI monthly futures and options expiry date for year/month.

    Rule: HKEX HSI options expire on the second to last business day of the contract month.
    """
    days_in_month = cal_mod.monthrange(year, month)[1]
    trading_days = [
        date(year, month, d)
        for d in range(1, days_in_month + 1)
        if is_hk_trading_day(date(year, month, d))
    ]
    if len(trading_days) >= 2:
        return trading_days[-2]
    elif trading_days:
        return trading_days[-1]
    else:
        return date(year, month, days_in_month)


def _next_weekday(d: date, weekday: int) -> date:
    """Return the next date that falls on `weekday` (0=Mon, 6=Sun)."""
    days_ahead = weekday - d.weekday()
    if days_ahead <= 0:
        days_ahead += 7
    return d + timedelta(days=days_ahead)


def _nth_weekday_of_month(year: int, month: int, n: int, weekday: int) -> date:
    """Return the nth weekday of a month (n=1 means 1st, n=-1 means last)."""
    if n > 0:
        first = date(year, month, 1)
        first_wd = _next_weekday(first, weekday)
        if first_wd.month != month:
            first_wd = _next_weekday(first_wd, weekday)
        return first_wd + timedelta(weeks=n - 1)
    else:
        last_day = cal_mod.monthrange(year, month)[1]
        last = date(year, month, last_day)
        while last.weekday() != weekday:
            last -= timedelta(days=1)
        return last + timedelta(weeks=n + 1)


def _next_business_day(d: date, country: str = "hk") -> date:
    """Return d if it's a business day, else next business day."""
    while True:
        if country == "hk" and is_hk_trading_day(d):
            return d
        elif country == "cn" and is_cn_trading_day(d):
            return d
        elif country not in ("hk", "cn") and d.weekday() < 5:
            return d
        d += timedelta(days=1)


# ── FOMC meeting dates (scraped from federalreserve.gov + estimates) ──────

_FOMC_CACHE: dict[str, list[date]] = {}
_FOMC_CACHE_TS: datetime | None = None

_MONTH_MAP = {
    "january": 1, "february": 2, "march": 3, "april": 4,
    "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
}


def _scrape_fomc_dates() -> dict[str, list[date]]:
    """Scrape FOMC meeting dates from the Federal Reserve calendar page."""
    global _FOMC_CACHE, _FOMC_CACHE_TS
    if _FOMC_CACHE and _FOMC_CACHE_TS:
        age = (datetime.now(HKT) - _FOMC_CACHE_TS).total_seconds()
        if age < 86400:
            return _FOMC_CACHE

    result: dict[str, list[date]] = {}
    try:
        import urllib.request

        url = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
        req = urllib.request.Request(url, headers={"User-Agent": "HSI-Calendar/1.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            text = resp.read().decode("utf-8")

        year_positions = []
        for m in re.finditer(r"(\d{4})\s+FOMC\s+Meetings", text):
            year_positions.append((int(m.group(1)), m.start()))
        year_positions.sort(key=lambda x: x[1])

        meetings = []
        for m in re.finditer(
            r'class="fomc-meeting__month[^"]*"[^>]*>(.*?)</div>\s*'
            r'<div[^>]*class="fomc-meeting__date[^"]*"[^>]*>(.*?)</div>',
            text, re.DOTALL,
        ):
            month_raw = re.sub(r"<[^>]+>", "", m.group(1)).strip()
            date_raw = re.sub(r"<[^>]+>", "", m.group(2)).strip()
            meetings.append((month_raw, date_raw, m.start()))

        for i, (yr, ypos) in enumerate(year_positions):
            next_ypos = year_positions[i + 1][1] if i + 1 < len(year_positions) else len(text)
            yr_meetings = []
            for month_raw, date_raw, pos in meetings:
                if ypos < pos < next_ypos:
                    d = _parse_fomc_date(yr, month_raw, date_raw)
                    if d:
                        yr_meetings.append(d)
            if yr_meetings:
                result[str(yr)] = sorted(yr_meetings)

        _FOMC_CACHE = result
        _FOMC_CACHE_TS = datetime.now(HKT)
        log.info("fomc_scraped", years=len(result), meetings=sum(len(v) for v in result.values()))
    except Exception as e:
        log.warning("fomc_scrape_failed", err=str(e), hint="Using hardcoded fallback FOMC dates")

    return result or _FOMC_CACHE


def _parse_fomc_date(year: int, month_str: str, date_str: str) -> date | None:
    if "notation" in date_str.lower():
        return None
    date_clean = re.sub(r"\*", "", date_str)
    date_clean = re.sub(r"\([^)]*\)", "", date_clean).strip()
    parts = date_clean.split("-")
    if len(parts) != 2:
        return None
    end_day = int(parts[1])
    start_day = int(parts[0])
    month_name = month_str.split("/")[0].strip().lower()
    if end_day < start_day and "/" in month_str:
        month_name = month_str.split("/")[1].strip().lower()
    month_num = _MONTH_MAP.get(month_name, 0)
    if month_num == 0:
        return None
    try:
        return date(year, month_num, end_day)
    except ValueError:
        return None


def _estimate_remaining_fomc(official: list[date], year: int) -> list[date]:
    if not official:
        return _hardcoded_fomc(year)
    if len(official) >= 8:
        return sorted(official)

    result = list(official)
    gap_days = 43
    for i in range(len(official) - 1):
        gap = (official[i + 1] - official[i]).days
        if gap > 56:
            mid = official[i] + timedelta(days=gap_days)
            if (mid - official[i]).days >= 30 and (official[i + 1] - mid).days >= 30:
                result.append(mid)
    return sorted(result)


def _hardcoded_fomc(year: int) -> list[date]:
    fallbacks = {
        2025: [
            date(2025, 1, 29), date(2025, 3, 19), date(2025, 5, 7),
            date(2025, 6, 18), date(2025, 7, 30), date(2025, 9, 17),
            date(2025, 11, 5), date(2025, 12, 10),
        ],
        2026: [
            date(2026, 1, 28), date(2026, 3, 18), date(2026, 5, 6),
            date(2026, 6, 17), date(2026, 7, 29), date(2026, 9, 16),
            date(2026, 11, 4), date(2026, 12, 16),
        ],
        2027: [
            date(2027, 1, 27), date(2027, 3, 17), date(2027, 5, 5),
            date(2027, 6, 16), date(2027, 7, 28), date(2027, 9, 15),
            date(2027, 11, 3), date(2027, 12, 15),
        ],
    }
    return fallbacks.get(year, [])


def get_fomc_dates(year: int) -> list[date]:
    global _FOMC_CACHE
    cache_key = f"estimated_{year}"
    if cache_key in _FOMC_CACHE:
        return _FOMC_CACHE[cache_key]
    scraped = _scrape_fomc_dates()
    official = scraped.get(str(year), [])
    if official:
        result = _estimate_remaining_fomc(official, year)
    else:
        result = _hardcoded_fomc(year)
    _FOMC_CACHE[cache_key] = result
    return result


# ── Event generators ─────────────────────────────────────────────────────

def _generate_events(
    from_dt: datetime,
    to_dt: datetime,
) -> list[CalendarEvent]:
    """Generate all economic events, expiries, and holiday alerts in [from_dt, to_dt]."""
    events: list[CalendarEvent] = []

    today = from_dt.date()
    end_date = to_dt.date()

    # Walk month by month
    cursor = date(today.year, today.month, 1)
    while cursor <= end_date:
        y, m = cursor.year, cursor.month

        # ── US NFP: 1st Friday, 8:30am ET = 20:30 HKT ──
        nfp_date = _nth_weekday_of_month(y, m, 1, 4)
        if nfp_date.weekday() == 4:
            nfp_dt = datetime.combine(nfp_date, time(20, 30), tzinfo=HKT)
            if from_dt <= nfp_dt <= to_dt:
                events.append(CalendarEvent(
                    name="US Non-Farm Payrolls (NFP)",
                    importance=Importance.CRITICAL,
                    dt=nfp_dt, country="US",
                    pre_hours=2.0, post_hours=1.0,
                    size_reduce_pct=1.0,
                    notes="High volatility US employment report",
                ))

        # ── US CPI: ~12th of month, 8:30am ET = 20:30 HKT ──
        cpi_day = _next_business_day(date(y, m, 12), "us")
        cpi_dt = datetime.combine(cpi_day, time(20, 30), tzinfo=HKT)
        if from_dt <= cpi_dt <= to_dt:
            events.append(CalendarEvent(
                name="US Consumer Price Index (CPI)",
                importance=Importance.HIGH,
                dt=cpi_dt, country="US",
                pre_hours=1.0, post_hours=0.5,
                size_reduce_pct=0.50,
            ))

        # ── US PPI: ~13th of month, 8:30am ET = 20:30 HKT ──
        ppi_day = _next_business_day(date(y, m, 13), "us")
        ppi_dt = datetime.combine(ppi_day, time(20, 30), tzinfo=HKT)
        if from_dt <= ppi_dt <= to_dt:
            events.append(CalendarEvent(
                name="US Producer Price Index (PPI)",
                importance=Importance.MEDIUM,
                dt=ppi_dt, country="US",
                pre_hours=0.5, post_hours=0.5,
                size_reduce_pct=0.30,
            ))

        # ── US Retail Sales: ~15th of month, 8:30am ET = 20:30 HKT ──
        rs_day = _next_business_day(date(y, m, 15), "us")
        rs_dt = datetime.combine(rs_day, time(20, 30), tzinfo=HKT)
        if from_dt <= rs_dt <= to_dt:
            events.append(CalendarEvent(
                name="US Retail Sales",
                importance=Importance.MEDIUM,
                dt=rs_dt, country="US",
                pre_hours=0.5, post_hours=0.5,
                size_reduce_pct=0.30,
            ))

        # ── PBOC LPR: 20th monthly, 9:15am HKT ──
        lpr_day = _next_business_day(date(y, m, 20), "cn")
        lpr_dt = datetime.combine(lpr_day, time(9, 15), tzinfo=HKT)
        if from_dt <= lpr_dt <= to_dt:
            events.append(CalendarEvent(
                name="PBOC Loan Prime Rate (LPR)",
                importance=Importance.HIGH,
                dt=lpr_dt, country="CN",
                pre_hours=0.5, post_hours=0.5,
                size_reduce_pct=0.50,
            ))

        # ── China Manufacturing PMI (Official): last day of month, 9:30am HKT ──
        last_day_num = cal_mod.monthrange(y, m)[1]
        pmi_day = _next_business_day(date(y, m, last_day_num), "cn")
        pmi_dt = datetime.combine(pmi_day, time(9, 30), tzinfo=HKT)
        if from_dt <= pmi_dt <= to_dt:
            events.append(CalendarEvent(
                name="China Manufacturing PMI (Official)",
                importance=Importance.HIGH,
                dt=pmi_dt, country="CN",
                pre_hours=0.5, post_hours=0.5,
                size_reduce_pct=0.50,
            ))

        # ── China Caixin Manufacturing PMI: ~1st-3rd business day, 9:45am HKT ──
        caixin_day = _next_business_day(date(y, m, 1), "cn")
        caixin_dt = datetime.combine(caixin_day, time(9, 45), tzinfo=HKT)
        if from_dt <= caixin_dt <= to_dt:
            events.append(CalendarEvent(
                name="China Caixin Manufacturing PMI",
                importance=Importance.MEDIUM,
                dt=caixin_dt, country="CN",
                pre_hours=0.25, post_hours=0.25,
                size_reduce_pct=0.30,
            ))

        # ── China CPI / PPI: ~9th-11th of month, 9:30am HKT ──
        cn_cpi_day = _next_business_day(date(y, m, 9), "cn")
        cn_cpi_dt = datetime.combine(cn_cpi_day, time(9, 30), tzinfo=HKT)
        if from_dt <= cn_cpi_dt <= to_dt:
            events.append(CalendarEvent(
                name="China CPI / PPI",
                importance=Importance.HIGH,
                dt=cn_cpi_dt, country="CN",
                pre_hours=0.5, post_hours=0.5,
                size_reduce_pct=0.50,
            ))

        # ── China Trade Balance (Exports/Imports): ~12th of month, 11:00am HKT ──
        cn_tb_day = _next_business_day(date(y, m, 12), "cn")
        cn_tb_dt = datetime.combine(cn_tb_day, time(11, 0), tzinfo=HKT)
        if from_dt <= cn_tb_dt <= to_dt:
            events.append(CalendarEvent(
                name="China Trade Balance & Exports",
                importance=Importance.MEDIUM,
                dt=cn_tb_dt, country="CN",
                pre_hours=0.25, post_hours=0.25,
                size_reduce_pct=0.30,
            ))

        # ── China Industrial Production & Retail Sales: ~16th of month, 10:00am HKT ──
        cn_ip_day = _next_business_day(date(y, m, 16), "cn")
        cn_ip_dt = datetime.combine(cn_ip_day, time(10, 0), tzinfo=HKT)
        if from_dt <= cn_ip_dt <= to_dt:
            events.append(CalendarEvent(
                name="China Industrial Production & Retail Sales",
                importance=Importance.MEDIUM,
                dt=cn_ip_dt, country="CN",
                pre_hours=0.25, post_hours=0.25,
                size_reduce_pct=0.30,
            ))

        # ── HK CPI: ~22nd of month, 16:30 HKT ──
        hk_cpi_day = _next_business_day(date(y, m, 22), "hk")
        hk_cpi_dt = datetime.combine(hk_cpi_day, time(16, 30), tzinfo=HKT)
        if from_dt <= hk_cpi_dt <= to_dt:
            events.append(CalendarEvent(
                name="Hong Kong Consumer Price Index (CPI)",
                importance=Importance.MEDIUM,
                dt=hk_cpi_dt, country="HK",
                pre_hours=0.5, post_hours=0.0,
                size_reduce_pct=0.30,
            ))

        # ── HK Retail Sales: ~2nd business day of month, 16:30 HKT ──
        hk_rs_day = _next_business_day(date(y, m, 2), "hk")
        hk_rs_dt = datetime.combine(hk_rs_day, time(16, 30), tzinfo=HKT)
        if from_dt <= hk_rs_dt <= to_dt:
            events.append(CalendarEvent(
                name="Hong Kong Retail Sales Value",
                importance=Importance.MEDIUM,
                dt=hk_rs_dt, country="HK",
                pre_hours=0.5, post_hours=0.0,
                size_reduce_pct=0.30,
            ))

        # ── HK External Merchandise Trade: ~26th of month, 16:30 HKT ──
        hk_tr_day = _next_business_day(date(y, m, 26), "hk")
        hk_tr_dt = datetime.combine(hk_tr_day, time(16, 30), tzinfo=HKT)
        if from_dt <= hk_tr_dt <= to_dt:
            events.append(CalendarEvent(
                name="Hong Kong External Merchandise Trade",
                importance=Importance.MEDIUM,
                dt=hk_tr_dt, country="HK",
                pre_hours=0.5, post_hours=0.0,
                size_reduce_pct=0.30,
            ))

        # ── HK Unemployment Rate: ~19th of month, 16:30 HKT ──
        hk_unemp_day = _next_business_day(date(y, m, 19), "hk")
        hk_unemp_dt = datetime.combine(hk_unemp_day, time(16, 30), tzinfo=HKT)
        if from_dt <= hk_unemp_dt <= to_dt:
            events.append(CalendarEvent(
                name="Hong Kong Unemployment Rate",
                importance=Importance.MEDIUM,
                dt=hk_unemp_dt, country="HK",
                pre_hours=0.5, post_hours=0.0,
                size_reduce_pct=0.30,
            ))

        # ── HK GDP (quarterly: Feb, May, Aug, Nov ~15th), 16:30 HKT ──
        if m in {2, 5, 8, 11}:
            hk_gdp_day = _next_business_day(date(y, m, 15), "hk")
            hk_gdp_dt = datetime.combine(hk_gdp_day, time(16, 30), tzinfo=HKT)
            if from_dt <= hk_gdp_dt <= to_dt:
                events.append(CalendarEvent(
                    name="Hong Kong Quarterly GDP",
                    importance=Importance.MEDIUM,
                    dt=hk_gdp_dt, country="HK",
                    pre_hours=0.5, post_hours=0.0,
                    size_reduce_pct=0.30,
                ))

        # ── HSI Monthly Futures & Options Expiry (second to last business day) ──
        exp_date = get_hsi_expiry_date(y, m)
        exp_dt = datetime.combine(exp_date, time(16, 0), tzinfo=HKT)
        if from_dt <= exp_dt <= to_dt:
            events.append(CalendarEvent(
                name=f"HSI Monthly Expiry Settlement ({y}-{m:02d})",
                importance=Importance.HIGH,
                dt=exp_dt, country="HK",
                pre_hours=2.0, post_hours=0.0,  # 14:00 - 16:00 settlement window
                size_reduce_pct=0.50,
                notes="HKEX settlement price computed from 5m quotes between 09:35 and 15:55",
            ))

        cursor = date(y + (m // 12), ((m % 12) + 1), 1)

    # ── US Weekly Jobless Claims: Thursdays, 20:30 HKT ──
    d = today
    while d <= end_date:
        if d.weekday() == 3:
            jc_dt = datetime.combine(d, time(20, 30), tzinfo=HKT)
            if from_dt <= jc_dt <= to_dt:
                events.append(CalendarEvent(
                    name="US Initial Jobless Claims",
                    importance=Importance.LOW,
                    dt=jc_dt, country="US",
                    pre_hours=0, post_hours=0,
                    size_reduce_pct=0,
                ))
        d += timedelta(days=1)

    # ── FOMC Rate Decisions ──
    for yr in range(today.year, end_date.year + 1):
        for fomc_date in get_fomc_dates(yr):
            next_day = fomc_date + timedelta(days=1)
            fomc_dt = datetime.combine(next_day, time(2, 0), tzinfo=HKT)
            if from_dt <= fomc_dt <= to_dt:
                events.append(CalendarEvent(
                    name="FOMC Rate Decision",
                    importance=Importance.CRITICAL,
                    dt=fomc_dt, country="US",
                    pre_hours=4.0, post_hours=2.0,
                    size_reduce_pct=1.0,
                    notes="Federal Reserve interest rate announcement & statement",
                ))

    # Sort by datetime
    events.sort(key=lambda e: e.dt)
    return events


# ── Public API ────────────────────────────────────────────────────────────

@dataclass
class EventGateResult:
    """Result of checking if an event blocks trading right now."""
    blocked: bool              # should we block new entries?
    reason: str                # human-readable reason
    size_multiplier: float     # 1.0 = full size, 0.0 = blocked, 0.5 = half
    active_events: list[CalendarEvent] = field(default_factory=list)
    next_event: CalendarEvent | None = None
    upcoming_24h: list[CalendarEvent] = field(default_factory=list)


def check_event_gate(
    now: datetime | None = None,
    lookahead_hours: float = 24.0,
) -> EventGateResult:
    """Check if current time falls within a pre/post-event blackout window."""
    now = now or datetime.now(HKT)
    lookahead = now + timedelta(hours=lookahead_hours)

    search_start = now - timedelta(hours=24)
    events = _generate_events(search_start, lookahead)

    active: list[CalendarEvent] = []
    upcoming: list[CalendarEvent] = []
    next_ev: CalendarEvent | None = None
    max_importance = Importance.LOW
    min_multiplier = 1.0
    block_reason = ""

    for ev in events:
        pre_start = ev.dt - timedelta(hours=ev.pre_hours)
        post_end = ev.dt + timedelta(hours=ev.post_hours)

        if pre_start <= now <= post_end:
            active.append(ev)
            if ev.importance > max_importance:
                max_importance = ev.importance

            if ev.size_reduce_pct >= 1.0 and ev.importance >= Importance.CRITICAL:
                ev_mult = 0.0
            elif ev.size_reduce_pct >= 0.5:
                ev_mult = 1.0 - ev.size_reduce_pct
            elif ev.size_reduce_pct > 0:
                ev_mult = 1.0 - ev.size_reduce_pct
            else:
                ev_mult = 1.0

            min_multiplier = min(min_multiplier, ev_mult)

        if ev.dt > now and ev.dt <= lookahead:
            upcoming.append(ev)

        if ev.dt > now and (next_ev is None or ev.dt < next_ev.dt):
            next_ev = ev

    if active:
        names = ", ".join(e.name for e in active)
        if min_multiplier == 0:
            block_reason = f"Event blackout active: {names}"
        elif min_multiplier < 1.0:
            block_reason = f"Event window active (size reduced): {names}"
        else:
            block_reason = f"Low-impact event window: {names}"
    elif next_ev and next_ev.dt <= lookahead:
        block_reason = f"No blackout; next event: {next_ev.name} at {next_ev.dt.strftime('%a %H:%M HKT')}"

    blocked = min_multiplier == 0

    return EventGateResult(
        blocked=blocked,
        reason=block_reason or "No economic events in window",
        size_multiplier=min_multiplier,
        active_events=active,
        next_event=next_ev,
        upcoming_24h=upcoming,
    )


def get_upcoming_events(days: int = 7) -> list[CalendarEvent]:
    """Get all economic events in the next N days."""
    now = datetime.now(HKT)
    end = now + timedelta(days=days)
    return _generate_events(now, end)


if __name__ == "__main__":
    print("=" * 70)
    print("Economic Calendar — Upcoming Events (next 30 days)")
    print("=" * 70)
    upcoming = get_upcoming_events(days=30)
    for ev in upcoming:
        print(f"  [{ev.importance.name:8s}] {ev.dt.strftime('%a %d %b %H:%M HKT')}  {ev.name} ({ev.country})")
        if ev.notes:
            print(f"            {ev.notes}")
    print()
    res = check_event_gate()
    print(f"Current Status: blocked={res.blocked}, size_multiplier={res.size_multiplier:.2f}, reason={res.reason}")
