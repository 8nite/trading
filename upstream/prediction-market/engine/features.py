"""Feature vectors for the inference engine (architecture §2.2).

Computes, per ACTIVE window, the seven named features feeding the fair-value
model:

1. ``tick_velocity``          — least-squares slope of spot ticks over the
                                last 60 s, in $/min (VAL-ENG-007 sign/
                                magnitude semantics).
2. ``contract_set_windows``   — remaining seconds in the window plus the set
                                of concurrent active windows (count and
                                (asset, timeframe) breakdown).
3. ``book_depth_imbalance``   — (bidDepth − askDepth)/(bidDepth + askDepth)
                                over the top-N book levels nearest the touch,
                                from the UP token's live CLOB snapshot;
                                bounded to [−1, 1].
4. ``tape_flow``              — signed churn proxy: how much the top-of-book
                                depth shifted toward the bid side between
                                successive book snapshots of the UP token.
5. ``volatility_short``       — population stdev of 1-second spot log returns
                                over the last 120 s.
6. ``spot_distance``          — (spot − benchmark)/benchmark, where the
                                 benchmark is the strike when one exists,
                                 else the window-open print (TWAP-vs-open);
                                 ``None`` only when neither reference nor
                                 spot is usable (INFO tape event once per
                                 window).
7. ``inventory_imbalance``    — (Up notional − Down notional)/total notional
                                held by the bot for this window.

Pure Python: no Flask imports, no LLM calls, stdlib math only. All outputs are
finite floats (or the single sanctioned None above); empty/degraded inputs map
onto neutral defaults rather than NaN.
"""

from __future__ import annotations

import logging
import math
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

from engine.config import config

logger = logging.getLogger(__name__)

#: Feature lookback windows (architecture §2.2).
VELOCITY_LOOKBACK_S = 60.0     # tick_velocity regression span
VOLATILITY_LOOKBACK_S = 120.0  # stdev-of-returns span

#: Top-N book levels counted as "top N" for depth imbalance.
TOP_N_LEVELS = 2


def _finite(value: Any) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and value == value and value not in (float("inf"),
                                                 float("-inf")))


def _clamp(value: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, value))


# ---------------------------------------------------------------------------
# individual feature computations
# ---------------------------------------------------------------------------

def compute_tick_velocity(ticks: Iterable[Tuple[float, float]],
                          now: float,
                          lookback_s: float = VELOCITY_LOOKBACK_S) -> float:
    """$/min slope of spot ticks inside ``(now − lookback_s, now]``.

    Ordinary least squares over ``(t, price)`` with t centered at *now* and
    expressed in minutes; 0.0 when fewer than two ticks exist in the span.
    Sign tracks the realized move direction (VAL-ENG-007).
    """
    pts = [(float(t), float(p)) for t, p in ticks or ()
           if now - lookback_s <= float(t) <= now]
    if len(pts) < 2:
        return 0.0
    xs = [(t - now) / 60.0 for t, _ in pts]      # minutes relative to now
    ys = [p for _, p in pts]
    n = float(len(pts))
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    sxx = sum((x - mean_x) ** 2 for x in xs)
    if sxx <= 0.0:
        return 0.0
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    return sxy / sxx                              # $ per minute


def compute_volatility_short(ticks: Iterable[Tuple[float, float]],
                             now: float,
                             lookback_s: float = VOLATILITY_LOOKBACK_S
                             ) -> float:
    """Stdev of ~1 s spot log returns over the last *lookback_s* seconds.

    Ticks are bucketed into consecutive 1 s cells within the span (last price
    per cell wins), then the population standard deviation of the log returns
    between adjacent cells is computed. 0.0 when fewer than three buckets.
    """
    pts = sorted((float(t), float(p)) for t, p in ticks or ()
                 if now - lookback_s <= float(t) <= now)
    if len(pts) < 3:
        return 0.0
    # bucket to integer seconds → uniform ~1 s return spacing
    buckets: Dict[int, float] = {}
    for t, p in pts:
        if p > 0:
            buckets[int(t)] = p                    # last print per second
    if len(buckets) < 3:
        return 0.0
    times = sorted(buckets)
    rets = [math_log_return(buckets[times[i]], buckets[times[i - 1]])
            for i in range(1, len(times))]
    if len(rets) < 2:
        return 0.0
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    vol = var ** 0.5
    return vol if _finite(vol) else 0.0


def math_log_return(new: float, old: float) -> float:
    """Log return old→new guarded against non-positive/identical prices."""
    import math as _math
    if new <= 0.0 or old <= 0.0:
        return 0.0
    try:
        lr = _math.log(new / old)
    except ValueError:
        return 0.0
    return lr if _finite(lr) else 0.0


def compute_book_depth_imbalance(state, up_token: str,
                                 top_n: int = TOP_N_LEVELS) -> float:
    """(bidDepth − askDepth)/(bidDepth + askDepth) over top-N levels.

    Reads the precomputed top-N depths mirrored into EngineState.books by the
    CLOB client (which already applies "N levels nearest the touch" on both
    sides). Falls back to recomputing from raw levels when totals are absent.
    Bounded to [−1, 1]; 0.0 for absent/empty books.
    """
    book = state.books_snapshot().get(str(up_token)) or {}

    bid_depth = book.get("bid_depth")
    ask_depth = book.get("ask_depth")
    if not (_finite(bid_depth) and _finite(ask_depth)):
        bids = book.get("bids") or []
        asks = book.get("asks") or []
        n = max(1, int(top_n))
        bid_depth = sum(lvl.get("size", 0.0) or 0.0 for lvl in bids[-n:])
        ask_depth = sum(lvl.get("size", 0.0) or 0.0 for lvl in asks[:n])

    bid_depth = float(bid_depth or 0.0)
    ask_depth = float(ask_depth or 0.0)
    total = bid_depth + ask_depth
    if total <= 0.0:
        return 0.0
    return _clamp((bid_depth - ask_depth) / total)


def compute_tape_flow(up_token: str,
                      current_book: Optional[Dict[str, Any]],
                      previous_book: Optional[Dict[str, Any]]) -> float:
    """Signed quote-churn pressure proxy between two book snapshots.

    Compares top-of-book depth totals: thickening bids vs asks reads as
    buy-side pressure (positive), thinning bids vs asks as sell-side. The
    delta is squashed through ``Δ/(|Δ|+k)`` so the output stays in (−1, 1)
    with a smooth neutral zone around zero churn.
    """
    def side_totals(book):
        if not isinstance(book, dict):
            return 0.0, 0.0
        bid = book.get("bid_depth")
        ask = book.get("ask_depth")
        if not (_finite(bid) and _finite(ask)):
            n = max(1, TOP_N_LEVELS)
            bids = book.get("bids") or []
            asks = book.get("asks") or []
            bid = sum(lvl.get("size", 0.0) or 0.0 for lvl in bids[-n:])
            ask = sum(lvl.get("size", 0.0) or 0.0 for lvl in asks[:n])
        return float(bid or 0.0), float(ask or 0.0)

    cb, ca = side_totals(current_book)
    pb, pa = side_totals(previous_book)
    delta_bid, delta_ask = cb - pb, ca - pa
    signed = delta_bid - delta_ask                # + when bid side gains share
    k = 50.0                                      # shares; soft saturation
    flow = signed / (abs(signed) + k)
    return _clamp(flow) if _finite(flow) else 0.0


def compute_spot_distance(spot: Optional[float],
                          strike: Optional[float]) -> Optional[float]:
    """(spot − strike)/strike; None when either input is unusable."""
    if not (_finite(spot) and _finite(strike)) or float(strike) == 0.0:
        return None
    return (float(spot) - float(strike)) / abs(float(strike))


def twap_ticks(ticks: Iterable[Tuple[float, float]],
               lookback_s: float,
               now: float) -> Optional[float]:
    """Mean price of ticks inside [now - lookback_s, now]; None when empty."""
    ref = float(now)
    cutoff = ref - float(lookback_s)
    prices = [float(p) for t, p in (ticks or ()) if cutoff <= float(t) <= ref]
    if not prices:
        return None
    return sum(prices) / len(prices)


def open_reference(ticks: Iterable[Tuple[float, float]],
                   window_start: float,
                   lookback_s: float = 60.0) -> Tuple[Optional[float], Optional[str]]:
    """Window-open print for null-strike (TWAP-vs-open) markets.

    Returns ``(price, source)`` where source is ``"open_twap_60s"`` when
    ``ENGINE_TWAP_BENCHMARK_MODE`` is enabled and pre-open ticks exist inside
    ``[window_start - lookback_s, window_start]``, else ``"first_tick"`` for
    the first cached tick at/after ``window_start`` or ``"pre_open"`` for the
    last tick before it. ``(None, None)`` when no usable tick exists.
    """
    ordered = sorted(((float(t), float(p)) for t, p in ticks or ()),
                     key=lambda tp: tp[0])
    if not ordered:
        return None, None
    if getattr(config, "ENGINE_TWAP_BENCHMARK_MODE", False):
        tw = twap_ticks(ordered, lookback_s, float(window_start))
        if tw is not None:
            return float(tw), "open_twap_60s"
    for t, p in ordered:
        if t >= float(window_start):
            return p, "first_tick"
    return ordered[-1][1], "pre_open"


def compute_inventory_imbalance(positions: Dict[Any, Dict[str, Any]],
                                window_id: str) -> float:
    """(Up notional − Down notional)/total notional for one window.

    Notional uses shares × avg_price_cents/100 when available (falls back to
    shares alone when a position lacks an average price). 0.0 when flat.
    """
    up_pos = positions.get(f"{window_id}|UP") or positions.get(("UP"))
    down_pos = positions.get(f"{window_id}|DOWN") or positions.get(("DOWN"))

    def notional(pos) -> float:
        if not pos:
            return 0.0
        shares = pos.get("shares", 0) or 0
        avg = pos.get("avg_price_cents")
        weight = (shares * float(avg) / 100.0
                  if _finite(avg) and float(avg) > 0 else float(shares))
        return max(0.0, float(shares)) * (weight / float(shares)) \
            if shares else 0.0

    up_n = notional(up_pos)
    down_n = notional(down_pos)
    total = up_n + down_n
    if total <= 0.0:
        return 0.0
    return _clamp((up_n - down_n) / total)


def compute_contract_set_windows(window: Dict[str, Any],
                                 all_windows: Dict[str, Dict[str, Any]],
                                 now: float) -> Tuple[float, int, list]:
    """Remaining seconds + concurrency census of currently-active windows.

    Returns ``(remaining_s, concurrent_total, concurrent_by_asset_tf)``
    where the third element is a sorted list of ``(asset, timeframe)`` pairs
    covering every window active at *now*.
    """
    remaining = max(0.0, float(window["window_end"]) - float(now))
    pairs = sorted({
        (rec.get("asset"), rec.get("timeframe"))
        for wid, rec in all_windows.items()
        if rec.get("status") in ("ACTIVE", "EXPIRING")
        and float(rec.get("window_start", 0))
        <= now < float(rec.get("window_end", 0))
    })
    return remaining, len(pairs), pairs


# ---------------------------------------------------------------------------
# per-window assembly + engine loop body
# ---------------------------------------------------------------------------

FEATURE_NAMES = (
    "tick_velocity",
    "contract_set_windows",
    "book_depth_imbalance",
    "tape_flow",
    "volatility_short",
    "spot_distance",
    "inventory_imbalance",
)

#: Model-facing scalar view of the composite feature (model.py consumes this).
MODEL_FEATURES = ("tick_velocity", "book_depth_imbalance", "tape_flow",
                  "volatility_short", "spot_distance", "inventory_imbalance")


def compute_features_for_window(window: Dict[str, Any], state, spot_feed,
                                now: float,
                                prev_books: Optional[Dict[str, Any]] = None,
                                books: Optional[Dict[str, Any]] = None,
                                registry: Optional[Dict[str, Any]] = None,
                                broker_positions: Optional[Dict[str, Any]] = None,
                                ) -> Dict[str, Any]:
    """All seven named feature values for one active window.

    Returns a dict keyed by :data:`FEATURE_NAMES`; every value is a finite
    float except ``spot_distance``, which is ``None`` for null-strike windows
    (with a one-time INFO tape event documenting the degradation).

    ``registry`` / ``broker_positions`` accept one per-tick shared snapshot
    so a tick over N windows costs one windows/broker copy instead of N
    (live registries hold ~2k windows; per-window deep copies stalled
    production ticks by seconds on slow CPUs).
    """
    wid = str(window.get("id"))
    asset = str(window.get("asset") or "").upper()
    strike = window.get("strike")

    history = spot_feed.history_snapshot(asset) if spot_feed else []
    spots = state.spots_snapshot() if state is not None else {}
    latest_spot = (spots.get(asset) or {}).get("price")

    velocity = compute_tick_velocity(history, now)
    volatility = compute_volatility_short(history, now)

    book_map = books if books is not None else (
        state.books_snapshot() if state is not None else {})
    prev_books = prev_books if prev_books is not None else {}
    up_tok = wid_up_token(window)
    cur_book = _fresh_book(book_map.get(up_tok), now)
    prev_book = prev_books.get(up_tok) if cur_book is not None else None
    imbalance = compute_book_depth_imbalance_from_book(cur_book)
    flow = compute_tape_flow(up_tok, cur_book, prev_book)

    spot_ref = latest_spot if _finite(latest_spot) else (
        history[-1][1] if history else None)
    twap_mode = bool(getattr(config, "ENGINE_TWAP_BENCHMARK_MODE", False))
    try:
        lookback_s = float(window.get("twap_lookback_seconds") or 60.0)
    except (TypeError, ValueError):
        lookback_s = 60.0
    # Null-strike (TWAP-vs-open) windows have no dollar strike: benchmark
    # against the window-open print — the same reference the settlement
    # worker resolves against — so the model sees what expiry pays on.
    # Prefer the persisted opening print when one was captured while the
    # window was live; it survives history eviction and restarts.
    benchmark = strike
    if benchmark is None:
        stored = window.get("open_ref")
        if stored is not None:
            try:
                benchmark = float(stored)
            except (TypeError, ValueError):
                benchmark = None
        if benchmark is None:
            try:
                start = float(window.get("window_start") or now)
            except (TypeError, ValueError):
                start = float(now)
            benchmark, src = open_reference(history, start, lookback_s=lookback_s)
            if benchmark is not None and state is not None:
                # One-time anchor: later ticks (model, settlement) reuse it
                # instead of re-deriving from an evicted history.
                try:
                    state.upsert_window({"id": wid, "open_ref": float(benchmark),
                                         "open_source": str(src),
                                         "updated_at": float(now)})
                except Exception:  # noqa: BLE001 — anchor is advisory only
                    pass
    if twap_mode and strike is None:
        micro_spot = twap_ticks(history, 5.0, float(now))
        eff_spot = micro_spot if _finite(micro_spot) else spot_ref
        try:
            end_ts = float(window.get("window_end") or now)
        except (TypeError, ValueError):
            end_ts = float(now)
        rem_s = max(0.0, end_ts - float(now))
        if _finite(eff_spot) and 0.0 <= rem_s < lookback_s and lookback_s > 0.0:
            locked_span = lookback_s - rem_s
            eval_ts = min(float(now), end_ts)
            locked_twap = (twap_ticks(history, locked_span, eval_ts)
                           if locked_span > 0.0 else None)
            if _finite(locked_twap):
                eff_spot = (
                    locked_span * float(locked_twap) + rem_s * float(eff_spot)
                ) / lookback_s
        distance = compute_spot_distance(eff_spot, benchmark)
        dz = max(
            0.0, float(getattr(config, "ENGINE_TWAP_BASIS_DEADZONE_BPS", 2.0))
        ) / 10000.0
        if distance is not None and dz > 0.0:
            distance = (
                math.copysign(max(0.0, abs(distance) - dz), distance)
                if abs(distance) > dz else 0.0
            )
    else:
        distance = compute_spot_distance(spot_ref, benchmark)
    if distance is None:
        _note_null_strike(state, window)

    if broker_positions is not None:
        positions = broker_positions
    elif state is not None:
        positions = state.broker_snapshot().get("positions") or {}
    else:
        positions = {}
    inventory = compute_inventory_imbalance(positions, wid)
    if registry is None and state is not None:
        registry = state.live_windows_snapshot()
    remaining, concurrent_total, concurrent_pairs = \
        compute_contract_set_windows(window, registry or {}, now)

    vec = {
        "tick_velocity": float(velocity),
        # composite: seconds left + concurrency census of the active set
        "contract_set_windows": {
            "remaining_s": float(remaining),
            "concurrent_total": int(concurrent_total),
            "concurrent_by_asset_tf": [
                {"asset": a, "timeframe": tf}
                for a, tf in concurrent_pairs],
        },
        "book_depth_imbalance": float(imbalance),
        "tape_flow": float(flow),
        "volatility_short": float(volatility),
        "spot_distance": (float(distance)
                          if distance is not None else None),
        "inventory_imbalance": float(inventory),
    }
    for name in FEATURE_NAMES:
        value = vec[name]
        if name == "contract_set_windows":
            continue
        if name == "spot_distance":
            continue                       # None allowed only for null strike
        assert _finite(value), f"feature {name} not finite: {value!r}"
    return vec


def wid_up_token(window: Dict[str, Any]) -> str:
    """The UP-side token id for a window record ('' when unknown)."""
    return str(window.get("up_token") or "")


def compute_book_depth_imbalance_from_book(book) -> float:
    """Depth imbalance straight from one parsed book snapshot (state-free)."""
    if not isinstance(book, dict):
        return 0.0
    bid = book.get("bid_depth")
    ask = book.get("ask_depth")
    if not (_finite(bid) and _finite(ask)):
        n = max(1, TOP_N_LEVELS)
        bids = book.get("bids") or []
        asks = book.get("asks") or []
        bid = sum(lvl.get("size", 0.0) or 0.0 for lvl in bids[-n:])
        ask = sum(lvl.get("size", 0.0) or 0.0 for lvl in asks[:n])
    total = float(bid or 0.0) + float(ask or 0.0)
    if total <= 0.0:
        return 0.0
    return _clamp((float(bid or 0.0) - float(ask or 0.0)) / total)


def reset_null_strike_notes_for_tests() -> None:
    """Clear the once-per-window degradation memo (test scaffolding only).

    The memo is module-level by design (one INFO per window id per process),
    so test modules that rebuild the same fixture window ids need this seam
    to observe the event again.
    """
    _NULL_STRIKE_NOTED.clear()


_NULL_STRIKE_NOTED: set = set()


def _note_null_strike(state, window: Dict[str, Any]) -> None:
    """Log the documented null-strike degradation once per window id."""
    wid = str(window.get("id"))
    if wid in _NULL_STRIKE_NOTED:
        return
    _NULL_STRIKE_NOTED.add(wid)
    if state is None or not hasattr(state, "tape"):
        return
    try:
        parts = str(wid).split("-")
        symbol = f"{parts[0].upper()}-{parts[2]}" if len(parts) >= 3 else wid
        state.tape.append({
            "kind": "INFO",
            "ts": time.time(),
            "symbol": symbol,
            "window_id": wid,
            "text": f"null strike on {wid}: spot_distance unavailable, "
                    f"directional edge degraded",
            "meta": {"feature": "spot_distance"},
        })
    except Exception:  # noqa: BLE001 — tape must never break features
        pass


class FeatureEngine:
    """Per-tick feature computation over every ACTIVE window in EngineState."""

    def __init__(self, state, spot_feed=None) -> None:
        self.state = state
        self.spot_feed = spot_feed
        self._prev_books: Dict[str, Any] = {}

    def compute_once(self, now: Optional[float] = None,
                     windows: Optional[Dict[str, Any]] = None) -> Dict[str, dict]:
        """Compute + publish feature vectors for all ACTIVE/EXPIRING windows.

        Returns ``{window_id: feature_vector}``. Published under the ``fair``
        section's ``features`` key so the model/API/UI read one structure.
        ``windows`` accepts one per-tick shared registry snapshot (see
        :func:`compute_features_for_window`); broker positions and prior
        fair blocks are likewise snapshotted once per call, not per window.
        """
        ref = time.time() if now is None else float(now)
        out: Dict[str, dict] = {}
        books_now = self.state.books_snapshot()
        if windows is None:
            windows = self.state.live_windows_snapshot()
        broker_positions = (self.state.broker_positions_snapshot())
        live_ids = [wid for wid, w in windows.items()
                    if isinstance(w, dict)
                    and w.get("status") in ("ACTIVE", "EXPIRING")]
        prior_fairs = self.state.fair_blocks(live_ids)
        for wid, window in sorted(windows.items()):
            if window.get("status") not in ("ACTIVE", "EXPIRING"):
                continue
            try:
                vec = compute_features_for_window(
                    window, self.state, self.spot_feed, now=ref,
                    prev_books=self._prev_books, books=books_now,
                    registry=windows, broker_positions=broker_positions)
            except Exception as exc:  # noqa: BLE001 — one bad window ≠ dead tick
                logger.warning("features failed for %s: %s", wid, exc)
                continue
            block = dict(prior_fairs.get(wid) or {})
            block.update({
                "window_id": wid,
                "ts": ref,
                "features": vec,
            })
            self.state.set_fair(wid, block)
            out[wid] = vec
        # remember this cycle's fresh top-of-book for next tick's tape_flow proxy
        self._prev_books = {
            tok: dict(book) for tok, book in books_now.items()
            if _fresh_book(book, ref) is not None}
        return out


def _fresh_book(book: Any, now: float) -> Optional[Dict[str, Any]]:
    """Return *book* only if its received_ts is within ENGINE_BOOK_MAX_AGE_S."""
    if not isinstance(book, dict):
        return None
    rec_ts = book.get("received_ts")
    if rec_ts is None:
        return book
    try:
        age = float(now) - float(rec_ts)
    except (TypeError, ValueError, OverflowError):
        return None
    max_age = float(getattr(config, "ENGINE_BOOK_MAX_AGE_S", 2.0))
    if not math.isfinite(age) or age < -1.0 or age > max_age:
        return None
    return book
