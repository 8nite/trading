"""Append-only, capped event tape (architecture §2.2 tape.py).

Structured events feed the live execution ticker, the Sankey counters and the
persistence layer. Rules enforced here:

* every event carries ``ts`` and ``kind``;
* every kind except ``INFO`` must also carry at least one of ``symbol`` /
  ``window_id`` **and** a non-empty ``text``;
* the log is capped (~500 events by default) — appending beyond the cap evicts
  the oldest entries;
* ids are strictly increasing; snapshot order == insertion order.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any, Dict, Iterable, List, Optional

#: All sanctioned tape kinds (architecture §2.2; ``REJECT`` added by the
#: broker feature for order-rejection events; ``WARN`` added by the settlement
#: worker for stale-feed / degradation events).
TAPE_KINDS = (
    "FILL",
    "QUOTE",
    "CUT_UP_RISK",
    "CUT_DOWN_RISK",
    "HEDGE_ADD",
    "MINT_SET",
    "SETTLE",
    "CANCEL",
    "REJECT",
    "WARN",
    "INFO",
    "HALT",
    "RESUME",
    "SHADOW",
)

_IDENTIFIER_KINDS = frozenset(TAPE_KINDS) - {"INFO"}
_DEFAULT_MAX_EVENTS = 500


class TapeEventError(ValueError):
    """Raised when an event violates the required-fields contract."""


class TapeLog:
    """Thread-safe capped append-only event log.

    Instances default to a shared process-wide backing buffer so every
    producer (broker, risk, settlement, ...) appends into one tape. Pass
    ``shared=False`` for an isolated log (unit tests).
    """

    _shared_instance: Optional["TapeLog"] = None

    def __init__(self, max_events: int = _DEFAULT_MAX_EVENTS,
                 shared: bool = True):
        if max_events < 1:
            raise ValueError("max_events must be >= 1")
        if shared:
            with self._class_lock():
                lone = TapeLog._shared_instance
                if lone is None:
                    lone = TapeLog(max_events=max_events, shared=False)
                    TapeLog._shared_instance = lone
                self.__dict__.update(lone.__dict__)
                return
        self._max = max_events
        self._events: deque = deque(maxlen=max_events)
        # Boxed counter: sharing copies ``__dict__`` across instances, so the
        # id must live in a shared mutable cell — an unboxed int would be
        # snapshotted per instance and produce duplicate ids in the stream.
        self._next_id_cell = [1]
        self._lock = threading.RLock()

    @property
    def _next_id(self) -> int:
        return self._next_id_cell[0]

    @_next_id.setter
    def _next_id(self, value: int) -> None:
        self._next_id_cell[0] = int(value)

    @classmethod
    def _class_lock(cls) -> threading.Lock:
        if getattr(cls, "_cls_lock", None) is None:
            cls._cls_lock = threading.Lock()
        return cls._cls_lock

    # -- writing -----------------------------------------------------------

    def append(self, event: Dict[str, Any]) -> Dict[str, Any]:
        """Validate *event*, stamp it with a monotonic id, store it.

        Returns the stored copy (with id). Raises :class:`TapeEventError`
        (a ValueError) on contract violations. The original dict is not mutated.
        """
        ev = dict(event or {})
        ts = ev.get("ts")
        if not isinstance(ts, (int, float)):
            raise TapeEventError(
                f"ts is a required numeric field, got {ts!r}")
        kind = ev.get("kind")
        if kind not in TAPE_KINDS:
            raise TapeEventError(
                f"kind must be one of {TAPE_KINDS}, got {kind!r}")

        symbol = ev.get("symbol")
        window_id = ev.get("window_id")
        text = ev.get("text")

        has_identifier = bool(symbol) or bool(window_id)
        if kind in _IDENTIFIER_KINDS:
            if not has_identifier:
                raise TapeEventError(
                    f"{kind} events require symbol or window_id")
            if not isinstance(text, str) or not text.strip():
                raise TapeEventError(f"{kind} events require non-empty text")

        with self._lock:
            stored = {
                "id": self._next_id_cell[0],
                "ts": float(ts),
                "kind": kind,
                "symbol": symbol,
                "window_id": window_id,
                "text": str(text) if text is not None else "",
                "meta": ev.get("meta") or {},
            }
            self._events.append(stored)
            self._next_id_cell[0] += 1
            return dict(stored)

    def info(self, text: str, **meta) -> Dict[str, Any]:
        """Convenience helper for INFO events."""
        return self.append({"kind": "INFO", "text": text, "meta": meta})

    # -- reading -----------------------------------------------------------

    def snapshot(self, limit: Optional[int] = None,
                 kinds: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
        """Copy of events in insertion (ascending id) order.

        ``limit`` returns the most recent N events (still ascending);
        ``kinds`` filters to the given kinds before limiting.
        """
        kinds = set(kinds) if kinds is not None else None
        with self._lock:
            events = [dict(e) for e in self._events]
        if kinds is not None:
            events = [e for e in events if e["kind"] in kinds]
        if limit is not None and limit >= 0:
            events = events[-limit:] if limit else []
        return events

    def latest_id(self) -> int:
        with self._lock:
            return self._next_id_cell[0] - 1

    def __len__(self):
        with self._lock:
            return len(self._events)
