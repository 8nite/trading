"""PaperBroker — simulated order matching, fees and inventory (architecture §2.2).

The broker owns open orders, fills, positions and the cash ledger for the
paper-trading engine. Matching is conservative and deterministic against the
live Polymarket books:

* a **resting** BUY at ``p`` fills when the live best ask ≤ ``p``;
* a **resting** SELL at ``p`` fills when the live best bid ≥ ``p``;
* **taker** orders walk all displayed opposite levels within the submitted
  limit, require full cumulative depth (FOK), and fill at level-weighted VWAP;
* fills are atomic: all-or-nothing, no partials;
* limit prices are integer cents 1..99; VWAP fill prices may be fractional;
  sizes are integer shares ≥ 5;
* sells require held inventory (Polymarket has no naked shorts).

**Oversell clamp policy** (VAL-ENG-020 rounds 4–5): the submit-time
inventory guard is point-in-time only — aggregate resting SELL exposure
across several orders, or inventory shrinking between submit and match,
can escape it. Therefore matching enforces the invariant itself: every
SELL fill moves exactly ``min(ordered_size, currently_held)`` shares, and
ALL bookings (proceeds, removed basis, realized PnL, fees) ride the
actually-moved shares. A sell whose inventory has vanished entirely moves
nothing: no fill row is recorded, the order reaches the terminal
``CANCELLED`` status, and a ``WARN`` tape event documents the void.
Partially clamped fills record ``ordered_size`` / ``clamped_shares``
metadata on the fill row. Positions can consequently never go negative,
and no fill can ever book basis beyond shares that actually moved.

Fees follow the 2026 dynamic taker schedule (zero maker fees)::

    fee_usd = rate × 0.25 × (p × (1 − p))² × shares      (p = price 0..1)

peaking at ~1.56% of notional per share at p=0.50 and →0 at the extremes,
charged on aggressive fills (TAKER, TRIM, MINT, HEDGE — every leg submitted
at the touch to trade now); only passive MAKER quotes rest and fill free.
``rate`` scales the
curve (``ENGINE_FEE_RATE`` = 1.0 tracks the live schedule). The maker/taker
liquidity flag is recorded on every fill. Taker fees flow into ``realized_pnl`` at trade
time, which keeps the ledger identity

    cash == deposited + realized_pnl − Σ(shares × avg_price_cents / 100)

exact at every instant (VAL-ENG-020).

Cash can never go negative: orders whose worst-case outlay (cost + maximal
taker fee) exceeds available cash, or breaches the gross-exposure cap, are
rejected with a ``REJECT`` tape event, leaving cash/positions untouched. When
a window settles, the settlement worker calls
:meth:`PaperBroker.mark_settled` (which cancels everything open); afterwards
the window is dead — no new orders and no further fills against it.

Books arrive through an injectable ``quote_provider(token_id)`` seam carrying
best quotes, full ``bids``/``asks`` levels, touch sizes and optional local
``received_ts`` (integer cents — the single decimal→cents conversion happens
in ``clobclient.parse_book``, so the default provider reads EngineState books
without re-scaling) and windows through
``window_lookup(window_id) -> {"up_token": ..., "down_token": ...}`` so unit
tests stay network-free while production wires EngineState snapshots in.
"""

from __future__ import annotations

import math
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from engine.book import walk_cents_book
from engine.config import config
from engine.tape import TapeLog

#: Sanctioned order kinds (architecture §2.2 / §2.4).
VALID_KINDS = ("MAKER", "TAKER", "HEDGE", "TRIM", "MINT")

#: Order kinds mirrored into the live shadow log (Gate 2): these are the
#: only kinds a real-money pilot would ever send (taker micro-bets +
#: risk trims/hedges). MAKER/MINT never go live in pilot scope.
SHADOW_KINDS = frozenset({"TAKER", "TRIM", "HEDGE"})


def _fee_model(model: Optional[str] = None) -> str:
    raw = model if model is not None else getattr(config, "ENGINE_FEE_MODEL", "legacy")
    return str(raw or "legacy").strip().lower()


def taker_fee_usd(price_cents: float, shares: float,
                  rate: float = 1.0,
                  model: Optional[str] = None) -> float:
    """Taker fee at a cents price; fractional VWAP/level sizes are valid."""
    p = min(99.0, max(1.0, float(price_cents))) / 100.0
    if _fee_model(model) == "v2_live":
        return float(rate) * 0.07 * p * (1.0 - p) * float(shares)
    return float(rate) * 0.25 * (p * (1.0 - p)) ** 2 * float(shares)

#: Minimum order size in shares (Polymarket ``orderMinSize``).
MIN_SHARES = 5

#: Side keys used in position books ("UP" / "DOWN").
UP = "UP"
DOWN = "DOWN"


class Rejected(Exception):
    """Raised when an order violates validation/cash/cap/settled rules."""


#: Risk-reduction kinds: when a TRIM/HEDGE order would rest locked-loss
#: crossed against an own resting quote, it DISPLACES the quote (cancel
#: first) instead of being rejected — risk reduction must never stall
#: behind maker chatter (fix-self-crossing-quote-loop).
RISK_ORDER_KINDS = frozenset({"TRIM", "HEDGE"})

#: Order kinds that lift the quote instead of resting it. TAKER/MINT fill
#: immediately by construction (MINT legs resting produced adversely
#: selected broken sets live: 6/6 unfilled-partner legs lost, Dec-15);
#: TRIM/HEDGE legs are submitted at the touch (sell at the bid, buy at
#: the ask) to exit now, so they pay the taker schedule even though they
#: rest for one match pass in the paper broker. Only pure MAKER quotes
#: rest passively and fill free.
TAKER_FEE_KINDS = frozenset({"TAKER", "TRIM", "MINT", "HEDGE"})


def economic_up_view(token_id: str, side: str, price_cents: int,
                     down_token: Optional[str]) -> "Tuple[str, int]":
    """Economic UP-side view of an order on a binary window.

    On an UP/DOWN pair a DOWN share pays exactly when UP does not, so:

    * DOWN BUY  @ ``p`` ≡ UP SELL @ ``100 − p``  (acquiring the complement
      is shorting the binary);
    * DOWN SELL @ ``p`` ≡ UP BUY  @ ``100 − p``;
    * UP-token orders pass through unchanged.

    Every anti-self-cross comparison runs in this space so the complement
    mapping can never hide a crossed own pair.
    """
    if down_token and str(token_id) == str(down_token):
        return ("SELL" if str(side).upper() == "BUY" else "BUY",
                100 - int(price_cents))
    return (str(side).upper(), int(price_cents))


def locked_loss_pair(cand_view: "Tuple[str, int]",
                     exist_view: "Tuple[str, int]") -> bool:
    """True when two own orders (as :func:`economic_up_view` tuples) would
    lock in a *strict* loss if both filled.

    Opposite economic views cross exactly when the BUY-view price is
    STRICTLY above the SELL-view price: both resting orders can then fill
    against the real book (at distinct times) while guaranteeing
    ``cash_out < cash_in`` per share — the round-4 runaway fed on exactly
    such pairs. Exact-price pairs (``buy == sell``) break even at worst
    (both-maker legs carry no fee) and stay allowed; same-view pairs never
    lock a loss.
    """
    (c_side, c_px), (e_side, e_px) = cand_view, exist_view
    if c_side == e_side:
        return False
    buy_px = c_px if c_side == "BUY" else e_px
    sell_px = e_px if c_side == "BUY" else c_px
    return sell_px < buy_px


def _default_window_lookup(window_id: str) -> Optional[Dict[str, Any]]:
    """Live window metadata source: one-window copy, never a full snapshot.

    windows_snapshot() deep-copies all ~1.5k settled rows; this seam runs
    per position per equity/mark pass (risk update + unrealized), so the
    full copy made risk_evaluate ~1.5s. window_copy() is O(1).
    """
    from engine.state import get_state

    st = get_state()
    wc = getattr(st, "window_copy", None)
    if callable(wc):
        try:
            return wc(window_id)
        except Exception:  # noqa: BLE001 — fall back to full snapshot
            pass
    return st.windows_snapshot().get(window_id)


def _default_quote_provider() -> Callable[[str], Dict[str, Any]]:
    """Latest EngineState book, including full levels and local receipt age.

    Books are integer cents end-to-end. Production books carry
    ``received_ts`` from the CLOB poller; over-age books stay visible for
    marks but cannot execute. Legacy/injected books without a receipt time
    keep the previous behavior so unit tests and offline tools remain valid.
    """

    def provider(token_id: str) -> Dict[str, Any]:
        from engine.state import get_state

        book = get_state().books_snapshot().get(str(token_id)) or {}
        bid, ask = book.get("best_bid"), book.get("best_ask")

        def cents(v):
            return int(round(float(v))) if v is not None else None

        out: Dict[str, Any] = {
            "best_bid": cents(bid), "best_ask": cents(ask),
            "bids": book.get("bids") or [], "asks": book.get("asks") or [],
            "received_ts": book.get("received_ts"), "stale": False,
        }
        # Touch sizes from the stored level arrays (best bid = highest,
        # best ask = lowest; both ascending post-parse_book).
        try:
            bids = out["bids"]
            asks = out["asks"]
            if bids:
                out["bid_size"] = float(bids[-1].get("size", 0) or 0)
            if asks:
                out["ask_size"] = float(asks[0].get("size", 0) or 0)
        except Exception:  # noqa: BLE001 — depth is advisory, never fatal
            pass
        # Top-2 depth fallback when level arrays are absent (legacy books).
        if out.get("bid_size") is None and book.get("bid_depth") is not None:
            try:
                out["bid_size"] = float(book.get("bid_depth") or 0)
            except (TypeError, ValueError):
                pass
        if out.get("ask_size") is None and book.get("ask_depth") is not None:
            try:
                out["ask_size"] = float(book.get("ask_depth") or 0)
            except (TypeError, ValueError):
                pass
        received = out.get("received_ts")
        if received is not None:
            try:
                age = time.time() - float(received)
                out["book_age_s"] = age
                max_age = float(getattr(config, "ENGINE_BOOK_MAX_AGE_S", 2.0))
                out["stale"] = (not math.isfinite(age) or age < -1.0
                                or age > max_age)
            except (TypeError, ValueError, OverflowError):
                out["book_age_s"] = None
                out["stale"] = True
        return out

    return provider


def _as_callable(provider):
    """Accept either a raw callable or an object exposing ``.quote(token)``."""
    if hasattr(provider, "quote") and callable(getattr(provider, "quote")):
        return provider.quote
    return provider


class Order:
    """Plain mutable order record (JSON-friendly via :meth:`to_dict`)."""

    __slots__ = ("id", "window_id", "token_id", "side", "price_cents",
                 "size", "kind", "status", "created_ts", "filled_ts",
                 "_broker")

    def __init__(self, id: str, window_id: str, token_id: str, side: str,
                 price_cents: int, size: int, kind: str, status: str,
                 created_ts: float, filled_ts: Optional[float] = None,
                 broker: Optional["PaperBroker"] = None) -> None:
        self.id = id
        self.window_id = window_id
        self.token_id = token_id
        self.side = side
        self.price_cents = price_cents
        self.size = size
        self.kind = kind
        self.status = status
        self.created_ts = created_ts
        self.filled_ts = filled_ts
        self._broker = broker

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id, "window_id": self.window_id,
            "token_id": self.token_id, "side": self.side,
            "price_cents": self.price_cents, "size": self.size,
            "kind": self.kind, "status": self.status,
            "created_ts": self.created_ts, "filled_ts": self.filled_ts,
        }

    def match_now(self) -> "Order":
        """Chainable: run one broker match pass right after submission.

        Convenience for tests/scripts; production code calls
        ``broker.match()`` once per strategy tick instead.
        """
        if self._broker is not None:
            self._broker.match()
        return self


def _default_gas_source() -> Dict[str, Any]:
    """Live Polygon USD-per-order from the EngineState gas section."""
    from engine.state import get_state

    try:
        return dict(get_state().gas_snapshot() or {})
    except Exception:  # noqa: BLE001 — degraded fill prices gas at 0
        return {}


def _gas_usd_for_fill(gas_source: Callable[[], Dict[str, Any]]) -> float:
    """Current USD execution cost of one on-chain order (0.0 when unknown or gasless V2)."""
    if _fee_model() == "v2_live":
        return 0.0
    try:
        return max(0.0, float((gas_source() or {}).get("usd_per_order", 0.0)))
    except Exception:  # noqa: BLE001 — gas must never break a fill
        return 0.0


class PaperBroker:
    """Owns orders/fills/positions/cash for the paper engine.

    Parameters
    ----------
    cash:
        Opening cash balance. ``None`` seeds the starting bankroll deposit
        (``PAPER_DEPOSIT_USD``) idempotently per ``deposit_key``.
    deposit_key:
        Idempotency key for the starting-bankroll deposit.
    quote_provider:
        ``callable(token_id) -> {"best_bid": int|None, "best_ask": int|None}``
        in integer cents. Defaults to reading live EngineState books.
    window_lookup:
        ``callable(window_id) -> {"up_token": ..., "down_token": ...} | None``
        resolving token ids onto UP/DOWN sides. Defaults to EngineState.
    fee_rate:
        Taker fee scale (default ``ENGINE_FEE_RATE`` = 1.0 = live 2026 curve).
    max_gross_usd:
        Gross exposure cap in USD (default ``ENGINE_MAX_GROSS_USD``).
    max_single_order_shares:
        Hard per-order share ceiling (default ``ENGINE_MAX_SINGLE_ORDER_SHARES``
        = 500). Orders above it are rejected with a REJECT tape event —
        runaway-loop containment (fix-self-crossing-quote-loop).
    gas_source:
        ``callable() -> {"usd_per_order": float}`` for the live Polygon
        execution cost charged on every fill. Defaults to the EngineState
        gas section (GasOracle writes); tests inject a fixed value.
    live_executor:
        Gate 2 shadow mirror (``LiveExecutor`` or None). None disables
        shadowing with zero behavior change.
    """

    def __init__(self,
                 cash: Optional[float] = None,
                 deposit_key: str = "boot",
                 quote_provider: Optional[Callable[[str], Dict[str, Any]]] = None,
                 window_lookup: Optional[Callable[[str], Optional[dict]]] = None,
                 fee_rate: Optional[float] = None,
                 max_gross_usd: Optional[float] = None,
                 max_single_order_shares: Optional[int] = None,
                 tape: Optional[TapeLog] = None,
                 gas_source: Optional[Callable[[], Dict[str, Any]]] = None,
                 live_executor=None) -> None:
        self._lock = threading.RLock()
        self._deposit_key = str(deposit_key)
        self._fee_rate = float(fee_rate if fee_rate is not None
                               else config.ENGINE_FEE_RATE)
        self._max_gross_usd = (
            float(max_gross_usd if max_gross_usd is not None
                  else config.ENGINE_MAX_GROSS_USD))
        # Runaway-loop guards read from live config at call time (set-config
        # surface) unless pinned by the test seam.
        self._max_single_order_shares_override = (
            int(max_single_order_shares)
            if max_single_order_shares is not None else None)
        self._gas_source = gas_source or _default_gas_source
        self._quote_provider = _as_callable(
            quote_provider if quote_provider is not None
            else _default_quote_provider())
        self._window_lookup = window_lookup or _default_window_lookup

        # ONE shared process-wide tape by default: broker events join the
        # settlement / risk / strategy stream so a single repo.mirror_tape
        # pass persists the whole audit trail into engine_tape (round-1
        # tape-mirror fix — previously a private log that never reached
        # sqlite). Inject ``TapeLog(shared=False)`` for isolation in tests.
        self.tape = tape if tape is not None else TapeLog()
        # Gate 2 live shadow mirror (None = disabled, zero behavior change).
        # Set to a LiveExecutor to record every TAKER/TRIM/HEDGE submit.
        # Public attribute so the runtime can attach it post-recovery.
        self.live_executor = live_executor
        self.orders: List[Order] = []
        self.fills: List[Dict[str, Any]] = []
        # positions keyed (window_id, "UP"|"DOWN") -> {shares, avg_price_cents}
        self.positions: Dict[Any, Dict[str, Any]] = {}
        self.deposited = 0.0
        self.cash = 0.0
        self.realized_pnl = 0.0
        self._settled_windows: set = set()
        # window_id -> token ids that have been quoted/submitted against it
        # (marking fallback when window registry metadata is unavailable)
        self._quoted_tokens: Dict[str, List[str]] = {}
        # Runaway-loop containment (fix-self-crossing-quote-loop): submissions
        # per (window, logical tick) since the last match() boundary. A
        # requote-on-fill feedback loop must never again submit without bound
        # within one tick; the cap is read from live config each check.
        self._tick_submissions: Dict[str, int] = {}
        # Same-snapshot liquidity tracking: token_id -> (received_ts,
        # {(side, price_cents): consumed_shares}). Prevents consecutive fills on
        # one unchanged CLOB snapshot from double-spending the same touch depth.
        self._consumed_depth: Dict[
            str, Tuple[float, Dict[Tuple[str, int], float]]] = {}

        if cash is None:
            seeded = self._load_seed_deposit()
            self.deposited = seeded
            self.cash = seeded
        else:
            self.deposited = float(cash)
            self.cash = float(cash)

    # ------------------------------------------------------------------
    # quoting / resolution helpers
    # ------------------------------------------------------------------

    def quotes_for(self, token_id: str) -> Dict[str, Any]:
        """Current quote with freshness applied for every provider seam."""
        quote = dict(self._quote_provider(str(token_id)) or {})
        received = quote.get("received_ts")
        if received is not None and "stale" not in quote:
            try:
                age = time.time() - float(received)
                quote["book_age_s"] = age
                max_age = float(getattr(config, "ENGINE_BOOK_MAX_AGE_S", 2.0))
                quote["stale"] = (not math.isfinite(age) or age < -1.0
                                  or age > max_age)
            except (TypeError, ValueError, OverflowError):
                quote["book_age_s"] = None
                quote["stale"] = True
        return quote

    @staticmethod
    def _walk_quote(quote: Dict[str, Any], side: str, size: int,
                    limit_cents: int) -> Optional[Dict[str, Any]]:
        """Cumulative FOK walk for one quote; legacy touch fallback allowed."""
        levels = quote.get("asks") if side == "BUY" else quote.get("bids")
        if levels:
            return walk_cents_book(levels, side, size, limit_cents)
        level = quote.get("best_ask") if side == "BUY" else quote.get("best_bid")
        if level is None:
            return None
        level = float(level)
        over_limit = ((side == "BUY" and level > limit_cents)
                      or (side == "SELL" and level < limit_cents))
        touch = quote.get("ask_size") if side == "BUY" else quote.get("bid_size")
        enough = touch is None or float(touch) >= float(size)
        ok = enough and not over_limit
        return {
            "taken": [{"price_cents": level, "size": float(size)}] if ok else [],
            "avg_cents": level if ok else None,
            "shortfall": 0.0 if ok else float(size),
            "reason": "" if ok else "no executable depth within limit",
        }

    def _effective_quote(self, token_id: str,
                         quote: Dict[str, Any]) -> Dict[str, Any]:
        """Return *quote* minus depth already consumed on its ``received_ts``."""
        q = dict(quote or {})
        rec_ts = q.get("received_ts")
        if rec_ts is None:
            return q
        try:
            ts_val = float(rec_ts)
        except (TypeError, ValueError, OverflowError):
            return q
        if not math.isfinite(ts_val):
            return q
        entry = self._consumed_depth.get(str(token_id))
        if not entry or abs(entry[0] - ts_val) > 1e-9 or not entry[1]:
            return q
        consumed = entry[1]
        for book_key, order_side, best_key, size_key in (
                ("asks", "BUY", "best_ask", "ask_size"),
                ("bids", "SELL", "best_bid", "bid_size")):
            levels = q.get(book_key)
            if not levels:
                continue
            rem_levels = []
            for lvl in levels:
                if not isinstance(lvl, dict):
                    continue
                px = lvl.get("price")
                sz = lvl.get("size")
                if px is None or sz is None:
                    continue
                px_i = int(round(float(px)))
                rem = float(sz) - float(consumed.get((order_side, px_i), 0.0))
                if rem > 1e-9:
                    rem_levels.append({"price": px_i, "size": round(rem, 6)})
            q[book_key] = rem_levels
            if rem_levels:
                q[best_key] = int(rem_levels[0]["price"])
                q[size_key] = float(rem_levels[0]["size"])
            else:
                q[best_key] = None
                q[size_key] = 0.0
        return q

    def _consume_walk(self, token_id: str, side: str,
                      received_ts: Any, walk: Optional[Dict[str, Any]],
                      *, scale: float = 1.0) -> None:
        """Record depth consumed from one CLOB snapshot so later fills see it."""
        if received_ts is None or not walk or not walk.get("taken"):
            return
        try:
            ts_val = float(received_ts)
        except (TypeError, ValueError, OverflowError):
            return
        if not math.isfinite(ts_val) or scale <= 0.0:
            return
        tok = str(token_id)
        entry = self._consumed_depth.get(tok)
        if not entry or abs(entry[0] - ts_val) > 1e-9:
            bucket: Dict[Tuple[str, int], float] = {}
            self._consumed_depth[tok] = (ts_val, bucket)
        else:
            bucket = entry[1]
        order_side = str(side).upper()
        for row in walk["taken"]:
            px_i = int(round(float(row["price_cents"])))
            amt = float(row["size"]) * float(scale)
            if amt > 0.0:
                bucket[(order_side, px_i)] = (
                    bucket.get((order_side, px_i), 0.0) + amt)

    def _down_token_for(self, window_id: str) -> Optional[str]:
        """DOWN token id for a window (registry metadata; None when unknown).

        Only used to orient the candidate order's own view; existing orders
        are compared via :meth:`_pair_view`, which orients them relative to
        the candidate and stays consistent even without registry metadata.
        """
        info = self._window_lookup(window_id) or {}
        down = (info or {}).get("down_token")
        return str(down) if down else None

    def _pair_view(self, window_id: str, token_id: str, side: str,
                   price_cents: int, ref_token: Optional[str]):
        """Economic UP-space view of one order relative to ``ref_token``.

        Registry known → mirror exactly the DOWN-complement token. Registry
        unknown → two distinct tokens on one window are necessarily the
        complement pair, so mirroring an order relative to the candidate
        whenever their token ids differ is always internally consistent
        (the locked-loss predicate is invariant under flipping BOTH views
        of a comparison, so absolute UP/DOWN labelling is irrelevant there).
        """
        info = self._window_lookup(window_id) or {}
        down = (info or {}).get("down_token")
        if down:
            flip = str(token_id) == str(down)
        else:
            flip = (ref_token is not None
                    and str(token_id) != str(ref_token))
        if flip:
            return ("SELL" if str(side).upper() == "BUY" else "BUY",
                    100 - int(price_cents))
        return (str(side).upper(), int(price_cents))

    def _resolve_side(self, window_id: str, token_id: str) -> str:
        """Map a clob token id onto its UP/DOWN side via the window registry."""
        info = self._window_lookup(window_id) or {}
        if not info:
            # Degraded-registry fallback: trust the last token actually
            # quoted/submitted for this window (marking path parity).
            with self._lock:
                seen = self._quoted_tokens.get(str(window_id)) or []
            if len(seen) == 1 and str(seen[0]) == str(token_id):
                return UP
        if str(info.get("down_token")) == str(token_id):
            return DOWN
        return UP  # unknown tokens default to the Up side

    def mark_mid(self, window_id: str) -> Optional[float]:
        """Mark mid price in cents for a window's UP token (None if unquoted).

        When the window registry has no entry (fresh tests, degraded
        discovery) the UP token id is unknown; in that case the broker marks
        from the *most recently quoted* book it has seen for this window,
        falling back to any single-sided quote.
        """
        info = self._window_lookup(window_id) or {}
        tokens = [t for t in (info.get("up_token"), info.get("down_token"))
                  if t]
        if not tokens:
            # Registry miss: use whatever token this window last traded or
            # quoted. Keeps marks alive when discovery metadata is absent.
            with self._lock:
                tokens = list(self._quoted_tokens.get(window_id, ()))
        best = None
        for token in dict.fromkeys(tokens):  # dedupe, keep order
            q = self.quotes_for(token)
            if q.get("stale"):
                continue
            bid, ask = q.get("best_bid"), q.get("best_ask")
            if info.get("down_token") == token:
                # Down book -> Up complement (also handles single-sided quotes)
                nbid = (100.0 - float(ask)) if ask is not None else None
                nask = (100.0 - float(bid)) if bid is not None else None
                bid, ask = nbid, nask
            if bid is not None and ask is not None:
                return (bid + ask) / 2.0
            if bid is not None or ask is not None:
                best = bid if bid is not None else ask
        return best

    def mark_side_mid(self, window_id: str, side_key: str) -> Optional[float]:
        """Mark mid price in cents in the held token's own price space."""
        if str(side_key).upper() != DOWN:
            return self.mark_mid(window_id)
        info = self._window_lookup(window_id) or {}
        dt = info.get("down_token")
        single: Optional[float] = None
        if dt:
            q = self.quotes_for(dt)
            if not q.get("stale"):
                bid, ask = q.get("best_bid"), q.get("best_ask")
                if bid is not None and ask is not None:
                    return (float(bid) + float(ask)) / 2.0
                if bid is not None or ask is not None:
                    single = float(bid if bid is not None else ask)
        ut = info.get("up_token")
        if single is not None and ut:
            uq = self.quotes_for(ut)
            if (not uq.get("stale") and uq.get("best_bid") is not None
                    and uq.get("best_ask") is not None):
                return 100.0 - (float(uq["best_bid"]) + float(uq["best_ask"])) / 2.0
            return single
        if single is not None:
            return single
        up_mid = self.mark_mid(window_id)
        return (100.0 - float(up_mid)) if up_mid is not None else None

    # ------------------------------------------------------------------
    # submission
    # ------------------------------------------------------------------

    def submit(self, window_id: str, token_id: str, side: str,
               price_cents: int, size: int, kind: str = "MAKER",
               ts: Optional[float] = None) -> Order:
        """Validate and record one order; takers execute immediately.

        Raises :class:`Rejected` (leaving all ledger state untouched and a
        REJECT tape event behind) on validation failures, breached cash /
        exposure caps, or orders targeting an already-settled window.
        """
        side = str(side).upper()
        kind = str(kind).upper() if kind else "MAKER"
        ts = time.time() if ts is None else float(ts)

        post_live: Optional[Tuple["Order", Optional[float]]] = None
        submitted_order: Optional["Order"] = None
        with self._lock:
            try:
                self._validate_fields(window_id, token_id, side,
                                      price_cents, size, kind)
                self._remember_token(window_id, token_id)
                self._validate_rate_cap(window_id)

                # Anti-self-cross containment (fix-self-crossing-quote-loop):
                # no new own order may rest locked-loss crossed against an
                # own OPEN order on the same window — checked in the economic
                # UP-price space so the DOWN-complement mapping can't hide a
                # cross. Risk-reduction orders displace conflicting maker
                # quotes instead of being refused.
                cand_view = economic_up_view(token_id, side, price_cents,
                                             self._down_token_for(window_id))
                for existing in self.open_orders(str(window_id)):
                    if kind in ("TAKER", "MINT") or existing.kind == "TAKER":
                        continue    # immediate kinds never rest; no pair forms
                    exist_view = self._pair_view(window_id, existing.token_id,
                                                 existing.side,
                                                 existing.price_cents,
                                                 token_id)
                    if kind in RISK_ORDER_KINDS \
                            and existing.kind not in RISK_ORDER_KINDS \
                            and locked_loss_pair(cand_view, exist_view):
                        self.cancel(existing.id)   # displace stale quote
                        continue
                    if locked_loss_pair(cand_view, exist_view):
                        raise Rejected(
                            f"{kind} {side} {size}@{int(price_cents)}¢ "
                            f"would rest crossed against own OPEN order "
                            f"{existing.id} ({existing.side} "
                            f"@{existing.price_cents}¢); cancel-then-place "
                            f"is required (anti-self-cross guard)")

                if kind in ("TAKER", "MINT"):
                    raw_quote = self.quotes_for(token_id)
                    quote = self._effective_quote(token_id, raw_quote)
                    walk = self._walk_quote(quote, side, size, price_cents)
                    order_id = self._next_order_id()
                    # Capture every valid intent before execution so paper
                    # rejects do not disappear from the live-realism evidence.
                    self._shadow_intent(order_id, window_id, token_id, side,
                                        price_cents, size, kind, ts,
                                        quote=quote, walk=walk)
                    if quote.get("stale"):
                        raise Rejected(
                            f"{kind} {side} rejected: stale book "
                            f"age={quote.get('book_age_s')}s")
                    if not walk or not walk.get("taken"):
                        raise Rejected(
                            f"{kind} {side} has no executable depth within "
                            f"limit {price_cents}c (book: {quote})")
                    if float(walk.get("shortfall") or 0.0) > 1e-9:
                        raise Rejected(
                            f"{kind} {side} {size} cumulative depth shortfall "
                            f"{float(walk['shortfall']):g} shares")
                    level = float(walk["avg_cents"])
                    self._validate_funds(side, level, size)
                    order = Order(id=order_id, window_id=window_id,
                                  token_id=str(token_id), side=side,
                                  price_cents=int(price_cents), size=int(size),
                                  kind=kind, status="OPEN", created_ts=ts,
                                  broker=self)
                    self.orders.append(order)
                    fee = sum(taker_fee_usd(row["price_cents"], row["size"],
                                            self._fee_rate)
                              for row in walk["taken"])
                    self._fill(order, level, ts, fee_usd=fee)
                    self._consume_walk(token_id, side,
                                       raw_quote.get("received_ts"), walk,
                                       scale=1.0)
                    submitted_order = order
                    post_live = (order, level)
                else:
                    self._validate_funds(side, price_cents, size)
                    order = Order(id=self._next_order_id(), window_id=window_id,
                                  token_id=str(token_id), side=side,
                                  price_cents=int(price_cents), size=int(size),
                                  kind=kind, status="OPEN", created_ts=ts,
                                  broker=self)
                    self.orders.append(order)
                    self._emit("QUOTE",
                               text=f"{kind} {side} {size}@{int(price_cents)}¢ "
                                    f"resting on {window_id}",
                               symbol=self._symbol_for(window_id),
                               window_id=window_id,
                               meta={"order_id": order.id,
                                     "price": int(price_cents),
                                     "size": int(size)})
                    sh_quote = None
                    sh_walk = None
                    if kind in SHADOW_KINDS and self.live_executor is not None:
                        sh_quote = self._effective_quote(
                            token_id, self.quotes_for(token_id))
                        sh_walk = self._walk_quote(
                            sh_quote, side, size, price_cents)
                    self._shadow_intent(order.id, window_id, token_id, side,
                                        price_cents, size, kind, ts,
                                        quote=sh_quote, walk=sh_walk)
                    submitted_order = order
                    post_live = None
            except Rejected as rej:
                self._emit("REJECT",
                           text=f"rejected {kind} {side} "
                                f"{size}@{price_cents}¢: {rej}",
                           symbol=self._symbol_for(window_id),
                           window_id=window_id,
                           meta={"reason": str(rej)})
                raise
        if post_live is not None:
            self._post_submit_live(post_live[0], fill_price_cents=post_live[1])
        return submitted_order

    def _shadow_intent(self, order_id: str, window_id: str, token_id: str,
                       side: str, price_cents: int, size: int, kind: str,
                       ts: float, *, quote=None, walk=None) -> None:
        """Record a valid live-scope intent before paper execution.

        Rejected TAKERs stay visible as SHADOW tape rows with no matching
        fill, removing the old selection bias where only paper-filled
        intents reached the realism audit. Never raises.
        """
        try:
            live = self.live_executor
            if live is None or kind not in SHADOW_KINDS:
                return
            live.shadow(window_id, token_id, side, int(price_cents), int(size),
                        kind=kind)
            if quote is None:
                try:
                    quote = self.quotes_for(token_id)
                except Exception:  # noqa: BLE001 — touch is advisory
                    quote = {}
            q = quote or {}
            meta = {
                "order_id": order_id, "token_id": str(token_id), "side": side,
                "limit_cents": int(price_cents), "size": int(size),
                "kind": kind, "shadow": True,
            }
            for key in ("bid_size", "ask_size"):
                if q.get(key) is not None:
                    meta[f"touch_{key}"] = float(q[key])
            level_key = "best_ask" if side == "BUY" else "best_bid"
            if q.get(level_key) is not None:
                meta["touch_level_cents"] = int(q[level_key])
            for key in ("received_ts", "book_age_s", "stale"):
                if q.get(key) is not None:
                    meta[key] = q[key]
            if walk:
                meta["executable_shares"] = float(sum(
                    row["size"] for row in walk.get("taken") or []))
                meta["expected_vwap_cents"] = walk.get("avg_cents")
                meta["shortfall_shares"] = float(walk.get("shortfall") or 0.0)
                meta["walk_levels"] = walk.get("taken") or []
            self._emit("SHADOW",
                       text=f"shadow {kind} {side} {size}@{int(price_cents)}c "
                            f"on {window_id}",
                       symbol=self._symbol_for(window_id), window_id=window_id,
                       meta=meta)
        except Exception:  # noqa: BLE001 — shadow never breaks fills
            pass

    def _post_submit_live(self, order: "Order", *,
                          fill_price_cents: Optional[float] = None,
                          filled_size: Optional[int] = None) -> None:
        """Run live auto-pilot/mirror outside the broker lock after paper fills."""
        kind = str(order.kind).upper()
        side = str(order.side).upper()
        parity = bool(getattr(config, "ENGINE_LIVE_PARITY_MODE", False))
        if kind != "TAKER" and not (parity and kind == "TRIM" and side == "SELL"):
            return
        pilot_cap = int(getattr(config, "ENGINE_LIVE_MAX_SINGLE_ORDER_SHARES",
                                5) or 5)
        paper_size = int(filled_size if filled_size is not None else order.size)
        if kind == "TAKER":
            live_size = (pilot_cap if pilot_cap > 0 and paper_size >= pilot_cap
                         else paper_size)
        else:
            live_size = paper_size
        avg_px = (float(fill_price_cents) if fill_price_cents is not None
                  else float(order.price_cents))
        ts = float(getattr(order, "filled_ts", None)
                   or getattr(order, "created_ts", 0.0) or time.time())
        intent = {
            "window_id": order.window_id,
            "token_id": order.token_id,
            "side": side,
            "price_cents": int(order.price_cents),
            "size": live_size,
            "paper_size": paper_size,
            "avg_fill_cents": avg_px,
            "kind": kind,
            "ts": ts,
        }
        try:
            live = self.live_executor
            if live is not None:
                live.maybe_auto_pilot(dict(intent))
        except Exception:
            pass
        try:
            from engine.mirror import mirror_enabled, mirror_submit
            if mirror_enabled():
                mirror_submit(dict(intent))
        except Exception:
            pass

    def _remember_token(self, window_id: str, token_id: str) -> None:
        """Track which token ids a window has been quoted against (marking
        fallback when the window registry carries no metadata)."""
        seen = self._quoted_tokens.setdefault(str(window_id), [])
        if token_id not in seen:
            seen.append(token_id)

    # -- validation ------------------------------------------------------

    @property
    def max_single_order_shares(self) -> int:
        """Live single-order share ceiling (set-config aware)."""
        if self._max_single_order_shares_override is not None:
            return int(self._max_single_order_shares_override)
        try:
            return int(config.ENGINE_MAX_SINGLE_ORDER_SHARES)
        except AttributeError:            # pre-guard config snapshot
            return 500

    @property
    def max_order_rate_per_tick(self) -> int:
        """Live per-(tick, window) submission ceiling (set-config aware)."""
        try:
            return int(config.ENGINE_MAX_ORDER_RATE_PER_TICK)
        except AttributeError:            # pre-guard config snapshot
            return 10

    def _validate_rate_cap(self, window_id: str) -> None:
        """Reject the (N+1)th submission for a window within one tick.

        The counter is keyed by window only and reset at every
        :meth:`match` boundary (the strategy loop calls ``match()`` once
        per tick), so "per tick" is enforced as "per inter-match interval"
        without threading a tick id through every submit call.
        """
        cap = self.max_order_rate_per_tick
        if cap <= 0:
            return                        # guard disabled by config
        used = self._tick_submissions.get(str(window_id), 0)
        if used >= cap:
            raise Rejected(
                f"order rate cap {cap} submissions per tick exceeded on "
                f"{window_id} ({used} already submitted since last match; "
                f"ENGINE_MAX_ORDER_RATE_PER_TICK)")
        self._tick_submissions[str(window_id)] = used + 1

    def _validate_fields(self, window_id, token_id, side, price_cents, size,
                         kind) -> None:
        if window_id in self._settled_windows:
            raise Rejected(f"window {window_id} is settled; no new orders")
        if side not in ("BUY", "SELL"):
            raise Rejected(f"side must be BUY|SELL, got {side!r}")
        if kind not in VALID_KINDS:
            raise Rejected(f"kind must be one of {VALID_KINDS}, got {kind!r}")
        if isinstance(price_cents, bool) or not isinstance(price_cents, int):
            raise Rejected(
                f"price_cents must be integer cents 1..99, got {price_cents!r}")
        if not 1 <= price_cents <= 99:
            raise Rejected(f"price_cents out of range 1..99: {price_cents}")
        if isinstance(size, bool) or not isinstance(size, int):
            raise Rejected(f"size must be an integer share count, got {size!r}")
        if size < MIN_SHARES:
            raise Rejected(f"size below minimum {MIN_SHARES} shares: {size}")
        cap = self.max_single_order_shares
        if size > cap:
            raise Rejected(
                f"size {size} exceeds single-order share cap {cap} "
                f"(ENGINE_MAX_SINGLE_ORDER_SHARES)")
        if side == "SELL":
            held = self.position_shares(window_id,
                                        self._resolve_side(window_id, token_id))
            if held < size:
                raise Rejected(
                    f"sell {size} exceeds held {held} shares of {window_id} "
                    f"(no naked shorts)")

    def _validate_funds(self, side, price_cents, size) -> None:
        """Cash/exposure guards against the worst-case outlay of an order."""
        # worst case over all prices: the curve peaks at p=0.50
        if _fee_model() == "v2_live":
            worst_fee = self._fee_rate * 0.07 * 0.25 * size
        else:
            worst_fee = self._fee_rate * 0.25 * 0.0625 * size
        worst_gas = _gas_usd_for_fill(self._gas_source)
        notional = price_cents / 100.0 * size
        if side == "BUY":
            projected_gross = self.gross_exposure_usd + notional
            if projected_gross > self._max_gross_usd + 1e-9:
                raise Rejected(
                    f"gross exposure cap ${self._max_gross_usd:.2f} exceeded: "
                    f"${projected_gross:.2f} > cap")
            if notional + worst_fee + worst_gas > self.cash + 1e-9:
                raise Rejected(
                    f"insufficient cash: need "
                    f"${notional + worst_fee + worst_gas:.2f} "
                    f"(incl. worst-case fee + gas), have ${self.cash:.2f}")
        else:
            if worst_fee + worst_gas > self.cash + 1e-9:
                raise Rejected(
                    f"insufficient cash for worst-case taker fee + gas "
                    f"${worst_fee + worst_gas:.4f}, have ${self.cash:.2f}")

    # ------------------------------------------------------------------
    # matching
    # ------------------------------------------------------------------

    def match(self) -> List[Dict[str, Any]]:
        """One deterministic match pass over all OPEN resting orders.

        Returns the fills produced during this pass. Fills are atomic —
        an order either fills completely or stays OPEN.

        Performance (VAL-ENG-022): the OPEN set is collected once under the
        broker lock, then quotes are read WITHOUT re-entering the lock per
        order — the quote provider is user-supplied and may take its own
        (state-side) locks, but holding the broker lock across it serialized
        publishers against the strategy loop for no correctness gain. A dead
        book (both sides None) costs two dict reads, nothing else.
        """
        produced: List[Dict[str, Any]] = []
        trim_dispatches: List[Tuple[Order, float, int]] = []
        with self._lock:
            # Match-pass boundary: the strategy loop runs exactly one
            # match() per tick, so this reset is what makes the per-(tick,
            # window) submission counter tick-scoped (runaway-loop guard).
            self._tick_submissions.clear()
            pending = [o for o in self.orders
                       if o.status == "OPEN" and o.kind != "TAKER"
                       and o.window_id not in self._settled_windows]
        for order in pending:
            quote = self.quotes_for(order.token_id)
            if quote.get("stale"):
                continue
            if order.kind in TAKER_FEE_KINDS:
                with self._lock:
                    if order.status != "OPEN":
                        continue
                    eff_quote = self._effective_quote(order.token_id, quote)
                    walk = self._walk_quote(eff_quote, order.side, order.size,
                                            order.price_cents)
                    if not walk or not walk.get("taken") or float(
                            walk.get("shortfall") or 0.0) > 1e-9:
                        continue
                    price = float(walk["avg_cents"])
                    fee = sum(taker_fee_usd(row["price_cents"], row["size"],
                                            self._fee_rate)
                              for row in walk["taken"])
                    self._fill(order, price, time.time(), fee_usd=fee)
                    if order.status == "FILLED":
                        produced.append(self.fills[-1])
                        moved = float(self.fills[-1]["size"])
                        scale = moved / float(order.size) if order.size else 1.0
                        self._consume_walk(order.token_id, order.side,
                                           quote.get("received_ts"), walk,
                                           scale=scale)
                        if order.kind == "TRIM" and order.side == "SELL":
                            trim_dispatches.append((order, price, int(moved)))
                continue
            bid, ask = quote.get("best_bid"), quote.get("best_ask")
            if order.side == "BUY":
                if ask is not None and ask <= order.price_cents:
                    with self._lock:
                        if order.status == "OPEN":   # no double fill on races
                            self._fill(order, order.price_cents, time.time())
                            if order.status == "FILLED":
                                # a voided/clamped-to-zero sell records no
                                # fill row — only report real fills here
                                produced.append(self.fills[-1])
            else:  # SELL
                if bid is not None and bid >= order.price_cents:
                    with self._lock:
                        if order.status == "OPEN":
                            self._fill(order, order.price_cents, time.time())
                            if order.status == "FILLED":
                                produced.append(self.fills[-1])
        if trim_dispatches and getattr(config, "ENGINE_LIVE_PARITY_MODE", False):
            for t_order, t_px, t_sz in trim_dispatches:
                self._post_submit_live(
                    t_order, fill_price_cents=t_px, filled_size=t_sz)
        return produced

    # ------------------------------------------------------------------
    # fills & ledger
    # ------------------------------------------------------------------

    def _fill(self, order: Order, price_cents: float, ts: float,
              *, fee_usd: Optional[float] = None) -> None:
        """Apply a fill of *order* at *price_cents* (VWAP may be fractional).

        SELL fills are clamped to the inventory actually held at match
        time (see "Oversell clamp policy" in the module docstring):
        ``moved = min(order.size, pos.shares)``; every booking below rides
        *moved*. A fully-voided sell (nothing held) records no fill, marks
        the order CANCELLED and emits a WARN event.

        Accounting (keeps cash == deposited + realized − Σcost exact):

        * BUY:  cash −= notional + fee + gas; realized −= fee + gas;
                avg basis = pure price avg
        * SELL: cash += notional − fee − gas;
                realized += (notional − basis) − fee − gas

        (On buys the fee leaves the cash ledger at trade time; otherwise the
        identity would drift by exactly the fee on every taker buy. Gas —
        the live Polygon per-order cost — leaves the same way.)
        """
        side = order.side
        size = order.size
        liquidity = "TAKER" if order.kind in TAKER_FEE_KINDS else "MAKER"
        window_id = order.window_id
        side_key = self._resolve_side(window_id, order.token_id)

        # -- oversell clamp (match-time inventory enforcement) ------------
        moved = int(size)
        if side == "SELL":
            pos_pre = self.positions.get((window_id, side_key))
            held_now = int(pos_pre["shares"]) if pos_pre else 0
            if held_now <= 0:
                # Zero movement: no fill row, terminal status, audit event.
                order.status = "CANCELLED"
                self.positions.pop((window_id, side_key), None)
                self._emit("WARN",
                           text=f"SELL voided: {order.kind} {size}"
                                f"@{float(price_cents):.2f}¢ clamped to 0 shares "
                                f"(position empty on {side_key}; oversell "
                                f"clamp)",
                           symbol=self._symbol_for(window_id),
                           window_id=window_id,
                           meta={"order_id": order.id,
                                 "kind": "oversell_clamp",
                                 "ordered_size": int(size),
                                 "clamped_shares": 0})
                return
            moved = min(size, held_now)

        if fee_usd is not None and moved != size:
            fee_usd = float(fee_usd) * float(moved) / float(size)
        fee = (float(fee_usd) if fee_usd is not None
               else taker_fee_usd(price_cents, moved, self._fee_rate)) \
            if liquidity == "TAKER" else 0.0
        gas = (_gas_usd_for_fill(self._gas_source)
               if liquidity == "TAKER" else 0.0)
        notional = price_cents / 100.0 * moved

        pos = self.positions.setdefault(
            (window_id, side_key), {"shares": 0, "avg_price_cents": 0.0})
        if side == "BUY":
            total_cost = (pos["avg_price_cents"] * pos["shares"]
                          + price_cents * size)
            pos["shares"] += size
            pos["avg_price_cents"] = (total_cost / pos["shares"]
                                      if pos["shares"] else 0.0)
            self.cash -= notional + fee + gas
            self.realized_pnl -= fee + gas
        else:  # SELL reduces the position by MOVED shares; PnL realizes vs avg basis
            remaining = pos["shares"] - moved
            basis = pos["avg_price_cents"] / 100.0 * moved
            self.cash += notional - fee - gas
            self.realized_pnl += (notional - basis) - fee - gas
            pos["shares"] = max(0, remaining)
            if pos["shares"] == 0:
                pos["avg_price_cents"] = 0.0
        if self.positions.get((window_id, side_key), {}).get("shares") == 0:
            del self.positions[(window_id, side_key)]

        if self.cash < 0.0:  # belt-and-braces; guards should prevent this
            self.cash = 0.0

        order.status = "FILLED"
        order.filled_ts = ts
        fill = {
            "order_id": order.id,
            "window_id": window_id,
            "token_id": order.token_id,
            "symbol": self._symbol_for(window_id),
            "side": side,
            "price_cents": float(price_cents),
            "size": int(moved),
            "fee_usd": round(float(fee), 10),
            "gas_usd": round(float(gas), 10),
            "liquidity": liquidity,
            "ts": ts,
        }
        if side == "SELL" and moved != size:
            fill["ordered_size"] = int(size)
            fill["clamped_shares"] = int(size - moved)
            self._emit("WARN",
                       text=f"SELL clamp: {order.kind} ordered {size} "
                            f"@{float(price_cents):.2f}¢ filled {moved} shares "
                            f"(held less than ordered)",
                       symbol=self._symbol_for(window_id),
                       window_id=window_id,
                       meta={"order_id": order.id,
                             "kind": "oversell_clamp",
                             "ordered_size": int(size),
                             "clamped_shares": int(size - moved)})
        self.fills.append(fill)
        moved_txt = (f"{size}@{float(price_cents):.2f}¢" if side == "BUY"
                     else f"{moved}@{float(price_cents):.2f}¢")
        self._emit("FILL",
                   text=f"{liquidity} {side} {moved_txt} "
                        f"fee=${fee:.4f} gas=${gas:.4f}",
                   symbol=self._symbol_for(window_id), window_id=window_id,
                   meta={k: fill[k] for k in
                         ("order_id", "side", "price_cents", "size",
                          "fee_usd", "gas_usd", "liquidity")})

    # ------------------------------------------------------------------
    # cancellation / settlement hooks
    # ------------------------------------------------------------------

    def cancel(self, order_id: str) -> bool:
        """Cancel one OPEN order by id (strategy requotes, VAL-ENG-010).

        Returns True when the order was OPEN and is now CANCELLED; False when
        the id is unknown or the order already reached a terminal state.
        Emits a ``CANCEL`` tape event for an actual cancellation.
        """
        with self._lock:
            for order in self.orders:
                if order.id == str(order_id):
                    if order.status != "OPEN":
                        return False
                    order.status = "CANCELLED"
                    self._emit("CANCEL",
                               text=f"cancelled {order.kind} {order.side} "
                                    f"{order.size}@{order.price_cents}¢ "
                                    f"(requote)",
                               symbol=self._symbol_for(order.window_id),
                               window_id=order.window_id,
                               meta={"order_id": order.id})
                    return True
            return False

    def cancel_all_for_window(self, window_id: str) -> int:
        """Cancel every OPEN order for *window_id*; returns count cancelled.

        Called by the settlement worker when a window settles. Emits one
        CANCEL tape event per cancelled order.
        """
        n = 0
        with self._lock:
            for order in self.orders:
                if (order.window_id == window_id
                        and order.status == "OPEN"):
                    order.status = "CANCELLED"
                    n += 1
                    self._emit("CANCEL",
                               text=f"cancelled OPEN {order.kind} "
                                    f"{order.side} {order.size}"
                                    f"@{order.price_cents}¢ (window settled)",
                               symbol=self._symbol_for(window_id),
                               window_id=window_id,
                               meta={"order_id": order.id})
        return n

    def mark_settled(self, window_id: str) -> None:
        """Freeze a settled window: no further orders or fills may occur."""
        with self._lock:
            self.cancel_all_for_window(window_id)
            self._settled_windows.add(window_id)

    def claim_settlement(self, window_id: str) -> bool:
        """Atomically claim the right to settle *window_id* (exactly-once).

        VAL-CROSS-103 live defect: multiple SettlementWorker instances share
        one broker; each raced the same expired window and every racer
        emitted its own SETTLE tape event (the losing duplicates even
        flipped real wins into losses in the W/L counters). The claim is
        the shared ``_settled_windows`` marker taken under the broker lock,
        BEFORE any credit/event work: exactly one racer wins.

        Returns True when this caller owns the settlement, False when the
        window is already claimed/settled.
        """
        with self._lock:
            if window_id in self._settled_windows:
                return False
            self._settled_windows.add(window_id)
            return True

    def abandon_settlement(self, window_id: str) -> None:
        """Release an unfulfilled claim (deferred/unresolvable attempt).

        Only valid when no credit/event followed the claim — a deferred
        window must stay retryable on later scans.
        """
        with self._lock:
            self._settled_windows.discard(window_id)

    # ------------------------------------------------------------------
    # settlement seam
    # ------------------------------------------------------------------

    def settle_window(self, window_id: str,
                      winning_side: str) -> float:
        """Public settlement seam: redeem *window_id* positions at expiry.

        Winning-side shares credit **$1.00/share** into cash; losing-side
        shares expire worthless. All of the window's positions are consumed
        and the window is frozen (:meth:`mark_settled` semantics — every
        OPEN order cancels, no new orders/fills ever again).

        Ledger algebra (keeps cash == deposited + realized − Σcost exact):
        ``cash`` receives the gross redemption while ``realized_pnl``
        absorbs ``credited − removed_basis``.

        Returns the gross credited amount in USD (0.0 when only losers were
        held or nothing remained). Idempotent: a second call finds no
        positions and credits $0.

        Atomicity (VAL-ENG-020 round-3 fix): the whole settlement — window
        freeze, position consumption, cash credit and realized booking — is
        computed and applied as ONE step under a SINGLE lock acquisition,
        reading only the LIVE position book inspected inside that hold.
        The legacy shape read ``positions_snapshot()`` OUTSIDE the lock and
        applied the deltas it produced after re-acquiring it, so a fill
        landing in the gap mutated positions/cash between delta computation
        and application: cash moved without the matching ``realized_pnl``
        booking (user-testing round 3: intermittent misbookings growing a
        constant +$2839.80 residual across settlement bursts). Freezing the
        window FIRST additionally guarantees no resting order can fill
        against inventory the settlement is consuming mid-sequence.
        """
        winning_side = str(winning_side).upper()
        credited = 0.0
        basis_removed = 0.0
        with self._lock:
            # Freeze FIRST: cancel every OPEN order for this window and bar
            # new ones before any position moves (no mid-settlement fills).
            self.cancel_all_for_window(window_id)
            self._settled_windows.add(window_id)
            for key, pos in list(self.positions.items()):
                wid, side_key = key
                if wid != window_id:
                    continue
                shares = int(pos.get("shares", 0))
                basis_removed += shares * float(
                    pos.get("avg_price_cents", 0.0)) / 100.0
                if side_key == winning_side and shares > 0:
                    credited += shares * 1.0  # gross $1.00 per share
                del self.positions[key]
            # Lockstep tail: cash and realized_pnl move together, derived
            # from the SAME inspection that consumed the positions above.
            self.cash += credited
            self.realized_pnl += credited - basis_removed
        return float(credited)

    def settled_windows(self) -> set:
        """Ids of windows frozen by :meth:`mark_settled` / settle_window."""
        with self._lock:
            return set(self._settled_windows)

    def prune_settled_memory(self, keep_fills: int = 2000) -> int:
        """Drop terminal orders on settled windows; cap the fills tail.

        Memory-hygiene for long-lived processes. Call ONLY after a
        successful ledger flush (the persistence writer does this): every
        row dropped here is already durable in ``engine_orders`` /
        ``engine_fills`` (idempotent snapshot writes), and settled windows
        can never match again. Returns orders dropped.
        """
        with self._lock:
            settled = set(self._settled_windows)
            kept = [o for o in self.orders
                    if o.status == "OPEN"
                    or str(o.window_id) not in settled]
            dropped = len(self.orders) - len(kept)
            self.orders = kept
            if len(self.fills) > keep_fills:
                del self.fills[:-int(keep_fills)]
            return dropped

    # ------------------------------------------------------------------
    # views
    # ------------------------------------------------------------------

    def open_orders(self, window_id: Optional[str] = None) -> List[Order]:
        with self._lock:
            return [o for o in self.orders
                    if o.status == "OPEN"
                    and (window_id is None or o.window_id == window_id)]

    def position_shares(self, window_id: str, side_key: str) -> int:
        with self._lock:
            pos = self.positions.get((window_id, side_key))
            return int(pos["shares"]) if pos else 0

    def positions_snapshot(self) -> Dict[Any, Dict[str, Any]]:
        with self._lock:
            return {k: dict(v) for k, v in self.positions.items()}

    @property
    def unrealized_pnl(self) -> float:
        """Open positions marked to book mid (skip windows without quotes)."""
        with self._lock:
            total = 0.0
            for (window_id, side_key), pos in self.positions.items():
                mid = self.mark_side_mid(window_id, side_key)
                if mid is None:
                    continue
                total += ((mid - pos["avg_price_cents"]) / 100.0
                          * pos["shares"])
            return total

    @property
    def gross_exposure_usd(self) -> float:
        """Σ(shares × avg basis) across all open positions."""
        with self._lock:
            return sum(pos["shares"] * pos["avg_price_cents"] / 100.0
                       for pos in self.positions.values())

    @property
    def equity(self) -> float:
        """cash + open positions marked at book mid (fallback: avg basis)."""
        with self._lock:
            mark = 0.0
            for (wid, sk), pos in self.positions.items():
                mid = self.mark_side_mid(wid, sk)
                px = mid if mid is not None else pos["avg_price_cents"]
                mark += px / 100.0 * pos["shares"]
            return self.cash + mark

    # ------------------------------------------------------------------
    # persistence-facing mirrors (used by the storage worker)
    # ------------------------------------------------------------------

    def ledger_invariant_error(self) -> float:
        """|cash − (deposited + realized − Σcost)|; 0.0 when consistent."""
        with self._lock:
            cost = sum(p["shares"] * p["avg_price_cents"] / 100.0
                       for p in self.positions.values())
            return abs(self.cash - (self.deposited + self.realized_pnl
                                    - cost))

    def publish_scalars(self, state) -> None:
        """Mirror ONLY the money scalars into shared EngineState (cheap).

        Full publish() copies the fills ledger (O(200k) after long sessions)
        and is reserved for settlement/boot. The per-tick path calls this so
        the terminal wallet number and /api/engine/state track fills, fees
        and mid-marks intraday instead of freezing between settlements (the
        equity-curve-vs-number mismatch). Positions/orders/fills sections
        keep their settlement-time refresh cadence.
        """
        with self._lock:
            cash = float(self.cash)
            deposited = float(self.deposited)
            realized_pnl = float(self.realized_pnl)
            unrealized = 0.0
            mark = 0.0
            for (window_id, side_key), pos in self.positions.items():
                if not pos.get("shares"):
                    continue
                mid = self.mark_side_mid(window_id, side_key)
                px = mid if mid is not None else pos["avg_price_cents"]
                mark += px / 100.0 * pos["shares"]
                if mid is not None:
                    unrealized += ((mid - pos["avg_price_cents"]) / 100.0
                                   * pos["shares"])
            state.broker_update(
                deposited=deposited,
                cash=cash,
                realized_pnl=realized_pnl,
                unrealized_pnl=unrealized,
                equity=cash + mark,
            )

    def publish(self, state) -> None:
        """Mirror broker state into the shared EngineState broker section.

        Atomic cross-section (VAL-ENG-020 round-3 fix): the ledger scalars,
        positions and orders are read under ONE continuous lock hold so
        downstream consumers (EngineState, persistence snapshots, API) can
        never observe a torn tuple — e.g. post-settlement cash with a
        pre-settlement realized_pnl — while a settlement interleaves with
        fills. ``unrealized_pnl``/``equity`` are computed from that same
        pinned position copy.
        """
        with self._lock:
            cash = float(self.cash)
            deposited = float(self.deposited)
            realized_pnl = float(self.realized_pnl)
            # one consistent position cross-section (shallow copies only:
            # settlement replaces whole entries and never mutates one in
            # place, so these stay valid after the lock is released)
            positions = {k: dict(v) for k, v in self.positions.items()}

            unrealized = 0.0
            mark = 0.0
            for (window_id, side_key), pos in positions.items():
                if not pos.get("shares"):
                    continue                     # zero-share sentinels
                mid = self.mark_side_mid(window_id, side_key)
                px = mid if mid is not None else pos["avg_price_cents"]
                mark += px / 100.0 * pos["shares"]
                if mid is not None:
                    unrealized += ((mid - pos["avg_price_cents"]) / 100.0
                                   * pos["shares"])

            state.broker_update(
                deposited=deposited,
                cash=cash,
                realized_pnl=realized_pnl,
                unrealized_pnl=unrealized,
                equity=cash + mark,
                open_orders=[o.to_dict() for o in self.orders
                             if o.status == "OPEN"],
                fills=list(self.fills),
                positions={f"{wid}|{sk}": dict(v)
                           for (wid, sk), v in positions.items()},
            )

    # -- internals -------------------------------------------------------

    def _load_seed_deposit(self) -> float:
        """Idempotent starting-bankroll seed, keyed once per process.

        Storage-backed persistence lands with the storage worker; until then
        the seed is process-local but still key-idempotent.
        """
        cache = getattr(PaperBroker, "_seed_cache", None)
        if cache is None:
            cache = PaperBroker._seed_cache = {}
        if self._deposit_key in cache:
            return cache[self._deposit_key]
        amount = float(config.PAPER_DEPOSIT_USD)
        cache[self._deposit_key] = amount
        return amount

    def _next_order_id(self) -> str:
        self._oid = getattr(self, "_oid", 0) + 1
        return f"o{self._oid}"

    @staticmethod
    def _restore_order(broker: "PaperBroker", row: Dict[str, Any]) -> Order:
        """Rebuild one persisted order row (engine/storage recovery path).

        A restored order keeps its original token id when known so side
        resolution and matching continue to work; the empty-token legacy
        shape (rows written before the column existed) falls back to
        resolving through the window registry at match time.
        """
        return Order(id=str(row["id"]), window_id=str(row["window_id"]),
                     token_id=str(row.get("token_id") or ""),
                     side=str(row["side"]),
                     price_cents=int(row["price_cents"]),
                     size=int(row["size"]), kind=str(row.get("kind")
                                                     or "MAKER"),
                     status=str(row.get("status") or "OPEN"),
                     created_ts=float(row.get("created_at") or 0.0),
                     filled_ts=(float(row["filled_at"])
                                if row.get("filled_at") is not None
                                else None),
                     broker=broker)

    def _emit(self, kind: str, text: str, **kw) -> None:
        try:
            kw.setdefault("ts", time.time())
            kw["kind"] = kind
            kw["text"] = text
            # ``self.tape`` IS the process-wide shared log by default, so
            # broker events share one stream (and one mirror) with the
            # settlement/risk/strategy producers.
            self.tape.append(kw)
        except Exception:  # noqa: BLE001 — tape must never break trading
            pass

    @staticmethod
    def _symbol_for(window_id: str) -> str:
        """Human symbol like ``BTC-5m`` derived from a window slug id."""
        parts = str(window_id or "").split("-")
        if len(parts) >= 3:
            return f"{parts[0].upper()}-{parts[2]}"
        return str(window_id)
