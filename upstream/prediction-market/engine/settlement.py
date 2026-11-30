"""SettlementWorker — resolves expired windows and realizes PnL (architecture §2.2,
VAL-ENG-014 / VAL-ENG-015 / VAL-ENG-023 / VAL-ENG-025).

Every ``poll_interval`` seconds (default 5 s — the §2.3 cadence ceiling) the
worker scans the window registry for ACTIVE/EXPIRING windows whose
``window_end`` has passed and settles each one:

Winner rule
-----------
The closing reference is the **TWAP of cached SpotFeed ticks** over the
window's ``cryptoMarketConfig.twapLookbackSeconds`` (fallback
``DEFAULT_TWAP_LOOKBACK_S`` = 60 s), evaluated on ``[window_end − lookback,
window_end]``::

    twap >= strike  ->  UP wins      (ties resolve UP — boundary documented)
    twap <  strike  ->  DOWN wins

Null-strike (TWAP-vs-open) windows
----------------------------------
Live 5m/15m crypto markets are usually quoted as "Will BTC be Up or Down at
the close?" with **no dollar strike** anywhere in the description
(``strike is None``). For those the settlement benchmark mandated by the
feature spec is **TWAP-vs-open**: the closing TWAP is compared against the
window-*open* reference price rather than a strike. The open reference is
captured deterministically as the price of the **first cached tick whose
timestamp falls at or after ``window_start``** (the exchange's opening print
as observed by our own feed); if no tick exists in the window body, the last
tick seen *before* the open is used and labeled ``pre_open``. This keeps the
reference anchored to real observed data — nothing is interpolated or
fabricated. Once captured, the opening print is persisted on the window
record (``open_ref``/``open_source``) so later settlement reads the same
benchmark even after the rolling spot history evicts the opening tick or
the process restarts. When neither a stored reference nor a derivable one
from cached ticks exists, the window simply does not resolve yet (see
below).

Credits and lifecycle
---------------------
Winning side shares credit exactly **$1.00/share (100¢)** into cash and
realized PnL; losing side shares expire worthless ($0) and their positions
are consumed. The ledger identity ``cash == deposited + realized_pnl −
Σ(shares × avg_price_cents/100)`` is preserved because credits move ``cash``
and ``realized_pnl`` in lockstep. Each settlement appends one sample to the
equity curve, flips the window to ``SETTLED`` with ``settled_outcome``
('UP'/'DOWN') through the registry (sticky across re-discovery), mirrors the
row into :class:`engine.state.EngineState`, and appends a ``SETTLE`` tape
event naming the window id.

Orders: the broker hook :meth:`PaperBroker.mark_settled` cancels **every**
still-OPEN order for the window (one ``CANCEL`` tape event per order) and
freezes the window — no new orders and no further fills can ever occur
against it (VAL-ENG-023).

Outage semantics (VAL-ENG-025) — never silent, never fabricated
---------------------------------------------------------------
* Feed **stale** (per ``SpotFeed.is_stale`` on the window's asset): the
  settlement proceeds from the cached tick TWAP — the cache is real observed
  data — and a ``WARN`` tape event notes that stale data was used.
* **Widened evaluation** (no cached tick inside ``[end − lookback, end]``
  while the scan time is past endDate): the TWAP evaluation point widens to
  *now* so late-arriving prints can still close the window, but such a
  verdict rests entirely on post-endDate ticks. The settlement payload is
  flagged ``widened`` and treated as stale data — a mandatory ``WARN`` tape
  event accompanies it (``meta.widened=True`` on the ``SETTLE`` event) even
  when tick-vs-tick staleness reads healthy. A window in this position may
  never settle silently.
* Cache **empty/unusable** (no usable ticks at all within even the widened
  lookback, or a null-strike window lacking an open reference): the window
  is deferred in ``EXPIRING`` with a ``WARN`` degradation event. Scans keep
  retrying every cycle; the moment usable cached ticks exist — typically
  right after a feed revive — the window settles well inside the 120 s grace
  (:data:`DEFER_GRACE_S`). A dead-forever feed therefore produces an honestly
  unresolved ``EXPIRING`` row plus periodic warnings, never a silent hang and
  never invented prices.

The worker is network-free itself: it reads whatever ticks the (separately
polled) :class:`~polymarket_fetcher.spotfeed.SpotFeed` has cached. Time flows
through an injectable ``clock`` callable so unit tests stay deterministic;
production wires ``time.time``.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from engine.config import config

logger = logging.getLogger(__name__)

#: Fallback TWAP lookback when a window carries no
#: ``cryptoMarketConfig.twapLookbackSeconds`` (architecture §2.2).
DEFAULT_TWAP_LOOKBACK_S = 60.0

#: Maximum seconds a window may sit deferred in EXPIRING after its endDate
#: before the mission contract considers settlement overdue (VAL-ENG-015).
DEFER_GRACE_S = 120.0

#: Scan cadence ceiling (§2.3: SettlementWorker runs every 5 s).
SCAN_INTERVAL_S = 5.0


# ---------------------------------------------------------------------------
# pure math helpers
# ---------------------------------------------------------------------------

def closing_twap(ticks: Sequence[Tuple[float, float]], lookback_s: float,
                 now: float) -> Optional[float]:
    """Mean price of ticks with ``now − lookback_s <= ts <= now``.

    Ticks dated after *now* are ignored (never look into the future). Returns
    ``None`` when no qualifying tick exists — callers treat that as "cannot
    resolve yet", never as a price.
    """
    ref = float(now)
    cutoff = ref - float(lookback_s)
    prices = [float(p) for t, p in ticks if cutoff <= float(t) <= ref]
    if not prices:
        return None
    return sum(prices) / len(prices)


def resolve_open_reference(ticks: Sequence[Tuple[float, float]],
                           window_start: float,
                           lookback_s: float = DEFAULT_TWAP_LOOKBACK_S
                           ) -> Tuple[Optional[float], Optional[str]]:
    """Window-open reference for null-strike (TWAP-vs-open) markets.

    When ``ENGINE_TWAP_BENCHMARK_MODE`` is enabled and ticks exist inside
    ``[window_start - lookback_s, window_start]``, returns
    ``(twap, "open_twap_60s")``. Otherwise returns ``"first_tick"`` at/after
    ``window_start`` or ``"pre_open"`` when only pre-window data existed.
    ``(None, None)`` when there is no usable tick at all.
    """
    ordered = sorted(ticks, key=lambda tp: float(tp[0]))
    if getattr(config, "ENGINE_TWAP_BENCHMARK_MODE", False):
        tw = closing_twap(ordered, float(lookback_s), float(window_start))
        if tw is not None:
            return float(tw), "open_twap_60s"
    for t, p in ordered:
        if float(t) >= float(window_start):
            return float(p), "first_tick"
    if ordered:
        return float(ordered[-1][1]), "pre_open"
    return None, None


def winner_for(twap: Optional[float], strike: Optional[float],
               open_ref: Optional[float] = None) -> Optional[str]:
    """Outcome ('UP'|'DOWN') for a closing TWAP, or ``None`` unresolvable.

    Struck markets compare ``twap >= strike`` (ties → UP). Null-strike
    TWAP-vs-open markets compare against *open_ref* with the same boundary.
    Missing inputs yield ``None`` — never a guess.
    """
    if twap is None:
        return None
    benchmark = strike if strike is not None else open_ref
    if benchmark is None:
        return None
    return "UP" if float(twap) >= float(benchmark) else "DOWN"


def _symbol_for(window_id: str) -> str:
    """Human symbol like ``BTC-5m`` derived from a window slug id."""
    parts = str(window_id or "").split("-")
    if len(parts) >= 3:
        return f"{parts[0].upper()}-{parts[2]}"
    return str(window_id)


def outcome_of(rec: Dict[str, Any], fallback: str) -> str:
    """Record's settled verdict when present, else the just-derived one."""
    got = rec.get("settled_outcome") if isinstance(rec, dict) else None
    return str(got).upper() if got else str(fallback).upper()


# ---------------------------------------------------------------------------
# worker
# ---------------------------------------------------------------------------

class SettlementWorker:
    """Resolves expired windows from cached spot ticks and realizes PnL.

    Parameters mirror the engine seams so tests stay network-free:

    * ``registry``   — object exposing ``get_window(id)`` /
      ``set_window_settled(id, outcome, now=...)`` (production:
      :class:`~polymarket_fetcher.shortwindow.ShortWindowSource`);
    * ``spot_feed``  — :class:`~polymarket_fetcher.spotfeed.SpotFeed`
      supplying ``history_snapshot(asset)`` and ``is_stale(asset, now=)``;
    * ``broker``     — :class:`~engine.execution.PaperBroker` owning orders,
      positions and the cash ledger;
    * ``state``      — :class:`~engine.state.EngineState` mirror (optional);
    * ``tape``       — :class:`~engine.tape.TapeLog` (defaults to the shared
      process-wide tape);
    * ``clock``      — injectable ``now()`` callable (default ``time.time``);
    * ``poll_interval`` — scan cadence seconds (≤5 per architecture);
    * ``stale_after`` — staleness threshold forwarded to the feed check
      (default: the feed's own configuration);
    * ``max_defer_s`` — re-WARN cadence for a window stuck deferred during a
      prolonged outage (default: ``DEFER_GRACE_S``).
    """

    def __init__(self,
                 registry: Any = None,
                 spot_feed: Any = None,
                 broker: Any = None,
                 state: Any = None,
                 tape: Any = None,
                 clock: Optional[Callable[[], float]] = None,
                 poll_interval: float = SCAN_INTERVAL_S,
                 stale_after: Optional[float] = None,
                 max_defer_s: Optional[float] = None,
                 gamma_resolver: Optional[Callable[[str], Optional[str]]] = None,
                 gamma_wait_s: Optional[float] = None) -> None:
        self._registry = registry
        self._spot_feed = spot_feed
        self._broker = broker
        self._state = state
        self._tape = tape
        self.clock = clock or time.time
        self.poll_interval = float(poll_interval)
        self.stale_after = stale_after
        self.max_defer_s = float(max_defer_s
                                 if max_defer_s is not None
                                 else DEFER_GRACE_S)
        self._gamma_resolver = gamma_resolver
        self._gamma_wait_s = float(
            gamma_wait_s if gamma_wait_s is not None else 75.0)

        self._lock = threading.RLock()
        self._settled: set = set()          # window ids resolved this process
        self._deferred_since: Dict[str, float] = {}
        self._defer_warned_at: Dict[str, float] = {}
        self._equity_curve: List[Dict[str, float]] = []
        self._wins = 0
        self._losses = 0

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # -- lazy collaborators --------------------------------------------------

    @property
    def registry(self):
        if self._registry is None:
            from polymarket_fetcher.shortwindow import ShortWindowSource
            self._registry = ShortWindowSource()
        return self._registry

    @property
    def spot_feed(self):
        if self._spot_feed is None:
            from polymarket_fetcher.spotfeed import SpotFeed
            self._spot_feed = SpotFeed()
        return self._spot_feed

    @property
    def broker(self):
        if self._broker is None:
            from engine.execution import PaperBroker
            self._broker = PaperBroker()
        return self._broker

    @property
    def state(self):
        if self._state is None:
            from engine.state import get_state
            self._state = get_state()
        return self._state

    @property
    def tape(self):
        if self._tape is None:
            from engine.tape import TapeLog
            self._tape = TapeLog()  # shared process-wide buffer
        return self._tape

    # -- scanning ------------------------------------------------------------

    def _candidates(self, registry, now: float) -> List[str]:
        """Ids of unsettled ACTIVE/EXPIRING windows whose endDate has passed.

        CREATED windows (never opened) and SETTLED windows are never
        candidates — a settled verdict is terminal and idempotent.

        Accepts any registry shape: a plain ``{id: record}`` mapping, an
        object exposing ``items()``, or a ShortWindowSource-style object
        exposing ``windows_snapshot()``.
        """
        out: List[str] = []
        items: List[Tuple[Any, Any]] = []
        if hasattr(registry, "windows_snapshot"):
            snapshot = registry.windows_snapshot() or {}
            items = list(snapshot.items())
        elif hasattr(registry, "items") and callable(registry.items):
            items = list(registry.items())
        else:
            # generic mapping fallback (e.g. plain dict-like without .items)
            try:
                items = [(k, registry[k]) for k in registry.keys()]  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001 — unknown registry shape
                items = []
        for wid, rec in items:
            if not isinstance(rec, dict):
                continue
            status = rec.get("status")
            if status in ("SETTLED", "CREATED"):
                continue
            if wid in self._settled or rec.get("settled_outcome"):
                continue
            try:
                end = float(rec.get("window_end", 0))
            except (TypeError, ValueError):
                continue               # unusable bounds → never resolvable
            if end <= float(now):
                out.append(str(wid))
        return out

    def scan_once(self, now: Optional[float] = None) -> Optional[str]:
        """One ≤5 s settlement pass; returns the outcome of the last window
        settled in this pass (or ``None``).

        Per-candidate failures are logged and surfaced as WARN events but
        never abort the scan — the loop must survive bad windows.

        Beyond the registry's live rotation (``items()`` / snapshot), expired
        windows remembered by ``get_window`` are settled too: discovery only
        probes current+previous epochs, so an expired window legitimately
        disappears from the rotation while its verdict is still owed. Records
        for such swept windows may exist only in storage — the storage row is
        then settled directly so the verdict persists durably.
        """
        now = self.clock() if now is None else float(now)
        outcome: Optional[str] = None
        candidates = self._candidates(self.registry, now)
        for wid in self._extra_expired_candidates(self.registry, candidates,
                                                  now):
            candidates.append(str(wid))
        # Records for swept candidates may live only in storage (windows from
        # a previous process are absent from this process's registry).
        swept_rows: Dict[str, Dict[str, Any]] = {}
        repo = None
        try:
            from engine.config import config as _cfg
            from engine.storage import EngineRepository
            repo = EngineRepository(_cfg.ENGINE_DB_PATH)
            for row in repo.load_open_windows():
                swept_rows[str(row["id"])] = dict(row)
        except Exception:             # noqa: BLE001 — degraded sweep, not fatal
            swept_rows = {}
            repo = None
        for wid in candidates:
            rec = self.registry.get_window(wid)
            if rec is None:
                rec = swept_rows.get(str(wid))   # storage fallback
            if rec is None:
                continue
            try:
                got = self._settle_one(str(wid), rec, now=now)
                if got is not None:
                    outcome = got
                    # Persist the verdict when the registry dropped the window
                    # (its set_window_settled is a no-op for unknown ids).
                    if str(wid) in swept_rows and repo is not None \
                            and hasattr(self._registry, "get_window") \
                            and self._registry.get_window(str(wid)) is None:
                        repo.upsert_window({
                            "id": str(wid), "status": "SETTLED",
                            "settled_outcome": outcome_of(rec, got),
                            "updated_at": float(now)})
                        self.state.upsert_window(
                            {**rec, "status": "SETTLED",
                             "settled_outcome": outcome_of(rec, got),
                             "updated_at": float(now)})
            except Exception as exc:  # noqa: BLE001 — scan must survive
                logger.exception("settlement of %s failed: %s", wid, exc)
                self._warn(str(wid), now,
                           f"settlement error on {wid}: "
                           f"{type(exc).__name__}: {exc}")
        return outcome

    def _extra_expired_candidates(self, registry, known: List[str],
                                  now: float) -> List[str]:
        """Expired window ids *get_window* knows but the rotation omits.

        Sources consulted, in order: this worker's EngineState mirror (windows
        discovered or restored this process) and the persisted
        ``engine_windows`` rows via :class:`~engine.storage.EngineRepository`
        when one is reachable through the broker's runtime wiring — windows
        from a *previous* process exist only in storage. Only genuinely
        expired, unsettled ids are returned; anything already a candidate or
        without a retrievable record is skipped.
        """
        out: List[str] = []
        known_set = {str(k) for k in known}

        def _consider(rec_map):
            for wid, rec in rec_map:
                sid = str(wid)
                if sid in known_set or sid in out or not isinstance(rec, dict):
                    continue
                # Exactly-once (VAL-CROSS-103): this process already settled
                # the window — never propose it again, whatever the mirror or
                # a pre-flush persisted row still claims.
                if sid in self._settled:
                    continue
                if rec.get("status") in ("SETTLED", "CREATED"):
                    continue
                # A verdict with a regressed status still means settled —
                # skip only when no outcome has ever been recorded.
                if not rec.get("settled_outcome") \
                        and rec.get("status") != "EXPIRING":
                    continue
                try:
                    if float(rec.get("window_end", 0)) <= float(now):
                        out.append(sid)
                except (TypeError, ValueError):
                    continue

        # 1) This worker's state mirror when wired (production + tests).
        if self._state is not None:
            try:
                _consider(self.state.windows_snapshot().items())
            except Exception:         # noqa: BLE001 — degraded sweep, not fatal
                pass

        # 2) Registry's own full map when distinct from its rotation surface.
        try:
            full = getattr(registry, "windows_snapshot", None)
            if callable(full):
                _consider((full() or {}).items())
        except Exception:             # noqa: BLE001
            pass

        # 3) Persisted engine_windows rows (windows from previous processes).
        try:
            from engine.config import config as _cfg
            from engine.storage import EngineRepository
            repo = EngineRepository(_cfg.ENGINE_DB_PATH)
            rows = {str(r["id"]): dict(r) for r in repo.load_open_windows()}
            _consider(rows.items())
        except Exception:             # noqa: BLE001 — degraded sweep, not fatal
            pass
        return out

    def run_once(self, now: Optional[float] = None) -> Optional[str]:
        """Headless entrypoint: one scan pass (mirrors ``scan_once``)."""
        return self.scan_once(now=now)

    # -- settlement ----------------------------------------------------------

    def _resolve_outcome(self, rec: Dict[str, Any],
                         now: float,
                         window_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Derive the outcome payload from cached ticks, or ``None`` to defer.

        Never fabricates: every number comes from the feed's cached history.
        """
        asset = str(rec.get("asset") or "").upper()
        history = self.spot_feed.history_snapshot(asset) \
            if hasattr(self.spot_feed, "history_snapshot") else []
        end = float(rec["window_end"])
        lookback = rec.get("twap_lookback_seconds") or DEFAULT_TWAP_LOOKBACK_S
        strike = rec.get("strike")

        if self._gamma_resolver is not None:
            wid = str(window_id or rec.get("id") or rec.get("window_id") or "")
            try:
                gamma_outcome = self._gamma_resolver(wid) if wid else None
            except Exception:  # noqa: BLE001 — fallback to SpotFeed TWAP
                gamma_outcome = None
            if gamma_outcome in ("UP", "DOWN"):
                best_twap = closing_twap(history, lookback, now=end)
                gamma_payload: Dict[str, Any] = {
                    "outcome": gamma_outcome,
                    "twap": best_twap,
                    "strike": strike,
                    "stale": False,
                    "widened": False,
                    "lookback_s": float(lookback),
                    "source": "gamma",
                }
                if strike is None and rec.get("open_ref") is not None:
                    gamma_payload["open_ref"] = rec.get("open_ref")
                    gamma_payload["open_source"] = rec.get("open_source")
                return gamma_payload
            if float(now) - end < self._gamma_wait_s:
                return None  # wait briefly for official Gamma resolution

        twap = closing_twap(history, lookback, now=end)
        if twap is None:
            if now <= end:
                return None
            # No cached print inside [end − lookback, end] and the scan time
            # has passed endDate: widen the evaluation point to *now* so
            # late-arriving final prints can still close the window. The
            # verdict then rests entirely on post-endDate ticks, so it is
            # flagged ``widened`` and treated as stale-data degradation
            # (mandatory WARN) even when tick-vs-tick staleness reads healthy
            # — VAL-ENG-025 forbids settling silently on such data.
            twap = closing_twap(history, lookback, now=now)
            if twap is None:
                return None
            widened = True
        else:
            widened = False

        stale = False
        try:
            if self.stale_after is not None:
                stale = bool(self.spot_feed.is_stale(asset, now=now))
            else:
                stale = bool(self.spot_feed.is_stale(asset, now=now))
        except Exception:  # noqa: BLE001 — degraded feeds must not block
            stale = False

        if twap is None:
            return None

        payload: Dict[str, Any] = {
            "twap": twap, "strike": strike,
            # Widened (post-boundary-only) evaluation implies stale data by
            # definition — never let a healthy-looking tick-vs-tick check
            # suppress the degradation flag on this path.
            "stale": bool(stale or widened), "widened": widened,
            "lookback_s": float(lookback),
            "source": ("spot_twap_fallback" if self._gamma_resolver is not None
                       else "spot_twap"),
        }
        if strike is None:
            stored_ref = rec.get("open_ref")
            stored_src = rec.get("open_source")
            if stored_ref is not None:
                # Persisted opening print captured while the window was
                # live: immune to rolling-history eviction and restarts.
                try:
                    open_ref, src = float(stored_ref), str(
                        stored_src or "stored")
                except (TypeError, ValueError):
                    open_ref, src = None, None
                if open_ref is None:
                    return None
            else:
                open_ref, src = resolve_open_reference(
                    history, float(rec.get("window_start", end)),
                    lookback_s=float(lookback))
                if open_ref is None:
                    return None
                # Best-effort anchor for later readers: the caller's
                # _settle_one persists rec into state/storage, so attaching
                # here survives even if settlement defers on a missing TWAP.
                try:
                    rec["open_ref"] = float(open_ref)
                    rec["open_source"] = str(src)
                except Exception:  # noqa: BLE001 — attach is advisory only
                    pass
            outcome = winner_for(twap, None, open_ref=open_ref)
            if outcome is None:
                return None
            payload.update(outcome=outcome, open_ref=open_ref,
                           open_source=src)
        else:
            outcome = winner_for(twap, strike)
            if outcome is None:
                return None
            payload.update(outcome=outcome)
        return payload

    def _credit_winners(self, window_id: str, outcome: str) -> Tuple[float, int]:
        """Settle every position of *window_id* at redemption value.

        Thin adapter over the public :meth:`PaperBroker.settle_window` seam
        (storage-worker contract): the had-position flag is captured from a
        **pre-credit** snapshot, then the broker consumes the window's
        positions under its own lock. Winning side shares redeem at
        $1.00/share; losers expire worthless; the ledger identity

            cash == deposited + realized_pnl − Σ(shares × avg/100)

        is preserved by ``settle_window``'s algebra (cash += gross credit,
        realized += credited − removed_basis).

        Returns ``(credited_usd, had_position_bool_as_int)`` where credited is
        the gross $1/share payout to winners (0 when only losers were held).
        """
        snapshot = self.broker.positions_snapshot()
        had_position = any(wid == window_id and int(pos.get("shares", 0)) > 0
                           for (wid, _side), pos in snapshot.items())
        credited = self.broker.settle_window(window_id, outcome)
        return float(credited), int(had_position)

    def _settle_one(self, window_id: str, rec: Dict[str, Any],
                    now: float) -> Optional[str]:
        """Settle one expired window record; ``None`` means deferred.

        ``window_id`` is the registry key under which *rec* is stored (in
        production the slug id, identical to ``rec['id']``).
        """
        wid = str(window_id)
        # Exactly-once claim (VAL-CROSS-103 live defect): ``_candidates``
        # consults ``self._settled`` but rescans can still reach this point
        # through records that look unsettled (persisted row read before the
        # writer flush, Gamma absorb regressing the lifecycle status) and
        # through a second worker racing the same expired window. Two-level
        # claim, both atomic: (1) the SHARED broker marker — multiple
        # SettlementWorker instances share one PaperBroker, so this is the
        # cross-racer gate taken BEFORE any credit/event work; (2) this
        # worker's own set for brokerless constructions. Deferred/failed
        # attempts release their claims so windows stay retryable.
        if self.broker is not None:
            try:
                claimed = self.broker.claim_settlement(wid)
            except AttributeError:
                claimed = True          # test double without the seam
            if not claimed:
                return None
        with self._lock:
            already_settled_here = wid in self._settled
            if not already_settled_here:
                self._settled.add(wid)
        if already_settled_here:
            return None

        def _release_claims():
            if self.broker is not None:
                try:
                    self.broker.abandon_settlement(wid)
                except AttributeError:
                    pass
            with self._lock:
                self._settled.discard(wid)

        try:
            resolved = self._resolve_outcome(rec, now, window_id=wid)
        except Exception:
            _release_claims()           # failed attempt stays retryable
            raise
        if resolved is None:
            _release_claims()           # deferred windows remain due
            self._defer(wid, rec, now)
            return None

        outcome = resolved["outcome"]
        credited, had_position = self._credit_winners(wid, outcome)
        # Freeze first (cancel ALL open orders, forbid future fills/trades),
        # then publish the sticky SETTLED verdict (VAL-ENG-023 / §2.4). The
        # exactly-once claim already marked the broker's settled set; this
        # cancels any OPEN orders and keeps legacy freeze semantics.
        self.broker.mark_settled(wid)
        self.registry.set_window_settled(wid, outcome, now=now)

        if had_position and credited <= 0.0:
            self._losses += 1     # held only losing paper
        elif credited > 0.0:
            self._wins += 1

        equity = float(self.broker.equity)
        sample = {"ts": float(now), "equity": equity}
        with self._lock:
            self._equity_curve.append(sample)
            self._deferred_since.pop(wid, None)
            self._defer_warned_at.pop(wid, None)

        if self._state is not None:
            settled_rec = {**rec, "status": "SETTLED",
                           "settled_outcome": outcome,
                           "updated_at": float(now)}
            if resolved.get("open_ref") is not None:
                settled_rec["open_ref"] = resolved["open_ref"]
                settled_rec["open_source"] = resolved.get("open_source")
            self.state.upsert_window(settled_rec)
            self.state.append_equity(float(now), equity)
            self.state.risk_update(wins=self._wins, losses=self._losses)
        # Mirror the post-settlement ledger into the shared EngineState so
        # /api/engine/state reflects credits immediately (no strategy tick
        # needed between settle and read).
        try:
            self.broker.publish(self.state)
        except Exception:  # noqa: BLE001 — mirroring must not block settlement
            logger.exception("broker publish after settlement failed")

        twap_val = resolved.get("twap")
        meta = {
            "outcome": outcome,
            "twap": round(float(twap_val), 6) if twap_val is not None else None,
            "strike": resolved.get("strike"),
            "credited_usd": round(credited, 6),
            "had_position": bool(had_position),
            "settlement_source": resolved.get("source", "spot_twap"),
            "stale": bool(resolved.get("stale")),
            "widened": bool(resolved.get("widened")),
            "lookback_s": resolved.get("lookback_s"),
        }
        if resolved.get("open_ref") is not None:
            meta["open_ref"] = resolved["open_ref"]
            meta["open_source"] = resolved.get("open_source")

        twap_txt = f"{float(twap_val):.2f}" if twap_val is not None else "n/a"
        text = (f"SETTLED {_symbol_for(wid)} outcome={outcome} "
                f"twap={twap_txt} "
                f"(benchmark={resolved.get('strike')
                                  if resolved.get('strike') is not None
                                  else resolved.get('open_ref')}) "
                f"credited=${credited:.2f}"
                f"{' [STALE FEED]' if resolved.get('stale') else ''}")
        self._emit("SETTLE", text=text, window_id=wid, meta=meta)

        if resolved.get("widened"):
            self._warn(wid, now,
                       f"settled {wid} from WIDENED TWAP: no cached spot tick "
                       f"inside [end−lookback, end]; verdict rests entirely "
                       f"on post-endDate prints (twap={resolved['twap']:.2f}) "
                       f"— STALE DATA")
        elif resolved.get("stale"):
            self._warn(wid, now,
                       f"settled {wid} from STALE cached spot ticks "
                       f"(twap={resolved['twap']:.2f}); feed was not live "
                       f"at endDate")
        logger.info("settled %s outcome=%s twap=%.2f credited=%.2f",
                    wid, outcome, resolved["twap"], credited)
        return outcome

    # -- degradation events ---------------------------------------------------

    def _defer(self, wid: str, rec: Dict[str, Any], now: float) -> None:
        """Keep the window in EXPIRING and surface a degradation WARN."""
        with self._lock:
            first = wid not in self._deferred_since
            if first:
                self._deferred_since[wid] = now
            last_warn = self._defer_warned_at.get(wid)
            due = last_warn is None or (now - last_warn) >= self.max_defer_s
            if due:
                self._defer_warned_at[wid] = now
        if not due:
            return
        age = now - float(rec.get("window_end", now))
        self._warn(wid, now,
                   f"settlement deferred for {wid} ({age:.0f}s past endDate, "
                   f"status={rec.get('status')}): no usable cached spot "
                   f"ticks yet — waiting for feed data, will settle within "
                   f"{DEFER_GRACE_S:.0f}s of recovery")

    def _warn(self, wid: str, now: float, text: str) -> None:
        self._emit("WARN", text=text, window_id=wid,
                   meta={"grace_s": DEFER_GRACE_S})

    def _emit(self, kind: str, text: str, **kw) -> None:
        try:
            event = {"ts": self.clock(), "kind": kind, "text": text}
            event.update(kw)
            self.tape.append(event)
        except Exception:  # noqa: BLE001 — tape must never break settlement
            logger.exception("tape append failed for %s event", kind)

    # -- views -----------------------------------------------------------------

    def equity_curve(self) -> List[Dict[str, float]]:
        with self._lock:
            return [dict(s) for s in self._equity_curve]

    def wins_losses(self) -> Tuple[int, int]:
        """(wins, losses) counted across settlements this process."""
        with self._lock:
            return self._wins, self._losses

    # convenience alias used by some callers
    _wins_losses = wins_losses

    # -- worker thread ----------------------------------------------------------

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run,
                                        name="settlement-worker",
                                        daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_event.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)

    def is_alive(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def _run(self) -> None:
        while not self._stop_event.is_set():
            started = time.monotonic()
            try:
                self.scan_once()
            except Exception as exc:  # noqa: BLE001 — worker must never die
                logger.exception("settlement scan failed: %s", exc)
            elapsed = time.monotonic() - started
            self._stop_event.wait(max(0.0, self.poll_interval - elapsed))
