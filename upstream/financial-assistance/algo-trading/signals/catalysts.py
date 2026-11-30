"""Catalyst Context — Earnings Calendar + SEC Insider Trading

Provides per-ticker catalyst data for the multi-agent debate:
  - Upcoming earnings date + EPS / revenue estimates (yfinance)
  - Recent Form 4 insider transactions (SEC EDGAR, free)

Why: Citadel's prompt asks "any near-term catalysts?" — currently answered with "no".
Real data turns that into "earnings in 5 days, EPS est $1.34" or "3 insider buys
totaling $4.2M in last 30 days" — actionable context for entry/exit timing.

Data sources (all free):
  - Earnings: yfinance Ticker.calendar (no API key)
  - Insider: SEC EDGAR submissions JSON + Form 4 XML (no API key, polite User-Agent)

Caching:
  - Earnings: 24h TTL (announcements infrequent)
  - Insider: 6h TTL (Form 4s filed continuously)
  - Ticker→CIK map: 7d TTL (rarely changes)

Usage:
    from signals.catalysts import get_catalyst_context
    ctx = get_catalyst_context("AAPL")
    print(ctx.summary_text)
"""

import os
import sys
import time
import json
import logging
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone, timedelta, date
from typing import Optional

import requests
import yfinance as yf
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from db.log_setup import get_logger

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"), override=True)

log = get_logger(__name__)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

EARNINGS_CACHE_TTL_HOURS = int(os.getenv("CATALYST_EARNINGS_TTL_H", "24"))
INSIDER_CACHE_TTL_HOURS = int(os.getenv("CATALYST_INSIDER_TTL_H", "6"))
CIK_MAP_CACHE_TTL_DAYS = int(os.getenv("CATALYST_CIK_TTL_D", "7"))

# SEC requires a User-Agent header with real contact info. We use a generic
# identifier — SEC's fair-access policy requires identification, not necessarily
# a real email. If you have many requests, register yours at:
# https://www.sec.gov/os/accessing-edgar-data
SEC_USER_AGENT = os.getenv(
    "SEC_USER_AGENT",
    "FinancialAssistance research-agent financial-assistance@local",
)
SEC_RATE_LIMIT_SEC = 0.15  # ~6 req/sec, well under the 10/sec documented limit
SEC_REQUEST_TIMEOUT = 12

# In-process caches (cross-ticker, cross-call within one Python process)
_earnings_cache: dict[str, tuple[float, Optional[dict]]] = {}
_insider_cache: dict[str, tuple[float, Optional[dict]]] = {}
_cik_cache: dict[str, str] = {}  # ticker → CIK (process-lifetime, refreshed weekly)
_cik_cache_loaded_at: Optional[datetime] = None

# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class EarningsInfo:
    next_earnings_date: Optional[str] = None   # ISO format
    days_until: Optional[int] = None
    eps_estimate_avg: Optional[float] = None
    eps_estimate_high: Optional[float] = None
    eps_estimate_low: Optional[float] = None
    revenue_estimate_avg: Optional[int] = None
    error: Optional[str] = None


@dataclass
class InsiderTransaction:
    """One Form 4 transaction."""
    filing_date: str            # YYYY-MM-DD (date Form 4 was filed)
    transaction_date: str       # YYYY-MM-DD (date trade occurred)
    insider_name: str
    insider_role: str           # e.g., "Director", "Officer", "10% Owner"
    transaction_code: str       # P=Purchase, S=Sale, A=Award, etc.
    shares: int = 0
    price_per_share: float = 0.0
    total_value: float = 0.0
    shares_owned_after: int = 0


@dataclass
class InsiderSummary:
    """Aggregated Form 4 activity for a ticker."""
    n_filings: int = 0
    n_buys: int = 0
    n_sells: int = 0
    total_buy_value: float = 0.0
    total_sell_value: float = 0.0
    net_value: float = 0.0       # buys - sells
    most_recent_filing: Optional[str] = None
    top_buyer: Optional[str] = None
    transactions: list[InsiderTransaction] = field(default_factory=list)
    error: Optional[str] = None


@dataclass
class CatalystContext:
    """Combined catalyst context for a single ticker."""
    ticker: str = ""
    fetched_at: str = ""
    earnings: Optional[EarningsInfo] = None
    insider: Optional[InsiderSummary] = None
    summary_text: str = ""
    risk_flags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "ticker": self.ticker,
            "fetched_at": self.fetched_at,
            "earnings": asdict(self.earnings) if self.earnings else None,
            "insider": {
                **asdict(self.insider),
                "transactions": [asdict(t) for t in self.insider.transactions] if self.insider else None,
            } if self.insider else None,
            "summary_text": self.summary_text,
            "risk_flags": self.risk_flags,
        }


# ---------------------------------------------------------------------------
# Earnings calendar
# ---------------------------------------------------------------------------

def get_upcoming_earnings(ticker: str, force: bool = False) -> Optional[EarningsInfo]:
    """Fetch upcoming earnings date + estimates from yfinance.

    Returns None on failure (logs at debug).
    Caches for EARNINGS_CACHE_TTL_HOURS.
    """
    now = time.monotonic()
    if not force and ticker in _earnings_cache:
        cached_at, cached = _earnings_cache[ticker]
        if (now - cached_at) < EARNINGS_CACHE_TTL_HOURS * 3600:
            return cached

    info = EarningsInfo()
    try:
        tk = yf.Ticker(ticker)
        cal = tk.calendar
        if cal is None or not cal:
            info.error = "no_calendar_data"
            _earnings_cache[ticker] = (now, info)
            return info

        # Earnings Date is a list (1 or 2 dates — confirmed + estimated)
        earnings_dates = cal.get("Earnings Date", [])
        if earnings_dates:
            next_date = earnings_dates[0]
            if isinstance(next_date, (datetime, date)):
                if isinstance(next_date, datetime):
                    next_date = next_date.date()
                days_until = (next_date - datetime.now(timezone.utc).date()).days
                info.next_earnings_date = next_date.isoformat()
                info.days_until = days_until

        info.eps_estimate_avg = cal.get("Earnings Average")
        info.eps_estimate_high = cal.get("Earnings High")
        info.eps_estimate_low = cal.get("Earnings Low")
        info.revenue_estimate_avg = cal.get("Revenue Average")

        log.debug(
            f"Earnings {ticker}: {info.next_earnings_date} "
            f"({info.days_until}d) EPS est={info.eps_estimate_avg}"
        )
    except Exception as e:
        info.error = f"{type(e).__name__}: {str(e)[:100]}"
        log.debug(f"Earnings fetch failed for {ticker}: {info.error}")

    _earnings_cache[ticker] = (now, info)
    return info


# ---------------------------------------------------------------------------
# SEC EDGAR — Ticker → CIK
# ---------------------------------------------------------------------------

def _ensure_cik_map() -> None:
    """Load the SEC company_tickers.json (ticker → CIK) and cache it."""
    global _cik_cache_loaded_at
    now = datetime.now(timezone.utc)
    if (_cik_cache_loaded_at
            and (now - _cik_cache_loaded_at).days < CIK_MAP_CACHE_TTL_DAYS
            and _cik_cache):
        return
    try:
        resp = requests.get(
            "https://www.sec.gov/files/company_tickers.json",
            headers={"User-Agent": SEC_USER_AGENT},
            timeout=SEC_REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        data = resp.json()
        for entry in data.values():
            ticker = entry.get("ticker", "").upper()
            cik = str(entry.get("cik_str", "")).zfill(10)
            if ticker and cik:
                _cik_cache[ticker] = cik
        _cik_cache_loaded_at = now
        log.debug(f"CIK map loaded: {len(_cik_cache)} tickers")
    except Exception as e:
        log.warning(f"CIK map fetch failed: {e}")


def _get_cik(ticker: str) -> Optional[str]:
    _ensure_cik_map()
    return _cik_cache.get(ticker.upper())


# ---------------------------------------------------------------------------
# SEC EDGAR — Form 4 insider trades
# ---------------------------------------------------------------------------

def _fetch_form4_xml(cik: str, accession: str) -> Optional[str]:
    """Fetch a single Form 4 XML. Returns the XML string or None on failure."""
    accession_clean = accession.replace("-", "")
    url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession_clean}/form4.xml"
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": SEC_USER_AGENT},
            timeout=SEC_REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        return resp.text
    except Exception as e:
        log.debug(f"Form 4 fetch failed ({accession}): {e}")
        return None


def _parse_form4_xml(xml_str: str) -> list[InsiderTransaction]:
    """Parse a Form 4 XML into a list of InsiderTransaction.

    Handles both non-derivative and derivative transactions.
    """
    import xml.etree.ElementTree as ET

    transactions = []
    try:
        root = ET.fromstring(xml_str)
    except ET.ParseError as e:
        log.debug(f"Form 4 XML parse error: {e}")
        return []

    # Reporting owner info
    owner = root.find("reportingOwner")
    if owner is not None:
        owner_id = owner.find("reportingOwnerId")
        insider_name = owner_id.findtext("rptOwnerName", "") if owner_id is not None else "Unknown"
        # Role: combine isDirector, isOfficer, isTenPercentOwner
        rel = owner.find("reportingOwnerRelationship")
        roles = []
        if rel is not None:
            if rel.findtext("isDirector") == "true":
                roles.append("Director")
            if rel.findtext("isOfficer") == "true":
                officer_title = rel.findtext("officerTitle", "")
                roles.append(f"Officer{f' ({officer_title})' if officer_title else ''}")
            if rel.findtext("isTenPercentOwner") == "true":
                roles.append("10% Owner")
        insider_role = ", ".join(roles) if roles else "Insider"
    else:
        insider_name = "Unknown"
        insider_role = "Insider"

    # Period of report
    period = root.findtext("periodOfReport", "")

    # Process non-derivative transactions
    for tx_section_name in ("nonDerivativeTransaction", "derivativeTransaction"):
        tx_section = root.find("nonDerivativeTable")
        if tx_section_name == "derivativeTransaction":
            tx_section = root.find("derivativeTable")
        if tx_section is None:
            continue

        for tx in tx_section.findall(tx_section_name):
            try:
                tx_date = tx.findtext("transactionDate/value", period)
                # Transaction codes: P=Purchase, S=Sale, A=Award/Grant, M=Option exercise, etc.
                tx_code = tx.findtext("transactionCoding/transactionCode", "")
                tx_amounts = tx.find("transactionAmounts")
                shares = 0
                price = 0.0
                if tx_amounts is not None:
                    shares_str = tx_amounts.findtext("transactionShares/value", "0")
                    try:
                        shares = int(float(shares_str))
                    except (ValueError, TypeError):
                        shares = 0
                    price_str = tx_amounts.findtext("transactionPricePerShare/value", "0")
                    try:
                        price = float(price_str)
                    except (ValueError, TypeError):
                        price = 0.0
                shares_owned_str = tx.findtext("postTransactionAmounts/sharesOwnedFollowingTransaction/value", "0")
                try:
                    shares_owned = int(float(shares_owned_str))
                except (ValueError, TypeError):
                    shares_owned = 0

                transactions.append(InsiderTransaction(
                    filing_date=period,           # period of report ≈ filing date for our purposes
                    transaction_date=tx_date,
                    insider_name=insider_name,
                    insider_role=insider_role,
                    transaction_code=tx_code,
                    shares=shares,
                    price_per_share=price,
                    total_value=round(shares * price, 2),
                    shares_owned_after=shares_owned,
                ))
            except Exception as e:
                log.debug(f"Form 4 transaction parse error: {e}")
                continue

    return transactions


def get_recent_insider_trades(
    ticker: str,
    days_back: int = 90,
    fetch_details: bool = True,
    force: bool = False,
) -> InsiderSummary:
    """Fetch recent Form 4 insider trades from SEC EDGAR.

    Args:
        ticker: Stock symbol
        days_back: How far back to look (90 days = ~1 quarter)
        fetch_details: If True, fetch each Form 4 XML for transaction details.
                       If False, return just filing dates + count (much faster).
        force: Bypass cache

    Returns:
        InsiderSummary with aggregated stats + (optionally) individual transactions.
        Never raises — returns InsiderSummary with .error set on failure.
    """
    now = time.monotonic()
    if not force and ticker in _insider_cache:
        cached_at, cached = _insider_cache[ticker]
        if (now - cached_at) < INSIDER_CACHE_TTL_HOURS * 3600:
            return cached

    summary = InsiderSummary()
    try:
        cik = _get_cik(ticker)
        if not cik:
            summary.error = "no_cik"
            _insider_cache[ticker] = (now, summary)
            return summary

        # Get recent filings
        resp = requests.get(
            f"https://data.sec.gov/submissions/CIK{cik}.json",
            headers={"User-Agent": SEC_USER_AGENT},
            timeout=SEC_REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        time.sleep(SEC_RATE_LIMIT_SEC)
        data = resp.json()

        recent = data.get("filings", {}).get("recent", {})
        forms = recent.get("form", [])
        dates = recent.get("filingDate", [])
        accessions = recent.get("accessionNumber", [])

        cutoff = datetime.now(timezone.utc) - timedelta(days=days_back)
        cutoff_str = cutoff.strftime("%Y-%m-%d")

        # Find Form 4 filings in window
        form4_filings = [
            (dates[i], accessions[i])
            for i, form in enumerate(forms)
            if form == "4" and dates[i] >= cutoff_str
        ]
        summary.n_filings = len(form4_filings)

        if not form4_filings:
            log.debug(f"Insider {ticker}: 0 Form 4 filings in last {days_back} days")
            _insider_cache[ticker] = (now, summary)
            return summary

        summary.most_recent_filing = form4_filings[0][0]

        if not fetch_details:
            _insider_cache[ticker] = (now, summary)
            return summary

        # Fetch XMLs for transaction details (cap to avoid rate limits)
        # 10 most recent is plenty for "are insiders buying or selling?"
        MAX_XML_FETCHES = 10
        all_transactions = []
        top_buyer_value = 0.0
        top_buyer_name = None

        # Standard Form 4 transaction codes
        # P = Open market purchase (genuine bullish signal)
        # S = Open market sale (genuine bearish signal)
        # F = Tax withholding on vesting (effectively a sell)
        # A = Award/grant (compensation, not a market trade)
        # M = Option exercise (compensation, not a market trade — has $0 cost basis)
        # G = Gift (not a market trade)
        # We exclude A/M/G from counts — only P/F/S reflect market conviction.
        BUY_CODES = {"P"}
        SELL_CODES = {"S", "F"}

        for filing_date, accession in form4_filings[:MAX_XML_FETCHES]:
            xml = _fetch_form4_xml(cik, accession)
            if xml is None:
                continue
            txns = _parse_form4_xml(xml)
            for t in txns:
                t.filing_date = filing_date  # Override with actual filing date
                all_transactions.append(t)
                # Aggregate — only market-relevant codes
                if t.transaction_code in BUY_CODES:
                    summary.n_buys += 1
                    summary.total_buy_value += t.total_value
                    if t.total_value > top_buyer_value:
                        top_buyer_value = t.total_value
                        top_buyer_name = t.insider_name
                elif t.transaction_code in SELL_CODES:
                    summary.n_sells += 1
                    summary.total_sell_value += t.total_value
            time.sleep(SEC_RATE_LIMIT_SEC)

        summary.transactions = all_transactions
        summary.net_value = round(summary.total_buy_value - summary.total_sell_value, 2)
        summary.top_buyer = top_buyer_name

        log.debug(
            f"Insider {ticker}: {summary.n_filings} Form 4s "
            f"({summary.n_buys} buys / {summary.n_sells} sells, "
            f"net ${summary.net_value:+,.0f})"
        )
    except Exception as e:
        summary.error = f"{type(e).__name__}: {str(e)[:100]}"
        log.warning(f"Insider fetch failed for {ticker}: {summary.error}")

    _insider_cache[ticker] = (now, summary)
    return summary


# ---------------------------------------------------------------------------
# Combined context
# ---------------------------------------------------------------------------

def get_catalyst_context(
    ticker: str,
    days_ahead: int = 60,
    days_back: int = 90,
    fetch_details: bool = True,
    force: bool = False,
) -> CatalystContext:
    """Get combined earnings + insider context for a ticker.

    Args:
        ticker: Stock symbol
        days_ahead: Earnings window (e.g., skip if beyond 60 days)
        days_back: Insider lookback
        fetch_details: If True, fetch Form 4 XMLs for transaction-level detail.
                       If False, only count filings (faster, 1 SEC call).
        force: Bypass caches

    Returns:
        CatalystContext with structured data + human-readable summary_text.
    """
    earnings = get_upcoming_earnings(ticker, force=force)
    insider = get_recent_insider_trades(
        ticker, days_back=days_back, fetch_details=fetch_details, force=force,
    )

    ctx = CatalystContext(
        ticker=ticker,
        fetched_at=datetime.now(timezone.utc).isoformat(),
        earnings=earnings,
        insider=insider,
    )

    # Build risk flags
    if earnings and earnings.days_until is not None:
        if 0 <= earnings.days_until <= 3:
            ctx.risk_flags.append(
                f"earnings_imminent: in {earnings.days_until} day(s) — binary event risk"
            )
        elif 0 <= earnings.days_until <= 7:
            ctx.risk_flags.append(
                f"earnings_upcoming: in {earnings.days_until} day(s)"
            )

    if insider and insider.n_filings > 0:
        if insider.net_value > 1_000_000:
            ctx.risk_flags.append(
                f"insider_buying_heavy: net +${insider.net_value:,.0f} ({insider.n_buys} buys vs {insider.n_sells} sells)"
            )
        elif insider.net_value < -1_000_000:
            ctx.risk_flags.append(
                f"insider_selling_heavy: net ${insider.net_value:,.0f} ({insider.n_sells} sells vs {insider.n_buys} buys)"
            )

    # Build human-readable summary (compact, for debate prompt)
    lines = [f"Catalyst Context for {ticker}:"]
    if earnings and not earnings.error and earnings.next_earnings_date:
        eps_str = f" EPS est=${earnings.eps_estimate_avg:.2f}" if earnings.eps_estimate_avg else ""
        lines.append(
            f"  Earnings: {earnings.next_earnings_date} "
            f"(in {earnings.days_until}d){eps_str}"
        )
    else:
        lines.append(f"  Earnings: no data")

    if insider and not insider.error and insider.n_filings > 0:
        net_sign = "+" if insider.net_value >= 0 else ""
        buyer_str = f" | top buyer: {insider.top_buyer}" if insider.top_buyer else ""
        lines.append(
            f"  Insider: {insider.n_filings} Form 4s in {days_back}d "
            f"({insider.n_buys} buys, {insider.n_sells} sells, "
            f"net {net_sign}${insider.net_value:,.0f}){buyer_str}"
        )
    elif insider and not insider.error:
        lines.append(f"  Insider: no Form 4 filings in last {days_back}d")

    ctx.summary_text = "\n".join(lines)
    return ctx


def _format_catalyst_for_prompt(ctx: CatalystContext) -> str:
    """Format catalyst context for LLM debate prompt — compact."""
    if not ctx:
        return "Catalysts: unavailable"

    parts = []
    earnings = ctx.earnings
    insider = ctx.insider

    if earnings and not earnings.error and earnings.next_earnings_date:
        eps_str = f" EPS_est=${earnings.eps_estimate_avg:.2f}" if earnings.eps_estimate_avg else ""
        days_str = f"in {earnings.days_until}d" if earnings.days_until is not None else earnings.next_earnings_date
        parts.append(f"earnings={days_str}{eps_str}")
    else:
        parts.append("earnings=unknown")

    if insider and not insider.error and insider.n_filings > 0:
        net_sign = "+" if insider.net_value >= 0 else ""
        parts.append(
            f"insider_90d={insider.n_buys}P/{insider.n_sells}S "
            f"net_{net_sign}${insider.net_value/1000:.0f}k"
        )
    else:
        parts.append("insider=no_recent_filings")

    return "CATALYSTS: " + " | ".join(parts)


# ---------------------------------------------------------------------------
# Standalone test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("ticker", nargs="?", default="AAPL")
    parser.add_argument("--days-back", type=int, default=90)
    parser.add_argument("--no-details", action="store_true", help="Skip Form 4 XML fetch")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO)
    ctx = get_catalyst_context(args.ticker, days_back=args.days_back, fetch_details=not args.no_details)
    print(ctx.summary_text)
    if ctx.risk_flags:
        print()
        print("Risk flags:")
        for f in ctx.risk_flags:
            print(f"  - {f}")
    if ctx.insider and ctx.insider.transactions:
        print()
        print(f"Top {min(5, len(ctx.insider.transactions))} transactions:")
        for t in ctx.insider.transactions[:5]:
            print(f"  {t.filing_date} {t.insider_name:<25s} {t.transaction_code} "
                  f"{t.shares:>10,} @ ${t.price_per_share:.2f} = ${t.total_value:,.0f} "
                  f"({t.insider_role})")
