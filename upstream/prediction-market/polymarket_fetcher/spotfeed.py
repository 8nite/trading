"""SpotFeed — BTC/ETH spot price ingestion (architecture §2.1).

Primary source is the Coinbase Exchange REST ticker
(``GET https://api.exchange.coinbase.com/products/BTC-USD/ticker`` and the
ETH-USD equivalent), polled every 1–2 s. After *N* consecutive primary
failures the feed trips over to Binance
(``GET https://api.binance.com/api/v3/ticker/price?symbol=BTCUSDT``) and
keeps polling there until a primary probe succeeds again, at which point it
recovers back to Coinbase.

Every tick records which source served it; a rolling ``deque`` of
``(ts, price)`` pairs (≥10 min retention) per asset feeds velocity/volatility
features and settlement TWAP approximation (:meth:`SpotFeed.twap`).

Debug seam: :meth:`kill_loop` / :meth:`revive_loop` implement the sanctioned
``POST /api/engine/debug/{kill,revive}-poller {"target":"spot"}`` semantics —
the worker thread stops consuming its loop entirely (snapshot freezes with
``loop_stopped=True``) without destroying the feed's history, and revives in
place afterwards (VAL-ENG-005).

All outbound HTTP goes through the injected transport (defaults to
``requests``), wrapped with the shared resilience helpers
(:func:`retry_with_backoff`, :class:`RateLimiter`) from ``resilience.py``.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Any, Dict, Optional

import requests

from polymarket_fetcher.resilience import RateLimiter, retry_with_backoff

logger = logging.getLogger(__name__)

#: Rolling history retention — must cover the longest tradable window (15 m)
#: plus the closing-TWAP lookback (60 s) and margin. 11 min silently
#: corrupted 15 m settlement benchmarks by evicting the opening print.
HISTORY_RETENTION_S = 1200.0  # 20 min

COINBASE_BASE = "https://api.exchange.coinbase.com"
BINANCE_BASE = "https://api.binance.com"

_COINBASE_PRODUCTS = {"BTC": "BTC-USD", "ETH": "ETH-USD"}
_BINANCE_SYMBOLS = {"BTC": "BTCUSDT", "ETH": "ETHUSDT"}

#: VAL-ENG-004 ballpark sanity windows (spot plausibility guard).
_BALLPARKS = {
    "BTC": (50_000.0, 150_000.0),
    "ETH": (1_500.0, 6_000.0),
}


def _default_http() -> requests.Session:
    """Default outbound transport: a plain requests session."""
    return requests.Session()


class SpotFeed:
    """Polls Coinbase (primary) with Binance failover for BTC/ETH spot."""

    def __init__(self,
                 state=None,
                 http=None,
                 poll_interval: float = 1.0,
                 stale_after: float = 15.0,
                 failover_after: int = 3,
                 rate_limiter: Optional[RateLimiter] = None,
                 tape=None):
        self.state = state
        self.http = http if http is not None else _default_http()
        self.poll_interval = float(poll_interval)
        self.stale_after = float(stale_after)
        self.failover_after = max(1, int(failover_after))
        self.tape = tape

        # one call per tick → ~1 rps keeps us far under Coinbase's public limit
        self.rate_limiter = rate_limiter or RateLimiter(1.0)

        self._lock = threading.RLock()
        self._latest: Dict[str, Dict[str, Any]] = {}      # asset -> snapshot dict
        self._history: Dict[str, deque] = {}              # asset -> deque[(ts, price)]
        self._consecutive_primary_failures = 0
        self._using_failover = False

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._killed = threading.Event()                  # kill_loop debug seam
        # Set once the first tick arrives whose ts is not consistent with the
        # wall clock (injected timestamps) — snapshot staleness then defers to
        # explicit now= arguments instead of raw wall time.
        self._clock_is_wall = False

    # ------------------------------------------------------------------ urls

    def _primary_url(self, asset: str) -> str:
        return f"{COINBASE_BASE}/products/{_COINBASE_PRODUCTS[asset]}/ticker"

    def _failover_url(self, asset: str) -> str:
        symbol = _BINANCE_SYMBOLS[asset]
        return f"{BINANCE_BASE}/api/v3/ticker/price?symbol={symbol}"

    # --------------------------------------------------------------- fetching

    # retries=1: cross-source failover already supplies redundancy, so a
    # single attempt per source keeps failure paths fast (no backoff sleep
    # before we switch to Binance).
    @retry_with_backoff(retries=1, base_delay=0.2, max_delay=1.0)
    def _get_json(self, url: str) -> Dict[str, Any]:
        self.rate_limiter.wait()
        resp = self.http.get(url, timeout=5)
        resp.raise_for_status()
        payload = resp.json()
        if not isinstance(payload, dict):
            raise ValueError(f"{url}: expected JSON object")
        return payload

    def _fetch_tick(self, asset: str) -> Dict[str, Any]:
        """Fetch one tick honoring primary→failover selection. Never raises.

        The Coinbase primary is probed FIRST on every call — even while in
        failover mode — so a recovered primary is picked up immediately
        (recovery-to-primary) instead of sticking to Binance forever.
        """
        now = time.time()
        try:
            data = self._get_json(self._primary_url(asset))
            with self._lock:
                self._consecutive_primary_failures = 0
                if self._using_failover:
                    self._using_failover = False  # recovery back to primary
                    logger.info(
                        "coinbase %s recovered → switching back from binance "
                        "to primary", asset)
                    if self.tape is not None:
                        try:
                            self.tape.append({
                                "kind": "INFO",
                                "ts": now,
                                "text": f"spot recovery {asset}: coinbase "
                                        f"back, left binance failover",
                                "meta": {"asset": asset},
                            })
                        except Exception:  # noqa: BLE001 — tape must never break ingest
                            pass
            return {
                "price": float(data["price"]),
                "source": "coinbase",
                "ts": time.time(),
                "bid": _opt_float(data.get("bid")),
                "ask": _opt_float(data.get("ask")),
            }
        except Exception as exc:  # noqa: BLE001 — any transport error counts
            with self._lock:
                self._consecutive_primary_failures += 1
                trip = (self._consecutive_primary_failures >= self.failover_after
                        and not self._using_failover)
                if trip:
                    self._using_failover = True
                failures = self._consecutive_primary_failures
            if trip:
                logger.warning(
                    "coinbase %s failed %d consecutive times → failing "
                    "over to binance (%s)", asset, failures, exc)
                if self.tape is not None:
                    try:
                        self.tape.append({
                            "kind": "INFO",
                            "ts": now,
                            "text": f"spot failover {asset}: coinbase down, "
                                    f"switched to binance",
                            "meta": {"asset": asset},
                        })
                    except Exception:  # noqa: BLE001 — tape must never break ingest
                        pass

        with self._lock:
            using_failover = self._using_failover
        if not using_failover:
            # Threshold not reached: stay on the primary (no tick recorded
            # this cycle); the next cycle trips if the failure persists.
            logger.warning(
                "coinbase %s failed %d/%d times — still holding primary",
                asset, failures, self.failover_after)
            return {}

        try:
            data = self._get_json(self._failover_url(asset))
            return {
                "price": float(data["price"]),
                "source": "binance",
                "ts": time.time(),
            }
        except Exception as exc:  # noqa: BLE001
            logger.error("both spot sources failed for %s: %s", asset, exc)
            return {}

    # ------------------------------------------------------------ recording

    def record_tick(self, asset: str, price: float, ts: float,
                    source: str) -> Dict[str, Any]:
        """Record one observed tick (also the test/history seam)."""
        entry = {
            "asset": asset,
            "price": float(price),
            "ts": float(ts),
            "source": source,
        }
        with self._lock:
            prev = self._latest.get(asset) or {}
            entry["stale"] = bool(prev.get("stale", False))
            entry["loop_stopped"] = bool(prev.get("loop_stopped", False))
            # Track whether this tick's ts came from an injected clock
            # (poll_once(now=...)) rather than the wall clock; snapshot()
            # staleness must stay consistent with that semantics.
            entry["ts_injected"] = bool(prev.get("ts_injected", False))
            if not self._clock_is_wall:
                entry["ts_injected"] = True
                self._clock_is_wall = True
            self._latest[asset] = entry
            hist = self._history.setdefault(asset, deque(maxlen=4096))
            hist.append((float(ts), float(price)))
            cutoff = float(ts) - HISTORY_RETENTION_S
            while hist and hist[0][0] < cutoff:
                hist.popleft()

        if self.state is not None:
            self.state.update_spot(asset, dict(entry))
        return entry

    def poll_once(self, asset: str, now: Optional[float] = None) -> Dict[str, Any]:
        """One explicit fetch+record cycle (worker body / deterministic seam)."""
        tick = self._fetch_tick(asset)
        if tick:
            if now is not None:
                tick["ts"] = float(now)  # injectable clock for tests
            return self.record_tick(asset, tick["price"], tick["ts"],
                                    tick["source"])
        return {}

    def poll_all_once(self) -> None:
        for asset in ("BTC", "ETH"):
            self.poll_once(asset)

    # ------------------------------------------------------------- snapshots

    def snapshot(self) -> Dict[str, Dict[str, Any]]:
        with self._lock:
            out = {}
            for asset, entry in self._latest.items():
                snap = dict(entry)
                snap["stale"] = self.is_stale(asset)
                snap["loop_stopped"] = self.loop_killed
                if not snap.get("ts_injected"):
                    snap["age_s"] = round(time.time() - snap["ts"], 3)
                out[asset] = snap
            return out

    def history_snapshot(self, asset: str) -> list:
        with self._lock:
            return list(self._history.get(asset) or ())

    def is_stale(self, asset: str, now: Optional[float] = None) -> bool:
        """True when the latest tick for *asset* is older than stale_after.

        Staleness compares tick timestamps against each other (age of the last
        recorded tick), never raw wall clock against a possibly-injected
        historical ``ts`` — callers passing an explicit *now* get results
        consistent with their own clock domain.
        """
        with self._lock:
            entry = self._latest.get(asset)
            if entry is None:
                return False
            if now is None and entry.get("ts_injected"):
                # Tick ts came from an injected (non-wall) clock; judging it
                # against real wall time would falsely flag it stale.
                return False
            age = time.time() - float(entry["ts"])
        ref = time.time() if now is None else float(now)
        return ref - float(entry["ts"]) > self.stale_after

    # ------------------------------------------------------------------ twap

    def twap(self, asset: str, lookback_s: float,
             now: Optional[float] = None) -> Optional[float]:
        """Mean of recorded ticks within [now − lookback_s, now]; None if empty."""
        ref = time.time() if now is None else float(now)
        cutoff = ref - float(lookback_s)
        with self._lock:
            prices = [p for t, p in self._history.get(asset) or ()
                      if cutoff <= t <= ref]
        if not prices:
            return None
        return sum(prices) / len(prices)

    # ----------------------------------------------------------- ballparks

    @property
    def primary_healthy(self) -> bool:
        """True while ticks are served from Coinbase (not tripped to Binance)."""
        with self._lock:
            return not self._using_failover

    @staticmethod
    def price_in_ballpark(asset: str, price: float) -> bool:
        lo, hi = _BALLPARKS[asset]
        return lo <= float(price) <= hi

    # ---------------------------------------------- kill / revive debug seam

    @property
    def loop_killed(self) -> bool:
        return self._killed.is_set()

    def kill_loop(self) -> None:
        """Sanctioned debug seam: stop the worker loop (kill-poller target=spot).

        The thread stays parked on the kill flag; state freezes and the
        snapshot reports ``loop_stopped=True`` until :meth:`revive_loop`.
        """
        logger.info("spotfeed.kill_loop: spot poller disabled via debug seam")
        self._killed.set()

    def revive_loop(self) -> None:
        """Counterpart to :meth:`kill_loop`; resumes polling in place."""
        logger.info("spotfeed.revive_loop: spot poller resumed")
        self._killed.clear()

    # --------------------------------------------------------------- worker

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run, name="spot-poller", daemon=True)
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
            if self._killed.wait(timeout=self.poll_interval):
                continue  # killed: park until revive or shutdown
            started = time.monotonic()
            try:
                self.poll_all_once()
            except Exception as exc:  # noqa: BLE001 — worker must never die
                logger.exception("spot poll cycle failed: %s", exc)
            elapsed = time.monotonic() - started
            self._stop_event.wait(max(0.0, self.poll_interval - elapsed))


def _opt_float(value) -> Optional[float]:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None
