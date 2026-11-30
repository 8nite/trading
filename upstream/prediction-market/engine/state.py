"""EngineState — the single in-process state container (architecture §2.3).

One singleton holds the latest snapshots for all engine sections:

``windows``   discovered ContractWindow dicts (keyed by window id)
``spots``     latest spot ticks per asset (BTC/ETH)
``books``     latest CLOB book snapshots per token id
``fair``      model fair P(Up) (+ confidence, contributions) per token/window
``broker``    open orders / fills / positions / cash ledger
``risk``      drawdown index, exposure caps telemetry
``tape``      the shared :class:`~engine.tape.TapeLog`
``equity``    equity curve samples (ts, equity)
``latency``   rolling ingest→decision latency stats

Each section is guarded by its own ``threading.RLock``; readers copy under the
lock and never hold it across I/O or long computation.

Performance note (VAL-ENG-022): ``books_snapshot`` returns a lightweight
read-only live *view* instead of a recursive deep copy — the books section is
the hottest read path in the engine (once per resting order per match pass,
per strategy leg, per feature), and deep-copying every level on every lookup
was measurable tick cost. Writers still replace whole book dicts (never
mutate a stored one), so readers observe either the old or the new dict,
never a torn entry.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping
from typing import Any, Dict, Iterator, List, Optional

from engine.tape import TapeLog

_LATENCY_WINDOW = 200  # rolling samples kept for median/p95


def _copy(value):
    if isinstance(value, dict):
        return {k: _copy(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_copy(v) for v in value]
    return value


class _LiveMapView(Mapping):
    """Read-only live mapping over ``{token: book_dict}``.

    Reads take the section lock only to fetch one reference — values are the
    stored (never-mutated) dicts themselves, so no deep copy happens.
    """

    __slots__ = ("_lock", "_data")

    def __init__(self, lock: threading.RLock, data: Dict[str, Dict[str, Any]]) -> None:
        self._lock = lock
        self._data = data

    def __getitem__(self, key):
        with self._lock:
            return self._data[key]

    def __iter__(self) -> Iterator[str]:
        with self._lock:
            return iter(list(self._data.keys()))

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)

    def get(self, key, default=None):
        with self._lock:
            return self._data.get(key, default)

    def __contains__(self, key) -> bool:
        with self._lock:
            return key in self._data


class EngineState:
    """Thread-safe container of the latest engine snapshots."""

    def __init__(self) -> None:
        self.windows_lock = threading.RLock()
        self.spots_lock = threading.RLock()
        self.books_lock = threading.RLock()
        self.fair_lock = threading.RLock()
        self.broker_lock = threading.RLock()
        self.gas_lock = threading.RLock()
        self.risk_lock = threading.RLock()
        self.tape_lock = threading.RLock()
        self.equity_lock = threading.RLock()
        self.latency_lock = threading.RLock()

        self.windows: Dict[str, Dict[str, Any]] = {}
        self.spots: Dict[str, Dict[str, Any]] = {}
        self.books: Dict[str, Dict[str, Any]] = {}
        self.fair: Dict[str, Dict[str, Any]] = {}
        self.broker: Dict[str, Any] = {
            "open_orders": [],
            "fills": [],
            "positions": {},
            "deposited": 0.0,
            "cash": 0.0,
            "realized_pnl": 0.0,
            "unrealized_pnl": 0.0,
            "equity": 0.0,
        }
        # Live Polygon execution cost per on-chain order (GasOracle writes,
        # PaperBroker reads per fill). 0.0 until the first refresh lands.
        self.gas: Dict[str, Any] = {
            "usd_per_order": 0.0,
            "gas_price_wei": None,
            "pol_usd": None,
            "gas_per_order": 140000,
            "stale": True,
            "ts": 0.0,
        }
        self.risk: Dict[str, Any] = {
            "drawdown_index": 0.0,
            "gross_exposure_usd": 0.0,
            "residual_pct": 0.0,
            "up_pct": 0.0,
            "down_pct": 0.0,
            "matched_pct": 0.0,
            "wins": 0,
            "losses": 0,
        }
        self.tape = TapeLog()
        self.equity: List[Dict[str, Any]] = []
        self.latency: Dict[str, Any] = {"median_ms": 0.0, "p95_ms": 0.0}
        self._latency_samples: List[float] = []

    # -- singleton -----------------------------------------------------------

    _instance: Optional["EngineState"] = None
    _instance_lock = threading.Lock()

    @classmethod
    def instance(cls) -> "EngineState":
        """Process-wide singleton accessor."""
        inst = cls._instance
        if inst is None:
            with cls._instance_lock:
                inst = cls._instance
                if inst is None:
                    inst = cls._instance = cls()
        return inst

    # -- windows -------------------------------------------------------------

    def upsert_window(self, window: Dict[str, Any]) -> None:
        wid = window.get("id")
        if not wid:
            raise ValueError("window requires an 'id'")
        with self.windows_lock:
            merged = dict(self.windows.get(wid) or {})
            merged.update(window)
            self.windows[wid] = merged

    def windows_snapshot(self) -> Dict[str, Dict[str, Any]]:
        with self.windows_lock:
            return _copy(self.windows)

    def window_statuses(self) -> Dict[str, Any]:
        """wid -> status only, no deepcopy — for the per-cycle scan.

        windows_snapshot() deep-copies every record (O(n) incl. settled
        history); the broadcaster lifecycle scan runs ~4Hz and only needs
        statuses. Transition detail comes from window_copy() on the rare
        changed wid.
        """
        with self.windows_lock:
            return {wid: (rec.get("status") if isinstance(rec, dict) else None)
                    for wid, rec in self.windows.items()}

    def window_copy(self, window_id: str) -> Dict[str, Any]:
        """Deep copy of one window record (transition detail on demand)."""
        with self.windows_lock:
            rec = self.windows.get(str(window_id))
            return _copy(rec) if isinstance(rec, dict) else {}

    def window_counts(self) -> Dict[str, int]:
        """O(n) count scan, no deep copy — for the probe path.

        health() must not build_state_payload (deep-copies the unbounded
        settled-window history); counts are all probes need.
        """
        with self.windows_lock:
            total = len(self.windows)
            active = sum(
                1 for r in self.windows.values()
                if isinstance(r, dict)
                and r.get("status") in ("ACTIVE", "EXPIRING"))
        return {"windows": total, "active_windows": active}

    def live_windows_snapshot(self) -> Dict[str, Dict[str, Any]]:
        """Non-terminal windows only — for the per-tick hot path.

        SETTLED rows accumulate unboundedly (terminal history needs them,
        the tick doesn't: every consumer filters ACTIVE/EXPIRING). Copying
        13k+ settled rows every second drove ticks to ~9s median.
        """
        with self.windows_lock:
            return _copy({wid: rec for wid, rec in self.windows.items()
                          if not (isinstance(rec, dict)
                                  and rec.get("status") == "SETTLED")})

    # -- spots ---------------------------------------------------------------

    def update_spot(self, asset: str, tick: Dict[str, Any]) -> None:
        with self.spots_lock:
            entry = dict(self.spots.get(asset) or {})
            entry.update(tick)
            self.spots[asset] = entry

    def spots_snapshot(self) -> Dict[str, Dict[str, Any]]:
        with self.spots_lock:
            return _copy(self.spots)

    # -- books ---------------------------------------------------------------

    def update_book(self, token_id: str, book: Dict[str, Any]) -> None:
        """Replace one token's stored book dict (writers never mutate a
        stored entry in place — readers of the live view stay torn-free)."""
        with self.books_lock:
            self.books[str(token_id)] = dict(book)

    def books_snapshot(self) -> "_LiveMapView":
        """Live read-only mapping over the latest books (O(active) reads).

        Hot-path contract: per-token lookups cost one lock acquisition and
        zero deep copies. Callers must treat the returned view as read-only;
        mutating attempts raise ``TypeError``.
        """
        return _LiveMapView(self.books_lock, self.books)

    # -- fair ----------------------------------------------------------------

    def set_fair(self, key: str, value: Dict[str, Any]) -> None:
        with self.fair_lock:
            self.fair[key] = dict(value)

    def fair_snapshot(self) -> Dict[str, Dict[str, Any]]:
        with self.fair_lock:
            return _copy(self.fair)

    def fair_blocks(self, ids) -> Dict[str, Dict[str, Any]]:
        """Copies of fair blocks for *ids* only — for the per-tick hot path.

        fair_snapshot() deep-copies every block ever modeled (O(13k) on
        long-lived processes); the tick only ever needs live windows.
        """
        with self.fair_lock:
            return {wid: _copy(self.fair[wid]) for wid in ids
                    if wid in self.fair}

    def prune_windows(self, max_age_s: float, now: float) -> int:
        """Drop SETTLED window rows that ended over *max_age_s* ago.

        In-place under one lock hold (no copy): the registry otherwise
        grows forever (14k rows deep-copied + serialized on every
        broadcast/REST read) while every consumer only needs live rows
        plus recent history (terminal matrix shows 24). Storage keeps the
        full durable record; rows without ``window_end`` are kept.
        """
        cutoff = float(now) - float(max_age_s)
        with self.windows_lock:
            stale = [wid for wid, rec in self.windows.items()
                     if isinstance(rec, dict)
                     and rec.get("status") == "SETTLED"
                     and rec.get("window_end") is not None
                     and float(rec["window_end"]) < cutoff]
            for wid in stale:
                del self.windows[wid]
            return len(stale)

    def prune_fair(self, max_age_s: float, now: float) -> int:
        """Drop fair blocks whose window ended over *max_age_s* ago.

        In-place under one lock hold (no copy): settled-window fair
        history is terminal-review data with a shelf life, not tick
        input. Returns rows dropped. Blocks without a ``window_end``
        (legacy) are kept.
        """
        cutoff = float(now) - float(max_age_s)
        with self.fair_lock:
            stale = [wid for wid, blk in self.fair.items()
                     if isinstance(blk, dict)
                     and blk.get("window_end") is not None
                     and float(blk["window_end"]) < cutoff]
            for wid in stale:
                del self.fair[wid]
            return len(stale)

    # -- broker --------------------------------------------------------------

    def broker_update(self, **fields: Any) -> None:
        with self.broker_lock:
            self.broker.update(fields)

    def broker_snapshot(self) -> Dict[str, Any]:
        with self.broker_lock:
            return _copy(self.broker)

    def broker_scalars(self) -> Dict[str, float]:
        """Money fields only — no fills/positions/orders copies.

        broker_snapshot() deep-copies the fills ledger (O(200k) after long
        sessions); oversight polling must use this instead.
        """
        with self.broker_lock:
            b = self.broker
            return {
                "deposited": float(b.get("deposited", 0.0)),
                "cash": float(b.get("cash", 0.0)),
                "realized_pnl": float(b.get("realized_pnl", 0.0)),
                "unrealized_pnl": float(b.get("unrealized_pnl", 0.0)),
                "equity": float(b.get("equity", 0.0)),
            }

    def broker_positions_snapshot(self) -> Dict[str, Dict[str, Any]]:
        """Positions only — for the per-tick inventory feature.

        Same fills-ledger rationale as broker_scalars(): the tick needs
        positions, never the ledger.
        """
        with self.broker_lock:
            return _copy(self.broker.get("positions") or {})

    # -- gas -------------------------------------------------------------------

    def gas_update(self, **fields: Any) -> None:
        with self.gas_lock:
            self.gas.update(fields)

    def gas_snapshot(self) -> Dict[str, Any]:
        with self.gas_lock:
            return _copy(self.gas)

    # -- risk ------------------------------------------------------------------

    def risk_update(self, **fields: Any) -> None:
        with self.risk_lock:
            self.risk.update(fields)

    def risk_snapshot(self) -> Dict[str, Any]:
        with self.risk_lock:
            return _copy(self.risk)

    # -- tape ------------------------------------------------------------------

    def tape_snapshot(self, limit: Optional[int] = None,
                      kinds: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        return self.tape.snapshot(limit=limit, kinds=kinds)

    # -- equity ------------------------------------------------------------------

    def append_equity(self, ts: float, equity: float) -> None:
        with self.equity_lock:
            self.equity.append({"ts": float(ts), "equity": float(equity)})

    def equity_snapshot(self) -> List[Dict[str, Any]]:
        with self.equity_lock:
            return _copy(self.equity)

    # -- latency -------------------------------------------------------------

    def record_latency(self, ms: float) -> None:
        """Record one ingest→decision span and recompute rolling median/p95."""
        ms = float(ms)
        with self.latency_lock:
            self._latency_samples.append(ms)
            if len(self._latency_samples) > _LATENCY_WINDOW:
                del self._latency_samples[:-_LATENCY_WINDOW]
            samples = sorted(self._latency_samples)

        n = len(samples)
        if n == 0:
            median, p95 = 0.0, 0.0
        elif n == 1:
            median = p95 = samples[0]
        else:
            mid = n // 2
            median = samples[mid] if n % 2 else (samples[mid - 1] + samples[mid]) / 2.0
            idx = min(n - 1, max(0, int(round(0.95 * (n - 1)))))
            p95 = samples[idx]

        with self.latency_lock:
            self.latency = {"median_ms": round(median, 3), "p95_ms": round(p95, 3)}

    def latency_snapshot(self) -> Dict[str, Any]:
        with self.latency_lock:
            return dict(self.latency)


#: Module-level convenience accessor for the process-wide singleton.
def get_state() -> EngineState:
    return EngineState.instance()


def reset_state_for_tests() -> None:
    """Drop the singleton + the shared tape's backing buffer (test
    scaffolding only — never call in production paths).

    Clearing ``TapeLog._shared_instance`` matters now that every engine
    component appends to ONE shared log: without this, events from earlier
    tests leak into later tests' kind/count assertions.
    """
    with EngineState._instance_lock:
        EngineState._instance = None
        TapeLog._shared_instance = None
