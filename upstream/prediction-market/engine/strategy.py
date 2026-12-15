"""StrategyEngine — two sub-strategies → desired orders per tick
(architecture §2.2).

Each :meth:`StrategyEngine.tick` walks every ACTIVE/EXPIRING window in the
registry and produces orders through the PaperBroker. Dynamic hedging lives
solely in :class:`~engine.risk.RiskManager` (single owner — the former
strategy hedge leg double-fired on the same residual):

**HFT MAKER** (VAL-ENG-010)
    Two-sided resting quotes ~1¢ wide around ``round(fair)``::

        anchor = round(fair_cents)          # fair 48.5 → 49
        bid    = anchor − MAKER_OFFSET_CENTS   # 48
        ask    = anchor + MAKER_OFFSET_CENTS   # 50

    Quotes refresh only when the model fair has moved by at least
    ``ENGINE_REQUOTE_CENTS`` (default 2¢) since the resting level was placed;
    a requote cancels the stale pair and replaces it at the new levels
    ("cancel + replace visible"). One-sided books suppress quoting entirely.
    When no inventory exists to rest a sell against, the ask leg is expressed
    as a **complement BUY**: buying the opposite token at ``100 − ask``
    is economically identical on Polymarket binary pairs (no naked shorts).

**DIRECTIONAL MICRO-BETS** (VAL-ENG-011)
    Fires only when the executable edge ``fair − ask ≥
    ENGINE_EDGE_THRESHOLD_CENTS`` (default 10¢, boundary inclusive) as a
    small TAKER toward the fair side: buy the UP token when fair_P(Up)
    exceeds the UP ask, else buy the DOWN token (or its complement book).
    Since v4.63 the fair in that test is shrunk toward the book mid
    (``ENGINE_FAIR_SHRINK_K``) and the edge is net of the V2 fee under
    ``ENGINE_FEE_MODEL=v2_live`` — the Dec-12 attribution measured the
    raw model's gross edge at ~0 with fees as the entire bleed. The same
    candidate feeds paper, mirror, and live parity intents, so the gates
    are identical in every lane; live caps only bind stricter on top.
    Mid-based edges are diagnostics only — entries pay the ask, so gating
    on the mid overstates edge by half the spread. Sub-threshold edges
    never trade. Entries above
    ``ENGINE_TAKER_MAX_PRICE_CENTS`` (default 60¢) never trade either (live
    60-90¢ bands ran net negative). Size rides the edge ladder
    ``TAKER_SIZE_TIERS`` — edges ≥30¢ take 15 shares, ≥20¢ take 10, else the
    5-share minimum — because live per-fill EV rises monotonically with edge.
    Every micro-bet tape row carries ``technique: "edge_size"`` (skips carry
    ``technique: "price_cap"``) so live attribution can split the legs.

**COMPLETE SET ARB** (VAL-ENG-012)
    With ``FEE_BUFFER = 1`` cent:

    * ``bestAsk(Up) + bestAsk(Down) ≤ 99 − FEE_BUFFER`` → MINT: buy both
      sides for less than $1 minus fees; the set redeems at $1.00.
    * ``bestBid(Up) + bestBid(Down) ≥ 101 + FEE_BUFFER`` → sell both sides
      of a held matched set for more than $1 plus fees.

    Boundary bands are exact: combined asks in ``(99 − buffer, 99]`` or bids
    in ``[101, 101 + buffer)`` produce **no** order. Each mint emits an
    ``MINT_SET`` tape event.

**SELL emission caps (VAL-ENG-020 rounds 4–5 complement)**: every SELL the
strategy layer emits — maker ask legs, sell-set arb legs — is sized at
``min(desired_size, held_inventory)`` at emission time, so desired orders
never exceed the inventory they stand against. The broker's match-time
oversell clamp remains the correctness guarantee (emission caps only reduce
how often it engages).

All thresholds are read from ``engine.config.config`` **at call time** so the
sanctioned ``set-config`` debug hook affects live behavior. Books arrive as
integer-cent best bid/ask through an injectable ``quote_provider`` seam
(production shares the execution provider and its local-book freshness gate);
the fair value comes from an injectable ``fair_source(window_id) -> {'p_up': float}``.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from engine.book import walk_cents_book
from engine.config import config

# Single source of truth for the economic UP-space view + locked-loss
# predicate (fix-self-crossing-quote-loop): strategy pre-scan and broker
# enforcement MUST agree on what "crossed own pair" means.
from engine.execution import (economic_up_view as _economic_up_view,
                              locked_loss_pair as _locked_loss_pair,
                              taker_fee_usd as _taker_fee_usd,
                              _default_quote_provider as _book_quote_provider)

logger = logging.getLogger(__name__)

#: Complete-set arb fee buffer in cents (architecture §2.2).
FEE_BUFFER = 1

#: Maker quote offset around round(fair), in cents ("~1¢" per §2.2).
MAKER_OFFSET_CENTS = 1

#: Default maker/taker/mint order size (shares; broker floor is 5).
DEFAULT_SIZE_SHARES = 5

#: Edge-weighted taker size ladder ``((edge_cents, shares), ...)`` descending:
#: live per-fill EV rises monotonically with edge (+$0.33 at 10-15c →
#: +$2.45 at 45-50c), so bigger edges earn bigger tickets. Edges below the
#: first rung stay at DEFAULT_SIZE_SHARES.
TAKER_SIZE_TIERS = ((30, 15), (20, 10))

#: Taker entry price ceiling in cents (live 60-90c bands ran net negative;
#: every band at or below 60c was positive). Read live from config at call
#: time; ``taker_max_price_override`` pins it in tests.
TAKER_MAX_PRICE_CENTS = 60

#: Taker entry price floor in cents (0 = legacy, no floor). Under honest
#: TWAP + Gamma settlement the longshot bands (10-29c) lose 6-10c/share;
#: EV rises monotonically with entry price, so sub-floor takers are skipped.
TAKER_MIN_PRICE_CENTS = 0


# ---------------------------------------------------------------------------
# pure helpers (unit-testable without any state)
# ---------------------------------------------------------------------------

def maker_levels(fair_cents: float,
                 offset: int = MAKER_OFFSET_CENTS) -> Tuple[int, int]:
    """Resting (bid, ask) pair ~offset ¢ around round(fair), clamped 1..99.

    Uses half-up rounding (not Python's banker's rounding) so a fair of
    48.5 anchors at 49 and a +3¢ move to 51.5 shifts every level by exactly
    3 — the VAL-ENG-010 "fair 48.5 → bid 48/ask 51 family" semantics.
    """
    anchor = int(math.floor(float(fair_cents) + 0.5))
    bid = max(1, min(99, anchor - offset))
    ask = max(1, min(99, anchor + offset))
    return bid, ask


def mint_signal(up_ask: Optional[int], down_ask: Optional[int],
                fee_buffer: int = FEE_BUFFER) -> bool:
    """True when buying both asks mints a complete set cheap enough:

    ``bestAsk(Up) + bestAsk(Down) ≤ 99 − fee_buffer``. The band boundary is
    inclusive at the trigger and exclusive above it: a sum of exactly
    ``99 − buffer`` mints; anything up to and including ``99`` does not.
    """
    if up_ask is None or down_ask is None:
        return False
    return (int(up_ask) + int(down_ask)) <= (99 - int(fee_buffer))


def sell_set_signal(up_bid: Optional[int], down_bid: Optional[int],
                    fee_buffer: int = FEE_BUFFER) -> bool:
    """True when selling both bids redeems more than $1 plus fees:

    ``bestBid(Up) + bestBid(Down) ≥ 101 + fee_buffer``. A sum inside the
    band ``[101, 101 + buffer)`` produces no signal (boundary respected).
    """
    if up_bid is None or down_bid is None:
        return False
    return (int(up_bid) + int(down_bid)) >= (101 + int(fee_buffer))


def edge_signal(fair_cents: float, mid_cents: Optional[float],
                edge_threshold_cents: int) -> bool:
    """True when ``|fair − mid| ≥ threshold`` (boundary inclusive)."""
    if mid_cents is None:
        return False
    return abs(float(fair_cents) - float(mid_cents)) >= float(
        edge_threshold_cents)


# ---------------------------------------------------------------------------
# engine
# ---------------------------------------------------------------------------

class StrategyEngine:
    """Per-tick desired-order generation across all ACTIVE windows.

    Parameters
    ----------
    broker:
        :class:`~engine.execution.PaperBroker` receiving every order.
    fair_source:
        ``callable(window_id) -> {"p_up": float} | None`` — production reads
        EngineState.fair; tests inject fixed values.
    window_lookup / quote_provider:
        Same seams as PaperBroker; ``quote_provider(token_id)`` returns
        integer-cent ``{"best_bid", "best_ask"}``. Defaults read the
        EngineState books, which are integer cents (converted once in
        ``clobclient.parse_book``).
    registry_snapshot:
        ``callable() -> {window_id: record}`` listing tradable windows
        (defaults to EngineState.windows_snapshot).
    tape:
        Shared :class:`~engine.tape.TapeLog` (defaults to the process-wide
        shared instance).
    advisor_source:
        Optional in-memory MiroFish advisor. It adjusts directional micro-bets
        only; every other strategy leg deliberately never reads it.
    """

    def __init__(self,
                 broker,
                 fair_source: Optional[Callable[[str], Optional[dict]]] = None,
                 window_lookup: Optional[Callable[[str], Optional[dict]]] = None,
                 quote_provider: Optional[Callable[[str], dict]] = None,
                 registry_snapshot: Optional[Callable[[], dict]] = None,
                 tape=None,
                 advisor_source=None) -> None:
        self.broker = broker
        self.advisor_source = advisor_source
        self._fair_source = fair_source
        self._window_lookup = window_lookup or _default_window_lookup
        self._quote_provider = _wrap_quote_provider(
            quote_provider if quote_provider is not None
            else _default_depth_quote_provider())
        self._registry_snapshot = registry_snapshot or _default_registry
        if tape is not None:
            self.tape = tape
        else:
            from engine.tape import TapeLog
            self.tape = TapeLog()          # shared process-wide buffer

        # window_id -> {"bid": Order|None, "ask": Order|None, "fair": float}
        self._quotes: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.RLock()

        # Test seams mirroring sanctioned config overrides (set-config):
        # production leaves these None and reads live config each tick.
        self.requote_cents_override: Optional[int] = None
        self.edge_cents_override: Optional[int] = None
        self.maker_size_cap_override: Optional[int] = None
        self.maker_enabled_override: Optional[bool] = None
        self.taker_cap_override: Optional[int] = None
        self.taker_cutoff_override: Optional[float] = None
        self.taker_max_price_override: Optional[int] = None
        self.taker_min_price_override: Optional[int] = None
        self.fair_shrink_k_override: Optional[float] = None
        self.taker_min_elapsed_frac_override: Optional[float] = None
        self.taker_size_tiers_override = None
        # window_id -> taker micro-bets submitted (per-window chase cap)
        self._taker_counts: Dict[str, int] = {}
        # (window_id, reason) already taped — skip rows fire every tick
        # (430 in 33min live, flooding the bounded tape ring); once per
        # window per reason keeps attribution without the flood.
        self._skip_taped: set = set()

    # -- live-config accessors (read at call time, never cached) ----------

    @property
    def requote_cents(self) -> int:
        if self.requote_cents_override is not None:
            return int(self.requote_cents_override)
        return int(config.ENGINE_REQUOTE_CENTS)

    @property
    def edge_threshold_cents(self) -> int:
        if self.edge_cents_override is not None:
            return int(self.edge_cents_override)
        return int(config.ENGINE_EDGE_THRESHOLD_CENTS)

    @property
    def maker_enabled(self) -> bool:
        if self.maker_enabled_override is not None:
            return bool(self.maker_enabled_override)
        return bool(config.ENGINE_ENABLE_MAKER)

    @property
    def max_taker_per_window(self) -> int:
        if self.taker_cap_override is not None:
            return max(1, int(self.taker_cap_override))
        return max(1, int(config.ENGINE_MAX_TAKER_PER_WINDOW))

    @property
    def taker_cutoff_s(self) -> float:
        if self.taker_cutoff_override is not None:
            return max(0.0, float(self.taker_cutoff_override))
        return max(0.0, float(config.ENGINE_TAKER_CUTOFF_S))

    @property
    def taker_max_price(self) -> int:
        """Entry ceiling: never pay above this for a taker micro-bet."""
        if self.taker_max_price_override is not None:
            return max(1, min(99, int(self.taker_max_price_override)))
        try:
            return max(1, min(99, int(config.ENGINE_TAKER_MAX_PRICE_CENTS)))
        except AttributeError:            # pre-ceiling config snapshot
            return TAKER_MAX_PRICE_CENTS

    @property
    def taker_min_price(self) -> int:
        """Entry floor: never pay below this for a taker micro-bet."""
        # ponytail: floor gates the order LIMIT (worst_px); the fill VWAP
        # may print lower (cheaper depth averaged in) — favorable, not a leak.
        # MINT arb legs are exempt by design (set economics, not direction).
        if self.taker_min_price_override is not None:
            return max(0, min(99, int(self.taker_min_price_override)))
        try:
            return max(0, min(99, int(config.ENGINE_TAKER_MIN_PRICE_CENTS)))
        except AttributeError:            # pre-floor config snapshot
            return TAKER_MIN_PRICE_CENTS

    @property
    def fair_shrink_k(self) -> float:
        """Fraction of |fair - mid| counted as edge (1.0 = legacy raw fair)."""
        if self.fair_shrink_k_override is not None:
            return max(0.0, min(1.0, float(self.fair_shrink_k_override)))
        try:
            return max(0.0, min(1.0, float(config.ENGINE_FAIR_SHRINK_K)))
        except AttributeError:            # pre-shrinkage config snapshot
            return 1.0

    @property
    def taker_min_elapsed_frac(self) -> float:
        """Earliest taker entry as a fraction of window elapsed (0 = off)."""
        if self.taker_min_elapsed_frac_override is not None:
            return max(0.0, float(self.taker_min_elapsed_frac_override))
        try:
            return max(0.0, float(config.ENGINE_TAKER_MIN_ELAPSED_FRAC))
        except AttributeError:            # pre-gate config snapshot
            return 0.0

    def _fee_cents_per_share(self, price_cents: float) -> float:
        """Venue taker fee in cents/share at a price (v2_live schedule only).

        Fee-net gating is part of the real-money economics: under the legacy
        fee model the historical surface is unchanged, under v2_live the
        edge hurdle is net of the fee actually charged on the fill.
        """
        if str(getattr(config, "ENGINE_FEE_MODEL", "legacy") or "legacy"
               ).strip().lower() != "v2_live":
            return 0.0
        rate = float(getattr(config, "ENGINE_FEE_RATE", 1.0))
        return _taker_fee_usd(float(price_cents), 1.0, rate=rate) * 100.0

    def _shrunk_fair_cents(self, fair_cents: float, q: Dict[str, Any]) -> float:
        """Fair shrunk toward the side's book mid (50 when one-sided).

        The market mid is the calibrated anchor; the model only earns the
        fraction K of its disagreement with it. K=1 returns the raw fair.
        """
        k = self.fair_shrink_k
        if k >= 1.0:
            return float(fair_cents)
        bid, ask = q.get("best_bid"), q.get("best_ask")
        if bid is not None and ask is not None:
            mid = (float(bid) + float(ask)) / 2.0
        elif ask is not None:
            mid = float(ask)      # one-sided book: anchor at the ask,
        elif bid is not None:     # never phantom-50 (Dec-15: @1c edge 48.8c)
            mid = float(bid)
        else:
            mid = 50.0
        return mid + k * (float(fair_cents) - mid)

    @property
    def taker_size_tiers(self):
        """Edge→shares ladder (descending (edge_cents, shares) pairs)."""
        if self.taker_size_tiers_override is not None:
            return list(self.taker_size_tiers_override)
        return list(TAKER_SIZE_TIERS)

    def taker_size(self, edge_cents: float) -> int:
        """Shares for a micro-bet with this edge (min lot 5)."""
        size = DEFAULT_SIZE_SHARES
        try:
            edge = float(edge_cents)
        except (TypeError, ValueError):
            return size
        for rung_edge, rung_size in self.taker_size_tiers:
            if edge >= float(rung_edge):
                size = max(size, int(rung_size))
                break                     # tiers are descending; first hit wins
        return max(5, size)

    def _prune_taker_counts(self) -> None:
        """Drop per-window taker tallies for settled windows."""
        try:
            settled = self.broker.settled_windows()
        except Exception:  # noqa: BLE001 — degraded prune keeps counting
            return
        for wid in list(self._taker_counts):
            if wid in settled:
                del self._taker_counts[wid]
        self._skip_taped = {k for k in self._skip_taped if k[0] not in settled}

    @property
    def maker_size(self) -> int:
        cap = self.maker_size_cap_override
        base = DEFAULT_SIZE_SHARES
        if cap is not None:
            return max(5, min(int(cap), 10_000))
        return base

    # -- main entry ---------------------------------------------------------

    def tick(self, now: Optional[float] = None) -> Dict[str, List[Any]]:
        """One strategy pass; returns ``{window_id: [orders...]}`` emitted."""
        now = time.time() if now is None else float(now)
        emitted: Dict[str, List[Any]] = {}
        try:
            windows = dict(self._registry_snapshot() or {})
        except Exception:  # noqa: BLE001 — degraded tick must not crash
            windows = {}
        for wid, rec in sorted(windows.items()):
            if not isinstance(rec, dict):
                continue
            if rec.get("status") not in ("ACTIVE", "EXPIRING"):
                continue
            produced = self.tick_window(str(wid), rec, now=now)
            if produced:
                emitted[str(wid)] = produced
        return emitted

    def tick_window(self, window_id: str, rec: Dict[str, Any],
                    now: float) -> List[Any]:
        """Run all sub-strategies for one window."""
        out: List[Any] = []
        if self.maker_enabled:
            out += self._maker_leg(window_id, rec, now)
        out += self._microbet_leg(window_id, rec, now)
        out += self._arb_leg(window_id, rec, now)
        return [o for o in out if o is not None]

    # -- quoting plumbing ---------------------------------------------------

    def quotes_for_window(self, rec: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        """Best bid/ask (integer cents) plus optional depth for both tokens."""
        out: Dict[str, Dict[str, Any]] = {}
        for key in ("up_token", "down_token"):
            token = rec.get(key)
            if not token:
                continue
            q = self._quote_provider(str(token)) or {}
            entry: Dict[str, Any] = {
                "best_bid": _int_or_none(q.get("best_bid")),
                "best_ask": _int_or_none(q.get("best_ask")),
            }
            if q.get("bids") is not None:
                entry["bids"] = q.get("bids")
            if q.get("asks") is not None:
                entry["asks"] = q.get("asks")
            out[key] = entry
        return out

    def up_mid(self, rec: Dict[str, Any]) -> Optional[float]:
        q = self.quotes_for_window(rec).get("up_token") or {}
        bid, ask = q.get("best_bid"), q.get("best_ask")
        if bid is None or ask is None:
            return None
        return (bid + ask) / 2.0

    def _fair_block(self, window_id: str) -> Optional[dict]:
        try:
            # ``fair_source`` is a settable test/config seam; prefer an
            # explicitly assigned attribute over the constructor closure.
            src = getattr(self, "fair_source", None) or self._fair_source
            return src(window_id) if src else _default_fair_source(window_id)
        except Exception:  # noqa: BLE001 — degraded fair must not crash tick
            return None

    def _submit(self, *args, **kw):
        """Broker submit that swallows Rejected (order simply doesn't exist)."""
        try:
            return self.broker.submit(*args, **kw)
        except Exception as exc:  # noqa: BLE001 — rejected/cash-guarded
            logger.debug("strategy submit rejected: %s", exc)
            return None

    # ------------------------------------------------------------------
    # HFT MAKER
    # ------------------------------------------------------------------

    def _maker_leg(self, window_id: str, rec: Dict[str, Any],
                   now: float) -> List[Any]:
        quotes = self.quotes_for_window(rec)
        up_q = quotes.get("up_token") or {}
        bid_mkt, ask_mkt = up_q.get("best_bid"), up_q.get("best_ask")
        if bid_mkt is None or ask_mkt is None:
            return []                       # one-sided/dead book → stand down

        fair_block = self._fair_block(window_id)
        p_up = float((fair_block or {}).get("p_up", 0.5))
        fair_cents = p_up * 100.0

        want_bid, want_ask = maker_levels(fair_cents)

        state = self._quotes.get(window_id) or {}
        prev_fair = state.get("fair")

        # Requote gating: touch quotes only when |Δfair| ≥ threshold…
        fair_moved = (prev_fair is None
                      or abs(fair_cents - float(prev_fair))
                      >= self.requote_cents)
        # …or the resting levels no longer exist (filled/cancelled).
        stale_legs = self._stale_legs(state)
        needs_requote = fair_moved or bool(stale_legs)

        if not needs_requote:
            return []

        # CANCEL-THEN-PLACE (fix-self-crossing-quote-loop): every stale leg —
        # the whole pair when fair repriced, only the dead legs otherwise —
        # is cancelled BEFORE any replacement order is submitted, so a fresh
        # quote can never rest crossed against a surviving own order.
        if fair_moved:
            legs_to_cancel = [state.get("bid"), state.get("ask")]
        else:
            legs_to_cancel = [state.get(k) for k in stale_legs]
        self._cancel_orders(legs_to_cancel)

        up_token = str(rec.get("up_token") or "")
        down_token = str(rec.get("down_token") or "")
        size = self.maker_size

        keep_bid = (not fair_moved and "bid" not in stale_legs
                    and state.get("bid") is not None)
        keep_ask = (not fair_moved and "ask" not in stale_legs
                    and state.get("ask") is not None)

        bid_order = state["bid"] if keep_bid else None
        ask_order = state["ask"] if keep_ask else None

        # Anti-self-cross pre-scan across BOTH token mappings (the broker's
        # authoritative guard is the backstop; this avoids the doomed submit
        # + REJECT round-trip). Every own OPEN order is converted to its
        # economic UP-space view via the SAME primitive the broker uses —
        # a DOWN-token BUY at q is an UP SELL at 100−q on a binary pair — so
        # the complement mapping can't hide a cross.
        held_up = self.broker.position_shares(window_id, "UP")
        own = [(o, _economic_up_view(o.token_id, o.side, o.price_cents,
                                     down_token or None))
               for o in self.broker.open_orders(window_id)]

        def buy_would_cross(buy_price_up_space: int) -> bool:
            """True when buying in UP space at *p* locks a loss against any
            own resting order (strictly-crossed pair)."""
            cand = ("BUY", int(buy_price_up_space))
            return any(_locked_loss_pair(cand, view) for _o, view in own)

        def sell_would_cross(sell_price_up_space: int) -> bool:
            """True when selling in UP space at *p* locks a loss against
            any own resting order."""
            cand = ("SELL", int(sell_price_up_space))
            return any(_locked_loss_pair(cand, view) for _o, view in own)

        if bid_order is None and want_bid <= ask_mkt \
                and not buy_would_cross(want_bid):
            bid_order = self._submit(window_id, up_token, "BUY", want_bid,
                                     size, kind="MAKER", ts=now)

        # The SELL leg rests only against held UP inventory (broker forbids
        # naked shorts), **capped at min(size, held)** so emission never
        # manufactures oversell candidates (VAL-ENG-020 r4-5); below the
        # minimum lot it is expressed as a complement-token BUY at
        # 100 − ask, which is economically identical on binary pairs.
        ask_size = min(size, max(0, held_up))
        if ask_order is None and not sell_would_cross(want_ask):
            if ask_size >= 5 and want_ask >= bid_mkt:
                ask_order = self._submit(window_id, up_token, "SELL",
                                         want_ask, ask_size,
                                         kind="MAKER", ts=now)
            elif down_token and (100 - want_ask) <= (100 - bid_mkt):
                comp_price = max(1, min(99, 100 - want_ask))
                ask_order = self._submit(window_id, down_token, "BUY",
                                         comp_price, size,
                                         kind="MAKER", ts=now)

        self._quotes[window_id] = {
            "bid": bid_order, "ask": ask_order, "fair": fair_cents,
        }
        self._emit_quote_event(bid_order, ask_order, fair_cents, window_id)
        return [o for o in (bid_order, ask_order)
                if o is not None and o is not state.get("bid")
                and o is not state.get("ask")]

    def _stale_legs(self, state: Dict[str, Any]) -> List[str]:
        """Keys of stored legs that are no longer resting OPEN.

        A ``None`` leg means it filled, was rejected or never fit; it is
        stale too, but ONLY that leg rebuilds — the surviving opposite leg
        keeps resting (the old all-or-nothing ``_pair_alive`` shape rebuilt
        the whole pair every tick and was the round-4 runaway amplifier).
        """
        stale: List[str] = []
        for key in ("bid", "ask"):
            order = state.get(key)
            if order is None:
                stale.append(key)
            elif getattr(order, "status", "FILLED") != "OPEN":
                stale.append(key)
        return stale

    def _cancel_orders(self, orders) -> None:
        """Cancel the given stored legs (cancel-then-place requote order)."""
        cancel = getattr(self.broker, "cancel", None)
        if not callable(cancel):
            return
        for order in orders:
            if order is None:
                continue
            try:
                cancel(order.id)
            except Exception:  # noqa: BLE001 — cancel failures are benign
                pass

    def _emit_quote_event(self, bid_order, ask_order, fair_cents,
                          window_id: str) -> None:
        try:
            prices = [o.price_cents for o in (bid_order, ask_order)
                      if o is not None]
            text = (f"maker pair @{prices} around fair "
                    f"{fair_cents:.1f}¢") if prices else \
                   f"maker requote skipped (fair {fair_cents:.1f}¢)"
            self.tape.append({
                "kind": "QUOTE", "ts": time.time(), "symbol":
                    _symbol_for(window_id), "window_id": window_id,
                "text": text,
                "meta": {"fair_cents": round(fair_cents, 2),
                         "prices": prices},
            })
        except Exception:  # noqa: BLE001 — tape must never break trading
            pass

    # ------------------------------------------------------------------
    # DIRECTIONAL MICRO-BETS
    # ------------------------------------------------------------------

    def _microbet_candidate(self, p_up: float,
                            quotes: Dict[str, Dict[str, Any]]) -> Optional[dict]:
        """Best executable side for one P(Up), walking ask depth when given."""
        p_down = 1.0 - p_up
        threshold = float(self.edge_threshold_cents)
        lot_sizes = sorted(
            {int(s) for _e, s in self.taker_size_tiers if int(s) >= 5}
            | {int(DEFAULT_SIZE_SHARES)},
            reverse=True,
        )
        candidates: List[Tuple[float, str, dict, Optional[int], Optional[int]]] = []
        side_adj: Dict[str, float] = {}
        up_q = quotes.get("up_token") or {}
        dn_q = quotes.get("down_token") or {}
        for side_key, raw_fair_cents, q in (
                ("up_token", p_up * 100.0, up_q),
                ("down_token", p_down * 100.0, dn_q)):
            # Gate on the shrinkage-adjusted fair, net of the venue fee:
            # raw model disagreement with the market is overconfidence
            # (Dec-12: gross edge ~0 across bands, fees = the whole bleed).
            fair_cents = self._shrunk_fair_cents(raw_fair_cents, q)
            side_adj[side_key] = fair_cents
            best_ask = q.get("best_ask")
            if best_ask is None:
                continue
            asks = q.get("asks")
            picked = None
            if asks:
                max_limit = min(int(self.taker_max_price),
                                int(math.floor(fair_cents - threshold)))
                if max_limit >= 1:
                    for sz in lot_sizes:
                        walk = walk_cents_book(asks, "BUY", sz, max_limit)
                        if not walk or not walk.get("taken"):
                            continue
                        if float(walk.get("shortfall") or 0.0) > 1e-9:
                            continue
                        vwap = float(walk["avg_cents"])
                        vwap_edge = (fair_cents - vwap
                                     - self._fee_cents_per_share(vwap))
                        if vwap_edge < threshold:
                            continue
                        if sz > DEFAULT_SIZE_SHARES \
                                and self.taker_size(vwap_edge) < sz:
                            continue
                        worst_px = int(round(max(
                            float(r["price_cents"]) for r in walk["taken"])))
                        picked = (vwap_edge, side_key, q, worst_px, int(sz))
                        break
            if picked is not None:
                candidates.append(picked)
            else:
                candidates.append((fair_cents - float(best_ask)
                                   - self._fee_cents_per_share(float(best_ask)),
                                   side_key, q, int(best_ask), None))
        if not candidates:
            return None
        edge, side_key, _q, take_level, planned_size = max(
            candidates, key=lambda c: c[0])
        fair_cents = side_adj.get(
            side_key, p_up * 100.0 if side_key == "up_token" else p_down * 100.0)
        return {"edge_cents": edge, "side_key": side_key,
                "take_level": take_level, "fair_cents": fair_cents,
                "planned_size": planned_size}

    def _microbet_block_reason(self, window_id: str,
                               candidate: Optional[dict],
                               rec: Dict[str, Any], now: float) -> Optional[str]:
        if candidate is None:
            return "no_book"
        if candidate["edge_cents"] < float(self.edge_threshold_cents):
            return "below_edge"
        take_level = candidate["take_level"]
        if take_level is None:
            return "no_level"
        if int(take_level) > self.taker_max_price:
            return "price_cap"
        if int(take_level) < self.taker_min_price:
            return "price_floor"
        if not str(rec.get(candidate["side_key"]) or ""):
            return "no_token"
        try:
            end = rec.get("window_end")
            remaining = None if end is None else float(end) - float(now)
        except (TypeError, ValueError):
            remaining = None
        if remaining is not None and remaining < self.taker_cutoff_s:
            return "expiry_cutoff"
        if self.taker_min_elapsed_frac > 0:
            try:
                start = rec.get("window_start")
                if start is None:
                    start = float(str(window_id).rsplit("-", 1)[1])
                start_f, end_f = float(start), float(end)
                if end_f > start_f and (
                        (float(now) - start_f) / (end_f - start_f)
                        < self.taker_min_elapsed_frac):
                    return "too_early"
            except (TypeError, ValueError, IndexError, AttributeError, NameError):
                pass
        if self._taker_counts.get(str(window_id), 0) \
                >= self.max_taker_per_window:
            return "taker_cap"
        return None

    def _microbet_leg(self, window_id: str, rec: Dict[str, Any],
                      now: float) -> List[Any]:
        fair_block = self._fair_block(window_id) or {}
        quotes = self.quotes_for_window(rec)

        # Fair P(Up); some tests/sources provide p_down instead.
        try:
            if fair_block.get("p_up") is not None:
                p_up = float(fair_block["p_up"])
            elif fair_block.get("p_down") is not None:
                p_up = 1.0 - float(fair_block["p_down"])
            else:
                return []
        except (TypeError, ValueError, OverflowError):
            return []
        if not math.isfinite(p_up) or not 0.0 <= p_up <= 1.0:
            return []

        up_q = quotes.get("up_token") or {}
        dn_q = quotes.get("down_token") or {}

        def mid(q):
            b, a = q.get("best_bid"), q.get("best_ask")
            return (b + a) / 2.0 if b is not None and a is not None else None

        up_mid = mid(up_q)
        down_mid = mid(dn_q)

        self._prune_taker_counts()
        baseline = self._microbet_candidate(p_up, quotes)
        baseline_reason = self._microbet_block_reason(
            window_id, baseline, rec, now)
        baseline_ok = baseline_reason is None
        skip_key = (str(window_id), baseline_reason)
        if baseline_reason == "price_cap" and skip_key not in self._skip_taped:
            self._skip_taped.add(skip_key)
            # Preserve the existing baseline price-cap attribution.
            try:
                self.tape.append({
                    "kind": "INFO", "ts": time.time(),
                    "symbol": _symbol_for(window_id),
                    "window_id": window_id,
                    "text": f"micro-bet skipped @{baseline['take_level']}c > "
                            f"ceiling {self.taker_max_price}c "
                            f"(edge {baseline['edge_cents']:.1f}c)",
                    "meta": {"technique": "price_cap",
                             "edge_cents": round(baseline["edge_cents"], 2),
                             "take_px": int(baseline["take_level"]),
                             "ceiling_cents": self.taker_max_price},
                })
            except Exception:  # noqa: BLE001
                pass
        elif baseline_reason == "price_floor" \
                and skip_key not in self._skip_taped:
            self._skip_taped.add(skip_key)
            # Symmetric to price_cap: attribute the sub-floor skip so the
            # longshot bleed is visible on the tape.
            try:
                self.tape.append({
                    "kind": "INFO", "ts": time.time(),
                    "symbol": _symbol_for(window_id),
                    "window_id": window_id,
                    "text": f"micro-bet skipped @{baseline['take_level']}c < "
                            f"floor {self.taker_min_price}c "
                            f"(edge {baseline['edge_cents']:.1f}c)",
                    "meta": {"technique": "price_floor",
                             "edge_cents": round(baseline["edge_cents"], 2),
                             "take_px": int(baseline["take_level"]),
                             "floor_cents": self.taker_min_price},
                })
            except Exception:  # noqa: BLE001
                pass
        advice = None
        if self.advisor_source is not None:
            asset = str(rec.get("asset") or _symbol_for(window_id).split("-")[0])
            try:
                advice = self.advisor_source.advise(asset, p_up, now=now)
                if advice is not None:
                    adjusted_p = float(advice["adjusted_p_up"])
                    if advice.get("mode") not in ("shadow", "apply") \
                            or not math.isfinite(adjusted_p) \
                            or not 0.0 <= adjusted_p <= 1.0:
                        advice = None
            except Exception:  # noqa: BLE001 — advisor failure is baseline-only
                advice = None

        adjusted = None
        adjusted_reason = "advisor_off"
        adjusted_raw_size = 0
        adjusted_size = 0
        if advice is not None:
            adjusted = self._microbet_candidate(advice["adjusted_p_up"], quotes)
            adjusted_reason = self._microbet_block_reason(
                window_id, adjusted, rec, now)
            if adjusted_reason is None:
                ps = adjusted.get("planned_size")
                adjusted_raw_size = (
                    int(ps) if ps is not None
                    else self.taker_size(adjusted["edge_cents"]))
                adjusted_size = adjusted_raw_size

        baseline_size = (
            int(baseline["planned_size"])
            if baseline.get("planned_size") is not None
            else self.taker_size(baseline["edge_cents"])
        ) if baseline_ok else 0
        if baseline_ok and adjusted_size:
            # The advisor can add, suppress, flip, or downsize. It can never
            # upsize an order the baseline would already have submitted.
            adjusted_size = min(adjusted_size, baseline_size)

        if advice is None:
            decision = "baseline"
        elif baseline_ok and adjusted_reason is None:
            if baseline["side_key"] != adjusted["side_key"]:
                decision = "flip"
            elif adjusted_raw_size < baseline_size:
                decision = "downsize"
            elif adjusted_raw_size > baseline_size:
                decision = "no_upsize"
            else:
                decision = "unchanged"
        elif baseline_ok:
            decision = "suppress"
        elif adjusted_reason is None:
            decision = "add"
        else:
            decision = "stand_down"

        if advice is None:
            submitted = baseline if baseline_ok else None
            submitted_size = baseline_size
        elif advice["mode"] == "shadow":
            submitted = baseline if baseline_ok else None
            submitted_size = baseline_size
        else:
            submitted = adjusted if adjusted_reason is None else None
            submitted_size = adjusted_size

        if advice is not None:
            try:
                self.advisor_source.record_decision(decision)
            except Exception:  # noqa: BLE001 — telemetry never breaks trading
                pass

        order = None
        if submitted is not None:
            token = str(rec.get(submitted["side_key"]) or "")
            order = self._submit(window_id, token, "BUY",
                                 int(submitted["take_level"]), submitted_size,
                                 kind="TAKER", ts=now)
        if order is not None:
            self._taker_counts[window_id] = \
                self._taker_counts.get(window_id, 0) + 1
            try:
                self.tape.append({
                    "kind": "INFO", "ts": time.time(),
                    "symbol": _symbol_for(window_id),
                    "window_id": window_id,
                    "text": f"micro-bet BUY {str(order.token_id)[-8:]} "
                            f"@{order.price_cents}c "
                            f"(edge {submitted['edge_cents']:.1f}c)",
                    "meta": {"technique": "edge_size",
                             "edge_cents": round(submitted["edge_cents"], 2),
                             "threshold_cents": self.edge_threshold_cents,
                             "fair_cents": round(submitted["fair_cents"], 2),
                             "mid_cents": (round(up_mid, 2)
                                           if submitted["side_key"] == "up_token"
                                           else round(down_mid, 2))
                             if (up_mid if submitted["side_key"] == "up_token"
                                 else down_mid) is not None else None,
                             "take_px": int(order.price_cents),
                             "size": submitted_size,
                             "take_n": self._taker_counts[window_id],
                             "cap": self.max_taker_per_window},
                })
            except Exception:  # noqa: BLE001
                pass

        if advice is not None and (
                decision in ("add", "suppress", "flip", "downsize", "no_upsize")
                or order is not None):
            try:
                self.tape.append({
                    "kind": "INFO", "ts": time.time(),
                    "symbol": _symbol_for(window_id),
                    "window_id": window_id,
                    "text": f"MiroFish {advice['mode']} {decision}",
                    "meta": {
                        "technique": "mirofish_advisor",
                        "advisor_mode": advice["mode"],
                        "run_id": advice["run_id"],
                        "seed_sha256": advice["seed_sha256"],
                        "baseline_p_up": round(p_up, 6),
                        "adjusted_p_up": round(advice["adjusted_p_up"], 6),
                        "baseline_edge_cents": (
                            round(baseline["edge_cents"], 2)
                            if baseline is not None else None),
                        "adjusted_edge_cents": (
                            round(adjusted["edge_cents"], 2)
                            if adjusted is not None else None),
                        "baseline_side": baseline["side_key"] if baseline else None,
                        "adjusted_side": adjusted["side_key"] if adjusted else None,
                        "baseline_size": baseline_size,
                        "adjusted_size": adjusted_size,
                        "submitted_side": submitted["side_key"] if submitted else None,
                        "submitted_size": submitted_size if order is not None else 0,
                        "baseline_block": baseline_reason,
                        "adjusted_block": adjusted_reason,
                        "decision": decision,
                        "counterfactual": advice["mode"] == "shadow",
                    },
                })
            except Exception:  # noqa: BLE001
                pass
        return [order] if order is not None else []

    # ------------------------------------------------------------------
    # COMPLETE SET ARB
    # ------------------------------------------------------------------

    def _arb_leg(self, window_id: str, rec: Dict[str, Any],
                 now: float) -> List[Any]:
        quotes = self.quotes_for_window(rec)
        up_q = quotes.get("up_token") or {}
        dn_q = quotes.get("down_token") or {}
        up_token = str(rec.get("up_token") or "")
        down_token = str(rec.get("down_token") or "")
        if not up_token or not down_token:
            return []

        out: List[Any] = []

        # Fee-net gate (Dec-15): the Σ≤98 signal ignored the ~3.5¢/sh pair
        # fee at mid prices, so Σ97-98 sets printed ≈0/negative after fees.
        # Require the post-fee edge to still clear the buffer (0 under the
        # legacy fee model — historical surface unchanged).
        mint_fees_c = 0.0
        if up_q.get("best_ask") is not None and dn_q.get("best_ask") is not None:
            mint_fees_c = (self._fee_cents_per_share(float(up_q["best_ask"]))
                           + self._fee_cents_per_share(float(dn_q["best_ask"])))
        if mint_signal(up_q.get("best_ask"), dn_q.get("best_ask")) \
                and 100 - int(up_q["best_ask"]) - int(dn_q["best_ask"]) \
                - mint_fees_c >= FEE_BUFFER:
            size = DEFAULT_SIZE_SHARES
            o1 = self._submit(window_id, up_token, "BUY",
                              int(up_q["best_ask"]), size, kind="MINT",
                              ts=now)
            o2 = self._submit(window_id, down_token, "BUY",
                              int(dn_q["best_ask"]), size, kind="MINT",
                              ts=now)
            if o1 is not None or o2 is not None:
                total_ask = int(up_q["best_ask"]) + int(dn_q["best_ask"])
                try:
                    self.tape.append({
                        "kind": "MINT_SET", "ts": time.time(),
                        "symbol": _symbol_for(window_id),
                        "window_id": window_id,
                        "text": f"MINT set Σasks={total_ask}¢ ≤ "
                                f"{99 - FEE_BUFFER}¢ (buffer {FEE_BUFFER}¢)",
                        "meta": {"sum_ask_cents": total_ask,
                                 "fees_cents": round(mint_fees_c, 2),
                                 "fee_buffer": FEE_BUFFER,
                                 "size": size},
                    })
                except Exception:  # noqa: BLE001
                    pass
            out += [o for o in (o1, o2) if o is not None]
            return out                      # mint preempts sell-set this tick

        sell_fees_c = 0.0
        if up_q.get("best_bid") is not None and dn_q.get("best_bid") is not None:
            sell_fees_c = (self._fee_cents_per_share(float(up_q["best_bid"]))
                           + self._fee_cents_per_share(float(dn_q["best_bid"])))
        if sell_set_signal(up_q.get("best_bid"), dn_q.get("best_bid")) \
                and int(up_q["best_bid"]) + int(dn_q["best_bid"]) - 100 \
                - sell_fees_c >= FEE_BUFFER:
            size = DEFAULT_SIZE_SHARES
            # Per-side emission caps: each sell leg is sized at
            # min(size, held) — a side holding below the minimum lot cannot
            # host a sell leg at all (no oversell candidates, VAL-ENG-020).
            held_up = self.broker.position_shares(window_id, "UP")
            held_dn = self.broker.position_shares(window_id, "DOWN")
            up_size = min(size, max(0, held_up))
            dn_size = min(size, max(0, held_dn))
            if up_size >= 5 and dn_size >= 5:
                total_bid = int(up_q["best_bid"]) + int(dn_q["best_bid"])
                o1 = self._submit(window_id, up_token, "SELL",
                                  int(up_q["best_bid"]), up_size,
                                  kind="MINT", ts=now)
                o2 = self._submit(window_id, down_token, "SELL",
                                  int(dn_q["best_bid"]), dn_size,
                                  kind="MINT", ts=now)
                if o1 is not None or o2 is not None:
                    try:
                        self.tape.append({
                            "kind": "MINT_SET", "ts": time.time(),
                            "symbol": _symbol_for(window_id),
                            "window_id": window_id,
                            "text": f"SELL set Σbids={total_bid}¢ ≥ "
                                    f"{101 + FEE_BUFFER}¢ "
                                    f"(buffer {FEE_BUFFER}¢)",
                            "meta": {"sum_bid_cents": total_bid,
                                     "fees_cents": round(sell_fees_c, 2),
                                     "fee_buffer": FEE_BUFFER,
                                     "size": size},
                        })
                    except Exception:  # noqa: BLE001
                        pass
                out += [o for o in (o1, o2) if o is not None]
        return out


# ---------------------------------------------------------------------------
# module-level defaults wiring EngineState (books arrive as integer cents)
# ---------------------------------------------------------------------------

def _int_or_none(value) -> Optional[int]:
    """Coerce an already-cents quote to int; None preserved/unparseable.

    Books arrive as integer cents from the single conversion layer
    (``clobclient.parse_book``); no re-scaling happens here.
    """
    if value is None:
        return None
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def _wrap_quote_provider(provider):
    """Accept callable-or-.quote objects (mirrors execution.py behavior)."""
    if hasattr(provider, "quote") and callable(getattr(provider, "quote")):
        return provider.quote
    return provider


def _default_quote_provider():
    """EngineState books with the same freshness gate as execution."""
    book_provider = _book_quote_provider()

    def provider(token_id: str) -> Dict[str, Any]:
        quote = book_provider(token_id)
        if quote.get("stale"):
            return {"best_bid": None, "best_ask": None}
        return {"best_bid": quote.get("best_bid"),
                "best_ask": quote.get("best_ask")}
    return provider


def _default_depth_quote_provider():
    """EngineState books preserving bids/asks depth for StrategyEngine."""
    book_provider = _book_quote_provider()

    def provider(token_id: str) -> Dict[str, Any]:
        quote = book_provider(token_id)
        if quote.get("stale"):
            return {"best_bid": None, "best_ask": None}
        out = {"best_bid": quote.get("best_bid"),
               "best_ask": quote.get("best_ask")}
        if quote.get("bids") is not None:
            out["bids"] = quote.get("bids")
        if quote.get("asks") is not None:
            out["asks"] = quote.get("asks")
        return out
    return provider


def _default_window_lookup(window_id: str):
    from engine.state import get_state

    return get_state().windows_snapshot().get(window_id)


def _default_registry() -> Dict[str, Dict[str, Any]]:
    from engine.state import get_state
    return get_state().live_windows_snapshot()


def _default_fair_source(window_id: str):
    from engine.state import get_state

    return get_state().fair_snapshot().get(window_id)


def _symbol_for(window_id: str) -> str:
    parts = str(window_id or "").split("-")
    if len(parts) >= 3:
        return f"{parts[0].upper()}-{parts[2]}"
    return str(window_id)
