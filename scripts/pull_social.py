#!/usr/bin/env python3
"""Social trading impact collector → dashboard ingest API.

Primary source: StockTwits (free, no auth, finance-native "X"). Each message
carries an explicit bullish/bearish/neutral label + per-symbol sentiment_change
and volume_change, so the SVC signal (sentiment × volume change — arXiv
2508.02089, Springer 2023) is computed directly.

Optional enrichments (default OFF — GDELT is rate-limited on datacenter IPs):
  SOCIAL_GDELT=1    GDELT TimelineTone per ticker (1 req/5s, capped)
  SOCIAL_MASTODON=1 Mastodon search per ticker (noisy, capped)

Baseline: per-ticker daily message counts accumulate in a local JSON cache
(~/.trading-dashboard/social-baseline.json); volume-change = today's
day-equivalent count / 20-day average.

Usage: pull-social.py [dashboard-url] [api-key]
Env:   SOCIAL_WATCH="NVDA,TSLA,..."  extra tickers beyond the analyst top-N
       SOCIAL_LIMIT=N                max tickers per run (default 120)
       SOCIAL_THROTTLE=S             seconds between StockTwits calls (default 2.5)
"""
import json, os, random, sys, time, sqlite3, urllib.request, urllib.error
from datetime import date, datetime, timezone, timedelta

DASH = os.environ.get("DASHBOARD_URL", "http://127.0.0.1:3010")
KEY = os.environ.get("INGEST_API_KEY", "")
STOCKS_DB = os.environ.get("STOCKS_DB", os.path.expanduser("~/financial-assistance/stockAnalyst/data/stock-analyst.sqlite"))
WATCH = [s.strip().upper() for s in os.environ.get("SOCIAL_WATCH", "").split(",") if s.strip()]
# MT4 strategy instruments → StockTwits symbols. XAUUSD/DXY are native StockTwits
# FX/index instruments; WTI has no direct symbol so USO (oil ETF) is the proxy.
MT4_SOCIAL_RAW = os.environ.get(
    "MT4_SOCIAL",
    "XAUUSD:XAUUSD, BTCUSD:BTCUSD.X, USDINDEX:DXY, WTI:USO",
)
MT4_SOCIAL = [
    {"mt4": parts[0].strip().upper(), "st": parts[1].strip()}
    for pair in MT4_SOCIAL_RAW.split(",")
    if (parts := pair.split(":")) and len(parts) == 2
]
LIMIT = int(os.environ.get("SOCIAL_LIMIT", "120"))
THROTTLE = float(os.environ.get("SOCIAL_THROTTLE", "2.5"))
GDELT = os.environ.get("SOCIAL_GDELT", "0") == "1"
MASTODON = os.environ.get("SOCIAL_MASTODON", "0") == "1"
GDELT_MAX = int(os.environ.get("SOCIAL_GDELT_MAX", "15"))
CACHE_DIR = os.path.expanduser(os.environ.get("SOCIAL_CACHE_DIR", "~/.trading-dashboard"))
CACHE_FILE = os.path.join(CACHE_DIR, "social-baseline.json")
BAD_SYMBOLS_FILE = os.path.join(CACHE_DIR, "social-bad-symbols.json")
UA = "Mozilla/5.0 (X11; Linux x86_64) trading-dashboard-social/1.0"

# NOTE: the INGEST_API_KEY guard (sys.exit when KEY is empty and DASH is
# non-localhost) is deferred to main() so that importing this module never
# calls sys.exit — social-signals.py imports it transitively.

UA_HEADERS = {"User-Agent": UA}


def log(msg):
    print(f"[{datetime.now(timezone.utc).strftime('%H:%M:%S')}] {msg}", flush=True)


def get(url):
    req = urllib.request.Request(url, headers=UA_HEADERS)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


# ─── Universe ──────────────────────────────────────────────────────────────
def build_universe():
    # MT4 instruments + watch list are always included; analyst top-N fills the rest.
    base = list(WATCH)
    for m in MT4_SOCIAL:
        base.append(m["st"])
    base = sorted(set(base))
    bad = load_bad_symbols()
    analyst = []
    if os.path.exists(STOCKS_DB):
        try:
            db = sqlite3.connect(STOCKS_DB)
            rows = db.execute(
                "SELECT json_extract(data,'$.symbol') FROM documents WHERE type='analysis' "
                "AND json_extract(data,'$.score') IS NOT NULL ORDER BY CAST(json_extract(data,'$.score') AS INTEGER) DESC LIMIT ?",
                (max(0, LIMIT - len(base)),),
            ).fetchall()
            db.close()
            # filter out already-banned symbols so they never re-enter the universe
            clean = [r[0] for r in rows if r[0] and r[0] not in base and r[0] not in bad]
            skipped = len([r[0] for r in rows if r[0] and r[0] not in base and r[0] in bad])
            analyst = clean
            log(f"universe: {len(base)} base (mt4 {len(MT4_SOCIAL)} + watch {len(WATCH)}) + analyst top-{len(analyst)} = {len(base) + len(analyst)}" + (f" (skipped {skipped} bad)" if skipped else ""))
        except Exception as e:
            log(f"universe: sqlite read failed ({e}), using mt4 + watch lists")
    else:
        log(f"universe: no stock-analyst db, using mt4 + watch lists ({len(base)})")
    return base + analyst


def mt4_sym_for(st_sym):
    """Map a StockTwits symbol back to its MT4 strategy symbol, if any."""
    for m in MT4_SOCIAL:
        if m["st"] == st_sym:
            return m["mt4"]
    return None


# ─── Baseline cache ────────────────────────────────────────────────────────
def load_cache():
    try:
        with open(CACHE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def save_cache(cache):
    os.makedirs(CACHE_DIR, exist_ok=True)
    tmp = CACHE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(cache, f)
    os.replace(tmp, CACHE_FILE)


def load_bad_symbols():
    """Persistent set of symbols that return 404 — skip them forever."""
    try:
        with open(BAD_SYMBOLS_FILE) as f:
            return set(json.load(f))
    except Exception:
        return set()


def save_bad_symbols(bad):
    os.makedirs(CACHE_DIR, exist_ok=True)
    tmp = BAD_SYMBOLS_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(sorted(bad), f)
    os.replace(tmp, BAD_SYMBOLS_FILE)


def baseline_for(cache, symbol, today):
    """Average msgs/day over the last 20 unique dates before today."""
    counts = []
    for d in sorted(cache.get(symbol, {}).get("days", {}).keys()):
        if d >= today:
            continue
        counts.append(cache[symbol]["days"][d])
    if not counts:
        return None
    return sum(counts) / len(counts)


# ─── StockTwits fetch ──────────────────────────────────────────────────────
_RETRIES = 4             # total attempts per request
_BACKOFF_BASE = 6.0      # seconds — doubled each retry (6, 12, 24, 48)
_BACKOFF_JITTER = 0.3    # ±30 % random jitter to avoid thundering herd

def fetch_stocktwits(symbol, bad=None):
    """Returns (stats dict, recent messages list, [message ids]) or None on failure.

    If *bad* (a set) is provided and the API returns 404, the symbol is added
    to the set so it can be permanently banned from future runs.

    HTTP 403 (forbidden — likely bot-detection) is retried with exponential
    backoff up to _RETRIES times.  All other errors fail immediately.
    """
    msgs = []
    cursor = None
    for page in range(2):
        url = f"https://api.stocktwits.com/api/2/streams/symbol/{symbol}.json?limit=30"
        if cursor:
            url += f"&max={cursor}"

        data = None
        for attempt in range(_RETRIES):
            try:
                data = get(url)
                break  # success — exit retry loop
            except urllib.error.HTTPError as e:
                if e.code == 403 and attempt < _RETRIES - 1:
                    base = _BACKOFF_BASE * (2 ** attempt)
                    jitter = base * _BACKOFF_JITTER * (2 * random.random() - 1)
                    wait = base + jitter
                    log(f"  {symbol}: HTTP 403 — attempt {attempt+1}/{_RETRIES}, retry in {wait:.1f}s")
                    time.sleep(wait)
                    continue
                # final attempt failed, or non-retryable error
                if e.code == 404 and bad is not None:
                    bad.add(symbol)
                    log(f"  {symbol}: HTTP 404 — banned permanently")
                elif e.code == 429:
                    log(f"  {symbol}: rate-limited (429), skipping")
                else:
                    log(f"  {symbol}: HTTP {e.code}" + (f" — gave up after {_RETRIES} attempts" if e.code == 403 else ""))
                return None
            except Exception as e:
                log(f"  {symbol}: fetch error {e}")
                return None

        if data is None:
            return None  # all retries exhausted

        msgs.extend(data.get("messages", []))
        cur = data.get("cursor", {})
        if not cur.get("more") or not cur.get("max"):
            break
        cursor = cur["max"]
        if page == 0:
            time.sleep(THROTTLE)

    if not msgs:
        return None

    bull = bear = neutral = 0
    sentiment_deltas, volume_deltas = [], []
    recent = []
    for m in msgs:
        ent = (m.get("entities") or {}).get("sentiment") or {}
        s = (ent.get("basic") or "neutral").lower()
        if s == "bullish":
            bull += 1
        elif s == "bearish":
            bear += 1
        else:
            neutral += 1
        syms = m.get("symbols") or []
        if syms:
            s0 = syms[0]
            if isinstance(s0.get("sentiment_change"), (int, float)):
                sentiment_deltas.append(float(s0["sentiment_change"]))
            if isinstance(s0.get("volume_change"), (int, float)):
                volume_deltas.append(float(s0["volume_change"]))
        body = (m.get("body") or "").strip()
        if len(body) >= 20:
            recent.append(
                {
                    "id": str(m.get("id", "")),
                    "symbol": symbol,
                    "body": body[:400],
                    "sentiment": s,
                    "created_at": m.get("created_at", ""),
                    "source": "stocktwits",
                }
            )

    total = bull + bear + neutral
    polarity = round((bull - bear) / total, 4) if total else None
    stats = {
        "symbol": symbol,
        "msgs": total,
        "bull": bull,
        "bear": bear,
        "neutral": neutral,
        "polarity": polarity,
        "sentimentChange": round(sum(sentiment_deltas) / len(sentiment_deltas), 4) if sentiment_deltas else None,
        "volumeChange": round(sum(volume_deltas) / len(volume_deltas), 4) if volume_deltas else None,
        "sources": ["stocktwits"],
    }
    return stats, recent[:10], [int(m.get("id") or 0) for m in msgs]


# ─── GDELT tone (optional) ─────────────────────────────────────────────────
def fetch_gdelt_tone(symbol):
    url = f"https://api.gdeltproject.org/api/v2/doc/doc?query={symbol}&mode=TimelineTone&format=json&timespan=2d"
    try:
        data = get(url)
    except Exception:
        return None
    series = (data or {}).get("series") or []
    tones = [float(p.get("value", 0)) for p in series if p.get("value") is not None]
    if not tones:
        return None
    return round(sum(tones) / len(tones), 4)


# ─── Mastodon (optional) ───────────────────────────────────────────────────
def fetch_mastodon(symbol):
    url = f"https://mastodon.social/api/v2/search?q=%24{symbol}&type=statuses&limit=5"
    try:
        data = get(url)
    except Exception:
        return None
    posts = data.get("statuses") or []
    return len(posts)


# ─── Main ──────────────────────────────────────────────────────────────────
def main():
    # CLI arg overrides (only when run as a script, not on import)
    global DASH, KEY
    if len(sys.argv) > 1:
        DASH = sys.argv[1]
    if len(sys.argv) > 2:
        KEY = sys.argv[2]
    # Deferred guard: exit only when running as a script with a non-localhost
    # dashboard and no ingest key. Importing this module never sys.exits.
    if not KEY and "127.0.0.1" not in DASH and "localhost" not in DASH:
        print("ERROR: INGEST_API_KEY not set", file=sys.stderr)
        sys.exit(1)
    today = date.today().isoformat()
    cache = load_cache()
    bad = load_bad_symbols()
    universe = build_universe()

    tickers, messages = [], []
    errors = []
    gdelt_targets = []
    st_count = 0
    bans_before = len(bad)

    for sym in universe:
        res = fetch_stocktwits(sym, bad=bad)
        st_count += 1
        if res:
            stats, recent, msg_ids = res
            messages.extend(recent)
            # incremental daily count: only messages newer than last seen id
            # (StockTwits ids are monotonic timestamps)
            days = cache.setdefault(sym, {}).setdefault("days", {})
            last_seen = cache[sym].get("last_seen_id", 0)
            valid_ids = [i for i in msg_ids if i > 0]
            new_count = sum(1 for i in valid_ids if i > last_seen) if valid_ids else stats["msgs"]
            days[today] = days.get(today, 0) + new_count
            if valid_ids:
                cache[sym]["last_seen_id"] = max(valid_ids)

            # day-equivalent count (scale for partial day)
            now = datetime.now(timezone.utc)
            frac = min(1.0, max(0.1, (now.hour * 3600 + now.minute * 60 + now.second) / 86400))
            equiv = stats["msgs"] / frac
            base = baseline_for(cache, sym, today)
            volume_ratio = round(equiv / base, 3) if base else None
            # stocktwits' own volume_change (vs prior period) as fallback
            if volume_ratio is None and stats["volumeChange"] is not None:
                volume_ratio = round(1 + stats["volumeChange"] / 100.0, 3)
            svc = round(stats["polarity"] * (volume_ratio - 1), 4) if (stats["polarity"] is not None and volume_ratio) else None

            entry = {
                "symbol": sym,
                "msgs": stats["msgs"],
                "bull": stats["bull"],
                "bear": stats["bear"],
                "neutral": stats["neutral"],
                "polarity": stats["polarity"],
                "svc": svc,
                "volumeChange": volume_ratio,
                "sentimentChange": stats["sentimentChange"],
                "spike": bool(volume_ratio and volume_ratio >= 3.0),
                "crowd": bool(stats["polarity"] is not None and stats["polarity"] > 0.5 and volume_ratio and volume_ratio >= 5.0),
                "gdeltTone": None,
                "sources": stats["sources"],
                "mt4Symbol": mt4_sym_for(sym),
            }
            tickers.append(entry)
            if GDELT and stats["msgs"] >= 10 and len(gdelt_targets) < GDELT_MAX:
                gdelt_targets.append(sym)
        time.sleep(THROTTLE)

    if GDELT and gdelt_targets:
        for sym in gdelt_targets:
            tone = fetch_gdelt_tone(sym)
            for t in tickers:
                if t["symbol"] == sym and tone is not None:
                    t["gdeltTone"] = tone
                    t["sources"].append("gdelt")
                    break
            time.sleep(6)
    if MASTODON:
        for t in tickers[:25]:
            n = fetch_mastodon(t["symbol"])
            if n:
                t["sources"].append("mastodon")
            time.sleep(2)

    save_cache(cache)
    save_bad_symbols(bad)

    if not tickers:
        log("no social data collected — nothing pushed")
        sys.exit(1)

    payload = {
        "asOf": datetime.now(timezone.utc).isoformat(),
        "date": today,
        "tickers": tickers,
        "messages": messages,
        "meta": {
            "universe": len(universe),
            "sources": ["stocktwits"] + (["gdelt"] if GDELT else []) + (["mastodon"] if MASTODON else []),
            "mt4": [{"mt4": m["mt4"], "st": m["st"]} for m in MT4_SOCIAL],
            "errors": errors,
        },
    }
    body = json.dumps(payload)
    req = urllib.request.Request(
        f"{DASH}/api/ingest/social",
        data=body.encode("utf-8"),
        headers={"Content-Type": "application/json", "X-API-Key": KEY},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        res = json.loads(r.read().decode("utf-8"))
    spikes = sum(1 for t in tickers if t["spike"])
    crowd = sum(1 for t in tickers if t["crowd"])
    new_bans = len(bad) - bans_before
    log(f"✓ pushed {len(tickers)} tickers, {len(messages)} messages, {spikes} spike(s), {crowd} crowd flag(s) — {res.get('ok')}" + (f"  (banned {new_bans} new dead symbol(s))" if new_bans else ""))


if __name__ == "__main__":
    main()
