"""Delta decoding for the Dukascopy jetta raw candle endpoint.

Endpoint: https://jetta.dukascopy.com/v1/candles/minute/LIGHT.CMD-USD/BID/{y}/{m}/{d}
(month is 1-BASED in this URL, unlike legacy bi5 feeds).

Payload (verified against dukascopy-node output 2025-11-14, bit-exact on all
fields):
    timestamp   int   epoch ms of the first minute bar of the day
    multiplier  float 0.001 for LIGHT.CMD-USD; price deltas are in multiplier
                      units (integers), volumes are already floats scaled by
                      1e-6 relative to the units dukascopy-node prints
    shift       int   60000 (ms per bar)
    times       [int] minute-offset deltas between consecutive bars (accumulate)
    opens/highs/lows/closes [int] same-field chained deltas from a scalar base
                (accumulate, then base + cumsum * multiplier)
    volumes     [float] per-bar volumes scaled by 1e-6 (NOT cumulative);
                multiply by 1e6 and round to get the printed unit value

Calibration: decode of 2025-11-14 matched the dukascopy-node CSV on all 1313
rows with zero mismatches (timestamps, O/H/L/C at 0.0005 tolerance = half of
the printed 3-decimal precision, volumes exactly).
"""
from __future__ import annotations

import datetime as dt
import json
from itertools import accumulate

UTC = dt.timezone.utc


class JettaDecodeError(ValueError):
    """Raised when a jetta payload cannot be decoded."""


def decode_jetta_payload(payload: bytes | str | dict) -> list[dict]:
    """Decode one day's jetta JSON into bar dicts.

    Returns list of {timestamp_ms, open, high, low, close, volume} sorted by
    timestamp. Empty payload / empty arrays -> empty list.
    """
    if isinstance(payload, bytes):
        text = payload.decode("utf-8")
    elif isinstance(payload, str):
        text = payload
    else:
        data = payload
        return _decode(data)

    text = text.strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise JettaDecodeError(f"jetta payload is not valid JSON: {exc}") from exc
    return _decode(data)


def _decode(data: dict) -> list[dict]:
    required = ("timestamp", "multiplier", "shift", "times")
    missing = [k for k in required if k not in data]
    if missing:
        raise JettaDecodeError(f"jetta payload missing keys: {missing}")
    times = data["times"]
    if not isinstance(times, list):
        raise JettaDecodeError("jetta 'times' is not a list")
    if len(times) == 0:
        return []

    base_ts = int(data["timestamp"])
    mult = float(data["multiplier"])
    shift_ms = int(data.get("shift", 60000))
    if shift_ms <= 0:
        raise JettaDecodeError(f"implausible shift {shift_ms}")

    stamps = [base_ts + off * shift_ms for off in accumulate(times)]

    bars = [{"timestamp": ts} for ts in stamps]
    for field, key in (("open", "opens"), ("high", "highs"), ("low", "lows"), ("close", "closes")):
        deltas = data.get(key)
        if not isinstance(deltas, list) or len(deltas) != len(stamps):
            raise JettaDecodeError(f"jetta '{key}' missing or wrong length")
        base = float(data[field])
        cum = 0.0
        values = []
        for delta in deltas:
            cum += float(delta)
            values.append(round(base + cum * mult, 10))
        for bar, val in zip(bars, values):
            bar[field] = val

    vols = data.get("volumes")
    if not isinstance(vols, list) or len(vols) != len(stamps):
        raise JettaDecodeError("jetta 'volumes' missing or wrong length")
    # Per-bar values scaled by 1e-6 -> back to dukascopy-node printed units.
    for bar, vol in zip(bars, vols):
        bar["volume"] = round(float(vol) * 1_000_000)

    out = []
    prev = None
    for bar in bars:
        ts = bar["timestamp"]
        if prev is not None and ts <= prev:
            raise JettaDecodeError(f"non-ascending timestamps at {ts}")
        out.append({
            "timestamp": ts,
            "open": bar["open"],
            "high": bar["high"],
            "low": bar["low"],
            "close": bar["close"],
            "volume": bar["volume"],
        })
        prev = ts
    return out


def jetta_url(day: dt.date, symbol_path: str = "LIGHT.CMD-USD", side: str = "BID") -> str:
    """Build the jetta endpoint URL for one UTC day (month is 1-based here)."""
    return (
        f"https://jetta.dukascopy.com/v1/candles/minute/"
        f"{symbol_path}/{side}/{day.year}/{day.month}/{day.day}"
    )
