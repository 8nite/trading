"""ClobClient — CLOB order-book ingestion (architecture §2.1).

Talks to the public Polymarket CLOB API (``https://clob.polymarket.com``,

unauthenticated). One instance per tick fetches **all** active outcome tokens
in a single batched call:

* preferred: ``POST /books`` with ``[{"token_id": ...}, ...]`` — one request
  for the whole book set, returning an array aligned to the request order.

Outbound pacing is **non-blocking**: batch POSTs are spaced at least
``config.ENGINE_CLOB_MIN_INTERVAL_S`` apart, but a caller arriving sooner is
paced *out* (skipped; the negative-result cache keeps serving books) rather
than put to sleep — a sleeping fetch sat inside the timed strategy tick and
was the dominant VAL-ENG-022 latency term. A failed batch transport
negative-caches every requested token for this cycle instead of fanning out
per-token ``GET /book`` calls.

Book parsing follows the verified live wire format (research
§2.2–2.3): every price/size is a *string*, ``bids`` arrive ascending with the
best (highest) bid LAST and the ask side arrives price-descending — so the
best (lowest) ask sits at the far end of the list. Parsing normalizes both
sides ascending by price and derives best quotes as max(bids)/min(asks),
making it correct regardless of the exact wire ordering. Near resolution one
side can be empty — best quote/mid then degrade to ``None`` instead of a
fabricated extreme.

Depth metrics use the top-N levels *nearest the touch* (highest bids, lowest
asks; ``DEFAULT_TOP_N_LEVELS = 2``), computing best bid/ask, mid, top-N depth
totals and the depth imbalance ``(bidDepth − askDepth) / (bidDepth +
askDepth)`` (+1 all-bid, −1 all-ask, 0 balanced/empty). **Prices are
converted to INTEGER CENTS here** (round(price × 100)) — this module is the
engine's single unit-conversion layer (architecture §3.2); downstream
consumers receive true cents. Snapshots mirror into ``EngineState.books``
when a state is attached.

Optional extras: :meth:`ClobClient.get_price_history` wraps
``GET /prices-history?market=<token>&interval=&fidelity=`` (note: the
parameter is named ``market`` despite taking a clob token id).

All outbound HTTP goes through the injected transport (defaults to
``requests``). ``retry_with_backoff`` / ``RateLimiter`` remain available for
optional callers, but the hot ingest path performs no sleeps: pacing is the
non-blocking gate described above.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Dict, List, Optional, Sequence

import requests

from engine.config import config
from polymarket_fetcher.resilience import RateLimiter, retry_with_backoff

logger = logging.getLogger(__name__)

CLOB_BASE = "https://clob.polymarket.com"

#: Depth-imbalance window: how many top-of-book levels count as "top N".
DEFAULT_TOP_N_LEVELS = 2


def _cents(value):
    """Wire price (decimal probability string/number) → integer cents."""
    f = _f(value)
    return None if f is None else int(round(f * 100))

#: How long a token's failed fetch (404 / network error) suppresses further
#: attempts. Retired outcome tokens (their window ended/settled) answer
#: ``GET /book`` with a slow 404 forever; re-polling them every tick burns
#: the rate-limiter budget and inflates the tick span (VAL-ENG-022).
DEFAULT_NEGATIVE_TTL_S = 120.0

#: Default minimum spacing between outbound batch POSTs (seconds). Kept in
#: lockstep with ``config.ENGINE_CLOB_MIN_INTERVAL_S`` at call time so the
#: env var stays the single boot-time source of truth; the constructor
#: argument remains available for tests/isolated drivers.
DEFAULT_MIN_INTERVAL_S = 0.9


def _default_http() -> requests.Session:
    """Default outbound transport: a plain requests session."""
    return requests.Session()


def _f(value: Any) -> Optional[float]:
    """Cast a stringly-typed wire number to float; None on failure."""
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


class ClobClient:
    """Batched public-CLOB book fetcher + parser."""

    def __init__(self,
                 state=None,
                 http=None,
                 rate_limiter: Optional[RateLimiter] = None,
                 tape=None,
                 negative_ttl_s: Optional[float] = None,
                 min_interval_s: Optional[float] = None):
        self.state = state
        self.http = http if http is not None else _default_http()
        # one batched POST per tick → ~0.5 rps ceiling keeps us far under
        # limits. Enforcement is NON-BLOCKING (see _pace_out): a caller
        # arriving sooner than the spacing window is paced OUT — skipped for
        # this cycle, negative-cache style — never put to sleep inside the
        # strategy tick. The old RateLimiter(0.5).wait() slept up to 2 s
        # inside every fetch_books call and was the dominant VAL-ENG-022
        # latency term (~2 s per tick on top of all network time).
        self.rate_limiter = rate_limiter  # legacy seam; unused on hot path
        self.tape = tape
        self.negative_ttl_s = (float(negative_ttl_s)
                               if negative_ttl_s is not None
                               else DEFAULT_NEGATIVE_TTL_S)
        if min_interval_s is not None:
            self.min_interval_s = float(min_interval_s)
        elif getattr(config, "ENGINE_CLOB_MIN_INTERVAL_S", None) is not None:
            self.min_interval_s = float(config.ENGINE_CLOB_MIN_INTERVAL_S)
        else:
            self.min_interval_s = DEFAULT_MIN_INTERVAL_S
        # token_id -> monotonic time of the last failed fetch (negative-
        # result cache); such tokens are skipped until the TTL elapses.
        self._failed_until: Dict[str, float] = {}
        self._last_post_mono: float = 0.0     # outbound pacing watermark
        self._killed = threading.Event()      # kill_loop debug seam
        self._lock = threading.RLock()

    def _mono(self) -> float:
        import time
        return time.monotonic()

    def _mark_failed(self, token_id: str) -> None:
        with self._lock:
            self._failed_until[str(token_id)] = (
                self._mono() + self.negative_ttl_s)

    def _is_suppressed(self, token_id: str) -> bool:
        with self._lock:
            until = self._failed_until.get(str(token_id))
            return until is not None and self._mono() < until

    def suppressed_tokens(self) -> List[str]:
        """Token ids currently skipped by the negative-result cache."""
        with self._lock:
            return [t for t, u in self._failed_until.items()
                    if self._mono() < u]

    # ------------------------------------------- kill / revive debug seam

    @property
    def loop_killed(self) -> bool:
        """True while book refresh is disabled by the debug seam."""
        return self._killed.is_set()

    def kill_loop(self) -> None:
        """Sanctioned debug seam: stop refreshing CLOB books.

        ``fetch_books`` becomes an immediate no-op (empty dict, no wire
        call) while killed — simulating a book-feed outage for degradation
        tests. The negative cache and pacing watermarks are left untouched.
        """
        logger.info("clobclient.kill_loop: book poller disabled via "
                    "debug seam")
        self._killed.set()

    def revive_loop(self) -> None:
        """Counterpart to :meth:`kill_loop`; resumes book fetching."""
        logger.info("clobclient.revive_loop: book poller resumed")
        self._killed.clear()

    # ------------------------------------------------------------------ urls

    def _pace_out(self) -> bool:
        """Non-blocking outbound pacing gate for the batch POST.

        Returns True when the caller may proceed (spacing window elapsed and
        the watermark claimed), False when it arrived too soon and is paced
        OUT of this cycle. Never sleeps: a sleeping fetch sat INSIDE the
        timed strategy tick and produced the round-1 ~44 s/tick readings.
        """
        if self.min_interval_s <= 0:
            with self._lock:
                self._last_post_mono = self._mono()
            return True
        now = self._mono()
        with self._lock:
            # 5ms jitter tolerance avoids false skips when the 1.0s poller
            # wakes slightly early around the 0.9s spacing boundary.
            if now - self._last_post_mono < max(0.0, self.min_interval_s - 0.005):
                return False                      # too soon → skip this cycle
            self._last_post_mono = now
            return True

    @staticmethod
    def _books_url() -> str:
        return f"{CLOB_BASE}/books"

    @staticmethod
    def _book_url(token_id: str) -> str:
        return f"{CLOB_BASE}/book?token_id={token_id}"

    @staticmethod
    def _prices_history_url(token_id: str, interval: str = "max",
                            fidelity: int = 1) -> str:
        return (f"{CLOB_BASE}/prices-history?market={token_id}"
                f"&interval={interval}&fidelity={int(fidelity)}")

    # -------------------------------------------------------------- fetching

    # retries=1: the poller re-fetches on its own cadence anyway; a single
    # attempt per cycle keeps failure paths fast. No rate-limiter sleep on
    # these paths — pacing is enforced by the non-blocking _pace_out gate in
    # fetch_books, so a blocked/slow call is a caller decision, never an
    # invisible stall inside the timed tick.
    def _get_json(self, url: str) -> Any:
        resp = self.http.get(url, timeout=5)
        resp.raise_for_status()
        return resp.json()

    def _post_json(self, url: str, body: Any) -> Any:
        resp = self.http.post(url, json=body, timeout=5)
        resp.raise_for_status()
        return resp.json()

    # --------------------------------------------------------------- parsing

    @staticmethod
    def parse_book(raw: Dict[str, Any],
                   top_n_levels: int = DEFAULT_TOP_N_LEVELS) -> Dict[str, Any]:
        """Parse one raw CLOB book payload into numeric snapshot fields.

        Wire contract (research §2.3): stringly-typed DECIMAL PROBABILITY
        prices ("0.99".."0.01") with integer-share sizes; bids are listed
        ascending (best bid = last element) and asks descending (the best —
        lowest — ask is at the far end of the list); either side may be
        missing or empty near resolution. Prices are converted ONCE, here,
        into INTEGER CENTS (round(price × 100)) — the engine's canonical unit
        contract (architecture §3.2) — so every consumer downstream sees
        true cents. Both sides are normalized ascending by price and best
        quotes derived as max(bids) / min(asks).
        """
        bids_raw = raw.get("bids") or []
        asks_raw = raw.get("asks") or []

        bids: List[Dict[str, float]] = []
        for level in bids_raw:
            price = _cents(level.get("price"))
            size = _f(level.get("size"))
            if price is None or size is None:
                continue
            if price < 1 or price > 99 or size <= 0:
                continue  # sub-tick / crossed / empty level: no executable quote
            bids.append({"price": price, "size": size})

        asks: List[Dict[str, float]] = []
        for level in asks_raw:
            price = _cents(level.get("price"))
            size = _f(level.get("size"))
            if price is None or size is None:
                continue
            if price < 1 or price > 99 or size <= 0:
                continue  # sub-tick / crossed / empty level: no executable quote
            asks.append({"price": price, "size": size})

        # Normalize ascending by price on both sides. Best bid = highest bid;
        # best ask = lowest ask. (Live payloads arrive bids-ascending /
        # asks-descending; normalizing makes parsing order-agnostic.)
        bids.sort(key=lambda lvl: lvl["price"])
        asks.sort(key=lambda lvl: lvl["price"])

        best_bid = bids[-1]["price"] if bids else None
        best_ask = asks[0]["price"] if asks else None

        mid: Optional[int] = None
        if best_bid is not None and best_ask is not None:
            mid = (best_bid + best_ask) // 2

        n = max(1, int(top_n_levels))
        # "Top N" means the N levels *nearest the touch*: highest bids and
        # lowest asks (bids/asks are both ascending here; bids[-n:] takes the
        # best end, asks[:n] the best end).
        bid_depth = sum(lvl["size"] for lvl in bids[-n:])
        ask_depth = sum(lvl["size"] for lvl in asks[:n])
        total_depth = bid_depth + ask_depth
        imbalance = ((bid_depth - ask_depth) / total_depth
                     if total_depth > 0 else 0.0)

        return {
            "token_id": raw.get("asset_id"),
            "market": raw.get("market"),
            "timestamp": _f(raw.get("timestamp")),
            "received_ts": None,
            "best_bid": best_bid,
            "best_ask": best_ask,
            "mid": mid,
            "bid_depth": bid_depth,
            "ask_depth": ask_depth,
            "imbalance": imbalance,
            "bids": bids,
            "asks": asks,
            "last_trade_price_cents": _cents(raw.get("last_trade_price")),
        }

    # ---------------------------------------------------------------- ingest

    def fetch_books(self, token_ids: Sequence[str]) -> Dict[str, Dict[str, Any]]:
        """Fetch books for *token_ids* and record them in state.

        Preferred path: a single ``POST /books`` carrying every token (one
        network call per tick regardless of how many windows are active).
        Returns ``{token_id: parsed_book}`` for whatever succeeded.

        Pacing + negative-result caching (VAL-ENG-022): tokens whose previous
        fetch failed (404 for retired outcome tokens, or a network error) are
        skipped for ``negative_ttl_s`` so dead ids cannot dominate the tick
        budget. Outbound POSTs honor a minimum spacing
        (:data:`config.ENGINE_CLOB_MIN_INTERVAL_S`), enforced NON-BLOCKING:
        a call arriving sooner than the spacing window is paced OUT — it
        returns immediately (the negative cache keeps serving books) instead
        of sleeping inside the caller's timed tick. A failed batch transport
        negative-caches every requested token at once; there is deliberately
        NO per-token GET fallback storm behind a sleeping limiter any more.
        """
        requested = [str(t) for t in token_ids]
        out: Dict[str, Dict[str, Any]] = {}
        if not requested:
            return out
        if self._killed.is_set():          # kill-poller target=clob seam
            return out                     # outage simulation: no wire call

        # Skip tokens currently suppressed by a recent failure.
        missing = [t for t in requested if not self._is_suppressed(t)]
        if not missing:
            return out

        # Non-blocking outbound pacing: when this call arrives sooner than
        # the configured spacing since the last POST, it is paced OUT — no
        # wire call and no sleep happens inside the caller's tick.
        if not self._pace_out():
            return out

        try:
            payload = self._post_json(
                self._books_url(), [{"token_id": t} for t in missing])
        except Exception as exc:  # noqa: BLE001 — fail fast, stay fast
            # The whole batch transport failed. Negative-cache EVERY token
            # requested this cycle immediately: falling back to per-token
            # GETs here used to serialize N slow calls (~2 s each) INSIDE
            # one tick. The next cycle after min_interval_s retries the
            # batch cleanly.
            logger.warning("batch /books failed (%s); suppressing %d "
                           "token(s) until the next pacing window",
                           exc, len(missing))
            for token in missing:
                self._mark_failed(token)
            return out

        if isinstance(payload, list):
            seen = set()
            received_ts = time.time()
            for raw in payload:
                if not isinstance(raw, dict):
                    continue
                book = self.parse_book(raw)
                book["received_ts"] = received_ts
                token = book.get("token_id")
                if token:
                    out[token] = book
                    seen.add(str(token))
                    self._record(book)
            # Anything requested but absent from the reply counts as a
            # failed fetch for that token (e.g. retired → empty book).
            for token in missing:
                if str(token) not in seen:
                    self._mark_failed(token)
        else:
            logger.warning("POST /books returned %s, expected array",
                           type(payload).__name__)
            for token in missing:
                self._mark_failed(token)

        return out

    def _record(self, book: Dict[str, Any]) -> None:
        token = book.get("token_id")
        if not token:
            return
        if self.state is not None:
            self.state.update_book(str(token), dict(book))

    # --------------------------------------------------------- price history

    def get_price_history(self, token_id: str, interval: str = "max",
                          fidelity: int = 1) -> List[tuple]:
        """Contract price history for *token_id* as ``[(t, p), ...]``.

        Wraps ``GET /prices-history`` (research §3): the query parameter is
        named ``market`` but takes the clob token id; points are irregularly
        spaced snapshots of the outcome-token probability.
        """
        payload = self._get_json(
            self._prices_history_url(token_id, interval=interval,
                                     fidelity=fidelity))
        history = (payload or {}).get("history") or []
        pts: List[tuple] = []
        for point in history:
            t = point.get("t")
            p = _f(point.get("p"))
            if t is None or p is None:
                continue
            pts.append((float(t), p))
        pts.sort(key=lambda pt: pt[0])
        return pts
