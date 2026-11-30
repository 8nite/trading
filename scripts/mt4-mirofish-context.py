#!/usr/bin/env python3
"""MT4 MiroFish event context — XAUUSD review-hook adapter (v1).

There is deliberately NO per-signal simulation: an M1/H1 opportunity expires
long before a crowd run finishes, and nothing here may block or delay the
signal-api poll/ack flow. This script only checks that XAUUSD bars are fresh,
then — when an operator supplies an explicit event note — posts ONE review
request to the top-layer hook queue (/api/ingest/mirofish-opportunity).

ADVISORY ONLY: never reads signals for entry ideas, never places orders.
A hook means "recheck XAUUSD context before the event window", not "trade".

Env:
  MT4_MIROFISH_ENABLED=0|1       guard (cron runs no-op until explicitly armed)
  MT4_MIROFISH_DRYRUN=0|1        print the hook without posting it
  MT4_MIROFISH_SYMBOL=XAUUSD     single instrument (expand only after XAUUSD proves useful)
  MT4_MIROFISH_EVENT=""          free-text event note (empty = context check only, no hook)
  SIGNAL_API_BASE_URL=https://signal-api.nexvision.cc
  DASHBOARD_URL / INGEST_API_KEY  hook delivery (never echoed)

Usage: mt4-mirofish-context.py [dashboard-url] [ingest-key]
Exit 0 in all non-error paths, including stale-bars-no-hook (HOLD is valid).
"""
import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

DASH = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("DASHBOARD_URL", "https://trading-dashboard.nexvision.cc")
KEY = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("INGEST_API_KEY", "")
SIGNAL_API = os.environ.get("SIGNAL_API_BASE_URL", "https://signal-api.nexvision.cc").rstrip("/")
ENABLED = os.environ.get("MT4_MIROFISH_ENABLED", "0") == "1"
DRYRUN = os.environ.get("MT4_MIROFISH_DRYRUN", "0") == "1"
SYMBOL = os.environ.get("MT4_MIROFISH_SYMBOL", "XAUUSD").upper()
EVENT = os.environ.get("MT4_MIROFISH_EVENT", "").strip()
HOOK_EXPIRY_HOURS = 6  # event context decays fast on intraday timeframes


def log(msg):
    print(msg, flush=True)


def fetch_health():
    req = urllib.request.Request(f"{SIGNAL_API}/healthz", headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=8) as resp:
        return json.loads(resp.read().decode())


def bar_status(health, symbol):
    """Fresh/stale bar state for one symbol, or None when unknown."""
    bars = ((health or {}).get("runtime") or {}).get("bars") or {}
    symbols = bars.get("symbols") or {}
    for name, info in symbols.items():
        if str(name).upper() == symbol:
            return {"stale": bool(info.get("stale")), "age_seconds": info.get("age_seconds")}
    if symbol in (bars.get("fresh_symbols") or []):
        return {"stale": False, "age_seconds": None}
    if symbol in (bars.get("stale_symbols") or []):
        return {"stale": True, "age_seconds": None}
    return None


def build_hook(symbol, event, status):
    """Pure: event-driven review request. Never carries sizing/order fields."""
    now = datetime.now(timezone.utc)
    return {
        "system": "mt4",
        "kind": "review_requested",
        "severity": "watch",
        "instrument": symbol,
        "session": now.date().isoformat(),
        "title": f"XAUUSD event context review ({symbol})",
        "detail": (
            f"Event note: {event[:400]} Bars are fresh "
            f"(age {status.get('age_seconds')}s) — recheck the native S&R breakout "
            f"state and social-spike filters before the window; no signal is owed."
        )[:800],
        "expires_at": (now + timedelta(hours=HOOK_EXPIRY_HOURS)).isoformat(timespec="seconds"),
        "evidence": {"sources": ["signal-api-healthz"]},
        "invalidation_conditions": [
            f"{symbol} bars go stale",
            "event window passes or the note is superseded",
        ],
    }


def push_hook(hook):
    if DRYRUN:
        log(f"DRYRUN — hook not posted ({hook['kind']} {hook['instrument']})")
        return True
    if not KEY:
        log(" ! no INGEST_API_KEY — hook push skipped")
        return False
    req = urllib.request.Request(
        f"{DASH}/api/ingest/mirofish-opportunity", data=json.dumps(hook).encode(),
        headers={"Content-Type": "application/json", "X-API-Key": KEY}, method="POST")
    with urllib.request.urlopen(req, timeout=60) as resp:
        resp.read()
    log(f" ✓ pushed mirofish-opportunity ({hook['kind']} {hook['instrument']})")
    return True


def main():
    if not ENABLED and not DRYRUN:
        log("mt4 mirofish context disabled (MT4_MIROFISH_ENABLED=0) — nothing to do")
        return 0
    try:
        health = fetch_health()
    except Exception as e:
        log(f" ✗ signal-api unreachable: {e}")
        return 1
    status = bar_status(health, SYMBOL)
    if status is None:
        log(f" - {SYMBOL} bar state unknown — no hook (missing data = HOLD, not a guess)")
        return 0
    if status["stale"]:
        # Weekend market-closed staleness is expected; either way, never emit
        # event hooks on stale bars.
        log(f" - {SYMBOL} bars stale — no hook emitted")
        return 0
    log(f" ✓ {SYMBOL} bars fresh (age {status.get('age_seconds')}s)")
    if not EVENT:
        log(" - no event note supplied — context check only, no hook")
        return 0
    hook = build_hook(SYMBOL, EVENT, status)
    try:
        push_hook(hook)
    except Exception as e:
        log(f" ✗ hook push failed: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
