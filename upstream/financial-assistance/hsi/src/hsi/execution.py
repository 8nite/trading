"""Trade execution — places orders via FutuClient, enforces risk limits."""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from .client import FutuClient, FutuError
from .journal import hkt_today
from .logging_setup import get_logger
from .strategy import TradeIdea

log = get_logger(__name__)


class RiskBlock(Exception):
    pass


def _trading_day_paths(journal_dir: Path, today: date) -> list[Path]:
    """Journal paths spanning the current HKT trading day.

    The server runs in EDT; a single HKT trading day spans two EDT calendar
    dates (HKT 09:35-11:00 morning = EDT previous-evening; HKT 14:00-15:30
    afternoon = EDT early-morning). EDT midnight falls during HKT lunch.

    Daily-loss and idempotency checks must read BOTH files so that a loss or
    submission in the morning session (EDT yesterday) still counts in the
    afternoon session (EDT today). Without this, the daily loss limit can be
    circumvented and duplicate submissions can slip through across EDT midnight.
    """
    return [
        journal_dir / f"trades-{today.isoformat()}.jsonl",
        journal_dir / f"trades-{(today - timedelta(days=1)).isoformat()}.jsonl",
    ]


def _check_daily_loss(journal_dir: Path, today: date, limit_hkd: float) -> None:
    """Block if today's realized + unrealized losses already exceed limit.

    Reads both EDT-dated files that span the current HKT trading day (morning
    session data lives in yesterday's EDT file, afternoon in today's). See
    _trading_day_paths for the boundary rationale.
    """
    total_loss = 0.0
    for log_path in _trading_day_paths(journal_dir, today):
        if not log_path.exists():
            continue
        for line in log_path.read_text().splitlines():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            pnl = r.get("realized_pnl_hkd")
            if pnl is not None and pnl < 0:
                total_loss += abs(pnl)
    if total_loss > limit_hkd:
        raise RiskBlock(f"daily loss {total_loss:.0f} > limit {limit_hkd:.0f} HKD")


def _check_max_positions(client: FutuClient, max_open: int) -> int:
    positions = client.positions()
    if positions.empty:
        return 0
    # Count only real open positions (qty > 0). Futu may keep returning a
    # qty=0 row for the rest of the session after a close fills (settling);
    # those are not real positions and must not count against the limit.
    hsi = positions[positions["code"].astype(str).str.startswith("HK.HSI")]
    if "qty" not in hsi.columns:
        return len(hsi)
    real = hsi[pd.to_numeric(hsi["qty"], errors="coerce").fillna(0) > 0]
    return len(real)


def _already_submitted_today(journal_dir: Path, today: date, code: str) -> bool:
    """Idempotency guard: has this option code already been SUBMITTED today?

    The 2026-06-05 incident submitted the same CALL 25200 four times across
    retries within a single run because retry logic checked *open positions*
    (empty until an order fills) rather than *orders already placed*. This
    scans the HKT trading day's journal for a prior row with the same code
    and a SUBMITTED status, so a retried run is a no-op instead of a duplicate
    fill.

    DRY_RUN rows do not count (no order was placed). ERROR rows do not count
    (the order did not reach the exchange).

    Reads both EDT-dated files spanning the HKT trading day (see
    _trading_day_paths) so a morning submission blocks an afternoon duplicate
    across the EDT-midnight boundary.
    """
    code = str(code)
    for log_path in _trading_day_paths(journal_dir, today):
        if not log_path.exists():
            continue
        for line in log_path.read_text().splitlines():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if str(r.get("code", "")) == code and r.get("status") == "SUBMITTED":
                return True
    return False


def _check_expiry_concentration(client: FutuClient, idea: TradeIdea, max_per_expiry: int = 1) -> None:
    """Block if the new idea would push the count of same-direction open
    positions sharing the same expiry above `max_per_expiry`.

    Two PUTs (or two CALLs) in the same expiry are effectively a doubled
    position: same theta curve, same gamma event, same directional path. A
    CALL + PUT in the same expiry is a legitimate spread and is allowed.

    Direction is parsed from the option code: HK.HSI{YYMMDD}{C|P}{strike} —
    the C/P letter sits at index 12.

    Default max_per_expiry=1 (was 2). The prior value let a 2nd same-direction
    trade pile onto a winner (2026-06-25: 2nd PUT opened with conf=0.18 while
    the first PUT was still open), doubling downside on one signal.
    """
    positions = client.positions()
    if positions.empty:
        return
    # Filter to HSI options with real quantity (qty > 0). A qty=0 row is a
    # position that just closed and is settling — it must not block a new
    # same-expiry entry (the position is effectively gone).
    positions = positions[positions["code"].astype(str).str.startswith("HK.HSI")]
    if "qty" in positions.columns:
        positions = positions[
            pd.to_numeric(positions["qty"], errors="coerce").fillna(0) > 0
        ]
    if positions.empty:
        return
    same_dir_same_expiry = 0
    idea_expiry = str(idea.expiry)[:10]  # YYYY-MM-DD
    idea_dir_letter = "C" if idea.direction == "CALL" else "P"
    for _, p in positions.iterrows():
        code = str(p.get("code", ""))
        # HSI option codes: HK.HSI{YYMMDD}{C|P}{strike}
        # Need >= 13 chars to read yymmdd (6-12) + direction letter (12).
        if len(code) < 13 or not code.startswith("HK.HSI"):
            continue
        yymmdd = code[6:12]
        try:
            y, m, d = int("20" + yymmdd[:2]), int(yymmdd[2:4]), int(yymmdd[4:6])
            pos_expiry = f"{y:04d}-{m:02d}-{d:02d}"
        except (ValueError, TypeError):
            continue
        if pos_expiry == idea_expiry and code[12] == idea_dir_letter:
            same_dir_same_expiry += 1
    if same_dir_same_expiry >= max_per_expiry:
        raise RiskBlock(
            f"expiry concentration: {same_dir_same_expiry} {idea.direction} "
            f"position(s) already in expiry {idea_expiry} "
            f"(max_per_expiry={max_per_expiry})"
        )


def execute_trade(
    client: FutuClient,
    idea: TradeIdea,
    journal_dir: Path,
    *,
    max_open_positions: int,
    daily_loss_limit_hkd: float,
    dry_run: bool = False,
    max_positions_per_expiry: int = 1,
    today: date | None = None,
    variant: str = "default",
    strategy_id: str = "s1_control",
    combine_mode: str = "weighted",
    smoothing_enabled: bool = False,
    smoothing_span: int = 3,
) -> dict:
    """Place the order, write a journal row, return a summary dict.

    variant: strategy config tag baked into the journal row for attribution.
    strategy_id: sleeve id (s1_control / s2_spread / s3_intraday / s4_ivsell)
        for per-strategy P&L attribution ([[hsi-multi-strategy-plan-2026-08-17]]).
    """
    t_today = today or hkt_today()
    journal_dir.mkdir(parents=True, exist_ok=True)

    _check_daily_loss(journal_dir, t_today, daily_loss_limit_hkd)
    n_open = _check_max_positions(client, max_open_positions)
    if n_open >= max_open_positions:
        raise RiskBlock(f"max open positions reached: {n_open}/{max_open_positions}")
    # Per-expiry concentration check (a second safeguard against piled-on
    # same-week positions acting as a single concentrated bet)
    _check_expiry_concentration(client, idea, max_per_expiry=max_positions_per_expiry)
    # Idempotency: a prior run in this same calendar day may have already
    # submitted this exact code. Skip rather than double-fill. This is the
    # 2026-06-05 duplicate-submission fix.
    if _already_submitted_today(journal_dir, t_today, idea.code):
        raise RiskBlock(
            f"idempotency: {idea.code} already SUBMITTED today "
            f"({t_today.isoformat()}) — skipping to prevent duplicate fill"
        )

    summary = {
        "date": t_today.isoformat(),
        "ts": pd.Timestamp.now(tz="UTC").isoformat(),
        "kind": "trade",
        "variant": variant,
        "strategy_id": strategy_id,
        "combine_mode": combine_mode,
        "smoothing_enabled": smoothing_enabled,
        "smoothing_span": smoothing_span,
        "direction": idea.direction,
        "code": idea.code,
        "name": idea.name,
        "strike": idea.strike,
        "expiry": idea.expiry,
        "qty": idea.qty,
        "est_cost_hkd": idea.est_cost_hkd,
        "delta": idea.delta,
        "ask": idea.ask,
        "mid": idea.mid,
        "rationale": idea.rationale,
        "order_id": None,
        "status": "DRY_RUN",
    }

    if dry_run:
        log.info("dry_run_no_order", code=idea.code, qty=idea.qty)
    else:
        try:
            order = client.place_limit_order(
                code=idea.code, side="BUY", qty=idea.qty,
                price=idea.ask or idea.mid or 0,
            )
            # Defensive: futu may return order_id as int, str, or (rarely) a
            # DataFrame if the API misbehaves. Coerce to a clean string and
            # never let a DataFrame repr leak into the journal.
            raw_oid = order.get("order_id")
            if raw_oid is None:
                summary["order_id"] = None
                summary["status"] = "ERROR: place_order returned no order_id"
                log.error("order_no_id", code=idea.code, order=order)
            elif hasattr(raw_oid, "to_string"):  # DataFrame or Series
                # Should never happen — log once and refuse to journal the mess.
                summary["order_id"] = None
                summary["status"] = f"ERROR: order_id was a {type(raw_oid).__name__}, not a scalar"
                log.error("order_id_dataframe", code=idea.code,
                          order_id_type=type(raw_oid).__name__,
                          hint="futu API returned non-scalar order_id")
            else:
                summary["order_id"] = str(raw_oid).strip()
                summary["status"] = "SUBMITTED"
        except FutuError as e:
            summary["status"] = f"ERROR: {e}"
            log.error("order_failed", code=idea.code, err=str(e))

    # Journal append
    log_path = journal_dir / f"trades-{t_today.isoformat()}.jsonl"
    with log_path.open("a") as f:
        f.write(json.dumps(summary) + "\n")
    log.info("trade_journaled", path=str(log_path), status=summary["status"])
    return summary
