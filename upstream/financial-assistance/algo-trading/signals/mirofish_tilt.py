"""MiroFish score tilt — bounded reduce-only crowd overlay for Fund Manager.

The tilt enters ``process_candidate`` BEFORE the BUY bar, but only for a
non-calibrated, non-held candidate whose legacy decision is already BUY or
STRONG_BUY. It can downgrade that decision, never flip HOLD to BUY, never
boost bullish names, and never touches sells or holdings.

Fail-closed by default: flag OFF, live broker mode, missing/stale/invalid
forecast, bullish forecast, unavailable NYSE calendar, or any error all mean
0.0 with an attribution reason. No auto-promotion: bullish boost and larger
bounds still require the §9 gates + calibration-policy review
(MIROFISH-FM-PLAN.md).

Env:
  FM_MIROFISH_TILT_ENABLED=0  (opt-in; 1/true/yes/on arms it)
  FM_MIROFISH_TILT_MAX=0.02   (hard maximum downward nudge)
  FM_MIROFISH_FORECAST_PATH   (same file as the sizing pilot)
"""

import json
import math
import os
from datetime import date, datetime, timedelta


TILT_HARD_CAP = 0.02


def ny_now():
    """Current America/New_York time; no UTC/fixed-offset fallback."""
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("America/New_York"))


def exchange_open_dates(now=None, client=None, lookback_days: int = 15,
                        forward_days: int = 5):
    """Authoritative Alpaca NYSE open dates, or None when unavailable.

    Shared by the score tilt and sizing pilot. Malformed/empty calendars are
    unavailable: callers must never approximate sessions with weekdays.
    """
    try:
        now = now or ny_now()
        if now.tzinfo is None:
            return None
        from alpaca.trading.requests import GetCalendarRequest
        if client is None:
            from alpaca.trading.client import TradingClient
            key = os.environ.get("ALPACA_API_KEY") or os.environ.get("APCA_API_KEY_ID")
            secret = os.environ.get("ALPACA_SECRET_KEY") or os.environ.get("APCA_API_SECRET_KEY")
            if not key or not secret:
                return None
            client = TradingClient(key, secret, paper=True)
        rows = client.get_calendar(GetCalendarRequest(
            start=now.date() - timedelta(days=lookback_days),
            end=now.date() + timedelta(days=forward_days),
        ))
        if not rows:
            return None
        dates = set()
        for row in rows:
            raw = getattr(row, "date", None)
            if raw is None and isinstance(row, dict):
                raw = row.get("date")
            if raw is None:
                return None
            if isinstance(raw, datetime):
                day = raw.date()
            elif isinstance(raw, date):
                day = raw
            else:
                day = date.fromisoformat(str(raw)[:10])
            dates.add(day.isoformat())
        return dates or None
    except Exception:
        return None


def next_open_session(date_str: str, open_dates) -> str | None:
    """Next authoritative NYSE session strictly after date_str, else None."""
    if open_dates is None:
        return None
    try:
        date.fromisoformat(date_str)
    except (TypeError, ValueError):
        return None
    later = sorted(d for d in open_dates if d > date_str)
    return later[0] if later else None


def _tilt_cfg():
    raw = os.getenv("FM_MIROFISH_TILT_MAX", "0.02")
    try:
        value = float(raw)
        cap_valid = math.isfinite(value) and value != 0
    except (TypeError, ValueError):
        value, cap_valid = 0.0, False
    max_tilt = min(abs(value), TILT_HARD_CAP) if cap_valid else 0.0
    return {
        "enabled": os.getenv("FM_MIROFISH_TILT_ENABLED", "0").lower()
        in ("1", "true", "yes", "on"),
        "cap_valid": cap_valid,
        "max_tilt": max_tilt,
        "slope": max_tilt * 2,
        "path": os.path.expanduser(os.getenv(
            "FM_MIROFISH_FORECAST_PATH", "~/.mirofish/fm/forecasts.jsonl")),
    }


def _paper_mode() -> bool:
    base = (os.getenv("ALPACA_BASE_URL") or "").lower()
    if "paper" in base:
        return True
    if "live" in base or "api.alpaca.markets" in base:
        return False
    return os.getenv("ALPACA_PAPER", "true").lower() == "true"


def tilt_from_t1(prob_up, exp_bps, max_tilt=0.02, slope=0.04):
    """Pure reduce-only tilt from a T+1 forecast. Returns (tilt, reason)."""
    try:
        cap = float(max_tilt)
        if not math.isfinite(cap) or cap <= 0:
            return 0.0, "invalid_tilt_cap"
        cap = min(abs(cap), TILT_HARD_CAP)
        slope_value = float(slope)
        if not math.isfinite(slope_value) or slope_value < 0:
            return 0.0, "invalid_tilt_slope"
        p = float(prob_up)
        e = float(exp_bps)
    except (TypeError, ValueError):
        return 0.0, "non_numeric_forecast"
    if not (math.isfinite(p) and math.isfinite(e)):
        return 0.0, "non_finite_forecast"
    if not 0.0 <= p <= 1.0:
        return 0.0, "prob_out_of_range"
    if not (p < 0.5 and e < 0):
        return 0.0, "not_bearish"
    tilt = max(-cap, min(0.0, (p - 0.5) * slope_value))
    return round(tilt, 4), "bearish_tilt"


def _latest_valid_forecast(path):
    """Latest canonically-delivered valid SPY forecast rec, or None."""
    try:
        if not os.path.exists(path):
            return None
        latest = None
        with open(path) as f:
            for line in f:
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                if (not isinstance(r, dict) or r.get("status") != "ok"
                        or r.get("dashboard_delivered") is not True
                        or r.get("validation_errors") != []):
                    continue
                fc = r.get("forecast") or {}
                snapshot = r.get("snapshot") or {}
                digest = snapshot.get("sha256")
                if (fc.get("schema_version") != "fm-mirofish-forecast/v1"
                        or fc.get("target") != "SPY" or not fc.get("forecast_id")
                        or not r.get("run_id") or fc.get("run_id") != r["run_id"]
                        or not isinstance(digest, str) or len(digest) != 64
                        or any(c not in "0123456789abcdef" for c in digest)
                        or fc.get("input_snapshot_sha256") != digest
                        or fc.get("session_date") != snapshot.get("session_date")
                        or set(fc.get("horizons", {})) != {"t1", "t5", "t20"}
                        or not fc["horizons"].get("t1")):
                    continue
                latest = r
        return latest
    except Exception:
        return None


def evaluate_mirofish_tilt():
    """Score tilt for one eligible signal. Fail-closed: doubt means 0.0.

    Returns (tilt, attribution). Never raises.
    """
    cfg = _tilt_cfg()
    if not cfg["enabled"]:
        return 0.0, {"status": "disabled", "reason": "mirofish_tilt_disabled",
                     "applied": False}
    if not _paper_mode():
        return 0.0, {"status": "disabled", "reason": "paper_only",
                     "applied": False}
    if not cfg["cap_valid"]:
        return 0.0, {"status": "neutral", "reason": "invalid_tilt_cap",
                     "applied": False, "max_tilt": 0.0}
    try:
        rec = _latest_valid_forecast(cfg["path"])
        if not rec:
            return 0.0, {"status": "closed", "reason": "no_valid_forecast",
                         "applied": False}
        fc = rec.get("forecast") or {}
        session_date = fc.get("session_date", "")
        try:
            open_dates = exchange_open_dates()
            now = ny_now()
        except Exception:
            open_dates, now = None, None
        if not open_dates or now is None:
            return 0.0, {"status": "neutral", "reason": "calendar_unavailable",
                         "applied": False, "forecast_id": fc.get("forecast_id"),
                         "session_date": session_date}
        today = now.strftime("%Y-%m-%d")
        expected = next_open_session(session_date, open_dates)
        if session_date not in open_dates or today != expected:
            return 0.0, {"status": "closed", "reason": "stale_forecast",
                         "applied": False, "forecast_id": fc.get("forecast_id"),
                         "session_date": session_date, "expected_session": expected,
                         "today": today,
                         "forecast_session_open": session_date in open_dates}
        t1 = (fc.get("horizons") or {}).get("t1") or {}
        tilt, reason = tilt_from_t1(t1.get("prob_up"),
                                    t1.get("expected_return_bps"),
                                    cfg["max_tilt"], cfg["slope"])
        base = {"forecast_id": fc.get("forecast_id"),
                "session_date": session_date,
                "prob_up": t1.get("prob_up"),
                "expected_return_bps": t1.get("expected_return_bps"),
                "max_tilt": cfg["max_tilt"],
                "applied": bool(tilt)}
        if tilt:
            return tilt, {"status": "applied", "tilt": tilt,
                          "reason": reason, **base}
        return 0.0, {"status": "neutral", "reason": reason, **base}
    except Exception as exc:
        return 0.0, {"status": "error", "reason": type(exc).__name__,
                     "applied": False}
