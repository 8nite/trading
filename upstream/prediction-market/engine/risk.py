"""RiskManager — exposure caps, drawdown index, CUT RISK trims
(architecture §2.2, VAL-ENG-016 / VAL-ENG-017 / VAL-ENG-018).

Drawdown index (VAL-ENG-016)
----------------------------
Fractional drawdown ``dd = (peak_equity − equity) / peak_equity`` is mapped
onto [0, 10] with an **exponential** shape::

    drawdown_index = min(10, 10 × (e^(k·dd) − 1) / (e^k − 1))     k = 3

so small losses register gently but deep drawdowns ramp sharply; the value
is hard-capped at 10 and equals 0 exactly at a fresh equity high. The peak is
a running high-water mark updated from the injectable ``equity_source``.
``record_settlement(won=...)`` tracks wins/losses telemetry for the wallet.

CUT RISK trims (VAL-ENG-017)
----------------------------
When ``drawdown_index > ENGINE_RISK_DRAWDOWN_TRIGGER`` (default 4.0) or the
window's residual directional exposure exceeds ``ENGINE_MAX_RESIDUAL_PCT``
of that window's inventory, the manager:

* emits a ``CUT_UP_RISK`` / ``CUT_DOWN_RISK`` tape event naming the heavy
  side (UP excess → CUT_UP_RISK, DOWN excess → CUT_DOWN_RISK);
* submits TRIM orders shedding the heavy side (sized at
  ``min(trim_size, held_shares)``, re-read immediately before submission —
  VAL-ENG-020 oversell complement).

Trim-only discipline: de-risking never buys the light side (live hedge-buying
at 57¢/coin-flip cost −$35k). A per-window cooldown (default 20 s) prevents
duplicate trim spam while positions are unchanged.

    Value-based trim ban: de-risking never SELLS a side whose model fair
    value still meets or beats the live exit bid — holding dominates
    selling there, even when that side is the underdog (p < 50%). Live
    attribution showed value inventory bought at ~33¢ being trimmed at
    ~30¢ seconds later right before settling as winners. When the heavy
    side still holds non-negative model value vs the exit, the CUT event
    fires with ``trim_skipped: True`` (``technique: "trim_ban"``) and no
    TRIM order is submitted; the near-ruin halt stays the backstop. With
    no fair/quote signal the manager degrades to the legacy favoured-side
    check, then to trimming as before.

Caps (VAL-ENG-018)
------------------
:meth:`RiskManager.order_allowed` gates orders against the gross-exposure and
per-window notional caps **before** submission; beyond-cap requests are
rejected with a human-readable reason (the broker additionally enforces its
own gross-cap guard and cash guards, emitting REJECT events). Rejections
leave cash and positions untouched.

Thresholds are read live from ``engine.config.config`` at call time (the
sanctioned ``set-config`` debug hook therefore affects behavior); explicit
``*_override`` constructor/attribute seams exist for tests and lowered
triggers during validation.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple

from engine.config import config
from engine.execution import taker_fee_usd as _taker_fee_usd

logger = logging.getLogger(__name__)

#: Drawdown index at/above which trading halts (near-ruin breaker ≈45%
#: drawdown; auto-resumes after HALT_SECONDS).
HALT_DRAWNDOWN_INDEX = 1.5

#: Halt duration in seconds before trading auto-resumes.
HALT_SECONDS = 900.0

#: Exponential-map steepness for the drawdown index (see module docstring).
DRAWDOWN_K = 3.0

#: Default cooldown seconds between risk actions on the same window.
#: Previously 1 s (one engine tick), which let a trim/skipped-trim pair
#: re-fire every second on the same one-sided book. 20 s still de-risks
#: within a 5-minute window while cutting churn ~20x.
TRIM_COOLDOWN_S = 20.0

#: Default per-window cap as a fraction of the gross cap (when no explicit
#: ENGINE_MAX_WINDOW_USD is configured).
DEFAULT_WINDOW_CAP_SHARE = 0.5


# ---------------------------------------------------------------------------
# pure math helpers (unit-testable without any state)
# ---------------------------------------------------------------------------

def fractional_drawdown(equity: float, peak_equity: float) -> float:
    """(peak − equity)/peak clamped to [0, 1]; 0 when peak ≤ 0 or invalid."""
    try:
        peak = float(peak_equity)
        eq = float(equity)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(peak) or not math.isfinite(eq) or peak <= 0.0:
        return 0.0
    dd = (peak - eq) / peak
    return max(0.0, min(1.0, dd))


def drawdown_index_from(dd_frac: float) -> float:
    """Exponential map of fractional drawdown onto [0, 10].

    ``10 × (e^(k·dd) − 1)/(e^k − 1)``: 0 at dd = 0, 10 at dd ≥ 1,
    strictly increasing and convex (superlinear) in between.
    """
    dd = max(0.0, min(1.0, float(dd_frac)))
    if dd <= 0.0:
        return 0.0
    idx = 10.0 * (math.exp(DRAWDOWN_K * dd) - 1.0) / (math.exp(DRAWDOWN_K) - 1.0)
    return max(0.0, min(10.0, idx))


def residual_shares(positions: Dict[Tuple[str, str], Dict[str, Any]],
                    window_id: str) -> int:
    """Net directional shares (UP − DOWN) held for *window_id*."""
    def shares(side_key):
        pos = positions.get((window_id, side_key))
        return int(pos["shares"]) if pos else 0
    return shares("UP") - shares("DOWN")


def residual_pct_of(positions: Dict[Tuple[str, str], Dict[str, Any]],
                    window_id: str) -> float:
    """|UP − DOWN| / total shares held for *window_id* (0 when flat)."""
    def shares(side_key):
        pos = positions.get((window_id, side_key))
        return int(pos["shares"]) if pos else 0
    up, down = shares("UP"), shares("DOWN")
    total = up + down
    if total <= 0:
        return 0.0
    return abs(up - down) / float(total)


def trim_size(held: int, residual: int) -> int:
    """Shares to shed from the heavy side: floor to the 5-share lot, ≥5 when
    anything above the min lot is held, never more than *held*."""
    snapped = (max(0, int(held)) // 5) * 5
    if snapped < 5 and held >= 5:
        snapped = 5
    return int(max(0, min(snapped, held)))


# ---------------------------------------------------------------------------
# manager
# ---------------------------------------------------------------------------

class RiskManager:
    """Exposure caps + drawdown telemetry + forced de-risking actions.

    Parameters
    ----------
    broker:
        :class:`~engine.execution.PaperBroker` whose positions/orders are
        governed (and which receives TRIM/HEDGE submissions). Optional —
        without it the manager still computes telemetry from
        ``positions_source``.
    equity_source:
        ``callable() -> float`` current equity mark (production: broker).
    positions_source:
        ``callable() -> {(window_id, side): {shares, avg_price_cents}}``
        position snapshot (defaults to the broker's).
    registry_snapshot:
        ``callable() -> {window_id: record}`` for iterating active windows
        (defaults to EngineState.windows_snapshot).
    tape:
        Shared :class:`~engine.tape.TapeLog` (defaults to process-wide).
    state:
        EngineState mirror receiving ``risk_update(**telemetry)`` via
        :meth:`publish`-style flows (optional).
    *_override:
        Direct test seams mirroring sanctioned set-config overrides;
        production leaves them None and reads live config each call.
    """

    def __init__(self,
                 broker=None,
                 equity_source: Optional[Callable[[], float]] = None,
                 positions_source: Optional[Callable[[], dict]] = None,
                 registry_snapshot: Optional[Callable[[], dict]] = None,
                 tape=None,
                 state=None,
                 fair_source: Optional[Callable[[str], Optional[dict]]] = None,
                 drawdown_trigger_override: Optional[float] = None,
                 max_residual_pct_override: Optional[float] = None,
                 max_gross_usd_override: Optional[float] = None,
                 max_window_usd_override: Optional[float] = None) -> None:
        self.broker = broker
        self._equity_source = equity_source
        self._positions_source = positions_source
        self._registry_snapshot = registry_snapshot or _default_registry
        if tape is not None:
            self.tape = tape
        else:
            from engine.tape import TapeLog
            self.tape = TapeLog()          # shared process-wide buffer
        self.state = state
        # Fair-value seam for the directional trim ban (None = no signal:
        # degrade to trimming as before). Production passes a reader over
        # EngineState.fair; tests inject fixed p_up blocks.
        self._fair_source = fair_source

        self._lock = threading.RLock()
        self._peak_equity: Optional[float] = None
        self._halt_until: Optional[float] = None
        self._wins = 0
        self._losses = 0
        # wins/losses ownership flag: flips on once this manager's own
        # counters are seeded/updated (set_wins_losses / record_settlement).
        # Until then publish() preserves EngineState's existing values.
        self._owns_wl_counters = False
        self._last_action_ts: Dict[str, float] = {}

        # test/sanctioned-override seams
        self.drawdown_trigger_override = drawdown_trigger_override
        self.max_residual_pct_override = max_residual_pct_override
        self.max_gross_usd_override = max_gross_usd_override
        self.max_window_usd_override = max_window_usd_override

    # -- live-config accessors ------------------------------------------------

    @property
    def drawdown_trigger(self) -> float:
        if self.drawdown_trigger_override is not None:
            return float(self.drawdown_trigger_override)
        return float(config.ENGINE_RISK_DRAWDOWN_TRIGGER)

    @property
    def max_residual_pct(self) -> float:
        if self.max_residual_pct_override is not None:
            return float(self.max_residual_pct_override)
        return float(config.ENGINE_MAX_RESIDUAL_PCT)

    @property
    def max_window_usd(self) -> float:
        if self.max_window_usd_override is not None:
            return float(self.max_window_usd_override)
        return max(1.0, float(config.ENGINE_MAX_GROSS_USD)
                   * DEFAULT_WINDOW_CAP_SHARE)

    @property
    def max_gross_usd(self) -> float:
        if self.max_gross_usd_override is not None:
            return float(self.max_gross_usd_override)
        if self.broker is not None:
            return float(getattr(self.broker, "_max_gross_usd",
                                 config.ENGINE_MAX_GROSS_USD))
        return float(config.ENGINE_MAX_GROSS_USD)

    # -- sources ----------------------------------------------------------------

    def _equity(self) -> float:
        if self._equity_source is not None:
            return float(self._equity_source())
        if self.broker is not None:
            return float(self.broker.equity)
        return 0.0

    def _positions(self) -> Dict[Tuple[str, str], Dict[str, Any]]:
        if self._positions_source is not None:
            return self._positions_source()
        if self.broker is not None:
            snap = {}
            for key, val in self.broker.positions_snapshot().items():
                snap[key] = dict(val)
            return snap
        return {}

    def favoured_side(self, window_id: str) -> Optional[str]:
        """The side the fair model currently favours, or None.

        ``"UP"`` when fair P(Up) > 50%, ``"DOWN"`` when below, None when no
        fair signal exists (or exactly 50/50). The directional trim ban keys
        off this: a heavy side that is also the favoured side is never sold.
        """
        src = self._fair_source
        if src is None:
            return None
        try:
            block = src(str(window_id)) or {}
        except Exception:  # noqa: BLE001 — degraded fair must not break risk
            return None
        if not isinstance(block, dict):
            return None
        p_up = block.get("p_up")
        if p_up is None and block.get("p_down") is not None:
            try:
                p_up = 1.0 - float(block["p_down"])
            except (TypeError, ValueError):
                return None
        try:
            p_up = float(p_up)
        except (TypeError, ValueError):
            return None
        if p_up > 0.5:
            return "UP"
        if p_up < 0.5:
            return "DOWN"
        return None

    def _side_fair_cents(self, window_id: str, side: str) -> Optional[float]:
        """Model fair value in cents for one side, or None when unknown."""
        src = self._fair_source
        if src is None:
            return None
        try:
            block = src(str(window_id)) or {}
        except Exception:  # noqa: BLE001 — degraded fair must not break risk
            return None
        if not isinstance(block, dict):
            return None
        p_up = block.get("p_up")
        if p_up is None and block.get("p_down") is not None:
            try:
                p_up = 1.0 - float(block["p_down"])
            except (TypeError, ValueError):
                return None
        try:
            p_up = float(p_up)
        except (TypeError, ValueError):
            return None
        if not 0.0 <= p_up <= 1.0:
            return None
        return p_up * 100.0 if side == "UP" else (1.0 - p_up) * 100.0

    def _trim_banned_on_value(self, window_id: str, heavy_side: str,
                              rec: Optional[dict]) -> bool:
        """True when trimming the heavy side would destroy model value.

        Ban when the side's fair value still meets or beats the live exit
        bid (holding dominates selling). Falls back to the legacy
        favoured-side check when quotes or fair are unavailable so a
        missing feed never silently disables de-risking.
        """
        fair_heavy = self._side_fair_cents(window_id, heavy_side)
        token = ""
        try:
            rec = rec or {}
            token = str(rec.get("up_token" if heavy_side == "UP"
                                else "down_token") or "")
        except Exception:  # noqa: BLE001 — degraded record must not block
            token = ""
        bid: Optional[int] = None
        if token:
            try:
                bid = _quote_for(token, broker=self.broker).get("best_bid")
            except Exception:  # noqa: BLE001
                bid = None
        if fair_heavy is not None and bid is not None:
            try:
                # Fee-aware (v2_live): selling realizes bid - fee, so the
                # ban holds whenever fair still beats the NET exit price.
                # Dec-12: trims were gross-neutral fee burn (~$49/d).
                margin = 0.0
                if str(getattr(config, "ENGINE_FEE_MODEL", "legacy") or "legacy"
                       ).strip().lower() == "v2_live":
                    margin = _taker_fee_usd(
                        float(bid), 1.0,
                        rate=float(getattr(config, "ENGINE_FEE_RATE", 1.0)),
                    ) * 100.0
                return float(fair_heavy) >= float(bid) - margin
            except (TypeError, ValueError):
                pass
        return self.favoured_side(window_id) == heavy_side

    # -- drawdown index -----------------------------------------------------

    def compute_drawdown_index(self) -> float:
        """Index in [0, 10] for the *current* equity vs running peak."""
        return drawdown_index_from(
            fractional_drawdown(self._equity(), self._peak_or_current()))

    def _peak_or_current(self) -> float:
        eq = self._equity()
        if self._peak_equity is None:
            return eq
        return max(self._peak_equity, 1e-9)

    def update(self, now: Optional[float] = None) -> float:
        """Refresh the running high-water mark and recompute the index."""
        now = time.time() if now is None else float(now)
        with self._lock:
            eq = self._equity()
            if self._peak_equity is None or eq > self._peak_equity:
                self._peak_equity = eq
            idx = drawdown_index_from(
                fractional_drawdown(eq, self._peak_equity))
        self._publish_telemetry(idx, now=now)
        return idx

    def update_peak(self, equity: float) -> None:
        """Force the high-water mark (restart recovery / tests)."""
        with self._lock:
            eq = float(equity)
            if self._peak_equity is None or eq > self._peak_equity:
                self._peak_equity = eq

    def halted(self, now: Optional[float] = None) -> bool:
        """True while a near-ruin halt suppresses new trading."""
        if self._halt_until is None:
            return False
        now = time.time() if now is None else float(now)
        return now < self._halt_until

    def _check_halt(self, idx: float, now: float) -> None:
        """Trip/clear the near-ruin breaker (HALT/RESUME tape events)."""
        if self._halt_until is not None:
            if now >= self._halt_until:
                self._halt_until = None
                self._emit("RESUME", "GLOBAL", now,
                           text="trading resumed after near-ruin halt",
                           meta={"drawdown_index": round(idx, 3)})
        elif idx >= HALT_DRAWNDOWN_INDEX:
            self._halt_until = now + HALT_SECONDS
            self._emit("HALT", "GLOBAL", now,
                       text=f"trading halted {HALT_SECONDS:.0f}s: drawdown "
                            f"index {idx:.1f} ≥ {HALT_DRAWNDOWN_INDEX:.0f}",
                       meta={"drawdown_index": round(idx, 3)})

    def set_wins_losses(self, wins: int, losses: int) -> None:
        """Seed/replace the W/L telemetry (boot-recovery seam).

        Production wiring seeds this manager from persisted SETTLE evidence
        at boot so its own zero-start counters can never drag a live session
        back to 0W/0L (terminal-ui milestone fix).
        """
        with self._lock:
            self._wins = max(0, int(wins))
            self._losses = max(0, int(losses))
            self._owns_wl_counters = True

    def record_settlement(self, won: bool) -> None:
        """Track wins/losses counters from settlement outcomes."""
        with self._lock:
            if won:
                self._wins += 1
            else:
                self._losses += 1
            self._owns_wl_counters = True

    def wins_losses(self) -> Tuple[int, int]:
        with self._lock:
            return self._wins, self._losses

    # -- caps -----------------------------------------------------------------

    def order_allowed(self, side: str, price_cents: int, size: int,
                      window_id: str) -> Tuple[bool, Optional[str]]:
        """Cap gate for an intended order (VAL-ENG-018).

        Returns ``(True, None)`` when inside every cap, else ``(False,
        reason)``. Notional uses the order's limit price; existing position
        value counts toward both caps.
        """
        notional = float(price_cents) / 100.0 * max(0, int(size))

        gross = self.gross_exposure_usd()
        projected = gross + notional
        cap = self.max_gross_usd
        if projected > cap + 1e-9:
            return False, (f"gross exposure cap ${cap:.2f} exceeded: "
                           f"${projected:.2f} > cap")

        window_cap = self.max_window_usd
        window_notional = self.window_exposure_usd(window_id)
        if window_notional + notional > window_cap + 1e-9:
            return False, (f"per-window exposure cap ${window_cap:.2f} "
                           f"exceeded on {window_id}: "
                           f"${window_notional + notional:.2f} > cap")
        return True, None

    def gross_exposure_usd(self) -> float:
        total = 0.0
        if self.broker is not None:
            total += float(self.broker.gross_exposure_usd)
        else:
            for pos in self._positions().values():
                total += (int(pos.get("shares", 0))
                          * float(pos.get("avg_price_cents", 0.0)) / 100.0)
        return total

    def window_exposure_usd(self, window_id: str) -> float:
        total = 0.0
        for (wid, _side), pos in self._positions().items():
            if wid == window_id:
                total += (int(pos.get("shares", 0))
                          * float(pos.get("avg_price_cents", 0.0)) / 100.0)
        return total

    # -- evaluation loop (called once per strategy tick) -----------------------

    def evaluate(self, now: Optional[float] = None) -> Dict[str, Any]:
        """One risk pass over all ACTIVE windows.

        Updates the drawdown index, then for every window breaching the
        residual cap (or globally tripping the drawdown trigger) fires CUT
        events and TRIM orders shedding the heavy side. Returns a summary
        dict of what fired.
        """
        now = time.time() if now is None else float(now)
        idx = self.update(now=now)
        self._check_halt(idx, now)

        summary: Dict[str, Any] = {"drawdown_index": idx, "cuts": [],
                                   "hedges": []}
        trigger_tripped = idx > self.drawdown_trigger

        try:
            windows = dict(self._registry_snapshot() or {})
        except Exception:  # noqa: BLE001 — degraded tick must not crash
            windows = {}

        # Single snapshot per pass: _positions() copies the whole book, so
        # per-window snapshots made this O(W_active × P). Each wid is
        # visited once and trims only touch their own window (live re-read
        # before submit stays), so one snapshot is exact for the pass.
        try:
            positions = self._positions()
        except Exception:  # noqa: BLE001 — degraded tick must not crash
            positions = {}

        for wid, rec in sorted(windows.items()):
            if not isinstance(rec, dict):
                continue
            if rec.get("status") not in ("ACTIVE", "EXPIRING"):
                continue
            wid = str(wid)
            resid_pct = residual_pct_of(positions, wid)
            resid = residual_shares(positions, wid)

            # ponytail: sub-min-lot books (<=5 shares) can't converge under
            # the residual cap — one-sided 5 pins at 100% and CUTs loop
            # forever paying spread. Let them ride to settlement.
            held_total = int(positions.get(
                (wid, "UP"), {}).get("shares", 0)) + int(positions.get(
                    (wid, "DOWN"), {}).get("shares", 0))
            if held_total <= 5:
                continue

            over_residual = resid_pct > self.max_residual_pct + 1e-9
            if not (over_residual or (trigger_tripped and resid != 0)):
                continue
            if self._cooldown_active(wid, now):
                summary.setdefault("cooled", []).append(wid)
                continue
            self._last_action_ts[wid] = now

            heavy_side = "UP" if resid > 0 else "DOWN"
            cut_kind = ("CUT_UP_RISK" if resid > 0 else "CUT_DOWN_RISK")

            # Value-based trim ban: never sell a side whose model fair
            # value still meets or beats the current exit bid. The old
            # p>50% favoured-side check banned trims on the likely winner
            # but allowed dumping cheap value bets (e.g. fair 46c bought
            # at 13c, trimmed at 9c seconds later) — the largest confirmed
            # live loss source. Holding dominates selling whenever
            # fair_heavy >= exit bid, regardless of which side is likelier.
            # The CUT event still fires (trim_skipped + technique markers)
            # so the skip stays auditable.
            trim_banned = self._trim_banned_on_value(
                wid, heavy_side, rec)
            self._emit(cut_kind, wid, now,
                       text=f"{cut_kind}: residual {resid:+d} shares "
                            f"({resid_pct:.0%} > cap {self.max_residual_pct:.0%}"
                            f"{'' if over_residual else ', dd-trigger'})"
                            f"{' [trim skipped: model-favoured side]'
                               if trim_banned else ''}",
                       meta={"residual": resid,
                             "residual_pct": round(resid_pct, 4),
                             "drawdown_index": round(idx, 3),
                             "trim_skipped": bool(trim_banned),
                             "technique": ("trim_ban" if trim_banned
                                           else "trim")})
            summary["cuts"].append({"window_id": wid, "kind": cut_kind,
                                    "residual": resid,
                                    "trim_skipped": bool(trim_banned)})
            if trim_banned:
                continue

            # TRIM: shed the heavy side. Size is bounded by held shares AND
            # re-read immediately before submission (VAL-ENG-020 r4-5: the
            # snapshot can be stale by the time the order rests — fill 97365
            # was a TRIM SELL 10 vs held 5); the broker's match-time oversell
            # clamp stays the correctness guarantee behind this.
            held_heavy = int(positions.get(
                (wid, heavy_side), {}).get("shares", 0))
            t_size = trim_size(held_heavy, resid)
            trim_order = None
            if t_size >= 5 and self.broker is not None:
                rec_tokens = rec or {}
                token_key = ("up_token" if heavy_side == "UP"
                             else "down_token")
                token = str(rec_tokens.get(token_key) or "")
                held_now = self.broker.position_shares(wid, heavy_side)
                t_size = min(t_size, max(0, held_now))
            if t_size >= 5 and self.broker is not None:
                # Cancel stale OPEN TRIMs on this window before placing a fresh
                # replacement so un-matched TRIMs never stack across ticks.
                if hasattr(self.broker, "open_orders") and hasattr(
                        self.broker, "cancel"):
                    for existing in list(self.broker.open_orders(wid)):
                        if getattr(existing, "kind", None) == "TRIM" and str(
                                getattr(existing, "status", "")) == "OPEN":
                            self.broker.cancel(existing.id)
                quote = _quote_for(token, broker=self.broker)
                level = quote.get("best_bid")   # sell into the bid
                if token and level is not None:
                    trim_order = _safe_submit(
                        self.broker, wid, token, "SELL", int(level),
                        t_size, "TRIM", now)
            if trim_order is not None:
                summary["cuts"][-1]["trim_order"] = getattr(trim_order, "id",
                                                            None)
            # Trim-only discipline: de-risking NEVER buys the light side.
            # Hedge-buying 57¢ coin-flips cost −$35k live (z=−84.6); selling
            # the heavy side caps de-risk cost at the realized trim loss.
        return summary

    def _cooldown_active(self, window_id: str, now: float) -> bool:
        last = self._last_action_ts.get(window_id)
        return last is not None and (now - last) < TRIM_COOLDOWN_S

    # -- mirroring ---------------------------------------------------------------

    def publish(self, state) -> None:
        """Mirror risk telemetry into the shared EngineState risk section.

        wins/losses are mirrored from this manager's counters ONLY when the
        manager actually owns settlement bookkeeping (someone called
        record_settlement/set_wins_losses on it). A plain telemetry publisher
        must never overwrite counters maintained by the SettlementWorker in
        EngineState — that clobbering rendered the wallet panel 0W/0L
        (terminal-ui milestone fix).
        """
        idx = self.compute_drawdown_index()
        positions = self._positions()
        with self._lock:
            owns_counters = self._owns_wl_counters
            wins, losses = self._wins, self._losses
        up_sh = sum(int(p.get("shares", 0))
                    for (w, s), p in positions.items() if s == "UP")
        dn_sh = sum(int(p.get("shares", 0))
                    for (w, s), p in positions.items() if s == "DOWN")
        total = up_sh + dn_sh
        matched = 2 * min(up_sh, dn_sh)
        if owns_counters:
            state.risk_update(
                drawdown_index=round(idx, 4),
                gross_exposure_usd=round(self.gross_exposure_usd(), 4),
                residual_pct=(abs(up_sh - dn_sh) / total) if total else 0.0,
                up_pct=(up_sh / total) if total else 0.0,
                down_pct=(dn_sh / total) if total else 0.0,
                matched_pct=(matched / total) if total else 0.0,
                wins=wins,
                losses=losses,
            )
        else:
            # preserve whatever wins/losses already live in EngineState
            current = state.risk_snapshot()
            state.risk_update(
                drawdown_index=round(idx, 4),
                gross_exposure_usd=round(self.gross_exposure_usd(), 4),
                residual_pct=(abs(up_sh - dn_sh) / total) if total else 0.0,
                up_pct=(up_sh / total) if total else 0.0,
                down_pct=(dn_sh / total) if total else 0.0,
                matched_pct=(matched / total) if total else 0.0,
                wins=int(current.get("wins", 0)),
                losses=int(current.get("losses", 0)),
            )

    def _publish_telemetry(self, idx: float, now: float) -> None:
        if self.state is not None:
            try:
                self.publish(self.state)
            except Exception:  # noqa: BLE001 — mirror must not break risk
                logger.exception("risk publish failed")

    # -- tape -----------------------------------------------------------------

    def _emit(self, kind: str, window_id: str, now: float, text: str,
              meta: Optional[dict] = None) -> None:
        try:
            self.tape.append({
                "ts": now, "kind": kind, "symbol": _symbol_for(window_id),
                "window_id": window_id, "text": text,
                "meta": meta or {},
            })
        except Exception:  # noqa: BLE001 — tape must never break risk
            logger.exception("tape append failed for %s", kind)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _quote_for(token_id: str, broker=None) -> Dict[str, Optional[int]]:
    """Live integer-cent quotes: broker seam first, then EngineState books.

    Books are integer cents end-to-end (single conversion layer in
    ``clobclient.parse_book``); this helper only coerces types.
    """
    if not token_id:
        return {}
    if broker is not None:
        try:
            q = broker.quotes_for(str(token_id)) or {}
            if q.get("stale"):
                return {}
            bid, ask = q.get("best_bid"), q.get("best_ask")
            if bid is not None or ask is not None:
                return {"best_bid": _int_or_none(bid),
                        "best_ask": _int_or_none(ask)}
        except Exception:  # noqa: BLE001
            pass
    try:
        from engine.state import get_state
        book = get_state().books_snapshot().get(str(token_id)) or {}
    except Exception:  # noqa: BLE001
        return {}
    received = book.get("received_ts")
    if received is not None:
        try:
            age = time.time() - float(received)
            if age < -1.0 or age > float(config.ENGINE_BOOK_MAX_AGE_S):
                return {}
        except (TypeError, ValueError, OverflowError):
            return {}

    return {"best_bid": _int_or_none(book.get("best_bid")),
            "best_ask": _int_or_none(book.get("best_ask"))}


def _int_or_none(v):
    """Coerce an already-cents quote to int (None preserved/unparseable)."""
    if v is None:
        return None
    try:
        return int(round(float(v)))
    except (TypeError, ValueError):
        return None


def _safe_submit(broker, window_id: str, token_id: str, side: str,
                 price_cents: int, size: int, kind: str, ts: float):
    """Broker submit that logs instead of raising (Rejected/cash-guard)."""
    try:
        return broker.submit(window_id, token_id, side, int(price_cents),
                             int(size), kind=kind, ts=ts)
    except Exception as exc:  # noqa: BLE001 — rejected orders are expected
        logger.debug("risk %s submit rejected: %s", kind, exc)
        return None


def _default_registry() -> Dict[str, Dict[str, Any]]:
    from engine.state import get_state
    return get_state().live_windows_snapshot()


def _symbol_for(window_id: str) -> str:
    parts = str(window_id or "").split("-")
    if len(parts) >= 3:
        return f"{parts[0].upper()}-{parts[2]}"
    return str(window_id)
