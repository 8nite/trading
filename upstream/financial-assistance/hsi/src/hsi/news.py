"""Live news fetcher + sentiment scoring for HSI direction signal.

Pulls headlines from RSS feeds (English + Chinese feeds; no API key required)
and runs hybrid sentiment scoring:
- Chinese text -> Chinese Financial Lexicon (src/hsi/lexicon_zh.py)
- English text -> VADER + Finance Lexicon boost

Articles that mention HSI / Hang Seng / Hong Kong / China markets are weighted higher.
Includes per-source normalization and headline deduplication.

Returns a NewsSignal with composite sentiment, per-source breakdown,
and top headlines for the Telegram report.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import feedparser
from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

try:
    from .logging_setup import get_logger
    from .lexicon_zh import has_chinese, score_chinese_sentiment
except ImportError:
    from hsi.logging_setup import get_logger
    from hsi.lexicon_zh import has_chinese, score_chinese_sentiment

log = get_logger(__name__)


# Expanded default feed list with prominent HK / Chinese finance RSS sources
DEFAULT_FEEDS: list[dict] = [
    # Google News HK zh-Hant
    {
        "name": "google_hsi_zh",
        "url": "https://news.google.com/rss/search?q=%E6%81%92%E7%94%9F%E6%8C%87%E6%95%B8&hl=zh-HK&gl=HK&ceid=HK:zh-Hant",
        "weight": 2.5,
    },
    # Google News HK English
    {
        "name": "google_hsi_en",
        "url": "https://news.google.com/rss/search?q=Hang+Seng+Index&hl=en",
        "weight": 2.0,
    },
    # RTHK Local / Finance News (Chinese)
    {
        "name": "rthk_finance_zh",
        "url": "https://rthk.hk/rthk/news/rss/c_expressnews_clocal.xml",
        "weight": 2.0,
    },
    # RTHK Local / Finance News (English)
    {
        "name": "rthk_finance_en",
        "url": "https://rthk.hk/rthk/news/rss/e_expressnews_elocal.xml",
        "weight": 1.5,
    },
    # South China Morning Post Business
    {
        "name": "scmp_biz",
        "url": "https://www.scmp.com/rss/91/feed",
        "weight": 1.5,
    },
    # Bing News HSI Search
    {
        "name": "bing_hsi",
        "url": "https://www.bing.com/news/search?q=Hang+Seng+Index&format=rss",
        "weight": 1.5,
    },
    # Global markets context
    {
        "name": "bloomberg",
        "url": "https://feeds.bloomberg.com/markets/news.rss",
        "weight": 1.0,
    },
    {
        "name": "wsj_markets",
        "url": "https://feeds.a.dj.com/rss/RSSMarketsMain.xml",
        "weight": 1.0,
    },
    {
        "name": "investing_hk",
        "url": "https://www.investing.com/rss/news_25.rss",
        "weight": 1.0,
    },
]

# Keywords that make an article HSI-relevant (English + Traditional & Simplified Chinese)
HSI_KEYWORDS = [
    # Direct HSI references
    r"\bhang seng\b", r"\bHSI\b", r"\bHSCEI\b", r"\bHSI futures\b",
    r"恒生指數", r"恒指", r"恒生科技", r"國企指數", r"國指", r"期指",
    r"恒指期貨", r"恒指牛熊", r"恒指權證",
    # HK market & institutions
    r"\bHKEX\b", r"\bHKMA\b", r"\bHKD\b", r"\bHK dollar\b",
    r"\bHong Kong stock", r"\bHong Kong market", r"\bHong Kong share",
    r"\bHong Kong economy", r"\bHong Kong index\b",
    r"港股", r"港交所", r"香港金管局", r"港元", r"北水", r"南向", r"南下資金",
    # China markets & macro
    r"\bChina stock", r"\bChinese stock", r"\bChina market", r"\bChina share",
    r"\bShanghai (Composite|Index|Stock)\b", r"\bShenzhen (Component|Index)\b",
    r"\bCSI 300\b", r"\bSSE Composite\b", r"\bSZSE\b",
    r"\bPBOC\b", r"\bPeople's Bank of China\b",
    r"\bMainland (China|stock|market)\b",
    r"A股", r"滬深", r"上證", r"深證", r"滬指", r"深成指", r"人行", r"人民銀行",
    r"中概股", r"中資股",
    # Big HSI components
    r"\bTencent\b", r"\bAlibaba\b", r"\bMeituan\b", r"\bBYD\b",
    r"\bJD\.com\b", r"\bBaidu\b", r"\bXiaomi\b", r"\bNIO\b", r"\bLi Auto\b",
    r"\bPing An\b", r"\bICBC\b", r"\bChina Mobile\b", r"\bCNOOC\b",
    r"騰訊", r"阿里", r"美團", r"比亞迪", r"京東", r"百度", r"小米",
    r"平安", r"工行", r"中移動", r"中海油", r"網易", r"快手",
    # Macro/financial terms
    r"\bAsia[- ]Pacific (stock|market|equit)", r"\bAsian (stock|market|equit)",
    r"\bemerging market\b", r"\bEM (stock|equit|market)",
    r"\bYuan\b", r"\bRenminbi\b", r"\bRMB\b",
    r"\bUS[- ]China (trade|tension|tariff)", r"\bUS[- ]Chinese\b",
    r"人民幣", r"降準", r"降息", r"中美貿易", r"關稅",
]
HSI_REGEX = re.compile("|".join(HSI_KEYWORDS), re.IGNORECASE)

# Domain-specific sentiment overrides for English finance
FINANCE_BOOST: dict[str, float] = {
    # Bullish
    "rally": 1.5, "surge": 1.5, "soar": 1.5, "jump": 1.0, "climb": 1.0,
    "gain": 0.5, "gains": 0.5, "rise": 0.5, "rises": 0.5, "rising": 0.5,
    "recover": 1.0, "rebound": 1.0, "boost": 1.0,
    "bullish": 2.0, "outperform": 1.5, "beat": 1.0, "beats": 1.0,
    "upgrade": 1.5, "upgraded": 1.5, "raise": 0.5, "raised": 0.5,
    "stimulus": 1.5, "rate cut": 2.0, "dovish": 1.5,
    # Bearish
    "plunge": 2.0, "tumble": 2.0, "crash": 2.5, "slump": 1.5, "sink": 1.5,
    "drop": 1.0, "drops": 1.0, "fall": 0.5, "falls": 0.5, "falling": 0.5,
    "decline": 1.0, "declines": 1.0, "slide": 1.0, "slides": 1.0,
    "bearish": 2.0, "underperform": 1.5, "miss": 1.0, "missed": 1.0,
    "downgrade": 1.5, "downgraded": 1.5, "cut": 0.5,
    "recession": 2.0, "hike": 1.0, "hikes": 1.0, "hawkish": 1.5,
    "tariff": 1.5, "tariffs": 1.5, "sanction": 1.5, "sanctions": 1.5,
    "warning": 1.0, "concern": 0.5, "concerns": 0.5, "fear": 1.0, "fears": 1.0,
    "default": 2.0, "bankruptcy": 2.0, "layoff": 1.5, "layoffs": 1.5,
}


def _normalize_title_fingerprint(title: str) -> str:
    """Create a normalized fingerprint for title deduplication."""
    # Strip HTML tags, punctuation, extra whitespace, lowercase
    clean = re.sub(r"<[^>]+>", "", title)
    clean = re.sub(r"[^\w\s\u4e00-\u9fff]", "", clean.lower())
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean[:80]


@dataclass
class ArticleSentiment:
    title: str
    source: str
    url: str
    published: datetime | None
    raw_score: float          # -1..+1
    is_hsi_relevant: bool
    weight: float             # source weight × HSI relevance multiplier
    weighted_score: float     # raw_score × weight


@dataclass
class NewsSignal:
    sentiment: float = 0.0            # -1..+1, weighted composite
    raw_sentiment: float = 0.0        # -1..+1, unweighted average
    article_count: int = 0
    hsi_relevant_count: int = 0
    bullish_count: int = 0
    bearish_count: int = 0
    neutral_count: int = 0
    sources: list[str] = field(default_factory=list)
    top_headlines: list[dict] = field(default_factory=list)
    hsi_relevant_headlines: list[dict] = field(default_factory=list)
    error: str | None = None

    def is_actionable(self, min_articles: int = 3) -> bool:
        return self.hsi_relevant_count >= min_articles


class NewsFetcher:
    """Fetches RSS feeds, scores sentiment via hybrid Chinese + VADER engines."""

    def __init__(
        self,
        feeds: list[dict] | None = None,
        max_age_hours: int = 36,
        max_articles_per_feed: int = 15,
        request_timeout: float = 8.0,
    ):
        self.feeds = feeds or DEFAULT_FEEDS
        self.max_age_hours = max_age_hours
        self.max_articles_per_feed = max_articles_per_feed
        self.request_timeout = request_timeout
        self.analyzer = SentimentIntensityAnalyzer()
        self.analyzer.lexicon.update(FINANCE_BOOST)

    def _parse_published(self, entry) -> datetime | None:
        for key in ("published", "updated", "created"):
            raw = entry.get(key)
            if not raw:
                continue
            try:
                dt = parsedate_to_datetime(raw)
                if dt is None:
                    continue
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt
            except (TypeError, ValueError):
                continue
        return None

    def _score_article(self, title: str) -> float:
        """Score article title using Chinese lexicon if Chinese characters present, else VADER."""
        if not title:
            return 0.0

        if has_chinese(title):
            zh_score = score_chinese_sentiment(title)
            # If title is mixed (e.g. English tickers + Chinese), blend slightly with VADER
            vader_score = float(self.analyzer.polarity_scores(title)["compound"])
            if abs(vader_score) > 0.1:
                return 0.75 * zh_score + 0.25 * vader_score
            return zh_score

        vs = self.analyzer.polarity_scores(title)
        return float(vs["compound"])

    def _is_relevant(self, title: str, summary: str = "") -> bool:
        if HSI_REGEX.search(title):
            return True
        if summary and HSI_REGEX.search(summary):
            return True
        return False

    def fetch(self) -> NewsSignal:
        sig = NewsSignal()
        articles: list[ArticleSentiment] = []
        cutoff = datetime.now(timezone.utc) - timedelta(hours=self.max_age_hours)
        errors: list[str] = []
        seen_fingerprints: set[str] = set()

        # Group articles per source for per-source normalization
        source_articles: dict[str, list[ArticleSentiment]] = {}
        source_weights: dict[str, float] = {}

        for feed in self.feeds:
            name = feed["name"]
            url = feed["url"]
            base_weight = float(feed.get("weight", 1.0))
            source_weights[name] = base_weight
            source_articles[name] = []

            try:
                d = feedparser.parse(url, agent="HSI-News/1.0")
                entries = d.entries[: self.max_articles_per_feed]
            except Exception as e:
                errors.append(f"{name}:{e}")
                continue

            for entry in entries:
                title = entry.get("title", "").strip()
                if not title:
                    continue

                # Deduplication check
                fp = _normalize_title_fingerprint(title)
                if fp in seen_fingerprints:
                    continue
                seen_fingerprints.add(fp)

                published = self._parse_published(entry)
                if published and published < cutoff:
                    continue

                summary = entry.get("summary", "") or entry.get("description", "")
                is_hsi = self._is_relevant(title, summary)
                raw_score = self._score_article(title)

                # HSI-relevant articles receive 3.0x weight multiplier
                hsi_mult = 3.0 if is_hsi else 1.0
                art_weight = base_weight * hsi_mult

                art = ArticleSentiment(
                    title=title,
                    source=name,
                    url=entry.get("link", ""),
                    published=published,
                    raw_score=raw_score,
                    is_hsi_relevant=is_hsi,
                    weight=art_weight,
                    weighted_score=raw_score * art_weight,
                )
                articles.append(art)
                source_articles[name].append(art)

        if not articles:
            sig.error = "; ".join(errors) if errors else "no articles fetched"
            return sig

        sig.article_count = len(articles)
        sig.hsi_relevant_count = sum(1 for a in articles if a.is_hsi_relevant)
        sig.bullish_count = sum(1 for a in articles if a.raw_score > 0.1)
        sig.bearish_count = sum(1 for a in articles if a.raw_score < -0.1)
        sig.neutral_count = sig.article_count - sig.bullish_count - sig.bearish_count
        sig.sources = sorted(set(a.source for a in articles))

        # Per-source weighted aggregation
        # Compute composite sentiment: each source contributes according to its base_weight,
        # with its internal score being the weighted average of its articles.
        source_scores = []
        source_w_sum = 0.0
        for s_name, s_arts in source_articles.items():
            if not s_arts:
                continue
            s_weight = source_weights.get(s_name, 1.0)
            art_w_sum = sum(a.weight for a in s_arts) or 1.0
            s_mean = sum(a.weighted_score for a in s_arts) / art_w_sum
            source_scores.append(s_mean * s_weight)
            source_w_sum += s_weight

        sig.sentiment = sum(source_scores) / source_w_sum if source_w_sum > 0 else 0.0
        sig.raw_sentiment = sum(a.raw_score for a in articles) / len(articles)

        # Top 5 headlines (HSI-relevant first, sorted by absolute score)
        hsi_articles = sorted(
            [a for a in articles if a.is_hsi_relevant],
            key=lambda a: abs(a.raw_score),
            reverse=True,
        )[:6]
        sig.hsi_relevant_headlines = [
            {
                "title": a.title,
                "source": a.source,
                "score": round(a.raw_score, 3),
                "url": a.url,
            }
            for a in hsi_articles
        ]

        other_articles = sorted(
            [a for a in articles if not a.is_hsi_relevant],
            key=lambda a: abs(a.raw_score),
            reverse=True,
        )[:3]
        sig.top_headlines = [
            {
                "title": a.title,
                "source": a.source,
                "score": round(a.raw_score, 3),
                "url": a.url,
            }
            for a in other_articles
        ]

        log.info(
            "news_fetched",
            articles=sig.article_count,
            hsi_relevant=sig.hsi_relevant_count,
            bullish=sig.bullish_count,
            bearish=sig.bearish_count,
            sources=len(sig.sources),
            sentiment=round(sig.sentiment, 3),
        )

        # Archive daily sentiment for research & backtesting
        try:
            archive_path = Path(__file__).resolve().parents[2] / "data" / "processed" / "news_sentiment.jsonl"
            archive_path.parent.mkdir(parents=True, exist_ok=True)
            record = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "sentiment": round(sig.sentiment, 4),
                "raw_sentiment": round(sig.raw_sentiment, 4),
                "article_count": sig.article_count,
                "hsi_relevant_count": sig.hsi_relevant_count,
                "bullish_count": sig.bullish_count,
                "bearish_count": sig.bearish_count,
                "sources": list(sig.sources),
                "top_headlines": sig.hsi_relevant_headlines[:3],
            }
            with open(archive_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except Exception as e:
            log.warning("news_archive_failed", err=str(e))

        return sig


if __name__ == "__main__":
    nf = NewsFetcher()
    print("Fetching live news feeds...")
    sig = nf.fetch()
    print("=" * 70)
    print(f"Total Articles: {sig.article_count} (HSI-relevant: {sig.hsi_relevant_count})")
    print(f"Bullish: {sig.bullish_count} | Bearish: {sig.bearish_count} | Neutral: {sig.neutral_count}")
    print(f"Sentiment: {sig.sentiment:+.4f} (raw: {sig.raw_sentiment:+.4f})")
    print(f"Sources: {', '.join(sig.sources)}")
    print("=" * 70)
    print("Top HSI Relevant Headlines:")
    for h in sig.hsi_relevant_headlines:
        print(f"  [{h['score']:+.2f}] ({h['source']}) {h['title']}")
