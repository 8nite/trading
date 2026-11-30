"""In-process engine wiring for the Flask app (feature app-engine-wiring).

Architecture §2.3: background threads are started by the *app process*, never
by Werkzeug reloader children — api.py therefore boots with
``use_reloader=False`` and calls :func:`ensure_started` exactly once.

This module is the seam between the pure-Python ``engine`` package and the
Flask process. It stays framework-free (no flask imports, enforced by test)
so the headless CLI can reuse it later:

* :class:`EngineRuntime` owns one of each worker per process — SpotPoller,
  ShortWindowSource poller (the MarketPoller/ShortWindowSource worker),
  StrategyLoop, SettlementWorker, the Broadcaster and a single coalescing
  PersistenceWriter — all daemon threads guarded by a single start flag so
  a double call cannot duplicate engines.
* Persistence is asynchronous (VAL-ENG-022 round 2): engine loops only mark
  the writer dirty; ledger/windows/tape/equity flushes and periodic idle WAL
  checkpointing run on the persistence-writer thread. ``stop()`` performs a
  final synchronous durable flush before shutdown.
* Boot recovery goes through :func:`engine.storage.boot_recovery` so app and
  ``python -m engine.cli --once`` share one DB truth: positions/cash/open
  orders/deposits come from the ``engine_*`` tables, deposits stay idempotent
  per database (VAL-ENG-019).
* Discovered windows are mirrored from EngineState into ``engine_windows``
  every tick (merge-on-write upserts), so sqlite shows fresh rows while the
  app runs; on boot the runtime loads non-SETTLED rows back into state and
  re-freezes settled verdicts so API responses agree with storage.
* :meth:`EngineRuntime.snapshot` builds the pinned consolidated payload
  (windows/spots/fair_values/broker/risk/latency) that the streaming-API
  feature exposes at ``/api/engine/state``, plus :meth:`EngineRuntime.health`
  for the ``/api/engine/health`` probe.

Degradation contract: every stage failure logs + records an INFO tape event
and keeps polling — a dead feed must never take the web process down.

Latency span (VAL-ENG-022 honesty contract)
-------------------------------------------
The recorded tick span covers OUR decision pipeline only: it starts
immediately before feature/model computation in :meth:`EngineRuntime.
_tick_once` and stops after the last strategy/risk decision is emitted and
matched. Market-data poller network I/O (spot ticks, gamma discovery, CLOB
book refresh) runs in its own poller threads outside the timed span, and
persistence runs on the coalescing writer thread OUTSIDE the span. The
number is therefore an honest measure of the engine's decision latency — it
fabricates nothing and hides nothing of our own work; external API latency
is not part of a decision-latency metric by definition (see
:meth:`EngineRuntime._tick_once`, the same boundaries as ``engine/cli.py``).
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Mapping
from math import isfinite
from typing import Any, Callable, Dict, List, Optional

from engine.config import config
from engine.state import get_state

logger = logging.getLogger(__name__)

#: StrategyLoop cadence (§2.3: ~1 s base tick).
DEFAULT_TICK_S = max(0.05, config.ENGINE_TICK_MS / 1000.0)


#: Chart bucket cap: 5 s buckets → ~40 min of reference-spot candles.
CHART_BUCKETS = 480

#: Recent-fill tail carried on the consolidated snapshot (chart markers).
FILL_TAIL = 40


def _chart_buckets(history, bucket_s: float = 5.0) -> List[Dict[str, Any]]:
    """Aggregate ``(ts, price)`` spot ticks into bounded OHLC buckets.

    Bucket epoch is aligned to ``ts // bucket_s`` so consecutive snapshots
    produce identical buckets for identical inputs (stable across polls).
    The newest :data:`CHART_BUCKETS` rows are kept; each row carries
    ``{t, o, h, l, c}`` (bucket start ts + open/high/low/close price).
    """
    if not history:
        return []
    try:
        span = float(bucket_s)
        rows: Dict[int, List[float]] = {}
        for tick in history:
            try:
                ts, price = float(tick[0]), float(tick[1])
            except (TypeError, ValueError, IndexError):
                continue                      # malformed tick → skip
            if not (ts > 0 and price > 0 and isfinite(ts) and isfinite(price)):
                continue
            key = int(ts // span)
            slot = rows.get(key)
            if slot is None:
                rows[key] = [price, price, price, price]
            else:
                if price > slot[1]:
                    slot[1] = price
                if price < slot[2]:
                    slot[2] = price
                slot[3] = price               # ticks arrive time-ordered
    except TypeError:                          # non-subscriptable history item
        return []
    out: List[Dict[str, Any]] = []
    for key in sorted(rows.keys())[-CHART_BUCKETS:]:
        o, h, l, c = rows[key]
        out.append({"t": float(key) * span,
                    "o": round(o, 2), "h": round(h, 2),
                    "l": round(l, 2), "c": round(c, 2)})
    return out


# ---------------------------------------------------------------------------
# Broadcaster — consolidated 1 Hz ticks + event-driven emissions (§2.3)
# ---------------------------------------------------------------------------

#: Tape kinds that additionally fan out to a dedicated socket event.
_FILL_KINDS = frozenset({"FILL", "MINT_SET"})
_LIFECYCLE_FROM = {"CREATED", "ACTIVE", "EXPIRING", "SETTLED"}


class Broadcaster:
    """Fan-out hub between engine state/tape and streaming subscribers.

    The streaming-API feature subscribes its Socket.IO emitter here; tests and
    the fallback path subscribe plain callbacks. Emissions:

    * ``state_tick``      — consolidated snapshot every ~1 s;
    * ``tape_event``      — each new tape entry (newest-first batch order);
    * ``fill_event``      — FILL / MINT_SET tape entries;
    * ``lifecycle_event`` — window status transitions seen between polls.
    """

    def __init__(self, interval_s: float = 1.0, state=None,
                 tape=None) -> None:
        self.interval_s = float(interval_s)
        self.state = state if state is not None else get_state()
        self.tape = tape
        self._subs: List[Callable[[str, Dict[str, Any]], None]] = []
        self._sub_lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_tape_id = 0
        self._last_statuses: Dict[str, str] = {}

    # -- subscription --------------------------------------------------------

    def subscribe(self, fn: Callable[[str, Dict[str, Any]], None]) -> None:
        with self._sub_lock:
            self._subs.append(fn)

    def _emit(self, name: str, payload: Dict[str, Any]) -> None:
        with self._sub_lock:
            subs = list(self._subs)
        for fn in subs:
            try:
                fn(name, payload)
            except Exception:            # noqa: BLE001 — one bad sink dies alone
                logger.exception("broadcaster subscriber failed")

    # -- lifecycle -----------------------------------------------------------

    @property
    def alive(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run,
                                        name="engine-broadcaster",
                                        daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_event.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)

    def _run(self) -> None:
        next_tick = time.monotonic()
        while not self._stop_event.is_set():
            started = time.monotonic()
            try:
                self.emit_events_once()
                if started >= next_tick:
                    self.emit_state_tick()
                    while next_tick <= started:
                        next_tick += self.interval_s
            except Exception as exc:     # noqa: BLE001 — broadcaster never dies
                logger.exception("broadcaster cycle failed: %s", exc)
            elapsed = time.monotonic() - started
            delay = max(0.01, min(0.25, self.interval_s - elapsed))
            self._stop_event.wait(delay)

    # -- emissions -------------------------------------------------------------

    def emit_state_tick(self, payload: Optional[Dict[str, Any]] = None) -> None:
        """One consolidated snapshot emission (~1 Hz contract)."""
        body = dict(payload or build_state_payload(state=self.state))
        body["ts"] = time.time()
        self._emit("state_tick", body)

    def emit_events_once(self) -> int:
        """Drain new tape entries + detect window transitions once."""
        emitted = 0
        tape = self.tape
        if tape is None:
            from engine.tape import TapeLog
            tape = TapeLog()                       # shared process-wide buffer
        events = tape.snapshot(limit=50)
        newest = events[-1]["id"] if events else self._last_tape_id
        fresh = [e for e in events if e["id"] > self._last_tape_id]
        for ev in reversed(fresh):                 # oldest first, append-only
            self._emit("tape_event", ev)
            if ev.get("kind") in _FILL_KINDS:
                self._emit("fill_event", ev)
            emitted += 1
        self._last_tape_id = max(self._last_tape_id, newest)

        windows = self.state.window_statuses()
        for wid in sorted(windows):
            status = windows[wid]
            prev = self._last_statuses.get(wid)
            if prev is not None and prev != status \
                    and status in _LIFECYCLE_FROM and prev in _LIFECYCLE_FROM:
                rec = self.state.window_copy(wid)
                self._emit("lifecycle_event", {
                    "window_id": wid,
                    "asset": rec.get("asset"),
                    "timeframe": rec.get("timeframe"),
                    "from": prev,
                    "to": status,
                    "settled_outcome": rec.get("settled_outcome"),
                    "ts": time.time(),
                })
            self._last_statuses[wid] = status
        return emitted


# ---------------------------------------------------------------------------
# PersistenceWriter — single coalescing DB flush thread (VAL-ENG-022 round 2)
# ---------------------------------------------------------------------------

class PersistenceWriter:
    """Owns ALL periodic persistence for the runtime, off the strategy tick.

    Round-1 user testing measured ~44 s/tick because every strategy tick
    ended with a synchronous sqlite flush (broker snapshot + tape mirror +
    equity append + window upserts) that contended with the settlement
    loop's own flushes and api.py readers. This worker drains a small
    work-queue at its own cadence instead:

    * ledger/windows/tape/equity flushes are *requests* enqueued by the
      engine loops and coalesced here (one flush covers all pending marks);
    * an idle sweep runs :meth:`EngineRepository.maybe_checkpoint` so the
      WAL stays bounded on a continuously-writing app (12.4 GB incident);
    * ``flush_now()`` gives the shutdown path a durable barrier.

    A failure in any write is logged and retried on the next drain — the
    queue never grows unboundedly because requests are boolean marks.
    """

    def __init__(self, repo, runtime_fn=None, interval_s: float = 0.5) -> None:
        self.repo = repo
        self._runtime_fn = runtime_fn or (lambda: get_runtime(create=False))
        self.interval_s = max(0.1, float(interval_s))
        self._lock = threading.Lock()
        self._need_ledger = False
        self._need_windows = False
        self._need_mirror = False
        self._last_prune = 0.0
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.flush_count = 0
        self.last_error: Optional[str] = None

    # -- producer API (engine loops call these; they never touch sqlite) -----

    def mark_dirty(self, ledger: bool = True, windows: bool = True,
                   mirror: bool = False) -> None:
        """Flag data as needing a flush (coalesces repeated marks)."""
        with self._lock:
            if ledger:
                self._need_ledger = True
            if windows:
                self._need_windows = True
            if mirror:
                self._need_mirror = True

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run,
                                        name="persistence-writer",
                                        daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread.is_alive():
            thread.join(timeout=self.interval_s + 2.0)

    @property
    def alive(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    # -- worker ---------------------------------------------------------------

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.drain()
                self._maybe_checkpoint()
            except Exception as exc:     # noqa: BLE001 — writer never dies
                self.last_error = f"{type(exc).__name__}: {exc}"
                logger.exception("persistence writer cycle failed: %s", exc)
            self._stop_event.wait(self.interval_s)

    def _maybe_checkpoint(self) -> None:
        try:
            self.repo.maybe_checkpoint()
        except Exception as exc:         # noqa: BLE001 — hygiene, never fatal
            logger.debug("wal checkpoint skipped: %s", exc)

    def drain(self) -> int:
        """Run one flush pass over everything marked dirty; returns passes."""
        with self._lock:
            need_ledger, self._need_ledger = self._need_ledger, False
            need_windows, self._need_windows = self._need_windows, False
            need_mirror, self._need_mirror = self._need_mirror, False
        if not (need_ledger or need_windows or need_mirror):
            return 0
        runtime = self._runtime_fn()
        broker = getattr(runtime, "broker", None) if runtime else None
        try:
            if need_ledger and broker is not None:
                self.repo.save_broker_snapshot(broker)
                from engine.tape import TapeLog
                self.repo.mirror_tape(TapeLog())
                self.repo.append_equity(time.time(), float(broker.equity))
            if need_windows and runtime is not None:
                runtime.mirror_windows_to_storage()
            if need_mirror or need_ledger:
                from engine.mirror import drain_mirror_queue
                drain_mirror_queue(self.repo)
            self.flush_count += 1
            self._prune_settled_memory()
        except Exception as exc:         # noqa: BLE001 — retry next drain
            self.last_error = f"{type(exc).__name__}: {exc}"
            logger.exception("persistence drain failed: %s", exc)
            raise
        return 1

    #: Fair blocks older than this are terminal-review data, not tick
    #: input (terminal charts keep ~2h of post-expiry history).
    FAIR_MAX_AGE_S = 7200.0

    #: SETTLED window rows older than this leave the in-memory registries
    #: (terminal matrix shows 24 recent settlements; storage keeps the
    #: full durable record). Bounds the per-broadcast/per-scan copies.
    WINDOW_RETENTION_S = 172800.0

    def _prune_settled_memory(self) -> None:
        """Post-flush memory hygiene (≤1/min, never fatal).

        Runs only after a successful flush, so every pruned row is
        already durable: terminal broker orders on settled windows leave
        memory (storage serves /orders), the fills tail is capped, and
        fair blocks for long-expired windows are dropped. This bounds
        the per-tick/per-second deep copies that drove ticks to ~50s.
        """
        now = time.time()
        with self._lock:
            if now - self._last_prune < 60.0:
                return
            self._last_prune = now
        try:
            runtime = self._runtime_fn()
            broker = getattr(runtime, "broker", None) if runtime else None
            if broker is not None:
                broker.prune_settled_memory()
            state = getattr(runtime, "state", None) if runtime else None
            if state is not None:
                state.prune_fair(self.FAIR_MAX_AGE_S, now)
                state.prune_windows(self.WINDOW_RETENTION_S, now)
            shortwindow = getattr(runtime, "shortwindow", None) \
                if runtime else None
            if shortwindow is not None:
                shortwindow.prune_settled(self.WINDOW_RETENTION_S, now)
            if hasattr(self.repo, "prune_historical_telemetry"):
                self.repo.prune_historical_telemetry()
        except Exception:  # noqa: BLE001 — hygiene never breaks the writer
            logger.debug("settled-memory prune skipped", exc_info=True)


# ---------------------------------------------------------------------------
# snapshot builders — pinned shapes for the REST surface
# ---------------------------------------------------------------------------

def _lane_key(window_id: Any, rec: Dict[str, Any]) -> str:
    """Execution-ribbon lane key ``ASSET-TF`` (e.g. ``BTC-5M``).

    Prefers the window record's own asset/timeframe; falls back to parsing
    the slug id (``btc-updown-5m-<epoch>``); unknown ids land on ``?``.
    """
    asset = str(rec.get("asset") or "").upper()
    tf = str(rec.get("timeframe") or "").upper()
    if not asset or not tf:
        parts = str(window_id or "").split("-")
        if len(parts) >= 3:
            asset = asset or parts[0].upper()
            tf = tf or parts[2].upper()
    if not asset:
        asset = "?"
    if not tf:
        tf = "?"
    return f"{asset}-{tf}"


def _window_api_record(rec: Dict[str, Any],
                       books: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    out = {
        "id": rec.get("id"),
        "asset": rec.get("asset"),
        "timeframe": rec.get("timeframe"),
        "window_start": rec.get("window_start"),
        "window_end": rec.get("window_end"),
        "strike": rec.get("strike"),
        "status": rec.get("status"),
        "up_token": rec.get("up_token"),
        "down_token": rec.get("down_token"),
        "question": rec.get("question"),
        "settled_outcome": rec.get("settled_outcome"),
    }
    book_up = rec.get("best_bid_cents")
    if book_up is not None:
        out["best_bid_cents"] = rec.get("best_bid_cents")
        out["best_ask_cents"] = rec.get("best_ask_cents")
    # live book sizes at the touch + the DOWN token's quotes for the order
    # ladder and edge matrix (VAL-UI-013 / VAL-UI-017): attached only when
    # the book poller has seen this window's tokens.
    if books is not None:
        up_token = rec.get("up_token")
        down_token = rec.get("down_token")
        book = books.get(up_token) if up_token else None
        down_book = books.get(down_token) if down_token else None
        if book:
            bids = book.get("bids") or []
            asks = book.get("asks") or []
            if isinstance(bids, list) and bids:
                top = bids[-1] if isinstance(bids[-1], dict) else None
                if top and top.get("size") is not None:
                    out["best_bid_size"] = int(top.get("size") or 0)
            if isinstance(asks, list) and asks:
                top = asks[0] if isinstance(asks[0], dict) else None
                if top and top.get("size") is not None:
                    out["best_ask_size"] = int(top.get("size") or 0)
        if down_book:
            dbid, dask = down_book.get("best_bid"), down_book.get("best_ask")
            if dbid is not None:
                out["down_best_bid_cents"] = int(dbid)
            if dask is not None:
                out["down_best_ask_cents"] = int(dask)
    return out


def build_state_payload(state=None,
                        spot_feed: Optional[Any] = None) -> Dict[str, Any]:
    """Consolidated snapshot in the pinned /api/engine/state shape."""
    state = state if state is not None else get_state()

    spots: Dict[str, Any] = {}
    live = {}
    if spot_feed is not None:
        try:
            live = spot_feed.snapshot() or {}
        except Exception:                    # noqa: BLE001 — degraded feed
            live = {}
    for asset, snap in sorted(live.items()):
        entry = dict(snap)
        entry.setdefault("price", None)
        spots[asset] = entry
    for asset, cached in state.spots_snapshot().items():
        entry = dict(cached)
        if asset in spots:
            continue                          # live snapshot wins when present
        entry["stale"] = True                 # no live feed → mark stale
        spots[asset] = entry
    for asset in ("BTC", "ETH"):
        spots.setdefault(asset, {"price": None, "ts": 0.0, "stale": True})

    fair_out: Dict[str, Any] = {}
    for wid, blk in state.fair_snapshot().items():
        vec = blk.get("features") or {}
        fair_out[wid] = {
            "p_up": blk.get("p_up"),
            "confidence": blk.get("confidence"),
            "contributions": blk.get("contributions") or {},
            "features": {k: vec[k] for k in (
                "tick_velocity", "contract_set_windows",
                "book_depth_imbalance", "tape_flow", "volatility_short",
                "spot_distance", "inventory_imbalance") if k in vec},
        }
    broker = state.broker_snapshot()
    risk = state.risk_snapshot()
    latency = state.latency_snapshot()

    # 5 s OHLC buckets of the reference spot feed for the terminal
    # candlestick chart (VAL-UI-012). Bounded to CHART_BUCKETS rows so the
    # consolidated snapshot payload stays small; empty until the feed has
    # recorded ticks.
    if spot_feed is not None:
        try:
            history = spot_feed.history_snapshot("BTC") or []
        except Exception:                     # noqa: BLE001 — degraded feed
            history = []
        chart_rows = _chart_buckets(history, bucket_s=5.0)
        btc_entry = spots.get("BTC")
        if isinstance(btc_entry, dict):
            btc_entry["chart"] = chart_rows

    windows = [_window_api_record(rec, books=state.books_snapshot())
               for rec in state.windows_snapshot().values()]

    # open orders for the ladder + execution-ribbon in-flight counts
    # (VAL-CROSS-113). Additive field; consumers of the pinned shape are
    # unaffected.
    open_orders = [dict(o) for o in (broker.get("open_orders") or [])]

    # recent fills (bounded tail) — the chart overlays these as markers
    # (VAL-UI-012) and cross-checks read them for fill counts.
    fills_all = broker.get("fills") or []
    recent_fills = [dict(f) for f in fills_all[-FILL_TAIL:]]

    return {
        "windows": windows,
        "spots": spots,
        "fair_values": fair_out,
        "open_orders": open_orders,
        "recent_fills": recent_fills,
        "broker": {
            "deposited": round(float(broker.get("deposited", 0.0)), 6),
            "cash": round(float(broker.get("cash", 0.0)), 6),
            "realized_pnl": round(float(broker.get("realized_pnl", 0.0)), 6),
            "unrealized_pnl": round(
                float(broker.get("unrealized_pnl", 0.0)), 6),
            "equity": round(float(broker.get("equity", 0.0)), 6),
        },
        "risk": {
            "drawdown_index": float(risk.get("drawdown_index", 0.0)),
            "gross_exposure_usd": float(risk.get("gross_exposure_usd", 0.0)),
            "residual_pct": float(risk.get("residual_pct", 0.0)),
            "up_pct": float(risk.get("up_pct", 0.0)),
            "down_pct": float(risk.get("down_pct", 0.0)),
            "matched_pct": float(risk.get("matched_pct", 0.0)),
            "wins": int(risk.get("wins", 0)),
            "losses": int(risk.get("losses", 0)),
        },
        "latency": {
            "median_ms": float(latency.get("median_ms", 0.0)),
            "p95_ms": float(latency.get("p95_ms", 0.0)),
        },
    }


# ---------------------------------------------------------------------------
# EngineRuntime — one engine per process
# ---------------------------------------------------------------------------

class EngineRuntime:
    """Owns every engine worker thread; starts them exactly once."""

    def __init__(self,
                 state=None,
                 tick_seconds: float = DEFAULT_TICK_S,
                 deposit_key: str = "engine-app-boot",
                 enable_strategy: bool = True,
                 enable_features: bool = True,
                 broadcaster: Optional[Broadcaster] = None) -> None:
        self.state = state if state is not None else get_state()
        self.tick_seconds = max(0.05, float(tick_seconds))
        self._deposit_key = str(deposit_key)
        self.enable_strategy = bool(enable_strategy)
        self.enable_features = bool(enable_features)

        self.started_at: Optional[float] = None
        self._start_lock = threading.Lock()
        self._started = False
        self._stopped = threading.Event()
        self._threads: List[threading.Thread] = []
        self._latency_samples = 0
        self._last_tick_error: Optional[str] = None
        # Per-stage breakdown of the most recent strategy tick (ms) for
        # production triage of slow ticks; exposed via health().
        self._stage_ms: Dict[str, float] = {}
        self._last_window_mirror = 0.0
        # single-owner ledger discipline (VAL-ENG-020 round-2): the runtime
        # holds the advisory DB ownership for its whole lifetime; a second
        # engine process (engine.cli --once) then refuses write mode and
        # degrades to a read-only summary instead of folding/reverting the
        # shared ledger. Released in stop().
        self.owner_guard = None

        # collaborators (constructed eagerly so seams are swappable pre-start)
        from polymarket_fetcher.spotfeed import SpotFeed
        from polymarket_fetcher.shortwindow import ShortWindowSource
        from polymarket_fetcher.clobclient import ClobClient
        from engine.execution import PaperBroker
        from engine.storage import EngineRepository

        self.repo = EngineRepository(config.ENGINE_DB_PATH)
        # Boot-only durable load; no advisor thread and no tick-time SQLite.
        from engine.advisor import AdvisorSource
        self.advisor_source = AdvisorSource(self.repo)
        self.spot_feed = SpotFeed(state=self.state)
        # Discovery is cheap but pointless at 2 s: windows live 5–15 min,
        # so 12 s probes cut gamma/CPU/proxy traffic ~6x. The final-30 s
        # fast poll (0.5 s) still covers rollover responsiveness.
        self.shortwindow = ShortWindowSource(
            state=self.state,
            poll_interval=(2.0 if self.tick_seconds < 0.5 else 12.0))
        self.clob_client = ClobClient(state=self.state)
        self.broadcaster = broadcaster or Broadcaster(
            # 5 s socket ticks (was 1 s): each tick deep-copies +
            # serializes the full window/fair history (~6 MB); event-driven
            # tape/fill/lifecycle emissions already cover live updates.
            interval_s=5.0, state=self.state)
        # single coalescing persistence worker (VAL-ENG-022 round 2): the
        # strategy tick only marks dirty flags; sqlite work happens here.
        from engine.appwiring import PersistenceWriter as _PW  # local alias
        self._writer = PersistenceWriter(
            self.repo, runtime_fn=lambda: self)
        self.broker: Optional[PaperBroker] = None   # set by boot_recovery()
        # Gate 2 shadow log: every paper TAKER/TRIM/HEDGE submit is
        # mirrored here (ring) + durable SHADOW tape events. Attached to
        # the recovered broker in _boot_recovery; read via the debug-only
        # GET /api/engine/debug/shadow endpoint.
        from engine.live_exec import LiveExecutor
        self.live_executor = LiveExecutor()
        # Live Polygon execution-cost feed (paper fills pay real gas).
        from engine.gas import GasOracle
        self.gas_oracle = GasOracle(
            state=self.state, interval_s=config.ENGINE_GAS_POLL_S,
            gas_per_order=config.ENGINE_GAS_PER_ORDER,
            fallback_usd=config.ENGINE_GAS_FALLBACK_USD)
        self.strategy_engine = None
        self.risk_manager = None
        self.settlement_worker = None
        # lifetime W/L counters seeded from persisted SETTLE evidence at
        # boot (terminal-ui milestone); refreshed after each settlement.
        self._persisted_wins = 0
        self._persisted_losses = 0
        # SETTLED window ids already mirrored to storage (immutable verdicts
        # are written once, then skipped — see _mirror_windows_to_storage).
        self._mirrored_settled_ids: set = set()

    # -- lifecycle -----------------------------------------------------------

    @property
    def is_running(self) -> bool:
        return self._started and not self._stopped.is_set()

    started = is_running  # alias (bool-like attribute access)

    def start(self) -> bool:
        """Start all workers exactly once; returns True (idempotent).

        Raises :class:`engine.ownership.OwnershipError` when a live foreign
        engine process already owns the ledger DB — the app must never boot
        as a second writer (single-owner discipline, VAL-ENG-020 round 2).
        """
        with self._start_lock:
            if self._started:
                return True
            # claim ownership BEFORE any engine write path runs (boot repair
            # included): a refused claim leaves the DB completely untouched.
            from engine import ownership as _ow
            if not _ow.disabled():
                self.owner_guard = _ow.acquire_ownership(
                    component="app", db_path=self.repo.db_path)
                self.owner_guard.start_heartbeat()
            try:
                self._boot_recovery()
            except Exception as exc:         # noqa: BLE001 — degraded boot
                logger.exception("engine boot recovery failed: %s", exc)
                self._info(f"engine boot recovery degraded: "
                           f"{type(exc).__name__}: {exc}")
            self._spawn(self._strategy_loop, name="strategy-loop")
            self._spawn(self._settlement_loop, name="settlement-driver")
            self._spawn(self._book_poll_loop, name="book-poller")
            self.spot_feed.start()           # name: spot-poller
            self.shortwindow.start()         # name: shortwindow-poller
            self._settlement_lazy_guard()
            self.settlement_worker.start()   # name: settlement-worker
            self.broadcaster.start()         # name: engine-broadcaster
            self.gas_oracle.start()          # name: engine-gas-oracle
            self._writer.start()             # name: persistence-writer
            self.started_at = time.time()
            self._started = True
            self._stopped.clear()
            logger.info("engine runtime started (tick=%.2fs)",
                        self.tick_seconds)
            return True

    def stop(self) -> None:
        """Graceful shutdown: final persistence flush, then join threads.

        The last tick's ledger/window writes are flushed synchronously here
        so a clean stop never loses state that a SIGKILL reboot would have
        recovered anyway (restart-safe by storage, §3.4).
        """
        if not self._started:
            return
        self._stopped.set()
        for worker in (self.spot_feed, self.shortwindow,
                       self.settlement_worker, self.broadcaster,
                       self.gas_oracle):
            try:
                worker.stop()
            except Exception:                # noqa: BLE001 — best-effort stop
                logger.exception("worker stop failed")
        for thread in self._threads:
            thread.join(timeout=2.0)
        self._threads.clear()
        # final durability barrier: ledger + windows + tape + equity
        try:
            if self.broker is not None:
                self.repo.save_broker_snapshot(self.broker)
                self.repo.mirror_tape(self._shared_tape())
                self.repo.append_equity(time.time(),
                                        float(self.broker.equity))
            self.mirror_windows_to_storage()
            from engine.mirror import drain_mirror_queue
            drain_mirror_queue(self.repo)
            # one last checkpoint so the WAL never outlives a clean stop
            self.repo.maybe_checkpoint()
        except Exception as exc:             # noqa: BLE001 — best-effort
            logger.exception("final persistence flush failed: %s", exc)
        finally:
            self._writer.stop()              # stop AFTER the final sync flush
            # release the advisory ownership AFTER the final flush: from here
            # on the DB is free for the next engine process (restart safety).
            try:
                from engine import ownership as _ow
                _ow.release_ownership(self.owner_guard)
            except Exception:                # noqa: BLE001 — best-effort
                logger.exception("ownership release failed")
            finally:
                self.owner_guard = None
        self._started = False

    @staticmethod
    def _shared_tape():
        """The ONE process-wide tape consumed by repo.mirror_tape.

        Broker, SettlementWorker, RiskManager and StrategyEngine all append
        to this shared stream (round-1 tape-mirror fix), so a single mirror
        pass persists the whole engine audit trail into engine_tape.
        """
        from engine.tape import TapeLog
        return TapeLog()

    def _spawn(self, target: Callable[[], None], name: str) -> None:
        thread = threading.Thread(target=target, name=name, daemon=True)
        thread.start()
        self._threads.append(thread)

    def thread_status(self) -> List[Dict[str, Any]]:
        """Roster of managed threads with liveness (health/debug surface)."""
        roster = [{"name": t.name, "alive": t.is_alive()}
                  for t in self._threads]
        for label, worker in (("spot-poller", self.spot_feed),
                              ("shortwindow-poller", self.shortwindow),
                              ("settlement-worker", self.settlement_worker),
                              ("engine-broadcaster", self.broadcaster),
                              ("persistence-writer", self._writer)):
            if worker is not None and hasattr(worker, "is_alive"):
                roster.append({"name": label, "alive": worker.is_alive()})
            elif worker is not None:
                roster.append({"name": label, "alive": worker.alive})
        return roster

    def pollers_health(self) -> Dict[str, Dict[str, Any]]:
        """Debug-seam state per poller target (spot|gamma|clob).

        ``killed``  — parked by POST /api/engine/debug/kill-poller;
        ``alive``   — worker thread liveness (False while killed).
        """
        spot = self.spot_feed
        gamma = self.shortwindow
        clob = self.clob_client
        return {
            "spot": {"killed": bool(getattr(spot, "loop_killed", False)),
                     "alive": bool(spot.is_alive()),
                     "stale_btc": bool(spot.is_stale("BTC")),
                     "stale_eth": bool(spot.is_stale("ETH"))},
            "gamma": {"killed": bool(getattr(gamma, "loop_killed", False)),
                      "alive": bool(gamma.is_alive())},
            "clob": {"killed": bool(getattr(clob, "loop_killed", False)),
                     "alive": True},       # fetch-only client; no own thread
        }

    # -- boot recovery ---------------------------------------------------------

    def _boot_recovery(self) -> None:
        """Rebuild ledger from engine_* tables + restore window registry.

        One DB truth shared with the CLI: cash/positions/open orders come off
        disk, the lifetime deposit is keyed once per database, SETTLED rows
        re-enter state as terminal verdicts, and non-SETTLED rows are
        re-registered with the discovery source (which recomputes stale
        CREATED/ACTIVE/EXPIRING statuses against wall time).
        """
        from engine.storage import boot_recovery

        recovered = boot_recovery(deposit_key=self._deposit_key)
        self.broker = recovered["broker"]
        self.broker.live_executor = self.live_executor
        self.broker.publish(self.state)

        # Seed lifetime W/L telemetry from persisted SETTLE evidence so the
        # wallet win-rate survives restarts (terminal-ui milestone). The
        # seed also flips RiskManager into counter-owner mode, keeping its
        # periodic publish() from resetting the values to zero.
        self._persisted_wins = int(recovered.get("wins", 0))
        self._persisted_losses = int(recovered.get("losses", 0))
        self.state.risk_update(wins=self._persisted_wins,
                               losses=self._persisted_losses)

        stored = self.repo.load_open_windows()
        for row in stored:
            rec = dict(row)
            wid = str(rec.pop("id"))
            rec["id"] = wid
            self.state.upsert_window(rec)
            self.shortwindow.restore_window(rec)
        restored_settled = 0
        for row in self.repo.query(
                "SELECT * FROM engine_windows WHERE status='SETTLED'"):
            rec = dict(row)
            # Retention gate: ancient settled rows stay durable in storage
            # but never re-enter the live registries (or every restart
            # regrows the 14k-row copies this diet removes).
            try:
                end = float(rec.get("window_end") or 0)
            except (TypeError, ValueError):
                end = 0.0
            if end and end < time.time() - PersistenceWriter.WINDOW_RETENTION_S:
                continue
            self.state.upsert_window(rec)
            restored_settled += 1
            self.shortwindow.restore_window(rec)
        logger.info("boot recovery: %d open + %d settled windows restored "
                    "(retention-gated)",
                    len(stored), restored_settled)

    def _settlement_lazy_guard(self) -> None:
        """Build the SettlementWorker once, wired to THIS registry/feed/broker.

        Deferred past __init__ because the recovered broker only exists after
        boot recovery. Passing explicit collaborators matters: the worker's
        lazy defaults would otherwise construct their own empty registry.
        """
        if self.settlement_worker is not None:
            return
        from engine.settlement import SettlementWorker

        self.settlement_worker = SettlementWorker(
            registry=self.shortwindow,
            spot_feed=self.spot_feed,
            broker=self.broker,
            state=self.state,
            poll_interval=max(5.0, self.tick_seconds * 5),
            gamma_resolver=self.shortwindow.resolve_gamma_winner,
            gamma_wait_s=float(getattr(
                config, "ENGINE_GAMMA_SETTLE_WAIT_S", 300.0)))

    # -- strategy loop ----------------------------------------------------------

    def _strategy_loop(self) -> None:
        """One decision-pipeline pass per tick: features+model → strategy+risk
        → match → persist-mark → latency record.

        Market-data ingest does NOT run here: spot/gamma/books each have
        their own poller threads (VAL-ENG-022 honest span), persistence
        happens on the coalescing writer thread.
        """
        while not self._stopped.is_set():
            started = time.monotonic()
            try:
                self._tick_once()
                self._latency_samples += 1
            except Exception as exc:          # noqa: BLE001 — loop never dies
                self._last_tick_error = f"{type(exc).__name__}: {exc}"
                logger.exception("strategy loop tick failed: %s", exc)
                self._info(f"engine tick degraded: {type(exc).__name__}: "
                           f"{exc}")
            elapsed = time.monotonic() - started
            self._stopped.wait(max(0.0, self.tick_seconds - elapsed))

    def _settlement_loop(self) -> None:
        """SettlementWorker cadence driver (§2.3: scan every ≤5 s).

        The worker has its own thread; this driver flags the persistence
        writer dirty after each scan and syncs risk counters. The window→
        storage mirror itself runs on the writer thread.
        """
        while not self._stopped.is_set():
            started = time.monotonic()
            try:
                self._settlement_lazy_guard()
                if self.settlement_worker is not None:
                    outcome = self.settlement_worker.scan_once()
                    if outcome is not None and self.broker is not None:
                        self._writer.mark_dirty(ledger=True, windows=True)
                        # lifetime W/L = boot-time persisted baseline +
                        # this process's own settlements (monotone across
                        # restarts; terminal-ui milestone).
                        wins, losses = \
                            self.settlement_worker.wins_losses()
                        wins += self._persisted_wins
                        losses += self._persisted_losses
                        if self.risk_manager is not None:
                            self.risk_manager.set_wins_losses(wins, losses)
                        self.state.risk_update(wins=wins, losses=losses)
            except Exception as exc:          # noqa: BLE001 — loop never dies
                logger.exception("settlement loop pass failed: %s", exc)
            elapsed = time.monotonic() - started
            self._stopped.wait(max(0.0, 5.0 - elapsed))

    def _book_tokens_for_active_windows(self) -> List[str]:
        """Outcome tokens worth polling right now (ACTIVE/EXPIRING only).

        Dead/retired ids (SETTLED or past-end windows) are excluded here at
        the source so they can never dominate the fetch budget even before
        ClobClient's negative-result cache kicks in (VAL-ENG-022).
        """
        now = time.time()
        tokens: List[str] = []
        for rec in self.state.live_windows_snapshot().values():
            if rec.get("status") not in ("ACTIVE", "EXPIRING"):
                continue
            if float(rec.get("window_end") or 0) <= now:
                continue                     # expired but not yet re-flagged
            for key in ("up_token", "down_token"):
                tok = rec.get(key)
                if tok and str(tok) not in tokens:
                    tokens.append(str(tok))
        return tokens

    def _book_poll_loop(self) -> None:
        """CLOB book ingest on its own poller thread (VAL-ENG-022 round 3).

        Round 2 moved this stage OUT of the timed strategy tick (honesty)
        but left it homeless: nothing called ``fetch_books`` in the running
        app, so books never refreshed and depth/flow features starved.
        This loop restores the ingest cadence without ever letting its I/O
        land inside the recorded latency span. Failures are degraded WARNs;
        the loop never dies.
        """
        interval = max(0.5, min(1.0, self.tick_seconds * 2))
        while not self._stopped.is_set():
            started = time.monotonic()
            try:
                tokens = self._book_tokens_for_active_windows()
                if tokens:
                    self.clob_client.fetch_books(tokens)
            except Exception as exc:          # noqa: BLE001 — loop never dies
                logger.warning("book poll failed: %s: %s",
                               type(exc).__name__, exc)
            elapsed = time.monotonic() - started
            self._stopped.wait(max(0.0, interval - elapsed))

    def _tick_once(self) -> None:
        """One strategy pass. Latency span (VAL-ENG-022 honesty contract):
        starts immediately before feature/model computation and stops when
        the last strategy/risk decision is emitted and matched.

        Market-data poller network I/O (spot ticks, gamma discovery, CLOB
        books) runs in its OWN threads OUTSIDE this span by design; the
        recorded number is an honest measure of OUR decision pipeline
        (features → model → strategy → risk → match), not of external API
        latency we do not control. Persistence is asynchronous too: this
        method only marks the coalescing writer dirty and never touches
        sqlite. Span boundaries are documented here and in engine/cli.py.
        """
        tick_started = time.time()
        stage_ms: Dict[str, float] = {}
        stage_t0 = time.monotonic()

        # ---- per-tick shared snapshots ----------------------------------------
        # The registry holds 13k+ settled rows on long-lived processes;
        # deep-copying all of them every second drove ticks to ~9s median.
        # The tick only ever consults ACTIVE/EXPIRING windows, so it copies
        # the live (non-SETTLED) snapshot; terminal history still reads the
        # full snapshot on its own paths. One registry copy feeds every
        # stage; one post-model fair copy feeds strategy + risk through
        # their settable seams.
        registry = self.state.live_windows_snapshot()

        # ---- features + model -------------------------------------------------
        if self.enable_features:
            try:
                from engine.features import FeatureEngine
                from engine.model import run_model
                feature_engine = getattr(self, "_feature_engine", None)
                if feature_engine is None:
                    feature_engine = FeatureEngine(
                        self.state, spot_feed=self.spot_feed)
                    self._feature_engine = feature_engine
                run_model(self.state, spot_feed=self.spot_feed,
                          feature_engine=feature_engine,
                          windows=registry)
            except Exception as exc:          # noqa: BLE001
                logger.warning("features/model failed: %s: %s",
                               type(exc).__name__, exc)
            finally:
                stage_ms["model_ms"] = round(
                    (time.monotonic() - stage_t0) * 1000.0, 1)
                stage_t0 = time.monotonic()

        # Post-model fairs: strategy + risk read model output, never newer.
        # Live-only copy: fair_snapshot() deep-copies every block ever
        # modeled (O(13k) on long-lived processes); the tick only consults
        # ACTIVE/EXPIRING windows in `registry`. Same seam contract as the
        # features/model stages (engine/features.py, engine/model.py).
        fair_all = self.state.fair_blocks(list(registry))

        # ---- strategy + risk ----------------------------------------------------
        if self.enable_strategy:
            try:
                from engine.risk import RiskManager
                from engine.strategy import StrategyEngine
                if self.strategy_engine is None and self.broker is not None:
                    self.strategy_engine = StrategyEngine(
                        self.broker,
                        window_lookup=self.shortwindow.get_window,
                        registry_snapshot=lambda:
                        self.state.windows_snapshot(),
                        advisor_source=self.advisor_source)
                if self.risk_manager is None and self.broker is not None:
                    self.risk_manager = RiskManager(
                        broker=self.broker, state=self.state,
                        fair_source=lambda wid: (
                            self.state.fair_snapshot().get(str(wid))),
                        registry_snapshot=lambda:
                        self.state.windows_snapshot())
                    # hand the boot-seeded W/L counters to the manager so
                    # its own publish() mirrors them (never zeroes).
                    if (self._persisted_wins or self._persisted_losses):
                        self.risk_manager.set_wins_losses(
                            self._persisted_wins, self._persisted_losses)
                    # Seed the drawdown high-water mark so a restart never
                    # forgets the pre-restart peak (otherwise drawdown is
                    # measured from the post-loss equity and protection
                    # silently resets every deploy).
                    try:
                        self.risk_manager.update_peak(max(
                            float(self.broker.deposited),
                            float(self.broker.equity)))
                    except Exception:  # noqa: BLE001 — seed is advisory
                        pass
                # Point the managers at this tick's shared snapshots (their
                # settable seams; the constructor closures stay as fallback
                # for out-of-tick callers). Dict lookups replace ~20 full
                # fair/registry deep copies per tick.
                if self.strategy_engine is not None:
                    self.strategy_engine._registry_snapshot = (
                        lambda: registry)
                    self.strategy_engine.fair_source = (
                        lambda wid: fair_all.get(str(wid)))
                if self.risk_manager is not None:
                    self.risk_manager._registry_snapshot = (
                        lambda: registry)
                    self.risk_manager._fair_source = (
                        lambda wid: fair_all.get(str(wid)))
                if self.strategy_engine is not None:
                    halted_now = bool(
                        self.risk_manager is not None
                        and self.risk_manager.halted())
                    if not halted_now:
                        _t = time.monotonic()
                        self.strategy_engine.tick()
                        stage_ms["strategy_tick_ms"] = round(
                            (time.monotonic() - _t) * 1000.0, 1)
                        if self.broker is not None:
                            _t = time.monotonic()
                            self.broker.match()
                            stage_ms["broker_match_ms"] = round(
                                (time.monotonic() - _t) * 1000.0, 1)
                    # risk always evaluates (auto-resume + telemetry even
                    # while halted)
                if self.risk_manager is not None:
                    _t = time.monotonic()
                    risk_summary = self.risk_manager.evaluate()
                    stage_ms["risk_evaluate_ms"] = round(
                        (time.monotonic() - _t) * 1000.0, 1)
                    # No explicit publish: update() already telemetry-
                    # publishes on every evaluate (even while halted), so a
                    # second publish here paid a full duplicate pass.
                    stage_ms["risk_publish_ms"] = 0.0
                    has_trim = (
                        isinstance(risk_summary, dict)
                        and any(isinstance(c, dict) and c.get("trim_order")
                                for c in (risk_summary.get("cuts") or [])))
                    if self.broker is not None and (not halted_now or has_trim):
                        _t_m = time.monotonic()
                        self.broker.match()
                        stage_ms["broker_match_ms"] = round(
                            stage_ms.get("broker_match_ms", 0.0)
                            + (time.monotonic() - _t_m) * 1000.0, 1)
            except Exception as exc:          # noqa: BLE001
                logger.warning("strategy/risk failed: %s: %s",
                               type(exc).__name__, exc)
            finally:
                stage_ms["strategy_risk_ms"] = round(
                    (time.monotonic() - stage_t0) * 1000.0, 1)
                stage_t0 = time.monotonic()

        decisions_emitted = time.time()

        # ---- persistence: mark the coalescing writer dirty ----------------------
        # Never sqlite work inside the timed tick (VAL-ENG-022): the single
        # persistence-writer thread drains ledger/window/tape/equity flushes.
        try:
            self._writer.mark_dirty(ledger=True, windows=True)
        except Exception as exc:              # noqa: BLE001
            logger.exception("persistence mark failed: %s", exc)
        finally:
            stage_ms["persist_mark_ms"] = round(
                (time.monotonic() - stage_t0) * 1000.0, 1)
        self._stage_ms = stage_ms
        # ---- live money mirror -------------------------------------------------
        # Scalars only (no fills/positions copies): keeps the terminal wallet
        # number and /api/engine/state tracking fills/fees/marks intraday
        # instead of freezing between settlements.
        try:
            if self.broker is not None:
                self.broker.publish_scalars(self.state)
        except Exception as exc:              # noqa: BLE001 — mirror never fatal
            logger.debug("broker scalar mirror failed: %s", exc)

        # ---- honest pipeline latency (VAL-ENG-022) ------------------------------
        self.state.record_latency((decisions_emitted - tick_started) * 1000.0)
        return None

    # -- windows ↔ storage -------------------------------------------------------

    def _mirror_windows_to_storage(self, full: bool = False) -> None:
        """Persist window rows (merge-on-write, idempotent).

        Runs on the persistence-writer thread (marked dirty by the strategy
        loop, the settlement scan and the health probe) so freshly
        discovered windows land in ``engine_windows`` no later than the
        observation that can see them — a caller able to observe a window
        must never find its storage row missing. Live (non-SETTLED) rows
        mirror every drain; SETTLED rows are immutable verdicts, so each id
        is written once and skipped afterwards — re-upserting 13k+ settled
        rows at ~2 Hz cost seconds on network block storage and starved the
        strategy tick. ``full=True`` (shutdown barrier, tests) mirrors all.
        """
        now = time.time()
        live_rows = []
        settled_rows = []
        for wid, rec in list(self.state.live_windows_snapshot().items()):
            row = {k: rec.get(k) for k in (
                "id", "asset", "timeframe", "window_start", "window_end",
                "strike", "status", "up_token", "down_token", "condition_id",
                "question", "settled_outcome", "open_ref", "open_source")}
            row["updated_at"] = rec.get("updated_at") or now
            live_rows.append(row)
        if full:
            settled_ids = None
            for wid, rec in list(self.state.windows_snapshot().items()):
                if isinstance(rec, dict) and rec.get("status") == "SETTLED":
                    row = {k: rec.get(k) for k in (
                        "id", "asset", "timeframe", "window_start",
                        "window_end", "strike", "status", "up_token",
                        "down_token", "condition_id", "question",
                        "settled_outcome", "open_ref", "open_source")}
                    row["updated_at"] = rec.get("updated_at") or now
                    settled_rows.append(row)
        else:
            mirrored = self._mirrored_settled_ids
            for wid, rec in list(self.state.windows_snapshot().items()):
                if not (isinstance(rec, dict)
                        and rec.get("status") == "SETTLED"):
                    continue
                if wid in mirrored:
                    continue
                row = {k: rec.get(k) for k in (
                    "id", "asset", "timeframe", "window_start", "window_end",
                    "strike", "status", "up_token", "down_token",
                    "condition_id", "question", "settled_outcome",
                    "open_ref", "open_source")}
                row["updated_at"] = rec.get("updated_at") or now
                settled_rows.append(row)
                mirrored.add(wid)
        # One transaction for the whole mirror: ~2k per-row commits per
        # pass cost seconds on network block storage and starved the
        # strategy tick (VAL-ENG-022 write amplification at scale).
        try:
            self.repo.upsert_windows_bulk(live_rows + settled_rows)
        except Exception as exc:              # noqa: BLE001 — retry next drain
            logger.warning("bulk window mirror failed (%d rows): %s",
                           len(live_rows) + len(settled_rows), exc)

    # Backwards-compatible alias (the PersistenceWriter calls this name).
    mirror_windows_to_storage = _mirror_windows_to_storage

    def mirror_windows_now(self) -> int:
        """Force an immediate synchronous window→storage flush on the calling
        thread; returns rows written."""
        before = len(self.repo.query("SELECT id FROM engine_windows"))
        self._mirror_windows_to_storage()
        return len(self.repo.query("SELECT id FROM engine_windows")) - before

    # -- views ---------------------------------------------------------------

    def health(self) -> Dict[str, Any]:
        """Minimal probe payload for GET /api/engine/health.

        Deliberately cheap: counts + tiny snapshots only. A prior version
        built the full state payload here (deep-copying the unbounded
        settled-window history), so health() grew slower with uptime until
        probes exceeded their timeouts and the kubelet kill-looped the pod.
        """
        spots = self.state.spots_snapshot()
        counts = self.state.window_counts()
        # ponytail: probes never do synchronous sqlite writes (418-window
        # upserts on the kubelet path stalled readiness past 5s). Flag the
        # writer thread instead; it owns all persistence.
        try:
            self._writer.mark_dirty(windows=True)
        except Exception:                     # noqa: BLE001 — best-effort
            pass
        threads = {t["name"]: t["alive"] for t in self.thread_status()}
        # honest pipeline latency (VAL-ENG-022) + persistence-writer/WAL
        # vitals, so the <5000 ms steady-state bound and WAL bound are
        # observable on the running app's own surface.
        try:
            wal_bytes = int(self.repo.wal_size_bytes())
        except Exception:                     # noqa: BLE001 — best-effort
            wal_bytes = 0
        writer = self._writer
        guard = self.owner_guard
        return {
            "ok": True,
            "running": self.is_running,
            "uptime_s": round(max(0.0, time.time()
                                   - (self.started_at or time.time())), 3),
            "windows": counts["windows"],
            "active_windows": counts["active_windows"],
            "spots": {a: {"price": s.get("price"), "ts": s.get("ts")}
                      for a, s in sorted(spots.items())},
            "threads": threads,
            "tick_seconds": self.tick_seconds,
            "ticks_completed": self._latency_samples,
            "last_tick_error": self._last_tick_error,
            "stage_ms": dict(self._stage_ms),
            "latency": dict(self.state.latency_snapshot()),
            "ownership": {
                "held": bool(guard is not None and guard.held),
                "component": getattr(guard, "component", None),
                "pid": os.getpid() if guard is not None and guard.held
                else None,
            },
            "persistence": {
                "writer_alive": bool(writer.alive),
                "flush_count": int(writer.flush_count),
                "last_error": writer.last_error,
                "wal_bytes": wal_bytes,
            },
        }

    def snapshot(self) -> Dict[str, Any]:
        """Pinned consolidated snapshot (streaming-api builds routes on it)."""
        return build_state_payload(state=self.state,
                                   spot_feed=self.spot_feed)

    def latency_samples(self) -> int:
        return self._latency_samples

    # -- helpers -----------------------------------------------------------

    def _info(self, text: str) -> None:
        try:
            from engine.tape import TapeLog
            TapeLog().append({"kind": "INFO", "text": text,
                              "ts": time.time()})
        except Exception:                     # noqa: BLE001 — never fatal
            logger.exception("tape INFO append failed")


# ---------------------------------------------------------------------------
# process-wide singleton
# ---------------------------------------------------------------------------

_RUNTIME: Optional[EngineRuntime] = None
_RUNTIME_LOCK = threading.Lock()


def get_runtime(create: bool = False) -> Optional[EngineRuntime]:
    """Process-wide runtime accessor (one engine per process, guaranteed)."""
    global _RUNTIME
    if create and _RUNTIME is None:
        with _RUNTIME_LOCK:
            if _RUNTIME is None:
                _RUNTIME = EngineRuntime()
    return _RUNTIME


def ensure_started(**kwargs) -> EngineRuntime:
    """Create + start the process-wide engine exactly once (api.py boot hook)."""
    global _RUNTIME
    with _RUNTIME_LOCK:
        if _RUNTIME is None:
            _RUNTIME = EngineRuntime(**kwargs)
        runtime = _RUNTIME
    runtime.start()
    return runtime


def reset_runtime_for_tests() -> None:
    """Drop the singleton (test scaffolding only — never call in production)."""
    global _RUNTIME
    with _RUNTIME_LOCK:
        rt, _RUNTIME = _RUNTIME, None
    if rt is not None:
        rt.stop()
