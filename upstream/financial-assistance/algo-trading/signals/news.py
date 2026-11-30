"""
News archive: collect, persist, search, and inject news context.

Sources: yfinance (no auth required, ~10 most recent articles per ticker).
Storage: MongoDB collection `news_articles` with text index for full-text search.

Use cases:
1. Debate context — when a signal fires, inject top 3-5 most recent news items
   so LLM agents have current-event awareness.
2. Trade journaling — at trade execution time, capture the news backdrop.
3. Backtest forensics — "what was the news when we bought X on YYYY-MM-DD?"
4. Macro research — search news by keyword across all tickers (e.g., "yield curve",
   "Fed pivot", "AI rally").

Cache discipline:
- yfinance responses cached 30 min per ticker (yfinance news can lag, no value in
  fetching more often within a single signal pass)
- Persistent dedup via unique index on article_id

CLI:
    python -m signals.news collect AAPL MSFT
    python -m signals.news collect-batch
    python -m signals.news search "AI rally" --days 7
    python -m signals.news window AAPL --start 2026-05-01 --end 2026-05-15
    python -m signals.news recent AAPL --days 3
"""
from __future__ import annotations
import json
import logging
import os
import hashlib
import urllib.request
from datetime import datetime, timezone, timedelta
from typing import Optional
from dataclasses import dataclass, field, asdict

import yfinance as yf
from pymongo import ASCENDING, DESCENDING, TEXT
from pymongo.errors import DuplicateKeyError

from db.mongo import get_collection

log = logging.getLogger(__name__)

COLLECTION_NAME = "news_articles"
DEFAULT_TTL_MIN = int(os.getenv("NEWS_CACHE_TTL_MIN", "30"))
DEFAULT_LOOKBACK_DAYS = int(os.getenv("NEWS_LOOKBACK_DAYS", "14"))


@dataclass
class NewsArticle:
    """A single news article from any source."""
    ticker: str
    article_id: str
    title: str
    summary: str
    url: str
    source: str
    published_at: Optional[datetime]
    fetched_at: datetime
    first_seen_at: Optional[datetime] = None
    thumbnail_url: Optional[str] = None
    is_premium: bool = False
    is_editors_pick: bool = False
    additional_tickers: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["published_at"] = self.published_at
        d["fetched_at"] = self.fetched_at
        return d


def _ensure_indexes() -> None:
    """Create indexes on first use. Idempotent — pymongo skips if they exist."""
    col = get_collection(COLLECTION_NAME)
    col.create_index([("article_id", ASCENDING)], unique=True, name="uniq_article_id")
    col.create_index([("ticker", ASCENDING), ("published_at", DESCENDING)], name="ticker_pub")
    col.create_index([("published_at", DESCENDING)], name="pub_recent")
    col.create_index(
        [("title", TEXT), ("summary", TEXT)],
        name="text_search",
        weights={"title": 5, "summary": 1},
    )


def _parse_pub_date(raw: str) -> Optional[datetime]:
    """Parse yfinance's ISO-8601 pubDate to timezone-aware datetime."""
    if not isinstance(raw, str) or not raw:
        return None
    try:
        # yfinance uses '2026-06-02T10:00:00Z' format
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else None
    except (ValueError, TypeError) as e:
        log.debug(f"Failed to parse pubDate '{raw}': {e}")
        return None


def _fetch_yahoo_search_news(ticker: str, count: int = 10) -> list[dict]:
    """Fallback when yfinance `.news` is empty (Yahoo ncp endpoint 404s).

    Uses the query1 search API, which still serves headlines. Items carry
    title/link/publisher/publish-time but no summary/body, so VADER scores
    the title only — a graceful degradation, not a silent zero.
    Shape matches what the `content` parser below expects.
    """
    url = f"https://query1.finance.yahoo.com/v1/finance/search?q={ticker}&newsCount={count}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.loads(r.read().decode("utf-8"))
    out = []
    for n in data.get("news", []) or []:
        pub = n.get("providerPublishTime")
        out.append({
            "id": n.get("uuid", ""),
            "title": n.get("title", ""),
            "summary": "",
            "canonicalUrl": {"url": n.get("link", "")},
            "provider": {"displayName": n.get("publisher", "yahoo-search")},
            "pubDate": (datetime.fromtimestamp(pub, tz=timezone.utc).isoformat()
                        if isinstance(pub, (int, float)) else ""),
        })
    return out


def fetch_news_for_ticker(
    ticker: str,
    ttl_min: int = DEFAULT_TTL_MIN,
    force: bool = False,
) -> list[NewsArticle]:
    """Fetch recent news for a ticker from yfinance.

    Returns articles (may be empty). Articles are NOT persisted here —
    call `collect_news_for_ticker` to also write to MongoDB.

    Args:
        ticker: Stock symbol (uppercase recommended)
        ttl_min: If we collected within this many minutes, skip the fetch
        force: Bypass cache TTL
    """
    ticker = ticker.upper()
    col = get_collection(COLLECTION_NAME)
    fetches = get_collection("news_fetch_status")

    if not force:
        # Poll health is independent of whether the provider returned new
        # articles. Repeated/empty responses must still have a valid TTL.
        recent_cutoff = datetime.now(timezone.utc) - timedelta(minutes=ttl_min)
        recent = fetches.find_one({"_id": ticker, "status": "ok",
                                   "checked_at": {"$gte": recent_cutoff}})
        if recent:
            log.debug(f"News cache hit for {ticker} (TTL={ttl_min}m)")
            # Return articles from the most recent collection window
            return _read_persisted_articles(
                ticker, since=datetime.now(timezone.utc) - timedelta(days=7)
            )

    yf_failed = None
    try:
        yf_ticker = yf.Ticker(ticker)
        raw_news = yf_ticker.news or []
    except Exception as e:
        # yfinance raises (e.g. YFDataException while Yahoo's crumb/auth flow
        # is down) instead of returning [] — fall through to the search-API
        # fallback below rather than failing the ticker outright.
        yf_failed = e
        raw_news = []
        log.debug(f"[{ticker}] yfinance .news raised {type(e).__name__}, trying search-API fallback")

    if not raw_news:
        # yfinance .news is empty (Yahoo ncp 404 since ~Oct 2026) — try the
        # query1 search API before giving up for this run.
        try:
            raw_news = _fetch_yahoo_search_news(ticker)
            if raw_news:
                log.info(f"[{ticker}] yfinance .news empty, search-API fallback returned {len(raw_news)}")
        except Exception as e:
            log.debug(f"[{ticker}] search-API fallback failed: {e}")

    if not raw_news and yf_failed is not None:
        fetches.update_one({"_id": ticker}, {"$set": {
            "status": "error", "checked_at": datetime.now(timezone.utc),
            "error_code": type(yf_failed).__name__}}, upsert=True)
        raise RuntimeError("news_provider_unavailable") from None

    now = datetime.now(timezone.utc)
    articles = []
    for entry in raw_news:
        content = entry.get("content", entry)  # yfinance wraps in 'content' on newer versions
        if not content:
            continue
        try:
            article = NewsArticle(
                ticker=ticker,
                article_id=content.get("id") or entry.get("id", ""),
                title=content.get("title", ""),
                summary=content.get("summary", "") or content.get("description", ""),
                url=(content.get("canonicalUrl", {}) or {}).get("url", "")
                     or (content.get("clickThroughUrl", {}) or {}).get("url", ""),
                source=(content.get("provider", {}) or {}).get("displayName", "unknown"),
                published_at=_parse_pub_date(content.get("pubDate", "")),
                fetched_at=now,
                first_seen_at=now,
                thumbnail_url=(content.get("thumbnail", {}) or {}).get("originalUrl"),
                is_premium=(content.get("finance", {}) or {}).get("premiumFinance", {}).get("isPremiumNews", False),
                is_editors_pick=(content.get("metadata", {}) or {}).get("editorsPick", False),
            )
            if not article.title.strip():
                continue
            if not article.article_id:
                article.article_id = hashlib.sha256(
                    f"{article.url}|{article.title}|{article.published_at}".encode()
                ).hexdigest()
            articles.append(article)
        except Exception as e:
            log.debug(f"Failed to parse news entry for {ticker}: {e}")

    fetches.update_one({"_id": ticker}, {"$set": {
        "status": "ok", "checked_at": now, "article_count": len(articles),
        "invalid_dates": sum(a.published_at is None for a in articles),
    }}, upsert=True)
    log.debug(f"Fetched {len(articles)} news articles for {ticker}")
    return articles


def _read_persisted_articles(
    ticker: str,
    since: Optional[datetime] = None,
    limit: int = 50,
) -> list[NewsArticle]:
    """Read articles for a ticker from MongoDB, optionally since a date."""
    col = get_collection(COLLECTION_NAME)
    query = {"$or": [{"ticker": ticker.upper()}, {"additional_tickers": ticker.upper()}]}
    if since:
        query["published_at"] = {"$gte": since}
    cursor = col.find(query).sort("published_at", -1).limit(limit)
    out = []
    for d in cursor:
        d.pop("_id", None)
        out.append(NewsArticle(**d))
    return out


def collect_news_for_ticker(
    ticker: str,
    ttl_min: int = DEFAULT_TTL_MIN,
    force: bool = False,
) -> int:
    """Fetch and persist news for a ticker. Returns number of new articles written."""
    _ensure_indexes()
    articles = fetch_news_for_ticker(ticker, ttl_min=ttl_min, force=force)
    if not articles:
        return 0
    col = get_collection(COLLECTION_NAME)
    written = 0
    for article in articles:
        try:
            col.insert_one(article.to_dict())
            written += 1
        except DuplicateKeyError:
            # One canonical article may discuss multiple holdings. Preserve
            # the immutable first-seen timestamp and add the association.
            col.update_one({"article_id": article.article_id},
                           {"$addToSet": {"additional_tickers": article.ticker}})
    if written:
        log.info(f"[{ticker}] wrote {written} new news articles (of {len(articles)} fetched)")
    return written


def collect_news_batch(tickers: list[str]) -> dict:
    """Collect news for many tickers. Returns {ticker: n_articles}."""
    _ensure_indexes()
    out = {}
    for t in tickers:
        try:
            out[t] = collect_news_for_ticker(t)
        except Exception as e:
            log.warning(f"collect_news_for_ticker({t}) failed: {e}")
            out[t] = 0
    return out


def get_news_for_ticker_in_window(
    ticker: str,
    start: datetime,
    end: Optional[datetime] = None,
    limit: int = 10,
) -> list[NewsArticle]:
    """Get news for a ticker in a time window. Backtest/forensic use case.

    Args:
        ticker: Stock symbol
        start: Window start (inclusive)
        end: Window end (inclusive). Default: now
        limit: Max articles to return
    """
    if end is None:
        end = datetime.now(timezone.utc)
    col = get_collection(COLLECTION_NAME)
    cursor = col.find({
        "$and": [
            {"$or": [{"ticker": ticker.upper()}, {"additional_tickers": ticker.upper()}]},
            {"$or": [
                {"first_seen_at": {"$lte": end}},
                {"first_seen_at": None, "fetched_at": {"$lte": end}},
            ]},
        ],
        "published_at": {"$gte": start, "$lte": end},
    }).sort("published_at", -1).limit(limit)
    out = []
    for d in cursor:
        d.pop("_id", None)
        out.append(NewsArticle(**d))
    return out


def get_recent_news(ticker: str, days: int = 7, limit: int = 5) -> list[NewsArticle]:
    """Get most recent news for a ticker within the last N days."""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    return get_news_for_ticker_in_window(ticker, since, limit=limit)


def search_news(
    query: str,
    days_back: int = 30,
    tickers: Optional[list[str]] = None,
    limit: int = 20,
) -> list[dict]:
    """Full-text search over news archive.

    Uses MongoDB's text index (weighted: title*5 + summary*1). Optional ticker
    filter narrows to a watchlist. Results include a relevance score.

    Returns list of dicts with article fields + score.
    """
    _ensure_indexes()
    col = get_collection(COLLECTION_NAME)
    since = datetime.now(timezone.utc) - timedelta(days=days_back)
    mongo_query: dict = {
        "$text": {"$search": query},
        "published_at": {"$gte": since},
    }
    if tickers:
        mongo_query["ticker"] = {"$in": [t.upper() for t in tickers]}
    cursor = col.find(
        mongo_query,
        {"score": {"$meta": "textScore"}},
    ).sort([("score", {"$meta": "textScore"})]).limit(limit)
    out = []
    for d in cursor:
        score = d.pop("score", None)
        d.pop("_id", None)
        d["relevance"] = round(score, 3) if score is not None else None
        out.append(d)
    return out


def get_news_context_for_debate(
    ticker: str,
    days: int = 7,
    top_n: int = 3,
) -> dict:
    """Get news context suitable for debate prompt injection.

    Returns a dict with the top-N most recent articles, formatted for prompts.
    Reuses the article archive populated by the signal pipeline (get_news_score
    calls collect_news_for_ticker internally), so this is a pure DB read.
    """
    articles = get_recent_news(ticker, days=days, limit=top_n)
    ctx: dict = {}
    try:
        fetch = get_collection("news_fetch_status").find_one(
            {"_id": ticker.upper()}) or {}
        seen = [a.first_seen_at or a.fetched_at for a in articles
                if a.first_seen_at or a.fetched_at]
        if fetch.get("status") or seen:
            ctx = {"fetch_status": fetch.get("status"),
                   "first_seen_at": min(seen).isoformat() if seen else None}
    except Exception:
        ctx = {}
    return {
        "ticker": ticker.upper(),
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "n_articles": len(articles),
        "articles": [a.to_dict() for a in articles],
        "summary_text": _format_news_for_prompt(articles, ctx or None),
    }


def _format_news_for_prompt(articles: list[NewsArticle],
                            context: dict | None = None) -> str:
    """Format news articles for LLM debate prompt. Token-efficient."""
    prefix = ""
    if context:
        fs, st = context.get("first_seen_at"), context.get("fetch_status")
        if fs or st:
            prefix = f"[first_seen_at={fs or 'n/a'} fetch_status={st or 'n/a'}] "
    if not articles:
        return "NEWS: no recent articles"
    parts = []
    for a in articles[:5]:  # Hard cap at 5
        # Truncate title at ~80 chars, summary at ~120 chars
        title = a.title[:200].replace("\n", " ")
        summary = a.summary[:600].replace("\n", " ")
        citation = f" [{a.article_id}; {a.source}; {a.url}]"
        if summary:
            parts.append(f"[{a.published_at.strftime('%Y-%m-%d')}] {title} — {summary}{citation}")
        else:
            parts.append(f"[{a.published_at.strftime('%Y-%m-%d')}] {title}{citation}")
    return "NEWS: " + prefix + " || ".join(parts)


# VADER sentiment analyzer (lazy-init to avoid cold-start cost)
_vader_analyzer = None
def _get_vader():
    global _vader_analyzer
    if _vader_analyzer is None:
        from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
        _vader_analyzer = SentimentIntensityAnalyzer()
    return _vader_analyzer


def get_news_score(ticker: str, days: int = 7, force: bool = False) -> dict:
    """Get a numeric news-sentiment score for the signal pipeline.

    Contract (called by signals/engine.py):
        Returns dict with:
            score: float in [-1.0, +1.0] (VADER compound, weighted by recency)
            article_count: int (articles analyzed)
            source: str ('yfinance', 'cache', 'no_news', 'error')
            quota_exceeded: bool (always False; we don't use a quota'd API)
            skipped: bool (True if pre-filter rejected)
            articles: list of dicts (for downstream context, e.g. debate)

    Weighting: more recent articles count more. Decay = 0.7^(days_old).
    """
    try:
        # Use cache unless force=True
        if not force:
            cached = _read_recent_score(ticker, max_age_min=DEFAULT_TTL_MIN, days=days)
            if cached is not None:
                cached["source"] = "cache"
                return cached

        # Collect fresh articles (persists to archive as a side effect)
        collect_news_for_ticker(ticker, ttl_min=DEFAULT_TTL_MIN, force=force)
        articles = get_recent_news(ticker, days=days, limit=20)
        if not articles:
            fetch = get_collection("news_fetch_status").find_one({"_id": ticker.upper()}) or {}
            return {
                "score": 0.0,
                "article_count": 0,
                "source": "stale" if fetch.get("article_count", 0) else "no_news",
                "quota_exceeded": False,
                "skipped": False,
                "articles": [],
                "computed_at": datetime.now(timezone.utc),
                "schema_version": 2,
            }

        # Score each article with VADER
        analyzer = _get_vader()
        now = datetime.now(timezone.utc)
        weighted_sum = 0.0
        weight_sum = 0.0
        article_results = []
        for a in articles:
            text = f"{a.title}. {a.summary}".strip()
            if not text:
                continue
            vs = analyzer.polarity_scores(text)
            compound = vs["compound"]  # VADER's [-1, +1] normalized score
            # Recency decay — MongoDB strips timezone, so normalize to aware UTC
            pub_at = a.published_at
            if pub_at is None:
                continue
            if pub_at.tzinfo is None:
                pub_at = pub_at.replace(tzinfo=timezone.utc)
            age_hours = (now - pub_at).total_seconds() / 3600
            if age_hours < 0:
                continue
            decay = 0.7 ** (age_hours / 24)  # 30% decay per day
            weighted_sum += compound * decay
            weight_sum += decay
            article_results.append({
                "article_id": a.article_id,
                "url": a.url,
                "source": a.source,
                "first_seen_at": (a.first_seen_at or a.fetched_at).isoformat(),
                "title": a.title[:80],
                "published_at": pub_at.isoformat(),
                "compound": round(compound, 3),
                "decay_weight": round(decay, 3),
            })
        if weight_sum == 0:
            avg = 0.0
        else:
            avg = weighted_sum / weight_sum
        result = {
            "score": round(avg, 4),
            "article_count": len(article_results),
            "source": "yfinance",
            "quota_exceeded": False,
            "skipped": False,
            "articles": article_results,
            "schema_version": 2,
            "lookback_days": days,
        }
        _write_score_cache(ticker, result)
        return result
    except Exception as e:
        log.warning(f"get_news_score failed for {ticker}: {e}")
        return {
            "score": 0.0,
            "article_count": 0,
            "source": "error",
            "quota_exceeded": False,
            "skipped": False,
            "articles": [],
            "error": str(e),
        }


def _read_recent_score(ticker: str, max_age_min: int, days: int = 7) -> Optional[dict]:
    """Read the most recent score from a small cache collection.

    Cache: `news_scores` collection — written by get_news_score, expires after
    max_age_min. Avoids re-computing VADER for every signal pass.
    """
    try:
        col = get_collection("news_scores")
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=max_age_min)
        doc = col.find_one(
            {"ticker": ticker.upper(), "computed_at": {"$gte": cutoff},
             "schema_version": 2, "lookback_days": days},
            sort=[("computed_at", -1)],
        )
        if doc:
            doc.pop("_id", None)
            return doc
        return None
    except Exception:
        return None


def _write_score_cache(ticker: str, score_doc: dict) -> None:
    """Persist a computed score to news_scores for later reuse."""
    try:
        col = get_collection("news_scores")
        col.create_index([("ticker", ASCENDING), ("computed_at", DESCENDING)], name="ticker_recent")
        score_doc["ticker"] = ticker.upper()
        score_doc["computed_at"] = datetime.now(timezone.utc)
        col.insert_one(score_doc)
    except Exception as e:
        log.debug(f"Failed to cache news score for {ticker}: {e}")


# === CLI ===
def _cli():
    import argparse
    p = argparse.ArgumentParser(description="News archive: collect, search, retrieve")
    sub = p.add_subparsers(dest="cmd", required=True)

    s_collect = sub.add_parser("collect", help="Fetch and persist news for one or more tickers")
    s_collect.add_argument("tickers", nargs="+")

    s_collectb = sub.add_parser("collect-batch", help="Collect news for a batch of tickers")
    s_collectb.add_argument("--from", dest="src", help="Source: file path with one ticker per line, or 'watchlist'")

    s_search = sub.add_parser("search", help="Full-text search")
    s_search.add_argument("query", help="Search query (MongoDB text syntax)")
    s_search.add_argument("--days", type=int, default=30)
    s_search.add_argument("--tickers", nargs="*", help="Restrict to specific tickers")
    s_search.add_argument("--limit", type=int, default=10)

    s_window = sub.add_parser("window", help="Get news for a ticker in a time window")
    s_window.add_argument("ticker")
    s_window.add_argument("--start", required=True, help="ISO date (YYYY-MM-DD)")
    s_window.add_argument("--end", default=None)
    s_window.add_argument("--limit", type=int, default=20)

    s_recent = sub.add_parser("recent", help="Recent news for a ticker")
    s_recent.add_argument("ticker")
    s_recent.add_argument("--days", type=int, default=7)
    s_recent.add_argument("--limit", type=int, default=5)

    args = p.parse_args()

    if args.cmd == "collect":
        for t in args.tickers:
            n = collect_news_for_ticker(t)
            print(f"{t}: wrote {n} new articles")
    elif args.cmd == "collect-batch":
        # Default: read from market-analysis watchlist if not specified
        if args.src == "watchlist" or args.src is None:
            # Try common watchlist locations
            import os.path
            candidates = [
                os.path.expanduser("~/market-analysis/data/watchlist.txt"),
                "watchlist.txt",
            ]
            tickers = []
            for c in candidates:
                if os.path.exists(c):
                    with open(c) as f:
                        tickers = [line.strip().upper() for line in f if line.strip()]
                    print(f"Loaded {len(tickers)} tickers from {c}")
                    break
            if not tickers:
                print("No watchlist found. Specify --from <file>")
                return
        else:
            with open(args.src) as f:
                tickers = [line.strip().upper() for line in f if line.strip()]
            print(f"Loaded {len(tickers)} tickers from {args.src}")
        result = collect_news_batch(tickers)
        total = sum(result.values())
        print(f"\nTotal: {total} new articles across {len(result)} tickers")
    elif args.cmd == "search":
        results = search_news(args.query, days_back=args.days, tickers=args.tickers, limit=args.limit)
        print(f"Found {len(results)} articles matching '{args.query}' in last {args.days}d:")
        for r in results:
            print(f"  [{r.get('relevance', '?'):.2f}] {r['ticker']} {r['published_at'].strftime('%Y-%m-%d')}: {r['title'][:80]}")
    elif args.cmd == "window":
        start = datetime.fromisoformat(args.start).replace(tzinfo=timezone.utc)
        end = datetime.fromisoformat(args.end).replace(tzinfo=timezone.utc) if args.end else None
        arts = get_news_for_ticker_in_window(args.ticker, start, end, limit=args.limit)
        print(f"News for {args.ticker.upper()} in {args.start} → {args.end or 'now'}: {len(arts)} articles")
        for a in arts:
            print(f"  {a.published_at.strftime('%Y-%m-%d %H:%M')} [{a.source}] {a.title[:80]}")
    elif args.cmd == "recent":
        arts = get_recent_news(args.ticker, days=args.days, limit=args.limit)
        print(f"Recent news for {args.ticker.upper()} (last {args.days}d): {len(arts)} articles")
        for a in arts:
            print(f"  {a.published_at.strftime('%Y-%m-%d %H:%M')} [{a.source}] {a.title[:80]}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    _cli()
