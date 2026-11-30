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
import logging
import os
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
    published_at: datetime
    fetched_at: datetime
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


def _parse_pub_date(raw: str) -> datetime:
    """Parse yfinance's ISO-8601 pubDate to timezone-aware datetime."""
    if not raw:
        return datetime.now(timezone.utc)
    try:
        # yfinance uses '2026-06-02T10:00:00Z' format
        if raw.endswith("Z"):
            return datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return datetime.fromisoformat(raw)
    except (ValueError, TypeError) as e:
        log.debug(f"Failed to parse pubDate '{raw}': {e}")
        return datetime.now(timezone.utc)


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

    if not force:
        # Check if we have a recent fetch (any article with fetched_at within TTL)
        recent_cutoff = datetime.now(timezone.utc) - timedelta(minutes=ttl_min)
        recent = col.find_one(
            {"ticker": ticker, "fetched_at": {"$gte": recent_cutoff}},
            {"_id": 1},
        )
        if recent:
            log.debug(f"News cache hit for {ticker} (TTL={ttl_min}m)")
            # Return articles from the most recent collection window
            return _read_persisted_articles(
                ticker, since=datetime.now(timezone.utc) - timedelta(days=7)
            )

    try:
        yf_ticker = yf.Ticker(ticker)
        raw_news = yf_ticker.news or []
    except Exception as e:
        log.warning(f"yfinance news fetch failed for {ticker}: {e}")
        return []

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
                thumbnail_url=(content.get("thumbnail", {}) or {}).get("originalUrl"),
                is_premium=(content.get("finance", {}) or {}).get("premiumFinance", {}).get("isPremiumNews", False),
                is_editors_pick=(content.get("metadata", {}) or {}).get("editorsPick", False),
            )
            articles.append(article)
        except Exception as e:
            log.debug(f"Failed to parse news entry for {ticker}: {e}")

    log.debug(f"Fetched {len(articles)} news articles for {ticker}")
    return articles


def _read_persisted_articles(
    ticker: str,
    since: Optional[datetime] = None,
    limit: int = 50,
) -> list[NewsArticle]:
    """Read articles for a ticker from MongoDB, optionally since a date."""
    col = get_collection(COLLECTION_NAME)
    query = {"ticker": ticker.upper()}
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
            pass  # Already in archive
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
        "ticker": ticker.upper(),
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
    return {
        "ticker": ticker.upper(),
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "n_articles": len(articles),
        "articles": [a.to_dict() for a in articles],
        "summary_text": _format_news_for_prompt(articles),
    }


def _format_news_for_prompt(articles: list[NewsArticle]) -> str:
    """Format news articles for LLM debate prompt. Token-efficient."""
    if not articles:
        return "NEWS: no recent articles"
    parts = []
    for a in articles[:5]:  # Hard cap at 5
        # Truncate title at ~80 chars, summary at ~120 chars
        title = a.title[:80].replace("\n", " ")
        summary = a.summary[:120].replace("\n", " ")
        if summary:
            parts.append(f"[{a.published_at.strftime('%m-%d')}] {title} — {summary}")
        else:
            parts.append(f"[{a.published_at.strftime('%m-%d')}] {title}")
    return "NEWS: " + " || ".join(parts)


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
            cached = _read_recent_score(ticker, max_age_min=DEFAULT_TTL_MIN)
            if cached is not None:
                cached["source"] = "cache"
                return cached

        # Collect fresh articles (persists to archive as a side effect)
        collect_news_for_ticker(ticker, ttl_min=DEFAULT_TTL_MIN, force=force)
        articles = get_recent_news(ticker, days=days, limit=20)
        if not articles:
            return {
                "score": 0.0,
                "article_count": 0,
                "source": "no_news",
                "quota_exceeded": False,
                "skipped": False,
                "articles": [],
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
            if pub_at.tzinfo is None:
                pub_at = pub_at.replace(tzinfo=timezone.utc)
            age_hours = (now - pub_at).total_seconds() / 3600
            decay = 0.7 ** (age_hours / 24)  # 30% decay per day
            weighted_sum += compound * decay
            weight_sum += decay
            article_results.append({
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


def _read_recent_score(ticker: str, max_age_min: int) -> Optional[dict]:
    """Read the most recent score from a small cache collection.

    Cache: `news_scores` collection — written by get_news_score, expires after
    max_age_min. Avoids re-computing VADER for every signal pass.
    """
    try:
        col = get_collection("news_scores")
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=max_age_min)
        doc = col.find_one(
            {"ticker": ticker.upper(), "computed_at": {"$gte": cutoff}},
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
