#!/usr/bin/env python3
"""HSI HK social collector → dashboard ingest API.

Primary source: Eastmoney guba (股吧) HK stock boards. Xueqiu was the first
choice but 403s datacenter IPs (400016 even after the cookie dance, tested
2026-08-13); guba serves server-rendered JSON (`var article_list={...}`) in
the list page HTML and is reachable from this host.

Signal (mirrors StockTwits SVC, adapted to guba):
- msgs = NEW user posts (post_type 0) today, deduped by post_id cache
- polarity = lexicon sentiment on post titles (bull/bear Chinese keyword lists)
- volRatio = today's day-equivalent msgs / 20-day baseline average
- svc = polarity × (volRatio − 1)
- spike = volRatio ≥ 3; crowd = |polarity| > 0.5 and volRatio ≥ 5 (fade risk)

Baseline: ~/.trading-dashboard/hsi-social-baseline.json — per-ticker daily
counts + seen post_id sets (pruned), so counts never double.

Usage: pull-hsi-social.py [dashboard-url] [api-key]
Env:   HSI_SOCIAL_WATCH="00700,09988,..."  override the default mega-cap list
       HSI_SOCIAL_PAGES=N      guba pages per ticker (default 2, ~80 posts each)
       HSI_SOCIAL_THROTTLE=S   seconds between fetches (default 1.5)
"""
import json, os, random, re, sys, time, urllib.request
from collections import Counter
from datetime import date, datetime, timezone

DASH = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("DASHBOARD_URL", "http://127.0.0.1:3010")
KEY = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("INGEST_API_KEY", "")
PAGES = int(os.environ.get("HSI_SOCIAL_PAGES", "2"))
THROTTLE = float(os.environ.get("HSI_SOCIAL_THROTTLE", "1.5"))
CACHE_DIR = os.path.expanduser(os.environ.get("SOCIAL_CACHE_DIR", "~/.trading-dashboard"))
CACHE_FILE = os.path.join(CACHE_DIR, "hsi-social-baseline.json")
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126 Safari/537.36"
UA_HEADERS = {"User-Agent": UA, "Referer": "https://guba.eastmoney.com/"}

# HSI mega-cap constituents (default watch). Index itself has no guba board.
DEFAULT_WATCH = [
    "00700", "09988", "03690", "00005", "01299", "00941", "00939", "01810",
    "02318", "00388", "09618", "09999", "01024", "02020", "01398", "03988",
    "02328", "02628", "01093", "00027",
]
WATCH = [s.strip() for s in os.environ.get("HSI_SOCIAL_WATCH", ",".join(DEFAULT_WATCH)).split(",") if s.strip()]

# Lexicon (v1 heuristic, documented as such). Order matters: longer/multi-char
# first so 减持 beats 减, 看空 beats 空.
BULL_WORDS = ["暴涨", "大涨", "利好", "看多", "突破", "新高", "起飞", "加仓", "增持", "回购", "反弹", "牛市", "买入", "抄底", "冲高", "翻倍", "上涨", "涨"]
BEAR_WORDS = ["暴跌", "大跌", "利空", "看空", "减持", "跳水", "崩盘", "割肉", "破位", "新低", "套牢", "熊市", "卖出", "清仓", "亏损", "下跌", "腰斩", "跌"]

SPIKE_RATIO = 3.0
CROWD_POL = 0.5
CROWD_RATIO = 5.0


def log(msg):
    print(f"[{datetime.now(timezone.utc).strftime('%H:%M:%S')}] {msg}", flush=True)


def load_cache():
    try:
        with open(CACHE_FILE) as f:
            c = json.load(f)
    except Exception:
        c = {}
    c.setdefault("tickers", {})
    return c


def save_cache(c):
    os.makedirs(CACHE_DIR, exist_ok=True)
    with open(CACHE_FILE, "w") as f:
        json.dump(c, f)


def get(url):
    req = urllib.request.Request(url, headers=UA_HEADERS)
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8", errors="replace")


def fetch_board(code, page):
    suffix = f"_{page}" if page > 1 else ""
    html = get(f"https://guba.eastmoney.com/list,hk{code}{suffix}.html")
    i = html.find("var article_list=")
    if i < 0:
        return None, []
    j = html.find("};", i)
    if j < 0:
        return None, []
    try:
        d = json.loads(html[i + len("var article_list="):j + 1])
    except Exception:
        return None, []
    return d.get("bar_name") or None, d.get("re", [])


def classify(title):
    for w in BULL_WORDS:
        if w in title:
            return "bullish"
    for w in BEAR_WORDS:
        if w in title:
            return "bearish"
    return "neutral"


def fetch_ticker(code):
    posts, seen_new = [], 0
    name = None
    for page in range(1, PAGES + 1):
        try:
            board_name, rows = fetch_board(code, page)
        except Exception as e:
            log(f"  hk{code} page {page}: {type(e).__name__} {e}")
            break
        if not rows:
            break
        if name is None:
            name = board_name
        for r in rows:
            r["_code"] = code
        posts.extend(rows)
        time.sleep(THROTTLE)
    return name, posts


def main():
    if not KEY and "127.0.0.1" not in DASH and "localhost" not in DASH:
        print("ERROR: INGEST_API_KEY not set", file=sys.stderr)
        sys.exit(1)

    cache = load_cache()
    today = date.today().isoformat()
    tickers_out, messages_out, errors = [], [], []
    now_utc = datetime.now(timezone.utc)
    asof = now_utc.isoformat()

    for code in WATCH:
        t0 = time.monotonic()
        try:
            name, posts = fetch_ticker(code)
        except Exception as e:
            log(f"hk{code}: fetch error {type(e).__name__} {e}")
            errors.append(f"hk{code}: {type(e).__name__}")
            continue
        if not posts:
            log(f"hk{code}: no posts (skipped)")
            continue

        tc = cache["tickers"].setdefault(code, {"days": {}, "seen": []})
        seen = set(tc.get("seen", []))
        user_posts = [p for p in posts if p.get("post_type") == 0]
        new_posts = [p for p in user_posts if p["post_id"] not in seen]
        for p in user_posts:
            seen.add(p["post_id"])
        # prune: keep the most recent 2000 ids
        if len(seen) > 2000:
            seen = set(sorted(seen)[-2000:])
        tc["seen"] = sorted(seen)

        days = tc.get("days", {})
        if today not in days:
            days[today] = {"count": 0, "bull": 0, "bear": 0}
        d = days[today]
        for p in new_posts:
            s = classify(p.get("post_title", ""))
            d["count"] += 1
            if s == "bullish":
                d["bull"] += 1
            elif s == "bearish":
                d["bear"] += 1
            messages_out.append({
                "id": f"guba-{code}-{p['post_id']}",
                "symbol": code,
                "body": p.get("post_title", "")[:400],
                "sentiment": s,
                "created_at": p.get("post_publish_time", ""),
                "source": "guba",
            })

        # prune days older than 30
        days = {k: v for k, v in sorted(days.items())[-30:]}
        tc["days"] = days

        msgs = d["count"]
        bull, bear = d["bull"], d["bear"]
        neutral = msgs - bull - bear
        polarity = round((bull - bear) / msgs, 4) if msgs else None
        hist = [days[k]["count"] for k in sorted(days) if k < today][-20:]
        base = sum(hist) / len(hist) if hist else 0.0
        frac = min(1.0, (now_utc.hour * 60 + now_utc.minute) / 1440.0)
        day_equiv = msgs / max(frac, 1 / 96) if frac > 0 else 0.0
        vol_ratio = round(day_equiv / base, 3) if base > 0 else (1.0 if msgs else None)
        svc = round(polarity * (vol_ratio - 1), 4) if (polarity is not None and vol_ratio is not None) else None
        spike = bool(vol_ratio and vol_ratio >= SPIKE_RATIO)
        crowd = bool(polarity is not None and abs(polarity) > CROWD_POL and vol_ratio and vol_ratio >= CROWD_RATIO)
        engagement = sum(p.get("post_click_count", 0) + 10 * p.get("post_comment_count", 0) for p in user_posts[:50])

        tickers_out.append({
            "symbol": code,
            "name": name or "",
            "msgs": msgs,
            "bull": bull,
            "bear": bear,
            "neutral": neutral,
            "polarity": polarity,
            "volumeChange": vol_ratio,
            "svc": svc,
            "spike": spike,
            "crowd": crowd,
            "engagement": engagement,
            "sources": ["guba"],
        })
        log(f"hk{code} {name or ''}: msgs={msgs} new={len(new_posts)} pol={polarity} "
            f"vol={vol_ratio} svc={svc} spike={spike} crowd={crowd} ({time.monotonic()-t0:.1f}s)")

    save_cache(cache)

    payload = {
        "asOf": asof,
        "date": today,
        "tickers": tickers_out,
        "messages": messages_out[:500],
        "meta": {"universe": len(WATCH), "sources": ["guba"], "errors": errors},
    }
    body = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json", "x-api-key": KEY}
    url = f"{DASH}/api/ingest/hsi-social"

    # retry transient errors (timeouts, 5xx) up to 3× with exponential backoff
    last_err = ""
    pushed = False
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, data=body, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=30) as r:
                resp = json.loads(r.read().decode("utf-8"))
            log(f"pushed: {resp}")
            pushed = True
            break
        except urllib.error.HTTPError as e:
            body_s = e.read().decode(errors="replace")[:200]
            last_err = f"HTTP {e.code} — {body_s}"
            if e.code not in (502, 503, 504):
                break  # don't retry 4xx
        except Exception as e:
            msg = str(e)
            last_err = f"{type(e).__name__} {msg}"
            if "timed out" not in msg.lower() and "timeout" not in msg.lower():
                break
        if attempt < 2:
            base = 5.0 * (2 ** attempt)
            jitter = base * 0.3 * (2 * random.random() - 1)
            wait = base + jitter
            log(f"  retry {attempt+1}/3 in {wait:.1f}s ({last_err})")
            time.sleep(wait)
    if not pushed:
        log(f"push failed: {last_err}")
        sys.exit(1)

    log(f"done — {len(tickers_out)} tickers, {len(messages_out)} new messages")


if __name__ == "__main__":
    main()
