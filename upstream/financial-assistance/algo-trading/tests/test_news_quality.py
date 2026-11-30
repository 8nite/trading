from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pytest

from signals import news
from test_workflow import Store, matches


def article(**overrides):
    now = datetime.now(timezone.utc)
    fields = dict(ticker="ONE", article_id="story", title="Company earnings release",
                  summary="Guidance was updated.", url="https://example.com/release",
                  source="Company IR", published_at=now - timedelta(hours=1),
                  fetched_at=now, first_seen_at=now)
    fields.update(overrides)
    return news.NewsArticle(**fields)


@pytest.mark.parametrize("value", ["", "bad date", None, 123, "2026-09-18T09:00:00"])
def test_unknown_publication_dates_are_not_now(value):
    assert news._parse_pub_date(value) is None


def test_valid_timestamp_preserves_timezone():
    assert news._parse_pub_date("2026-09-18T09:00:00-04:00") == datetime(
        2026, 9, 18, 13, tzinfo=timezone.utc)


def test_provider_failure_is_not_no_news(monkeypatch):
    store = Store()
    monkeypatch.setattr(news, "get_collection", store)
    monkeypatch.setattr(news.yf, "Ticker", lambda t: (_ for _ in ()).throw(TimeoutError()))
    monkeypatch.setattr(news, "_fetch_yahoo_search_news", lambda *a, **kw: (_ for _ in ()).throw(TimeoutError()))
    score = news.get_news_score("ONE", force=True)
    assert score["source"] == "error"
    assert store("news_fetch_status").docs[0]["status"] == "error"


def test_yfinance_raise_falls_back_to_search_api(monkeypatch):
    store = Store()
    monkeypatch.setattr(news, "get_collection", store)
    monkeypatch.setattr(news.yf, "Ticker", lambda t: (_ for _ in ()).throw(TimeoutError()))
    monkeypatch.setattr(news, "_fetch_yahoo_search_news", lambda ticker, count=10: [{
        "id": "fallback-1", "title": "Company earnings beat",
        "summary": "", "canonicalUrl": {"url": "https://example.com/fb"},
        "provider": {"displayName": "yahoo-search"},
        "pubDate": datetime.now(timezone.utc).isoformat(),
    }])
    articles = news.fetch_news_for_ticker("ONE", force=True)
    assert len(articles) == 1
    assert store("news_fetch_status").docs[0]["status"] == "ok"


def test_empty_success_has_its_own_cache_and_status(monkeypatch):
    store = Store()
    calls = []
    monkeypatch.setattr(news, "get_collection", store)
    monkeypatch.setattr(news.yf, "Ticker", lambda t: calls.append(t) or NS(news=[]))
    monkeypatch.setattr(news, "_fetch_yahoo_search_news", lambda *a, **kw: [])
    assert news.get_news_score("ONE")["source"] == "no_news"
    assert news.get_news_score("ONE")["source"] == "no_news"
    assert calls == ["ONE"]


def test_archive_queries_require_first_seen_by_decision(monkeypatch):
    captured = []

    class Col:
        def find(self, query):
            from test_workflow import Cursor
            captured.append(query)
            return Cursor()

    monkeypatch.setattr(news, "get_collection", lambda name: Col())
    end = datetime(2026, 9, 18, tzinfo=timezone.utc)
    news.get_news_for_ticker_in_window("ONE", end - timedelta(days=7), end)
    assert captured[0]["$and"][1]["$or"][0] == {"first_seen_at": {"$lte": end}}
    assert captured[0]["published_at"]["$lte"] == end
    assert captured[0]["$and"][0]["$or"][1] == {"additional_tickers": "ONE"}


def test_score_keeps_citations_and_ignores_future_articles(monkeypatch):
    store = Store()
    monkeypatch.setattr(news, "get_collection", store)
    monkeypatch.setattr(news, "collect_news_for_ticker", lambda *a, **kw: 0)
    monkeypatch.setattr(news, "get_recent_news", lambda *a, **kw: [
        article(), article(article_id="future", published_at=datetime.now(timezone.utc) + timedelta(days=1)),
    ])
    monkeypatch.setattr(news, "_get_vader", lambda: NS(polarity_scores=lambda text: {"compound": .3}))
    result = news.get_news_score("ONE", force=True)
    assert result["article_count"] == 1
    assert result["articles"][0]["article_id"] == "story"
    assert result["articles"][0]["url"].startswith("https://")
    assert result["schema_version"] == 2


def test_duplicate_story_adds_ticker_without_rewriting_first_seen(monkeypatch):
    writes = []

    class Col:
        def create_index(self, *a, **kw):
            pass

        def insert_one(self, doc):
            from pymongo.errors import DuplicateKeyError
            raise DuplicateKeyError("same story")

        def update_one(self, query, update):
            writes.append(update)

    monkeypatch.setattr(news, "get_collection", lambda name: Col())
    monkeypatch.setattr(news, "fetch_news_for_ticker",
                        lambda *a, **kw: [article(ticker="TWO")])
    assert news.collect_news_for_ticker("TWO") == 0
    assert writes == [{"$addToSet": {"additional_tickers": "TWO"}}]
