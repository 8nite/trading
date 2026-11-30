"""
Alpha Vantage Proxy API

Rotates between multiple Alpha Vantage API keys to distribute quota.
Tracks daily usage per key in MongoDB. Caches responses per ticker/day.

Endpoints:
  GET /news?ticker=AAPL&limit=10    → NEWS_SENTIMENT
  GET /health                        → health check
  GET /quota                         → quota status per key
"""

import os
import requests
import logging
from datetime import datetime, timezone, date
from fastapi import FastAPI, HTTPException, Query
from pymongo import MongoClient
from contextlib import asynccontextmanager

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("av-proxy")

# ── Config ────────────────────────────────────────────────────────────────────

MONGO_URI = os.getenv("MONGO_URI")
MONGO_DB  = os.getenv("MONGO_DB", "algo_trading")
DAILY_LIMIT = int(os.getenv("AV_DAILY_LIMIT", "25"))

# Keys loaded from env: AV_KEY_1, AV_KEY_2, AV_KEY_3, ...
def load_keys() -> list[str]:
    keys = []
    i = 1
    while True:
        k = os.getenv(f"AV_KEY_{i}")
        if not k:
            break
        keys.append(k.strip())
        i += 1
    return keys

# ── MongoDB ───────────────────────────────────────────────────────────────────

_client: MongoClient | None = None

def get_db():
    global _client
    if _client is None:
        _client = MongoClient(MONGO_URI)
    return _client[MONGO_DB]


def get_quota_collection():
    return get_db()["api_quota"]


def get_news_cache_collection():
    return get_db()["news_cache"]


def today_str() -> str:
    return date.today().isoformat()


def get_key_usage(key: str) -> int:
    """Get today's usage count for a key."""
    col = get_quota_collection()
    doc = col.find_one({"key_suffix": key[-8:], "date": today_str()})
    return doc["count"] if doc else 0


def increment_key_usage(key: str):
    """Increment today's usage count for a key."""
    col = get_quota_collection()
    col.update_one(
        {"key_suffix": key[-8:], "date": today_str()},
        {"$inc": {"count": 1}, "$set": {"updatedAt": datetime.now(timezone.utc)}},
        upsert=True,
    )


def select_key(keys: list[str]) -> str | None:
    """Pick the key with the lowest usage today (least-used first)."""
    best_key = None
    best_usage = DAILY_LIMIT + 1

    for key in keys:
        usage = get_key_usage(key)
        if usage < DAILY_LIMIT and usage < best_usage:
            best_usage = usage
            best_key = key

    return best_key


def get_cached_news(ticker: str) -> dict | None:
    """Return cached news response for ticker if fetched today."""
    col = get_news_cache_collection()
    doc = col.find_one({"ticker": ticker, "date": today_str()})
    if doc:
        log.info(f"Cache hit for {ticker}")
        return doc["data"]
    return None


def cache_news(ticker: str, data: dict):
    """Cache news response for today."""
    col = get_news_cache_collection()
    col.update_one(
        {"ticker": ticker, "date": today_str()},
        {"$set": {"data": data, "cachedAt": datetime.now(timezone.utc)}},
        upsert=True,
    )

# ── App ───────────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    keys = load_keys()
    log.info(f"AV Proxy started with {len(keys)} key(s). Daily limit per key: {DAILY_LIMIT}")
    yield
    if _client:
        _client.close()

app = FastAPI(title="Alpha Vantage Proxy", version="1.0.0", lifespan=lifespan)


@app.get("/health")
def health():
    return {"status": "ok", "ts": datetime.now(timezone.utc).isoformat()}


@app.get("/quota")
def quota_status():
    """Show daily usage per key."""
    keys = load_keys()
    result = []
    for key in keys:
        usage = get_key_usage(key)
        result.append({
            "key_suffix": f"...{key[-8:]}",
            "used_today": usage,
            "remaining": max(0, DAILY_LIMIT - usage),
            "limit": DAILY_LIMIT,
        })
    total_remaining = sum(max(0, DAILY_LIMIT - get_key_usage(k)) for k in keys)
    return {
        "keys": result,
        "total_remaining_today": total_remaining,
        "date": today_str(),
    }


@app.get("/news")
def get_news(
    ticker: str = Query(..., description="Stock ticker symbol"),
    limit: int  = Query(10, ge=1, le=50, description="Number of articles"),
):
    """
    Fetch news sentiment for a ticker via Alpha Vantage.
    Rotates API keys automatically, caches per ticker per day.
    """
    ticker = ticker.upper()

    # 1. Check cache first (saves quota)
    cached = get_cached_news(ticker)
    if cached:
        return {"source": "cache", "ticker": ticker, **cached}

    # 2. Select key with remaining quota
    keys = load_keys()
    if not keys:
        raise HTTPException(503, "No API keys configured")

    key = select_key(keys)
    if key is None:
        raise HTTPException(429, detail={
            "error": "quota_exceeded",
            "message": "All Alpha Vantage keys have hit their daily limit. Resets at midnight UTC.",
            "date": today_str(),
        })

    # 3. Fetch from Alpha Vantage
    log.info(f"Fetching news for {ticker} with key ...{key[-8:]}")
    try:
        resp = requests.get(
            "https://www.alphavantage.co/query",
            params={
                "function": "NEWS_SENTIMENT",
                "tickers": ticker,
                "limit": limit,
                "apikey": key,
            },
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException as e:
        log.error(f"Alpha Vantage request failed: {e}")
        raise HTTPException(502, f"Upstream error: {e}")

    # 4. Detect quota errors from AV response
    if "Information" in data or "Note" in data:
        msg = data.get("Information") or data.get("Note", "")
        log.warning(f"Key ...{key[-8:]} quota hit: {msg[:80]}")
        # Mark this key as exhausted
        col = get_quota_collection()
        col.update_one(
            {"key_suffix": key[-8:], "date": today_str()},
            {"$set": {"count": DAILY_LIMIT, "updatedAt": datetime.now(timezone.utc)}},
            upsert=True,
        )
        # Retry with next available key
        next_key = select_key([k for k in keys if k != key])
        if next_key is None:
            raise HTTPException(429, detail={"error": "quota_exceeded", "message": msg})
        log.info(f"Retrying with key ...{next_key[-8:]}")
        resp = requests.get(
            "https://www.alphavantage.co/query",
            params={"function": "NEWS_SENTIMENT", "tickers": ticker, "limit": limit, "apikey": next_key},
            timeout=15,
        )
        data = resp.json()
        key = next_key

    # 5. Track usage
    increment_key_usage(key)

    # 6. Cache response
    payload = {"feed": data.get("feed", []), "items": data.get("items", 0)}
    cache_news(ticker, payload)

    log.info(f"Served {ticker}: {len(payload['feed'])} articles via key ...{key[-8:]}")
    return {"source": "live", "ticker": ticker, **payload}
