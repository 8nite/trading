"""Position monitor — checks open HSI option positions and closes at stop/take-profit.

For each open HSI option position:
  1. Look up entry cost in the journal (trades-YYYY-MM-DD.jsonl)
  2. Get current bid/ask from the live snapshot
  3. Compute P&L = (current_mid - entry_cost) / entry_cost
  4. Determine stop/take/trail from DTE bucket in settings.yaml
  5. Update the high-water mark in state/{code}.json for trailing-stop tracking
  6. If P&L <= -stop_loss_pct: close (SELL) at bid
  7. If P&L >= +take_profit_pct: close (SELL) at bid
  8. If P&L < high_water * (1 - trail_pct) after trail activated: close
  9. If bid is 0 (no buyer): skip and warn
 10. Always journal a HOLD/CLOSE/NO_QUOTE/ERROR row, even when no action.

Why bid, not ask? When closing, we hit the bid (the price the market will pay us).
The journal records our original ask (what we paid); P&L is (bid - ask) / ask.

The result of each close is journaled to trades-{date}.jsonl with kind=monitor.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path

import pandas as pd

from .client import FutuClient, FutuError
from .journal import (
    default_multiplier,
    get_combine_mode,
    get_variant,
    hkt_today,
    row_multiplier,
    row_realized_pnl_hkd,
)
from .logging_setup import get_logger
from .notify import send as telegram_send
from .time_window import HKT

log = get_logger(__name__)

# Sidecar state directory for per-position high-water marks (for trailing stop).
_STATE_DIR = Path(__file__).resolve().parents[2] / "data" / "state"
# Single-file registry of broker-orphan counts (Phase 2 reconciliation).
_ORPHAN_STATE_PATH = _STATE_DIR / "orphans.json"


@dataclass
class PositionAction:
    code: str
    action: str  # "CLOSE_STOP" | "CLOSE_TAKE" | "CLOSE_TRAIL" | "CLOSE_GIVEBACK"
                 # | "CLOSE_DTE_URGENCY" | "CLOSE_TIME_EXIT" | "CLOSE_DEFERRED"
                 # | "CLOSE_EOD" (intraday-only CALL flatten, 2026-10-19)
                 # | "HOLD" | "NO_QUOTE" | "ORPHAN" | "ERROR"
    reason: str
    qty: int
    entry_cost: float
    current_bid: float
    current_ask: float
    pnl_pct: float
    order_id: str | None = None
    # Attribution (Phase 1): which session the close fired in, and how far past
    # its trigger level (gap-through slippage). None for non-close actions.
    close_session: str | None = None
    slippage_vs_trigger: float | None = None
    variant: str = "default"
    strategy_id: str = "s1_control"
    combine_mode: str = "weighted"
    reason_code: str | None = None
    peak_price: float | None = None
    peak_pnl_pct: float | None = None
    giveback_pct: float | None = None
    hold_duration_minutes: float | None = None
    contract_multiplier: float = 50.0
    # Underlying-stop shadow (2026-12-13): journal-only evidence fields.
    # Never consulted by exit logic until a shadow A/B promotes it.
    shadow_spot: float | None = None
    shadow_entry_spot: float | None = None
    shadow_adverse_pts: float | None = None
    shadow_atr: float | None = None
    shadow_stop_hit: bool = False


def _classify_session(now_hkt: datetime) -> str:
    """Bucket HKT wall-clock into a trading-session label for close attribution."""
    if now_hkt.weekday() >= 5:
        return "weekend"
    t = now_hkt.time()
    if dtime(9, 15) <= t < dtime(9, 35):
        return "pre_open"
    if dtime(9, 35) <= t < dtime(12, 0):
        return "morning"
    if dtime(12, 0) <= t < dtime(13, 0):
        return "lunch"
    if dtime(13, 0) <= t < dtime(15, 30):
        return "afternoon"
    if dtime(15, 30) <= t < dtime(16, 0):
        return "closing_auction"
    if dtime(16, 0) <= t < dtime(17, 15):
        return "post_close"
    return "aht"


def _load_orphans(state_dir: Path | None = None) -> dict:
    orphan_path = (state_dir or _STATE_DIR) / "orphans.json"
    if orphan_path.exists():
        try:
            return json.loads(orphan_path.read_text())
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def _save_orphans(data: dict, state_dir: Path | None = None) -> None:
    sdir = state_dir or _STATE_DIR
    sdir.mkdir(parents=True, exist_ok=True)
    orphan_path = sdir / "orphans.json"
    try:
        orphan_path.write_text(json.dumps(data))
    except OSError as e:
        log.warning("orphans_save_failed", err=str(e))


def _stops_for_dte(cfg: dict, dte: int) -> dict:
    """Resolve stop-loss, take-profit, and trailing-stop settings for a given DTE.

    Settings shape (from settings.yaml strategy.stops_by_dte):
      stops_by_dte:
        - {dte_max: 14, stop_loss_pct: 0.30, take_profit_pct: 0.80,
           trail_activate_pct: 0.20, trail_pct: 0.15}
        - {dte_max: 21, stop_loss_pct: 0.35, take_profit_pct: 1.00, ...}
        - {dte_max: 35, stop_loss_pct: 0.40, take_profit_pct: 1.50, ...}

    Returns a dict with stop_loss_pct, take_profit_pct, trail_activate_pct, trail_pct.
    Falls back to top-level stop_loss_pct / take_profit_pct if the table is missing.
    """
    s = (cfg.get("strategy", {}) or {})
    table = s.get("stops_by_dte")
    if table:
        for bucket in sorted(table, key=lambda b: b.get("dte_max", 999)):
            if dte <= bucket.get("dte_max", 999):
                return {
                    "stop_loss_pct": float(bucket.get("stop_loss_pct", s.get("stop_loss_pct", 0.5))),
                    "take_profit_pct": float(bucket.get("take_profit_pct", s.get("take_profit_pct", 1.5))),
                    "trail_activate_pct": float(bucket.get("trail_activate_pct", 0.25)),
                    "trail_pct": float(bucket.get("trail_pct", 0.20)),
                }
    return {
        "stop_loss_pct": float(s.get("stop_loss_pct", 0.5)),
        "take_profit_pct": float(s.get("take_profit_pct", 1.5)),
        "trail_activate_pct": 0.25,  # default trail
        "trail_pct": 0.20,
    }


def _dte_urgency_hit(pnl_pct: float, dte: int | None, stops: dict, cfg: dict | None) -> bool:
    """Return True if DTE-urgency rule fires (force-close before theta decay).

    Rule: if DTE <= dte_max AND P&L is between pnl_floor and (take_profit / 2),
    fire a CLOSE_DTE_URGENCY. Why: in the last week of an option's life, theta
    accelerates and a -30% mechanical stop can fire at the bid, even if the
    underlying hasn't moved. Exiting voluntarily at the bid 1-3 days earlier
    usually nets a smaller loss than holding to expiry.

    Configurable via cfg['strategy']['dte_urgency']:
        {'dte_max': 7, 'pnl_floor': -0.15}
    Default dte_max=7, pnl_floor=-0.15 (i.e. only force-close if we haven't
    already lost more than 15% — beyond that the existing stop/trail will fire
    anyway and we want to respect the original plan).

    If pnl_pct >= stops['take_profit_pct']/2, the position is in meaningful
    profit and we let the trailing stop manage it (don't force-close winners).
    """
    if dte is None or dte < 0:
        return False
    urgency = (cfg or {}).get("strategy", {}).get("dte_urgency", {}) or {}
    dte_max = int(urgency.get("dte_max", 7))
    pnl_floor = float(urgency.get("pnl_floor", -0.15))
    if dte > dte_max:
        return False
    if pnl_pct < pnl_floor:
        return False
    # Don't force-close a position that's already in meaningful profit
    if pnl_pct >= stops.get("take_profit_pct", 1.0) / 2.0:
        return False
    return True


# Naked-directional sleeves subject to intraday-only CALL flattening (s2/s4
# spread sleeves need multi-day holds and are excluded by design).
EOD_FLATTEN_SLEEVES = ("s1_control", "s5_explore")


def _entry_opened_today_hkt(opened_at: str | None, today: date) -> bool:
    """True if the entry timestamp falls on HKT `today` (entry-day exemption).

    `opened_at` is a UTC ISO timestamp from the journal; `today` is the HKT
    trading date. Entries made this afternoon have not had a full session yet,
    so same-day DTE-urgency would insta-close a DTE-4 fill within minutes.
    """
    if not opened_at:
        return False
    try:
        ts = datetime.fromisoformat(str(opened_at))
    except ValueError:
        return False
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(HKT).date() == today


def _eod_flatten_hit(*, direction: str | None, strategy_id: str | None,
                     now_hkt: datetime, cfg: dict | None) -> bool:
    """Intraday-only CALL rule (2026-10-19: 4/4 s5 CALL STOPs were overnight
    gaps, -276 of -309 CALL total; EOD-close counterfactual +208 on journal).

    Naked long CALLs (s1/s5) flatten at the last afternoon run instead of
    holding overnight. PUTs keep overnight (gaps are their tailwind). Fires
    inside the liquid afternoon session only, so the Phase-2 session gate
    passes without modification. Revert: strategy.eod_flatten_calls.enabled=false.
    """
    eodcfg = ((cfg or {}).get("strategy", {}) or {}).get("eod_flatten_calls", {}) or {}
    if not bool(eodcfg.get("enabled", False)):
        return False
    if str(direction or "").upper() != "CALL":
        return False
    if str(strategy_id or "s1_control") not in EOD_FLATTEN_SLEEVES:
        return False
    try:
        cutoff = datetime.strptime(str(eodcfg.get("from_hkt", "15:15")), "%H:%M").time()
    except ValueError:
        cutoff = dtime(15, 15)
    t = now_hkt.time()
    if not (dtime(13, 0) <= t < dtime(15, 30)):
        return False
    return t >= cutoff


def shadow_adverse_pts(direction: str | None, entry_spot: float | None,
                       spot: float | None) -> float | None:
    """Adverse underlying move in points (positive = against the position)."""
    if direction not in ("CALL", "PUT") or entry_spot is None or spot is None:
        return None
    return (entry_spot - spot) if direction == "CALL" else (spot - entry_spot)


def shadow_stop_hit(adverse_pts: float | None, atr: float | None,
                    atr_mult: float = 0.7) -> bool:
    """0.7×ATR14 adverse-move trigger (offline A/B candidate, 2026-12-13)."""
    if adverse_pts is None or not atr or atr <= 0:
        return False
    return adverse_pts >= atr_mult * atr


def _atr14_latest(parquet_path: Path, window: int = 14) -> float | None:
    """Latest ATR14 from the local daily-bars parquet (shadow use only)."""
    try:
        df = pd.read_parquet(parquet_path)
        if len(df) < window + 1:
            return None
        tail = df.tail(window + 1)
        trs = []
        closes = tail["close"].astype(float).tolist()
        for i in range(1, len(tail)):
            h, l, pc = float(tail["high"].iloc[i]), float(tail["low"].iloc[i]), closes[i - 1]
            trs.append(max(h - l, abs(h - pc), abs(l - pc)))
        return sum(trs) / len(trs) if trs else None
    except Exception as e:  # shadow must never break the monitor
        log.warning("shadow_atr_failed", err=str(e))
        return None


def _time_exit_hit(
    pnl_pct: float,
    opened_at: str | None,
    today: date,
    stops: dict,
    cfg: dict | None,
) -> tuple[bool, int | None]:
    """Return (should_exit, days_held) for the max_hold_days time-based exit.

    Rule: if the position has been held >= max_hold_days AND is not already in
    meaningful profit (> take_profit / 2), force-close. Why: the usable model
    forecasts 3 days forward. After that window, the directional edge is gone
    and holding is pure theta decay. Positions already in strong profit are
    left alone — the trailing stop manages winners.

    Configurable via cfg['strategy']['max_hold_days'] (default 4).
    Returns (False, None) if opened_at is missing or unparseable.
    """
    if not opened_at:
        return False, None
    max_hold = int((cfg or {}).get("strategy", {}).get("max_hold_days", 4))
    # Parse opened_at (ISO timestamp from the SUBMITTED journal row).
    # The journal's `ts` is UTC; `today` is the HKT trading date. Convert
    # opened_at to HKT date before differencing, otherwise evening trades
    # (e.g. 21:45 EDT = 01:45 UTC next day) yield days_held = -1 and the
    # max_hold_days exit never fires for them.
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        opened = datetime.fromisoformat(opened_at.replace("Z", "+00:00"))
        opened_local_date = opened.astimezone(ZoneInfo("Asia/Hong_Kong")).date()
    except (ValueError, TypeError, AttributeError):
        return False, None
    days_held = (today - opened_local_date).days
    if days_held < max_hold:
        return False, days_held
    # Don't force-close a winner — let the trail manage it
    if pnl_pct >= stops.get("take_profit_pct", 1.0) / 2.0:
        return False, days_held
    return True, days_held


def _compute_hold_minutes(opened_at: str | None, now_dt: datetime) -> float | None:
    """Compute elapsed duration in minutes from opened_at timestamp to now_dt."""
    if not opened_at:
        return None
    try:
        opened = datetime.fromisoformat(opened_at.replace("Z", "+00:00"))
        if opened.tzinfo is None:
            opened = opened.replace(tzinfo=timezone.utc)
        if now_dt.tzinfo is None:
            now_tz = now_dt.replace(tzinfo=timezone.utc)
        else:
            now_tz = now_dt
        return max(0.0, (now_tz - opened).total_seconds() / 60.0)
    except (ValueError, TypeError, AttributeError):
        return None


def _state_path(code: str, state_dir: Path | None = None) -> Path:
    """Per-position sidecar state file (high-water mark for trailing stop)."""
    sdir = state_dir or _STATE_DIR
    safe = code.replace(".", "_").replace("/", "_")
    return sdir / f"{safe}.json"


def _load_state(code: str, state_dir: Path | None = None) -> dict:
    """Load the per-position state; default to {'high_water': entry_cost} on miss."""
    p = _state_path(code, state_dir=state_dir)
    if p.exists():
        try:
            return json.loads(p.read_text())
        except (json.JSONDecodeError, OSError):
            pass
    return {"high_water": None}


def _save_state(code: str, state: dict, state_dir: Path | None = None) -> None:
    """Persist the per-position state."""
    sdir = state_dir or _STATE_DIR
    sdir.mkdir(parents=True, exist_ok=True)
    p = _state_path(code, state_dir=sdir)
    try:
        p.write_text(json.dumps(state))
    except OSError as e:
        log.warning("state_save_failed", code=code, err=str(e))


def _clear_state(code: str, state_dir: Path | None = None) -> None:
    """Remove state for a code (called on close)."""
    p = _state_path(code, state_dir=state_dir)
    try:
        if p.exists():
            p.unlink()
    except OSError:
        pass


def _load_entry_costs(journal_dir: Path) -> dict[str, dict]:
    """Scan all journal files, return {code: {entry_cost, direction, opened_at}}.

    For a code that appears in multiple journal rows, keep the LATEST entry
    (most recent open). Closed positions will not appear here: when we see a
    row with status=CLOSED for a code, we drop that code entirely (the close
    supersedes any earlier SUBMITTED row for the same code).

    Journal rows come in two shapes:
      * SUBMIT-side (execution.py):  status=SUBMITTED, has ask/mid/est_cost_hkd
      * monitor-side (this module):  status=CLOSED or MONITOR, has entry_cost,
                                     current_bid, realized_pnl_hkd
    Both shapes must be handled so closes correctly invalidate opens.
    """
    if not journal_dir.exists():
        return {}
    out: dict[str, dict] = {}
    for path in sorted(journal_dir.glob("trades-*.jsonl")):
        for line in path.read_text().splitlines():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            # Attribution skip rows carry no entry cost — ignore.
            if r.get("kind") == "skip":
                continue
            code = r.get("code")
            if not code:
                continue
            # A close (or a recorded error) supersedes any prior open for this
            # code — drop it so the position no longer looks open.
            if r.get("status") in ("CLOSED", "ERROR"):
                out.pop(code, None)
                continue
            qty = int(r.get("qty") or 1)
            mult = row_multiplier(r)
            entry = float(r.get("ask") or r.get("mid") or r.get("entry_cost") or 0)
            if entry <= 0 and r.get("est_cost_hkd"):
                # Legacy rows stored est_cost_hkd = ask*qty; new rows store ask*qty*mult.
                denom = max(1.0, qty * mult) if r.get("contract_multiplier") else max(1, qty)
                entry = float(r["est_cost_hkd"]) / denom
            if entry <= 0:
                continue
            # ponytail: MONITOR/CLOSING rows carry no direction/expiry and a
            # fresh ts — letting them overwrite the SUBMITTED entry silently
            # disabled EOD CALL-flatten (direction=None) and max_hold_days
            # (opened_at=now, held always 0d). Preserve identity fields from
            # the prior row unless this row is a fresh SUBMITTED open.
            prior = out.get(code, {})
            is_open = r.get("status") == "SUBMITTED"
            out[code] = {
                "entry_cost": entry,
                "direction": r.get("direction") or prior.get("direction"),
                "opened_at": r.get("ts") if is_open else (prior.get("opened_at") or r.get("ts")),
                "expiry": r.get("expiry") or prior.get("expiry"),
                "qty": qty,
                "contract_multiplier": mult,
                "strategy_id": r.get("strategy_id") or prior.get("strategy_id", "s1_control"),
            }
    return out


def _filter_hsi_options(positions: pd.DataFrame) -> pd.DataFrame:
    """Keep only HSI option positions (skip stock positions, HSI futures, etc.)."""
    if positions.empty:
        return positions
    # HSI options have codes like HK.HSI260629C25200000
    return positions[positions["code"].astype(str).str.startswith("HK.HSI")].copy()


def _order_is_pending(client: FutuClient, order_id: str) -> bool:
    """True if `order_id` is still in the broker's active order list (unfilled).

    Paper-sim order/deal history is unavailable, but the *active* order list is
    queryable — used by the anti-stacking guard to avoid placing duplicate
    SELLs when a prior close order is still sitting unfilled.
    """
    try:
        ret, ol = client._trade_ctx.order_list_query(
            trd_env=client.trd_env, acc_id=client._acc_id
        )
    except Exception as e:
        log.warning("order_list_query_failed", err=str(e))
        return False
    if ret != 0 or ol is None or ol.empty or "order_id" not in ol.columns:
        return False
    return str(order_id) in set(ol["order_id"].astype(str).tolist())


def _confirm_closing_positions(
    client: FutuClient, journal_dir: Path, broker_positions: pd.DataFrame,
    today: date, variant: str, combine_mode: str = "weighted", state_dir: Path | None = None,
) -> int:
    """Promote CLOSING rows → CLOSED when the broker confirms the position is gone.

    Broker position_list is ground truth. For each code with a provisional
    CLOSING row (close order placed, fill unconfirmed): if the broker no longer
    holds it, the close filled — record status CLOSED + realized P&L (computed
    from the CLOSING row's exit bid) and clear sidecar state. If the broker
    still holds it, the close did NOT fill — leave it CLOSING so the main loop
    re-manages it (anti-stacking prevents duplicate SELLs).
    """
    closing: dict[tuple[str, object], dict] = {}
    if journal_dir.exists():
        for path in sorted(journal_dir.glob("trades-*.jsonl")):
            for line in path.read_text().splitlines():
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if r.get("kind") in ("skip", "reconcile"):
                    continue
                if r.get("status") == "CLOSING" and r.get("order_id"):
                    closing[(r["code"], r.get("order_id"))] = r
                elif r.get("status") == "CLOSED":
                    closing.pop((r.get("code"), r.get("order_id")), None)
                    # Legacy rows keyed by code only (pre order_id tracking):
                    # clear any pending close for the same code as well.
                    for k in [k for k in closing if k[0] == r.get("code")]:
                        closing.pop(k, None)
    if not closing:
        return 0
    # Broker position_list may keep returning a code with qty=0 for the rest
    # of the session after a close fills (settling). A qty=0 row means the
    # broker has effectively dropped the position — the close filled. Only
    # treat qty>0 rows as "broker still holds" so CLOSING→CLOSED promotion
    # is not blocked by a stale qty=0 entry.
    if broker_positions is not None and not broker_positions.empty:
        held = broker_positions
        if "qty" in held.columns:
            held = held[pd.to_numeric(held["qty"], errors="coerce").fillna(0) > 0]
        broker_codes = set(held["code"].astype(str).tolist())
    else:
        broker_codes = set()
    confirmed = 0
    log_path = journal_dir / f"trades-{today.isoformat()}.jsonl"
    with log_path.open("a") as f:
        for (code, _order_id), c in closing.items():
            if code in broker_codes:
                continue  # broker still holds → close didn't fill; main loop re-manages
            entry = float(c.get("entry_cost") or 0)
            exit_bid = float(c.get("current_bid") or 0)
            qty = int(c.get("qty") or 0)
            mult = row_multiplier(c)
            realized = (
                round((exit_bid - entry) * qty * mult, 2) if entry > 0 and qty > 0 else None
            )
            row = {
                "date": today.isoformat(),
                "ts": pd.Timestamp.now(tz="UTC").isoformat(),
                "kind": "monitor",
                "variant": c.get("variant", variant),
                "strategy_id": c.get("strategy_id", "s1_control"),
                "combine_mode": c.get("combine_mode", combine_mode),
                "status": "CLOSED",
                "action": c.get("action"),
                "reason_code": c.get("reason_code"),
                "code": code,
                "reason": f"broker-confirmed close (position gone); {c.get('reason', '')}",
                "qty": qty,
                "contract_multiplier": mult,
                "entry_cost": entry,
                "current_bid": exit_bid,
                "current_ask": c.get("current_ask"),
                "pnl_pct": c.get("pnl_pct"),
                "realized_pnl_hkd": realized,
                "order_id": c.get("order_id"),
                "close_session": c.get("close_session"),
                "slippage_vs_trigger": c.get("slippage_vs_trigger"),
                "confirmed": True,
            }
            f.write(json.dumps(row) + "\n")
            _clear_state(code, state_dir=state_dir)
            confirmed += 1
            log.info("monitor_close_confirmed", code=code,
                     realized=realized, order_id=c.get("order_id"))
    return confirmed


def _get_current_quotes(client: FutuClient, codes: list[str], batch: int = 50) -> dict[str, dict]:
    """Snapshot quotes for codes; return {code: {bid, ask, last_price}}."""
    out: dict[str, dict] = {}
    for i in range(0, len(codes), batch):
        ret, snap = client._quote_ctx.get_market_snapshot(codes[i : i + batch])
        if ret != 0 or snap is None or snap.empty:  # type: ignore
            continue
        for _, row in snap.iterrows():
            out[str(row["code"])] = {
                "bid": float(row.get("bid_price", 0) or 0),
                "ask": float(row.get("ask_price", 0) or 0),
                "last": float(row.get("last_price", 0) or 0),
            }
    return out


def _cancel_stale_entry_orders(
    client: FutuClient,
    *,
    ttl_minutes: float = 30.0,
    now_hkt: datetime | None = None,
    dry_run: bool = False,
) -> list[str]:
    """Cancel resting HK.HSI BUY limit orders older than `ttl_minutes`."""
    if ttl_minutes <= 0 or not hasattr(client, "list_open_orders"):
        return []
    try:
        orders = client.list_open_orders()
    except Exception as e:
        log.warning("list_open_orders_failed", err=str(e))
        return []
    if orders is None or orders.empty:
        return []

    now_hkt = now_hkt or datetime.now(HKT)
    cancelled: list[str] = []
    for _, ord_row in orders.iterrows():
        code = str(ord_row.get("code", ""))
        if not code.startswith("HK.HSI"):
            continue
        side = str(ord_row.get("trd_side", "")).upper()
        if "BUY" not in side:
            continue
        oid = str(ord_row.get("order_id", "")).strip()
        ctime_raw = ord_row.get("create_time")
        if not oid or not ctime_raw:
            continue
        try:
            created = datetime.fromisoformat(str(ctime_raw).replace("Z", "+00:00"))
        except ValueError:
            continue
        if created.tzinfo is None:
            created = created.replace(tzinfo=HKT)
        else:
            created = created.astimezone(HKT)
        age_min = (now_hkt - created).total_seconds() / 60.0
        if age_min < ttl_minutes:
            continue
        if dry_run:
            log.info("monitor_dry_cancel_stale_entry", code=code, order_id=oid, age_min=round(age_min, 1))
            cancelled.append(oid)
            continue
        try:
            client.cancel_order(oid, side="BUY")
            cancelled.append(oid)
            log.info("monitor_stale_entry_cancelled", code=code, order_id=oid, age_min=round(age_min, 1))
        except FutuError as e:
            log.warning("monitor_stale_entry_cancel_failed", code=code, order_id=oid, err=str(e))
    return cancelled


def _positions_with_retry(client: FutuClient, attempts: int = 3, delay_s: float = 5.0) -> pd.DataFrame:
    """Fetch broker positions, absorbing transient OpenD blips.

    A single "Network interruption" used to kill the whole 15-min monitor
    cycle (missed stop window). Retry twice, then re-raise so the cron
    wrapper still alerts on a hard outage.
    """
    last: FutuError | None = None
    for i in range(attempts):
        try:
            return client.positions()
        except FutuError as e:
            last = e
            log.warning("monitor_positions_fetch_retry", attempt=i + 1, err=str(e)[:150])
            if i + 1 < attempts:
                time.sleep(delay_s)
    raise last  # type: ignore[misc]


def monitor_positions(
    client: FutuClient,
    journal_dir: Path,
    *,
    cfg: dict | None = None,
    stop_loss_pct: float | None = None,  # legacy: used if cfg is None
    take_profit_pct: float | None = None,  # legacy
    dry_run: bool = False,
    state_dir: Path | None = None,
    now_hkt: datetime | None = None,
    today: date | None = None,
) -> list[PositionAction]:
    """Check all open HSI option positions; close those that hit stop/take/trail.

    Stop/take/trail levels are resolved from cfg['strategy']['stops_by_dte'] keyed
    by the position's DTE. The legacy `stop_loss_pct` / `take_profit_pct` kwargs
    remain for backward compatibility (used when cfg is None).

    Returns a list of PositionAction records (one per checked position).
    """
    journal_dir.mkdir(parents=True, exist_ok=True)
    actions: list[PositionAction] = []
    today = today or hkt_today()
    variant = get_variant(cfg)
    combine_mode = get_combine_mode(cfg)

    positions = _filter_hsi_options(_positions_with_retry(client))
    # Broker-grounded confirmation: promote any CLOSING rows whose position has
    # since vanished from the broker (the close actually filled). Done BEFORE
    # the empty-check on purpose — a just-filled close leaves the broker with
    # zero positions, and we must still record its realized P&L.
    _confirm_closing_positions(client, journal_dir, positions, today, variant, combine_mode=combine_mode, state_dir=state_dir)
    now_hkt = now_hkt or datetime.now(HKT)
    s_cfg = (cfg or {}).get("strategy", {}) or {}
    is_real_env = str((cfg or {}).get("env", {}).get("futu_env", "SIMULATE")).upper() != "SIMULATE"
    live_cfg = (s_cfg.get("live", {}) or {}) if is_real_env else {}
    entry_ttl = float(live_cfg.get("entry_order_ttl_minutes", s_cfg.get("entry_order_ttl_minutes", 30.0)))
    _cancel_stale_entry_orders(client, ttl_minutes=entry_ttl, now_hkt=now_hkt, dry_run=dry_run)
    if positions.empty:
        log.info("monitor_no_positions")
        return actions

    entries = _load_entry_costs(journal_dir)
    codes = positions["code"].astype(str).tolist()
    quotes = _get_current_quotes(client, codes)

    log.info("monitor_checking", n=len(positions), with_quotes=len(quotes),
             with_entries=len(entries))

    # Underlying-stop shadow (journal-only): one spot fetch + one ATR read
    # per run. Any failure disables shadow for this cycle, never the monitor.
    _shadow_cfg = s_cfg.get("underlying_stop_shadow", {}) or {}
    shadow_enabled = bool(_shadow_cfg.get("enabled", False))
    shadow_mult = float(_shadow_cfg.get("atr_mult", 0.7))
    shadow_spot = None
    shadow_atr_now = None
    if shadow_enabled:
        try:
            snap = client.hsi_snapshot()
            shadow_spot = float(snap["last_price"].iloc[0])
        except Exception as e:
            log.warning("shadow_spot_failed", err=str(e))
        if shadow_spot:
            shadow_atr_now = _atr14_latest(
                Path(__file__).resolve().parents[2] / "data" / "raw" / "hsi_history.parquet")

    # Attribution + reconciliation setup.
    now_hkt = now_hkt or datetime.now(HKT)
    close_session = _classify_session(now_hkt)
    ocfg = (cfg or {}).get("strategy", {}).get("orphan", {}) or {}
    orphan_suppress_n = int(ocfg.get("suppress_after_cycles", 2))
    orphan_alert_n = int(ocfg.get("alert_after_cycles", 8))
    orphan_alert_cd = int(ocfg.get("alert_cooldown_minutes", 360))
    lc_guard_enabled = bool(
        (cfg or {}).get("strategy", {}).get("liquidity_close_guard", {}).get("enabled", False)
    )
    # Phase 2 close-execution policy ([[hsi-multi-strategy-plan-2026-08-17]]):
    #   - allowed_sessions: only place close orders in liquid regular sessions
    #     (pre_open/AHT/closing_auction fills are stale/wide → the Aug 17 20pp
    #     slippage and the Jul 02-06 deferred-bleed saga).
    #   - spread_max_pct: require a two-sided quote with a sane spread before
    #     executing a close (a one-sided ask=0 bid is a garbage-fill trap).
    #   - reprice_after_cycles / buffer_pct: stale pending close orders are
    #     cancelled + re-placed more aggressively instead of hanging for days.
    cecfg = (cfg or {}).get("strategy", {}).get("close_execution", {}) or {}
    close_allowed_sessions = set(cecfg.get("allowed_sessions", ["morning", "afternoon"]))
    close_spread_max_pct = float(cecfg.get("spread_max_pct", 1.0))
    reprice_after_cycles = int(cecfg.get("reprice_after_cycles", 3))
    reprice_buffer_pct = float(cecfg.get("reprice_buffer_pct", 0.02))
    reprice_min_price = float(cecfg.get("reprice_min_price", 1.0))
    orphans = _load_orphans(state_dir=state_dir)

    # Exit-quality layer (architecture A3, feature-flagged default OFF)
    eq_cfg = (cfg or {}).get("exit_quality") or (cfg or {}).get("strategy", {}).get("exit_quality") or {}
    eq_enabled = bool(eq_cfg.get("enabled", False))
    min_hold_minutes = float(eq_cfg.get("min_hold_minutes", 90))
    bypass_loss_pct = float(eq_cfg.get("bypass_loss_pct", -0.03))
    bypass_gain_pct = float(eq_cfg.get("bypass_gain_pct", 0.08))

    nb_cfg = eq_cfg.get("noise_band", {}) or {}
    nb_enabled = eq_enabled and bool(nb_cfg.get("enabled", True))
    nb_min_pct = float(nb_cfg.get("min_pct", -0.02))
    nb_max_pct = float(nb_cfg.get("max_pct", 0.03))
    nb_max_hold_hours = float(nb_cfg.get("max_hold_hours", 3.0))

    gb_cfg = eq_cfg.get("giveback", {}) or {}
    gb_enabled = eq_enabled and bool(gb_cfg.get("enabled", True))
    gb_arm_threshold = float(gb_cfg.get("arm_threshold_pct", 0.05))
    gb_giveback_pct = float(gb_cfg.get("giveback_pct", 0.40))

    for _, pos in positions.iterrows():
        code = str(pos["code"])
        qty = int(pos.get("qty", 0))
        # Skip stale/zero-qty rows. After a close, Futu may keep returning the
        # position with qty=0 for the rest of the session; without this filter
        # those rows spam "no journal entry" warnings forever (the journal has
        # already correctly dropped the code via the CLOSED row).
        if qty <= 0:
            log.info("monitor_skip_zero_qty", code=code)
            continue
        entry = entries.get(code)
        if entry is None:
            # ── Phase 2: orphan reconciliation ──────────────────────────
            # Broker holds qty>0 but the journal has no open entry for this
            # code. Two cases (broker position_list is ground truth):
            #   (a) close-in-flight: we submitted a SELL, journal marked CLOSED,
            #       Futu still settling — will self-resolve next cycles.
            #   (b) genuinely stuck close: SELL never filled, position stranded
            #       with no risk management. Alert after alert_after_cycles.
            # Either way: quote the position properly (NO hardcoded 0/0), track
            # persistence, suppress the spammy per-cycle warning, alert once.
            q = quotes.get(code, {})
            obid = q.get("bid", 0)
            oask = q.get("ask", 0)
            olast = q.get("last", 0)
            st = orphans.get(code) or {"count": 0, "first_ts": None, "last_alert_ts": None}
            st["count"] = int(st.get("count", 0)) + 1
            if st.get("first_ts") is None:
                st["first_ts"] = datetime.now(timezone.utc).isoformat()
            count = st["count"]
            orphans[code] = st

            reason = (
                f"orphan: broker holds {qty} but no journal entry "
                f"(close in flight? cycle {count}, bid={obid} ask={oask})"
            )
            # Alert only past the alert threshold and respecting cooldown.
            if count >= orphan_alert_n:
                last_alert = st.get("last_alert_ts")
                cooldown_ok = True
                if last_alert:
                    try:
                        last_dt = datetime.fromisoformat(last_alert.replace("Z", "+00:00"))
                        cooldown_ok = (datetime.now(timezone.utc) - last_dt) >= timedelta(
                            minutes=orphan_alert_cd
                        )
                    except (ValueError, TypeError):
                        cooldown_ok = True
                if cooldown_ok:
                    st["last_alert_ts"] = datetime.now(timezone.utc).isoformat()
                    try:
                        telegram_send(
                            f"⚠️ HSI orphan position unmanaged: {code} ×{qty} "
                            f"(cycle {count}, no journal entry, bid={obid} ask={oask}). "
                            f"Close may have failed — manual check needed."
                        )
                    except Exception as e:
                        log.warning("orphan_alert_failed", code=code, err=str(e))
                    log.error("monitor_orphan_alerted", code=code, count=count)
            elif count <= orphan_suppress_n:
                # First few cycles: log at info (audit) but don't spam warning.
                log.info("monitor_orphan_pending", code=code, count=count,
                         bid=obid, ask=oask)
            actions.append(PositionAction(
                code=code, action="ORPHAN", reason=reason,
                qty=qty, entry_cost=0, current_bid=obid, current_ask=oask, pnl_pct=0,
                close_session=close_session, variant=variant, combine_mode=combine_mode,
                reason_code="ORPHAN",
            ))
            continue
        entry_cost = entry["entry_cost"]
        expiry_str = entry.get("expiry")
        # Compute DTE for stop-bucket selection
        dte = None
        if expiry_str:
            try:
                expiry_date_obj = date.fromisoformat(str(expiry_str))
                dte = (expiry_date_obj - today).days
            except (ValueError, TypeError):
                pass
        # Resolve stop levels for this DTE
        if cfg is not None and dte is not None:
            stops = _stops_for_dte(cfg, dte)
        else:
            stops = {
                "stop_loss_pct": stop_loss_pct if stop_loss_pct is not None else 0.5,
                "take_profit_pct": take_profit_pct if take_profit_pct is not None else 1.5,
                "trail_activate_pct": 0.25,
                "trail_pct": 0.20,
            }

        q = quotes.get(code, {})
        bid = q.get("bid", 0)
        ask = q.get("ask", 0)
        last = q.get("last", 0)
        if bid <= 0 and ask <= 0 and last <= 0:
            actions.append(PositionAction(
                code=code, action="NO_QUOTE", reason="no bid/ask/last",
                qty=qty, entry_cost=entry_cost, current_bid=0, current_ask=0, pnl_pct=0,
                variant=variant, combine_mode=combine_mode,
                reason_code="NO_QUOTE",
            ))
            continue
        # Use bid for close-price (what the market will pay). Fall back to last.
        current_price = bid if bid > 0 else last
        pnl_pct = (current_price - entry_cost) / entry_cost if entry_cost > 0 else 0

        # Update high-water mark + sticky trail-arming state + peak-profit giveback state.
        state = _load_state(code, state_dir=state_dir)
        shadow_entry_spot = None
        shadow_adverse = None
        shadow_atr_v = None
        shadow_hit = False
        high_water = state.get("high_water")
        if high_water is None or current_price > high_water:
            high_water = current_price

        peak_price = state.get("peak_price")
        if peak_price is None or current_price > peak_price:
            peak_price = current_price
        peak_pnl_pct = (peak_price - entry_cost) / entry_cost if entry_cost > 0 else 0.0

        giveback_armed = bool(state.get("giveback_armed", False))
        if not giveback_armed and peak_pnl_pct >= gb_arm_threshold:
            giveback_armed = True

        trail_armed = bool(state.get("trail_armed", False))
        if not trail_armed and high_water is not None and entry_cost > 0:
            if (high_water - entry_cost) / entry_cost >= stops["trail_activate_pct"]:
                trail_armed = True
        if not trail_armed and pnl_pct >= stops["trail_activate_pct"]:
            trail_armed = True

        state_changed = False
        if high_water != state.get("high_water"):
            state["high_water"] = high_water
            state_changed = True
        if peak_price != state.get("peak_price"):
            state["peak_price"] = peak_price
            state_changed = True
        if peak_pnl_pct != state.get("peak_pnl_pct"):
            state["peak_pnl_pct"] = peak_pnl_pct
            state_changed = True
        if trail_armed != state.get("trail_armed"):
            state["trail_armed"] = trail_armed
            state_changed = True
        if giveback_armed != state.get("giveback_armed"):
            state["giveback_armed"] = giveback_armed
            state_changed = True
        if state_changed:
            state["updated_at"] = datetime.now(timezone.utc).isoformat()
            _save_state(code, state, state_dir=state_dir)

        # Underlying-stop shadow: set entry spot/ATR once (first cycle seen;
        # monitor runs */15 so this is normally minutes after entry), then
        # log adverse move + trigger state. Never affects `action`.
        if shadow_enabled and shadow_spot:
            if not state.get("shadow_entry_spot"):
                state["shadow_entry_spot"] = shadow_spot
                state["shadow_atr"] = shadow_atr_now
                state["updated_at"] = datetime.now(timezone.utc).isoformat()
                _save_state(code, state, state_dir=state_dir)
            shadow_entry_spot = state.get("shadow_entry_spot")
            shadow_atr_v = state.get("shadow_atr") or shadow_atr_now
            shadow_adverse = shadow_adverse_pts(
                entry.get("direction"), shadow_entry_spot, shadow_spot)
            shadow_hit = shadow_stop_hit(shadow_adverse, shadow_atr_v, shadow_mult)

        # Trailing stop math: once armed, the stop rises to high_water * (1 - trail_pct).
        trailing_stop_price = None
        if trail_armed and high_water > 0:
            trailing_stop_price = high_water * (1 - stops["trail_pct"])
            # If the trailing stop is above entry cost, treat it as a hard floor
            # (we never want the trailing stop below the original entry)
            trailing_stop_price = max(trailing_stop_price, entry_cost * 1.01)
        trailing_breached = (
            trailing_stop_price is not None
            and current_price <= trailing_stop_price
        )

        # Giveback math: fraction of peak profit surrendered
        giveback_fraction = 0.0
        giveback_breached = False
        if gb_enabled and giveback_armed and peak_pnl_pct > 0:
            giveback_fraction = (peak_pnl_pct - pnl_pct) / peak_pnl_pct
            if giveback_fraction >= gb_giveback_pct:
                giveback_breached = True

        # Decide action: stop, take, trail, giveback, dte-urgency, or hold (in priority order)
        reason_code = "HOLD"
        if pnl_pct <= -stops["stop_loss_pct"]:
            action = "CLOSE_STOP"
            reason = (
                f"P&L {pnl_pct:+.1%} <= stop {-stops['stop_loss_pct']:.0%} "
                f"(DTE {dte})"
            )
            reason_code = "STOP_LOSS"
        elif pnl_pct >= stops["take_profit_pct"]:
            action = "CLOSE_TAKE"
            reason = (
                f"P&L {pnl_pct:+.1%} >= take {stops['take_profit_pct']:+.0%} "
                f"(DTE {dte})"
            )
            reason_code = "TAKE_PROFIT"
        elif trailing_breached:
            action = "CLOSE_TRAIL"
            reason = (
                f"trailing stop: price {current_price:.0f} <= "
                f"high_water {high_water:.0f} * (1 - {stops['trail_pct']:.0%}); "
                f"P&L {pnl_pct:+.1%} (DTE {dte})"
            )
            reason_code = "TRAILING_STOP"
        elif giveback_breached:
            action = "CLOSE_GIVEBACK"
            reason = (
                f"giveback close: peak {peak_pnl_pct:+.1%} gave back "
                f"{giveback_fraction:.1%} >= {gb_giveback_pct:.0%} "
                f"(price {current_price:.1f} <= peak {peak_price:.1f}); "
                f"P&L {pnl_pct:+.1%} (DTE {dte})"
            )
            reason_code = "GIVEBACK_CLOSE"
        elif _dte_urgency_hit(pnl_pct, dte, stops, cfg) and not _entry_opened_today_hkt(entry.get("opened_at"), today):
            # Entry-day exemption (2026-10-19): a DTE-4 fill would otherwise
            # insta-close within minutes of entry (dte_max=4). Time-exit below
            # returns False at 0 days held, so this falls through to HOLD and
            # the position gets at least one full session.
            urgency = (cfg or {}).get("strategy", {}).get("dte_urgency", {}) or {}
            dte_max = int(urgency.get("dte_max", 7))
            pnl_floor = float(urgency.get("pnl_floor", -0.15))
            action = "CLOSE_DTE_URGENCY"
            reason = (
                f"DTE {dte} <= {dte_max} and P&L {pnl_pct:+.1%} >= floor "
                f"{pnl_floor:+.0%}; exit to avoid theta-decay bleed"
            )
            reason_code = "DTE_URGENCY"
        else:
            should_time_exit, days_held = _time_exit_hit(
                pnl_pct, entry.get("opened_at"), today, stops, cfg
            )
            if should_time_exit:
                max_hold = int((cfg or {}).get("strategy", {}).get("max_hold_days", 4))
                action = "CLOSE_TIME_EXIT"
                reason = (
                    f"held {days_held}d >= max_hold {max_hold}d and P&L {pnl_pct:+.1%} "
                    f"< take/2; model forecast window expired — exit"
                )
                reason_code = "TIME_EXIT"
            else:
                action = "HOLD"
                bits = [f"P&L {pnl_pct:+.1%}"]
                if trail_armed:
                    bits.append(
                        f"trail active @ {trailing_stop_price:.0f} "
                        f"(hw {high_water:.0f})"
                    )
                elif giveback_armed:
                    bits.append(
                        f"giveback armed @ peak {peak_pnl_pct:+.1%} (gb {giveback_fraction:.1%})"
                    )
                else:
                    bits.append(
                        f"within [{stops['stop_loss_pct']:.0%}, {stops['take_profit_pct']:+.0%}]"
                    )
                if dte is not None:
                    bits.append(f"DTE {dte}")
                if days_held is not None:
                    bits.append(f"held {days_held}d")
                reason = " ".join(bits)
                reason_code = "HOLD"

        # Intraday-only CALL flatten (2026-10-19; only overrides HOLD — real
        # close reasons above stand). Placed before the throttle layer on
        # purpose: session rules are not price signals, so min-hold/noise-band
        # must not block the flatten. The Phase-2 execution block below
        # (bid>0, two-sided, spread, liquid session) still applies.
        if action == "HOLD" and _eod_flatten_hit(
            direction=entry.get("direction"),
            strategy_id=entry.get("strategy_id", "s1_control"),
            now_hkt=now_hkt,
            cfg=cfg,
        ):
            action = "CLOSE_EOD"
            reason = (
                f"EOD flatten: naked long CALL held into the close "
                f"(P&L {pnl_pct:+.1%}, DTE {dte}); overnight gaps killed "
                f"4/4 prior CALLs — flatten at the bid, re-enter tomorrow"
            )
            reason_code = "EOD_FLATTEN"

        # Hold duration in minutes
        hold_minutes = _compute_hold_minutes(entry.get("opened_at"), now_hkt)

        # Exit-quality throttle layer (architecture A3)
        if eq_enabled and action in ("CLOSE_STOP", "CLOSE_TAKE", "CLOSE_TRAIL", "CLOSE_GIVEBACK", "CLOSE_DTE_URGENCY", "CLOSE_TIME_EXIT"):
            # 1. Min-hold throttle with price-basis bypasses
            if hold_minutes is not None and hold_minutes < min_hold_minutes:
                if pnl_pct <= bypass_loss_pct:
                    reason_code = "BYPASS_LOSS"
                    reason = f"{reason} [bypass loss {pnl_pct:+.1%} <= {bypass_loss_pct:.0%}]"
                elif pnl_pct >= bypass_gain_pct:
                    reason_code = "BYPASS_GAIN"
                    reason = f"{reason} [bypass gain {pnl_pct:+.1%} >= {bypass_gain_pct:+.0%}]"
                else:
                    action = "HOLD"
                    reason_code = "MIN_HOLD_BLOCK"
                    reason = (
                        f"min-hold throttle: held {hold_minutes:.0f}m < {min_hold_minutes:.0f}m "
                        f"(P&L {pnl_pct:+.1%} inside bypass [{bypass_loss_pct:.0%}, {bypass_gain_pct:+.0%}]); close suppressed"
                    )

            # 2. Noise-band throttle (if still a close after min-hold check)
            if nb_enabled and action in ("CLOSE_STOP", "CLOSE_TAKE", "CLOSE_TRAIL", "CLOSE_GIVEBACK", "CLOSE_DTE_URGENCY", "CLOSE_TIME_EXIT"):
                hold_hours = (hold_minutes / 60.0) if hold_minutes is not None else 0.0
                if nb_min_pct <= pnl_pct <= nb_max_pct and hold_hours < nb_max_hold_hours:
                    action = "HOLD"
                    reason_code = "NOISE_BAND_BLOCK"
                    reason = (
                        f"noise-band throttle: P&L {pnl_pct:+.1%} inside noise band "
                        f"[{nb_min_pct:.1%}, {nb_max_pct:+.1%}] (held {hold_hours:.1f}h < {nb_max_hold_hours:.1f}h); close suppressed"
                    )

        # Attribution: gap-through slippage = how far past the trigger level the
        # close is initiating (e.g. stop at -25%, firing at -46% → -0.21).
        trigger_pnl: float | None = None
        if action == "CLOSE_STOP":
            trigger_pnl = -stops["stop_loss_pct"]
        elif action == "CLOSE_TAKE":
            trigger_pnl = stops["take_profit_pct"]
        slippage_vs_trigger = (
            round(pnl_pct - trigger_pnl, 4) if trigger_pnl is not None else None
        )

        pa = PositionAction(
            code=code, action=action, reason=reason, qty=qty,
            entry_cost=entry_cost, current_bid=bid, current_ask=ask, pnl_pct=pnl_pct,
            close_session=close_session,
            slippage_vs_trigger=slippage_vs_trigger,
            variant=variant,
            strategy_id=entry.get("strategy_id", "s1_control"),
            combine_mode=combine_mode,
            reason_code=reason_code,
            peak_price=peak_price,
            peak_pnl_pct=peak_pnl_pct,
            giveback_pct=round(giveback_fraction, 4) if (giveback_armed and peak_pnl_pct > 0) else None,
            hold_duration_minutes=round(hold_minutes, 1) if hold_minutes is not None else None,
            contract_multiplier=float(entry.get("contract_multiplier") or default_multiplier(code)),
            shadow_spot=shadow_spot if shadow_enabled else None,
            shadow_entry_spot=shadow_entry_spot,
            shadow_adverse_pts=round(shadow_adverse, 2) if shadow_adverse is not None else None,
            shadow_atr=round(shadow_atr_v, 2) if shadow_atr_v else None,
            shadow_stop_hit=shadow_hit,
        )

        if action in ("CLOSE_STOP", "CLOSE_TAKE", "CLOSE_TRAIL", "CLOSE_GIVEBACK", "CLOSE_DTE_URGENCY", "CLOSE_TIME_EXIT", "CLOSE_EOD") and qty > 0:
            if bid <= 0:
                # No buyer at any price — keep the position, will retry next cycle
                pa.action = "NO_QUOTE"
                pa.reason_code = "NO_QUOTE"
                pa.reason = "would close but bid=0 (no buyer); skipped"
                log.warning("monitor_no_buyer", code=code, action=action)
            elif ask <= 0:
                # One-sided market (no offers). The bid is likely stale and a
                # close here is a garbage fill (cf. 2026-06-30 bid=135/ask=0
                # → -46% vs -25% stop). Defer to a two-sided market. Journaled
                # as CLOSE_DEFERRED so the wait's slippage impact is measurable.
                pa.action = "CLOSE_DEFERRED"
                pa.reason_code = "SESSION_CLOSED"
                pa.reason = (
                    f"{action} deferred: ask=0 (one-sided market, bid={bid}); "
                    f"retry next cycle for a healthier fill"
                )
                log.warning("monitor_close_deferred", code=code,
                            action=action, bid=bid, pnl_pct=round(pnl_pct, 3))
            elif close_session not in close_allowed_sessions:
                # Phase 2 session gate: only place close orders in liquid regular
                # sessions. pre_open/AHT/closing_auction quotes are stale/wide
                # (Aug 17 pre_open close slipped 20pp; the Jul 02-06 deferred-bleed
                # saga ran through pre_open/AHT sessions). Defer to a liquid
                # session instead of taking a garbage fill.
                pa.action = "CLOSE_DEFERRED"
                pa.reason_code = "SESSION_CLOSED"
                pa.reason = (
                    f"{action} deferred: session '{close_session}' not in "
                    f"allowed {sorted(close_allowed_sessions)}; retry in a liquid session"
                )
                log.info("monitor_close_session_deferred", code=code,
                         action=action, session=close_session)
            elif ask > 0 and bid > 0 and (ask - bid) / ((ask + bid) / 2) > close_spread_max_pct:
                # Two-sided but pathologically wide — same stale-market trap as
                # ask=0, just with a placeholder offer. Defer.
                pa.action = "CLOSE_DEFERRED"
                pa.reason_code = "SPREAD_WIDE"
                pa.reason = (
                    f"{action} deferred: spread {(ask-bid)/((ask+bid)/2):.0%} "
                    f"> max {close_spread_max_pct:.0%} (bid={bid} ask={ask}); "
                    f"retry next cycle for a tighter market"
                )
                log.warning("monitor_close_wide_spread_deferred", code=code,
                            action=action, bid=bid, ask=ask,
                            spread_pct=round((ask - bid) / ((ask + bid) / 2), 3))
            elif dry_run:
                log.info("monitor_dry_close", code=code, action=action,
                         bid=bid, qty=qty, pnl_pct=round(pnl_pct, 3))
            else:
                try:
                    # Anti-stacking: a prior close order may still be pending in
                    # the sim's order book (limit closes in thin sessions sit
                    # unfilled). Don't stack another SELL on top of a pending
                    # one — wait for it to fill or vanish, then retry.
                    pending_oid = state.get("closing_order_id")
                    if pending_oid and _order_is_pending(client, pending_oid):
                        # Phase 2 re-price ladder: a pending close that has
                        # outlived `reprice_after_cycles` cycles is stale — cancel
                        # it and re-place aggressively at bid - buffer (cross the
                        # spread from the buyer side). Without this, the Jul 02-06
                        # close order sat pending for days while the position bled
                        # -72% → -84%.
                        pending_cycles = int(state.get("pending_cycles", 0)) + 1
                        state["pending_cycles"] = pending_cycles
                        if pending_cycles >= reprice_after_cycles:
                            try:
                                client.cancel_order(pending_oid, side="SELL")
                                reprice_price = max(
                                    reprice_min_price, bid * (1 - reprice_buffer_pct)
                                )
                                state.pop("closing_order_id", None)
                                state.pop("pending_cycles", None)
                                _save_state(code, state, state_dir=state_dir)
                                order = client.place_limit_order(
                                    code=code, side="SELL", qty=qty, price=reprice_price,
                                )
                                raw_oid = order.get("order_id")
                                if raw_oid is None or hasattr(raw_oid, "to_string"):
                                    pa.action = "ERROR"
                                    pa.reason = "re-price close returned bad order_id"
                                else:
                                    pa.action = "CLOSE_REPRICED"
                                    pa.order_id = str(raw_oid).strip()
                                    state["closing_order_id"] = pa.order_id
                                    state["closing_order_ts"] = datetime.now(timezone.utc).isoformat()
                                    _save_state(code, state, state_dir=state_dir)
                                    pa.reason = (
                                        f"close {pending_oid} stale after {pending_cycles} "
                                        f"cycles; re-priced to {reprice_price:.0f} "
                                        f"(bid {bid:.0f} - {reprice_buffer_pct:.0%})"
                                    )
                                    log.info("monitor_close_reprice",
                                             code=code, old=pending_oid,
                                             new_price=reprice_price, cycles=pending_cycles)
                            except FutuError as e:
                                # Cancel failed (already filled, or race) — treat as
                                # still pending; the confirmation pass will resolve it.
                                pa.action = "CLOSE_PENDING"
                                pa.reason = (
                                    f"close {pending_oid} pending; re-price failed: {e}"
                                )
                                log.warning("monitor_close_reprice_failed",
                                            code=code, order_id=pending_oid, err=str(e))
                        else:
                            pa.action = "CLOSE_PENDING"
                            pa.reason = (
                                f"close order {pending_oid} still pending "
                                f"(cycle {pending_cycles}/{reprice_after_cycles}); "
                                f"awaiting fill"
                            )
                            log.info("monitor_close_pending",
                                     code=code, order_id=pending_oid,
                                     cycle=pending_cycles)
                            _save_state(code, state, state_dir=state_dir)
                    else:
                        if pending_oid:
                            # Stale pending id (order vanished without filling) —
                            # clear it before placing a fresh close.
                            state.pop("closing_order_id", None)
                        state.pop("pending_cycles", None)
                        order = client.place_limit_order(
                            code=code, side="SELL", qty=qty, price=bid,
                        )
                        # Defensive: coerce order_id to a clean string; never let a
                        # DataFrame repr leak into the journal.
                        raw_oid = order.get("order_id")
                        if raw_oid is None:
                            pa.action = "ERROR"
                            pa.reason = "close order returned no order_id"
                            log.error("monitor_close_no_id", code=code, order=order)
                        elif hasattr(raw_oid, "to_string"):  # DataFrame/Series
                            pa.action = "ERROR"
                            pa.reason = f"close order_id was a {type(raw_oid).__name__}"
                            log.error("monitor_close_oid_dataframe", code=code,
                                      order_id_type=type(raw_oid).__name__)
                        else:
                            pa.order_id = str(raw_oid).strip()
                            # Record the pending close; do NOT clear state — the
                            # position stays managed until the broker confirms the
                            # fill. closing_order_id drives the anti-stacking guard
                            # above; _confirm_closing_positions clears it on fill.
                            state["closing_order_id"] = pa.order_id
                            state["closing_order_ts"] = datetime.now(timezone.utc).isoformat()
                            _save_state(code, state, state_dir=state_dir)
                            log.info("monitor_close_order",
                                     code=code, action=action, qty=qty, price=bid,
                                     order_id=pa.order_id, pnl_pct=round(pnl_pct, 3))
                except FutuError as e:
                    pa.action = "ERROR"
                    pa.reason = f"close order failed: {e}"
                    log.error("monitor_close_failed", code=code, err=str(e))
        elif action == "HOLD":
            # Persist the high-water mark even on HOLD so trail survives restarts
            _save_state(code, state, state_dir=state_dir)

        actions.append(pa)

    # Prune orphan registry entries for codes the broker no longer holds (the
    # close finished settling / the position expired). This is how an orphan
    # self-resolves: it stops appearing in `positions`, so we drop its counter.
    live_codes = set(positions["code"].astype(str).tolist())
    resolved = [c for c in list(orphans.keys()) if c not in live_codes]
    for c in resolved:
        orphans.pop(c, None)
        log.info("monitor_orphan_resolved", code=c)
    _save_orphans(orphans, state_dir=state_dir)

    # Journal the results
    _journal_actions(actions, journal_dir, today)
    return actions


def _journal_actions(actions: list[PositionAction], journal_dir: Path, today: date) -> None:
    """Append each action to trades-{today}.jsonl for audit trail.

    Closes emit TWO signals that downstream code relies on:
      * status == "CLOSED"  — so _load_entry_costs stops re-loading a position
                              whose original SUBMIT row is still marked SUBMITTED
      * realized_pnl_hkd    — so _check_daily_loss (and any P&L aggregator) can
                              sum today's realized loss against the daily cap

    HOLD/NO_QUOTE/ORPHAN/CLOSE_DEFERRED/ERROR rows keep status="MONITOR" so they
    are not mistaken for opens or closes.
    """
    log_path = journal_dir / f"trades-{today.isoformat()}.jsonl"
    with log_path.open("a") as f:
        for a in actions:
            # Broker-grounded closes (Phase 2.1): a placed close order is
            # PROVISIONAL ("CLOSING"), NOT "CLOSED". Paper-sim limit closes in
            # thin sessions frequently fail to fill (the 2026-07-01 22600P close
            # never filled — the position bled 2+ sessions while the journal
            # falsely claimed -585 realized). Realized P&L + status CLOSED are
            # recorded only by _confirm_closing_positions, which promotes a
            # CLOSING row once the broker drops the position. Until then no
            # realized is booked (so daily-loss accounting can't double-count).
            realized_hkd = None
            if a.action in ("CLOSE_STOP", "CLOSE_TAKE", "CLOSE_TRAIL", "CLOSE_GIVEBACK",
                            "CLOSE_DTE_URGENCY", "CLOSE_TIME_EXIT", "CLOSE_EOD",
                            "CLOSE_REPRICED") and a.order_id and a.entry_cost > 0:
                status = "CLOSING"
            else:
                status = "MONITOR"

            row = {
                "date": today.isoformat(),
                "ts": pd.Timestamp.now(tz="UTC").isoformat(),
                "kind": "monitor",
                "variant": a.variant,
                "strategy_id": a.strategy_id,
                "combine_mode": a.combine_mode,
                "status": status,
                "action": a.action,
                "reason_code": a.reason_code,
                "code": a.code,
                "reason": a.reason,
                "qty": a.qty,
                "contract_multiplier": a.contract_multiplier,
                "entry_cost": a.entry_cost,
                "current_bid": a.current_bid,
                "current_ask": a.current_ask,
                "pnl_pct": round(a.pnl_pct, 4),
                "realized_pnl_hkd": realized_hkd,
                "order_id": a.order_id,
                "close_session": a.close_session,
                "slippage_vs_trigger": a.slippage_vs_trigger,
            }
            if a.peak_price is not None:
                row["peak_price"] = round(a.peak_price, 2)
            if a.peak_pnl_pct is not None:
                row["peak_pnl_pct"] = round(a.peak_pnl_pct, 4)
            if a.giveback_pct is not None:
                row["giveback_pct"] = round(a.giveback_pct, 4)
            if a.shadow_spot is not None:
                row["shadow_spot"] = round(a.shadow_spot, 2)
                row["shadow_entry_spot"] = round(a.shadow_entry_spot, 2) if a.shadow_entry_spot else None
                row["shadow_adverse_pts"] = a.shadow_adverse_pts
                row["shadow_atr"] = a.shadow_atr
                row["shadow_stop_hit"] = a.shadow_stop_hit
            if a.hold_duration_minutes is not None:
                row["hold_duration_minutes"] = round(a.hold_duration_minutes, 1)

            f.write(json.dumps(row) + "\n")


# ── self-test ────────────────────────────────────────────────────────
if __name__ == "__main__":
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    from hsi.config import load_settings
    from hsi.client import FutuClient

    cfg = load_settings()
    env = cfg["env"]
    s = cfg["strategy"]
    client = FutuClient(
        host=env["futu_host"], port=env["futu_port"],
        trade_password=env["futu_trade_pwd"],
        trd_env=env["futu_env"],
    )
    if not client.ping():
        print("OpenD unreachable"); sys.exit(2)

    dry = "--execute" not in sys.argv
    print(f"monitor_positions (dry_run={dry})")
    actions = monitor_positions(
        client,
        Path(__file__).resolve().parents[2] / "memory" / "trades",
        cfg=cfg,
        dry_run=dry,
    )
    print(f"  {len(actions)} positions checked")
    for a in actions:
        print(f"  {a.action:14s} {a.code}  qty={a.qty}  "
              f"entry={a.entry_cost:.0f} bid={a.current_bid:.0f}  "
              f"pnl={a.pnl_pct:+.1%}  ({a.reason})")
    client.close()
