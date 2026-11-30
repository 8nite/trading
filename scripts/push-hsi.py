#!/usr/bin/env python3
"""Push HSI trade + state data to the dashboard ingest API.
Run after the HSI daily prediction run.
Usage: push-hsi.py [dashboard-url] [api-key]
"""
import json, os, random, sys, time, glob, urllib.request, urllib.error

DASH = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("DASHBOARD_URL", "http://127.0.0.1:3010")
KEY = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("INGEST_API_KEY", "")
HSI_ROOT = os.environ.get("HSI_ROOT", os.path.expanduser("~/financial-assistance/hsi"))
TRADES_DIR = os.path.join(HSI_ROOT, "memory", "trades")
STATE_DIR = os.path.join(HSI_ROOT, "data", "state")
PROCESSED_DIR = os.path.join(HSI_ROOT, "data", "processed")
CACHE_DIR = os.path.expanduser(os.environ.get("SOCIAL_CACHE_DIR", "~/.trading-dashboard"))
CHECKPOINT_FILE = os.path.join(CACHE_DIR, "push-hsi-checkpoint.json")
RETRIES = 3
BACKOFF_BASE = 5.0

if not KEY:
    print("ERROR: INGEST_API_KEY not set", file=sys.stderr)
    sys.exit(1)

from datetime import date, timedelta
today = date.today().isoformat()


def load_checkpoint():
    try:
        with open(CHECKPOINT_FILE) as f:
            return json.load(f)
    except Exception:
        return {}  # date → True for successfully pushed days


def save_checkpoint(cp):
    os.makedirs(CACHE_DIR, exist_ok=True)
    tmp = CHECKPOINT_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(cp, f)
    os.replace(tmp, CHECKPOINT_FILE)


def post_with_retry(url, payload, headers):
    """POST with exponential-backoff retry for transient errors (timeouts, 5xx).
    Returns (True, response_bytes) on success, (False, error_message) on failure.
    """
    data = json.dumps(payload).encode()
    last_err = ""
    for attempt in range(RETRIES):
        try:
            req = urllib.request.Request(url, data=data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=120) as resp:
                body = resp.read()
            return True, body
        except urllib.error.HTTPError as e:
            if e.code in (502, 503, 504) and attempt < RETRIES - 1:
                last_err = f"HTTP {e.code}"
            else:
                detail = e.read().decode(errors="replace")[:300]
                return False, f"HTTP {e.code} — {detail}"
        except Exception as e:
            msg = str(e)
            if ("timed out" in msg.lower() or "timeout" in msg.lower()) and attempt < RETRIES - 1:
                last_err = msg
            else:
                return False, msg
        base = BACKOFF_BASE * (2 ** attempt)
        jitter = base * 0.3 * (2 * random.random() - 1)
        wait = base + jitter
        print(f"  retry {attempt+1}/{RETRIES} in {wait:.1f}s ({last_err})", flush=True)
        time.sleep(wait)
    return False, f"gave up after {RETRIES} attempts: {last_err}"


def _jsonl_tail(name, n=200):
    """Read the last n rows of a processed/*.jsonl file as a list of dicts."""
    path = os.path.join(PROCESSED_DIR, name)
    if not os.path.exists(path):
        return []
    out = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return out[-n:]

# Push a rolling 90-day window of trades (upserts by date). 90d (not 31d)
# so the dashboard's true-total P&L covers the 3-month multi-strategy replay
# window incl. expired-unclosed positions (the June 2026 CALLs, auto-realized
# by getHSIStrategyPnL; they were invisible under the old 31d window).
all_trades_by_day = []
for days_ago in range(91):
    d = (date.today() - timedelta(days=days_ago)).isoformat()
    trades_file = os.path.join(TRADES_DIR, f"trades-{d}.jsonl")
    if not os.path.exists(trades_file):
        continue
    day_trades = []
    with open(trades_file) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                day_trades.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    if day_trades:
        all_trades_by_day.append({"date": d, "trades": day_trades})

# Collect state files
state = []
for sf in glob.glob(os.path.join(STATE_DIR, "HK_HSI*.json")):
    try:
        with open(sf) as f:
            data = json.load(f)
        state.append({"id": os.path.basename(sf).replace(".json", ""), "data": data})
    except (json.JSONDecodeError, OSError):
        pass

# Push each day as a separate upsert, with retry + progress checkpoint.
checkpoint = load_checkpoint()
# IV history + news sentiment tails are time-series, not per-day. Attach them
# once (on the most-recent day's payload) so the ingest route can fan them into
# their own collections. Upserting by timestamp dedupes across daily pushes.
iv_tail = _jsonl_tail("iv_history.jsonl", 400) if all_trades_by_day else []
sent_tail = _jsonl_tail("news_sentiment.jsonl", 400) if all_trades_by_day else []
# Watcher budget (scripts/watch_explore.py) — attached on the most-recent
# payload like iv/sentiment; ingest upserts it as hsi_state 'explore_budget'.
try:
    with open(os.path.join(STATE_DIR, "explore_budget.json")) as f:
        explore_budget = json.load(f)
except (json.JSONDecodeError, OSError):
    explore_budget = None

headers = {"Content-Type": "application/json", "X-API-Key": KEY}
total_trades = 0
pushed = 0
skipped = 0
failed_dates = []

for idx, day in enumerate(all_trades_by_day):
    d = day["date"]
    if checkpoint.get(d):
        skipped += 1
        total_trades += len(day["trades"])
        continue

    payload_body = {"date": d, "trades": day["trades"], "state": state}
    if idx == 0:
        if iv_tail:
            payload_body["iv"] = iv_tail
        if sent_tail:
            payload_body["sentiment"] = sent_tail
        if explore_budget:
            payload_body["explore_budget"] = explore_budget

    ok, result = post_with_retry(f"{DASH}/api/ingest/hsi", payload_body, headers)
    if ok:
        pushed += 1
        total_trades += len(day["trades"])
        # checkpoint immediately so interrupted runs don't re-push
        checkpoint[d] = True
        save_checkpoint(checkpoint)
    else:
        failed_dates.append(d)
        print(f" ✗ HSI push failed for {d}: {result}", file=sys.stderr)

# Summary line
parts = [f"{pushed} days, {total_trades} trades, {len(state)} state files"]
if iv_tail:
    parts.append(f"{len(iv_tail)} iv")
if sent_tail:
    parts.append(f"{len(sent_tail)} sentiment")
if skipped:
    parts.append(f"{skipped} skipped (checkpoint)")
print(f" ✓ HSI pushed ({', '.join(parts)})")
if failed_dates:
    print(f" ✗ {len(failed_dates)} day(s) failed: {', '.join(failed_dates[:10])}" +
          (f" ..." if len(failed_dates) > 10 else ""),
          file=sys.stderr)
    sys.exit(1)
