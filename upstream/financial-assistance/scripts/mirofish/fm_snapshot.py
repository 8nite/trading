#!/usr/bin/env python3
"""FM MiroFish input snapshot builder — frozen point-in-time market state.

Builds the immutable seed snapshot for the after-close FM shadow forecast
(see ~/trading-dashboard/MIROFISH-FM-PLAN.md §2). Contains ONLY data timestamped
at/before the 16:30 ET cutoff: SPY + context daily bars, derived stats, scheduled
macro events, and fresh relevant news headlines with first-seen provenance.
NEVER contains FM scores/debate/orders or prior MiroFish forecasts.

Runs with the algo-trading venv (yfinance). Stdlib otherwise.
Output: ~/.mirofish/fm/snapshots/<session-date>.json + .sha256
        (--allow-stale wiring tests build into ~/.mirofish/fm/snapshots-test/
        instead, so a test build can never be reused by a production run)

Usage: fm_snapshot.py [--session-date YYYY-MM-DD] [--allow-stale]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import date, datetime, timedelta, time as dtime, timezone

try:
    from zoneinfo import ZoneInfo
    NY = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover - fail closed when timezone data is unavailable
    NY = None

SNAPSHOT_SCHEMA = "fm-input-snapshot/v1"
TARGET = "SPY"
CONTEXT_SERIES = {"VIX": "^VIX", "DXY": "DX-Y.NYB", "US10Y": "^TNX"}
HISTORY_SESSIONS = 70          # per-series closes kept in the snapshot
HEADLINE_LOOKBACK_HOURS = 24
HEADLINE_LIMIT = 40
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "algo-trading"))
SNAP_DIR = os.path.expanduser("~/.mirofish/fm/snapshots")
SNAP_TEST_DIR = os.path.expanduser("~/.mirofish/fm/snapshots-test")


class SnapshotError(Exception):
    pass


def ny_now() -> datetime:
    if NY is None:
        raise SnapshotError("America/New_York timezone unavailable — refusing UTC fallback")
    return datetime.now(NY)


def canonical_bytes(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sha256_of(obj) -> str:
    return hashlib.sha256(canonical_bytes(obj)).hexdigest()


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


_exchange_calendar_cache = {"ts": 0.0, "dates": None}


def exchange_open_dates(lookback_days: int = 15, forward_days: int = 2):
    """Authoritative NYSE open dates via Alpaca calendar, cached 1h.

    Returns a set of YYYY-MM-DD strings, or None when the calendar is
    unavailable (missing creds/SDK/network). Callers fail closed; there is no
    weekday approximation.
    """
    import time

    now_ts = time.time()
    cached = _exchange_calendar_cache
    if cached["dates"] is not None and now_ts - cached["ts"] < 3600:
        return cached["dates"]
    try:
        from alpaca.trading.client import TradingClient
        from alpaca.trading.requests import GetCalendarRequest
    except Exception:
        return None
    key = os.environ.get("ALPACA_API_KEY") or os.environ.get("APCA_API_KEY_ID")
    secret = os.environ.get("ALPACA_SECRET_KEY") or os.environ.get("APCA_API_SECRET_KEY")
    if not key or not secret:
        return None
    try:
        et_today = ny_now().date()
        client = TradingClient(key, secret, paper=True)
        rows = client.get_calendar(GetCalendarRequest(
            start=et_today - timedelta(days=lookback_days),
            end=et_today + timedelta(days=forward_days),
        ))
        dates = set()
        for row in rows or []:
            d = getattr(row, "date", None)
            if d is None and isinstance(row, dict):
                d = row.get("date")
            if d is None:
                return None
            try:
                if isinstance(d, datetime):
                    day = d.date()
                elif isinstance(d, date):
                    day = d
                else:
                    day = date.fromisoformat(str(d)[:10])
            except (TypeError, ValueError):
                return None
            dates.add(day.isoformat())
        if not dates:
            return None
        cached["dates"] = dates
        cached["ts"] = now_ts
        return dates
    except Exception:
        return None


def is_trading_session(date_str: str) -> bool:
    """True only when the authoritative Alpaca calendar says the session is open."""
    dates = exchange_open_dates()
    return bool(dates) and date_str in dates


def cutoff_check(as_of: datetime):
    """Enforce the after-close window: 16:30–23:59 ET on an NYSE session."""
    session_str = as_of.strftime("%Y-%m-%d")
    if not is_trading_session(session_str):
        raise SnapshotError(
            f"market closed or NYSE calendar unavailable ({session_str}) — skipping")
    minutes = as_of.hour * 60 + as_of.minute
    if minutes < 16 * 60 + 30:
        raise SnapshotError(
            f"snapshot runs after the 16:30 ET cutoff (now {as_of:%H:%M} ET) — "
            "running earlier would violate the point-in-time contract")


def _spy_series_from_alpaca(lookback_days: int = 400) -> dict:
    """SPY daily series via Alpaca IEX (publishes the official close same-day).

    Same-day-close fallback for the documented yfinance gotcha: yfinance can
    leave the session bar's Close NaN well past the 16:30 ET cutoff. The WHOLE
    SPY series is taken from Alpaca IEX so returns stay internally consistent
    (one provider, split-adjusted). Credentials: ALPACA_API_KEY/SECRET_KEY,
    falling back to the APCA_API_KEY_ID/APCA_API_SECRET_KEY names the FA root
    .env sets. Raises SnapshotError on any failure so callers fail closed.
    """
    try:
        from alpaca.data.historical import StockHistoricalDataClient
        from alpaca.data.requests import StockBarsRequest
        from alpaca.data.timeframe import TimeFrame, TimeFrameUnit
        from alpaca.data.enums import DataFeed, Adjustment
    except Exception as e:  # alpaca-py not installed on this host
        raise SnapshotError(f"alpaca fallback unavailable: {e}") from e

    key = os.environ.get("ALPACA_API_KEY") or os.environ.get("APCA_API_KEY_ID")
    secret = os.environ.get("ALPACA_SECRET_KEY") or os.environ.get("APCA_API_SECRET_KEY")
    if not key or not secret:
        raise SnapshotError("alpaca fallback: no ALPACA_API_KEY/APCA_API_KEY_ID credentials in env")

    end = datetime.now(timezone.utc) + timedelta(minutes=5)
    start = end - timedelta(days=lookback_days)
    try:
        bars = StockHistoricalDataClient(key, secret).get_stock_bars(StockBarsRequest(
            symbol_or_symbols=TARGET,
            timeframe=TimeFrame(1, TimeFrameUnit.Day),
            start=start, end=end,
            feed=DataFeed.IEX,          # SIP is blocked on this subscription
            adjustment=Adjustment.SPLIT,
        )).df
    except Exception as e:
        raise SnapshotError(f"alpaca fallback failed: {e}") from e
    if bars is None or bars.empty:
        raise SnapshotError("alpaca fallback: no bars returned")

    df = bars.reset_index()
    ts_col = "timestamp" if "timestamp" in df.columns else df.columns[0]
    df = df.sort_values(ts_col)
    dates = [str(ts.date()) for ts in df[ts_col]]
    closes = [round(float(x), 4) for x in df["close"]]
    volumes = [int(x) for x in df["volume"]]
    if not dates or any(c != c for c in closes):  # NaN closes can never be published
        raise SnapshotError("alpaca fallback: empty bars or NaN close returned")
    return {"symbol": TARGET, "dates": dates, "closes": closes, "volumes": volumes,
            "source_meta": {"provider": "alpaca-iex", "adjustment": "split",
                            "last_raw_bar_date": dates[-1],
                            "last_close_is_nan": False}}


def fetch_series() -> dict:
    """Daily bars via yfinance. Returns {series: {dates, closes, volumes, source_meta}}.

    SPY may be swapped wholesale to Alpaca IEX on weekday evenings when
    yfinance has not published the same-day close (see _spy_series_from_alpaca).
    """
    import yfinance as yf  # algo-trading venv

    out = {}
    fetches = {TARGET: TARGET, **{k: v for k, v in CONTEXT_SERIES.items()}}
    for name, symbol in fetches.items():
        raw = yf.Ticker(symbol).history(period="1y", interval="1d", auto_adjust=True)
        if raw is None or raw.empty:
            raise SnapshotError(f"no bars returned for {name} ({symbol})")
        last_raw_date = str(raw.index[-1].date())
        last_close_nan = bool(raw["Close"].isna().iloc[-1])
        df = raw.dropna(subset=["Close"])
        out[name] = {
            "symbol": symbol,
            "dates": [str(d.date()) for d in df.index],
            "closes": [round(float(x), 4) for x in df["Close"]],
            "volumes": [int(x) for x in df["Volume"]] if "Volume" in df else None,
            "source_meta": {"last_raw_bar_date": last_raw_date,
                            "last_close_is_nan": last_close_nan},
        }

    # Same-day-close fallback: only after the 16:30 ET cutoff on a weekday, and
    # only when yfinance's SPY close is NaN or the bar is missing entirely.
    # If Alpaca also fails or lacks today, keep the yf series so the caller's
    # existing checks raise the original fail-closed error.
    meta = out["SPY"]["source_meta"]
    et_now = ny_now()
    today = et_now.strftime("%Y-%m-%d")
    after_cutoff = (et_now.weekday() < 5
                    and et_now.hour * 60 + et_now.minute >= 16 * 60 + 30)
    if after_cutoff and (meta["last_close_is_nan"] or meta["last_raw_bar_date"] != today):
        try:
            alt = _spy_series_from_alpaca()
        except SnapshotError:
            alt = None
        if alt and alt["dates"][-1] == today:
            out["SPY"] = alt
    return out


def derive(series: dict, session_date: str) -> dict:
    """Point-in-time derived statistics from the frozen series."""
    import math

    def closes(name):
        return series[name]["closes"]

    def last_bar_date(name):
        return series[name]["dates"][-1]

    spy_last = closes("SPY")[-1]
    ret_bps = {}
    for h, n in (("d1", 1), ("d5", 5), ("d20", 20), ("d60", 60)):
        if len(closes("SPY")) > n:
            ret_bps[h] = round((spy_last / closes("SPY")[-1 - n] - 1) * 10000, 1)
        else:
            ret_bps[h] = None

    rets = [closes("SPY")[i] / closes("SPY")[i - 1] - 1
            for i in range(max(1, len(closes("SPY")) - 20), len(closes("SPY")))]
    mean = sum(rets) / len(rets) if rets else 0.0
    var = sum((r - mean) ** 2 for r in rets) / max(1, len(rets) - 1)
    rv20_ann = round(math.sqrt(var) * math.sqrt(252) * 100, 2) if len(rets) >= 2 else None

    vols = [v for v in (series["SPY"].get("volumes") or [])[-20:] if v]
    hi52, lo52 = max(closes("SPY")), min(closes("SPY"))

    vix = closes("VIX")[-1] if closes("VIX") else None
    vix_chg5 = None
    if closes("VIX") and len(closes("VIX")) > 5:
        vix_chg5 = round(closes("VIX")[-1] - closes("VIX")[-6], 2)

    return {
        "returns_bps": ret_bps,
        "realized_vol_20d_ann_pct": rv20_ann,
        "avg_volume_20d": int(sum(vols) / len(vols)) if vols else None,
        "dist_52w_high_pct": round((spy_last / hi52 - 1) * 100, 2),
        "dist_52w_low_pct": round((spy_last / lo52 - 1) * 100, 2),
        "vix_level": round(vix, 2) if vix else None,
        "vix_change_5d": vix_chg5,
        "us10y_level": round(closes("US10Y")[-1], 3) if closes("US10Y") else None,
        "dxy_level": round(closes("DXY")[-1], 2) if closes("DXY") else None,
        "spy_close": spy_last,
        "spy_last_bar_date": last_bar_date("SPY"),
        "session_date": session_date,
    }


def fetch_events(lookahead_days: int = 7) -> list:
    """Scheduled high-impact macro events (best-effort; FM's own macro module)."""
    try:
        sys.path.insert(0, REPO_ROOT)
        from macro.events import get_upcoming_events  # type: ignore
        events = get_upcoming_events(lookahead_days=lookahead_days) or []
        out = []
        for e in events:
            try:
                d = e.to_dict() if hasattr(e, "to_dict") else dict(e)
            except Exception:
                d = {"raw": str(e)}
            out.append(d)
        return out[:20]
    except Exception as e:  # events are additive context, never blocking
        return [{"error": f"unavailable: {e}"}]


def _mongo_collection(name):
    from db.mongo import get_collection
    return get_collection(name)


def _utc_datetime(value):
    """Parse an aware timestamp; naive/malformed values are not point-in-time evidence."""
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    return parsed.astimezone(timezone.utc) if parsed.tzinfo else None


def _headline_cutoff(session_date):
    try:
        day = date.fromisoformat(session_date)
    except (TypeError, ValueError):
        return None
    if NY is None:
        return None
    return datetime.combine(day, dtime(16, 30), NY).astimezone(timezone.utc)


def fetch_headlines(session_date: str, limit: int = HEADLINE_LIMIT) -> list[dict]:
    """Recent SPY/FM-universe news available by the frozen 16:30 ET cutoff.

    Mongo is the existing local archive. Both publication and first-seen time
    must be at/before the cutoff; only the last 24h is fresh enough for the
    daily seed. Missing archive/calendar/timezone data is additive context, so
    it returns [] and preserves the thin-seed fallback rather than inventing news.
    """
    cutoff = _headline_cutoff(session_date)
    if cutoff is None:
        return []
    since = cutoff - timedelta(hours=HEADLINE_LOOKBACK_HOURS)
    universe = {TARGET}
    try:
        candidates = _mongo_collection("candidates").find(
            {"eligible": {"$ne": False}, "sudden_death": {"$ne": True}}
        ).sort("fundamental_score", -1).limit(50)
        universe.update(str(c.get("ticker", "")).upper() for c in candidates
                        if c.get("ticker"))
    except Exception:
        pass
    query = {"$and": [
        {"$or": [{"ticker": {"$in": sorted(universe)}},
                 {"additional_tickers": {"$in": sorted(universe)}}]},
        {"published_at": {"$gte": since, "$lte": cutoff}},
        {"$or": [{"first_seen_at": {"$lte": cutoff}},
                 {"first_seen_at": None, "fetched_at": {"$lte": cutoff}}]},
    ]}
    try:
        rows = _mongo_collection("news_articles").find(query).sort(
            "published_at", -1).limit(limit * 2)
        out, seen = [], set()
        for raw in rows:
            published = _utc_datetime(raw.get("published_at"))
            first_seen = _utc_datetime(raw.get("first_seen_at") or raw.get("fetched_at"))
            if (not published or not first_seen or published < since
                    or published > cutoff or first_seen > cutoff):
                continue
            tickers = {str(raw.get("ticker", "")).upper()}
            tickers.update(str(t).upper() for t in (raw.get("additional_tickers") or []))
            if not tickers.intersection(universe):
                continue
            title = str(raw.get("title") or "").strip()
            if not title:
                continue
            article_id = str(raw.get("article_id") or raw.get("url") or title)
            if article_id in seen:
                continue
            seen.add(article_id)
            out.append({
                "article_id": article_id[:200],
                "title": title[:400],
                "summary": str(raw.get("summary") or "")[:600],
                "source": str(raw.get("source") or "unknown")[:120],
                "url": str(raw.get("url") or "")[:500],
                "tickers": sorted(tickers.intersection(universe)),
                "published_at": published.isoformat(),
                "first_seen_at": first_seen.isoformat(),
                "provenance": "mongodb:news_articles",
            })
            if len(out) >= limit:
                break
        return out
    except Exception:
        return []


def build_snapshot(session_date: str, allow_stale: bool = False) -> dict:
    as_of = ny_now()
    if not allow_stale:
        cutoff_check(as_of)
        if not is_trading_session(session_date):
            raise SnapshotError(
                f"market closed ({session_date}) — skipping: no NYSE session")

    series = fetch_series()

    # Cutoff integrity: the last SPY bar must be the session being forecast.
    spy_last_date = series["SPY"]["dates"][-1]
    if spy_last_date != session_date and not allow_stale:
        meta = series["SPY"].get("source_meta") or {}
        if meta.get("last_raw_bar_date") == session_date and meta.get("last_close_is_nan"):
            raise SnapshotError(
                f"source has a {session_date} bar but the CLOSE IS NOT PUBLISHED YET "
                "(NaN) — official close unavailable from yfinance; retry later or "
                "switch snapshot to a feed that publishes same-day closes (fail-closed)")
        raise SnapshotError(
            f"last published SPY close is {spy_last_date}, expected {session_date} "
            "(source data is stale or the session hasn't closed)")

    spy_provider = (series["SPY"].get("source_meta") or {}).get("provider", "yfinance")
    snap = {
        "schema_version": SNAPSHOT_SCHEMA,
        "session_date": session_date,
        "as_of": _iso(as_of),
        "cutoff": "16:30 America/New_York",
        "target": TARGET,
        "series": series,
        "derived": derive(series, session_date),
        "scheduled_events": fetch_events(),
        "headlines": fetch_headlines(session_date),
        "sources": {"provider": "yfinance", "adjustment": "auto_adjust=true",
                    "spy_provider": spy_provider,
                    "series_names": list(series.keys()),
                    "headlines": {"provider": "mongodb:news_articles",
                                  "lookback_hours": HEADLINE_LOOKBACK_HOURS,
                                  "cutoff": "16:30 America/New_York"}},
        "notes": [],
    }
    if spy_provider == "alpaca-iex":
        snap["notes"].append(
            "SPY series from Alpaca IEX (split-adjusted): yfinance same-day "
            "close was NaN after the cutoff; context series remain yfinance")
    if allow_stale:
        snap["notes"].append(
            "allow-stale build: no cutoff or same-day-close enforcement "
            "(wiring tests only)")
    return snap


def save_snapshot(snap: dict, directory: str = None) -> str:
    directory = directory or SNAP_DIR
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, f"{snap['session_date']}.json")
    with open(path, "w") as f:
        f.write(canonical_bytes(snap).decode())
    digest = sha256_of(snap)
    with open(path + ".sha256", "w") as f:
        f.write(digest + "\n")
    return digest


def validate_cached_snapshot(snap: dict, session_date: str, path: str):
    """Fail-closed revalidation of a cached snapshot before production reuse.

    A snapshot built with --allow-stale, or before the official close was
    published, must never be silently reused by a real run.
    """
    if snap.get("schema_version") != SNAPSHOT_SCHEMA:
        raise SnapshotError(f"cached snapshot {path}: schema_version "
                            f"{snap.get('schema_version')!r} != {SNAPSHOT_SCHEMA!r}")
    if snap.get("session_date") != session_date:
        raise SnapshotError(f"cached snapshot {path}: session_date "
                            f"{snap.get('session_date')!r} != {session_date!r}")
    derived = snap.get("derived") or {}
    if derived.get("spy_last_bar_date") != session_date:
        raise SnapshotError(
            f"cached snapshot {path}: last SPY bar is {derived.get('spy_last_bar_date')!r}, "
            f"expected the {session_date} official close (stale/partial build — move the "
            "file aside and rebuild)")
    digest_path = path + ".sha256"
    try:
        with open(digest_path) as f:
            expected = f.read().strip()
    except OSError:
        raise SnapshotError(f"cached snapshot {path}: missing checksum file {digest_path}")
    if expected != sha256_of(snap):
        raise SnapshotError(f"cached snapshot {path}: sha256 mismatch vs {digest_path}")


def load_or_build(session_date: str, allow_stale: bool = False):
    """Reuse a validated cached snapshot if present, else build.

    allow_stale is for wiring tests ONLY: snapshots build without cutoff checks
    and live in SNAP_TEST_DIR so production runs can never see them. Production
    runs (allow_stale=False) never build a historical session — a frozen snapshot
    must already exist or the point-in-time contract is violated.
    """
    snap_dir = SNAP_TEST_DIR if allow_stale else SNAP_DIR
    path = os.path.join(snap_dir, f"{session_date}.json")
    if os.path.exists(path):
        with open(path) as f:
            snap = json.load(f)
        validate_cached_snapshot(snap, session_date, path)
        if not allow_stale and not is_trading_session(session_date):
            raise SnapshotError(
                f"market closed or NYSE calendar unavailable ({session_date}) — skipping")
        return snap, sha256_of(snap), path
    if not allow_stale and session_date != ny_now().strftime("%Y-%m-%d"):
        raise SnapshotError(
            f"refusing to build a snapshot for historical session {session_date} "
            "(no frozen snapshot exists — building it now would violate the "
            "point-in-time contract)")
    snap = build_snapshot(session_date, allow_stale=allow_stale)
    return snap, save_snapshot(snap, snap_dir), path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--session-date", default=ny_now().strftime("%Y-%m-%d"))
    ap.add_argument("--allow-stale", action="store_true")
    args = ap.parse_args()
    try:
        snap, digest, path = load_or_build(args.session_date, args.allow_stale)
        d = snap["derived"]
        print(f"snapshot {path}\n  sha256={digest}\n  SPY close={d['spy_close']} "
              f"d1={d['returns_bps']['d1']}bps rv20={d['realized_vol_20d_ann_pct']}% "
              f"vix={d['vix_level']} events={len(snap['scheduled_events'])} "
              f"headlines={len(snap['headlines'])}")
        return 0
    except SnapshotError as e:
        print(f"SNAPSHOT REJECTED: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
