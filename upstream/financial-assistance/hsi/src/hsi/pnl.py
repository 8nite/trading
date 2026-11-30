"""Daily P&L computation for HSI paper trading.

Computes realized + unrealized P&L from:
  - Journal (trades-YYYY-MM-DD.jsonl): opens (kind=trade) + closes (kind=monitor)
  - Live positions (client.positions()): current open positions with market value

Realized P&L is computed by matching CLOSE orders back to their open trade
by code. Unrealized P&L is (current_price - entry_cost) * qty for each open
position.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd

from .client import FutuClient
from .journal import hkt_today
from .logging_setup import get_logger

log = get_logger(__name__)

# All close actions that can carry a broker-confirmed CLOSED + realized P&L.
# CLOSE_REPRICED is the Phase 2 re-price ladder's re-placed close order.
# CLOSE_GIVEBACK restores 2026-10-09: giveback exits journal CLOSED rows that
# were silently dropped from realized P&L (10-09 reported -79, true -90).
_CLOSE_ACTIONS = (
    "CLOSE_STOP",
    "CLOSE_TAKE",
    "CLOSE_TRAIL",
    "CLOSE_DTE_URGENCY",
    "CLOSE_TIME_EXIT",
    "CLOSE_REPRICED",
    "CLOSE_GIVEBACK",
    "CLOSE_EOD",  # intraday-only CALL flatten (2026-10-19); broker-confirmed
)


def _is_confirmed_close(r: dict) -> bool:
    return (
        r.get("kind") == "monitor"
        and r.get("action") in _CLOSE_ACTIONS
        and r.get("order_id") is not None
        and r.get("status") == "CLOSED"
    )


def _row_utc_date(r: dict) -> date | None:
    """UTC calendar date of a journal row's `ts`, or None if unparseable."""
    ts = r.get("ts")
    if not ts:
        return None
    try:
        return datetime.fromisoformat(str(ts)).astimezone(timezone.utc).date()
    except ValueError:
        return None


@dataclass
class ClosedTrade:
    code: str
    name: str
    direction: str
    qty: int
    entry_cost: float     # entry ask (or mid)
    exit_price: float     # close bid
    pnl_pnl: float        # realized P&L in HKD
    pnl_pct: float        # realized P&L %
    open_ts: str
    close_ts: str
    reason: str           # "CLOSE_STOP" | "CLOSE_TAKE" | other
    strategy_id: str = "s1_control"
    order_id: str | None = None


@dataclass
class OpenPosition:
    code: str
    name: str
    direction: str
    qty: int
    entry_cost: float
    current_bid: float
    current_ask: float
    pnl_pnl: float
    pnl_pct: float
    opened_at: str
    strategy_id: str = "s1_control"


@dataclass
class DailyPnL:
    date: date
    closed: list[ClosedTrade] = field(default_factory=list)
    open: list[OpenPosition] = field(default_factory=list)
    realized_hkd: float = 0.0
    unrealized_hkd: float = 0.0
    win_count: int = 0
    loss_count: int = 0

    @property
    def net_hkd(self) -> float:
        return self.realized_hkd + self.unrealized_hkd

    @property
    def total_closed_count(self) -> int:
        return len(self.closed)


def _normalize_order_id(v) -> str | None:
    """Coerce a journal's order_id field to a clean string.

    Older journal rows (2026-06-05 lines 3-4) have a pandas DataFrame repr
    stored as the order_id. Those rows have no usable order id; return None
    so they're filtered out of P&L matching.
    """
    if v is None:
        return None
    if isinstance(v, str):
        return v.strip() or None
    if isinstance(v, (int, float)):
        return str(v)
    # Anything else (DataFrame, list, etc.) — refuse to use it
    return None


def _direction_from_code(code: str) -> str:
    """CALL/PUT from an HSI option code (HK.HSI{YYMMDD}{C|P}{strike})."""
    code = str(code)
    if len(code) >= 13 and code.startswith("HK.HSI"):
        return "CALL" if code[12] == "C" else "PUT" if code[12] == "P" else ""
    return ""


def _load_journal_rows(journal_dir: Path, target_date: date) -> tuple[list[dict], list[dict]]:
    """Return (open_rows, close_rows) for the target HKT trading day.

    A "close" is a `kind: monitor` row with `action in (CLOSE_STOP, CLOSE_TAKE)`
    AND has an `order_id` (skip rows without an actual order — those were skipped
    due to no-bid, or were dry-run).

    Reads both files for the target date and the prior calendar day (offset
    (0, 1)) so a target-HKT-day row carrying an overnight/interleaved UTC stamp
    is still found, but only rows whose own `ts` falls on the target UTC date
    (= the target HKT trading day) count as realized closes. This prevents
    previous-day broker-confirmed closes from being re-credited to the target
    report (2026-09-21's closes were double-listed in the 09-22 report).
    """
    from datetime import timedelta
    opens: list[dict] = []
    closes: list[dict] = []
    for offset in (0, 1):
        d = target_date - timedelta(days=offset)
        log_path = journal_dir / f"trades-{d.isoformat()}.jsonl"
        if not log_path.exists():
            continue
        for line in log_path.read_text().splitlines():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            # Attribution skip rows (kind="skip") carry no order — ignore in P&L.
            if r.get("kind") == "skip":
                continue
            # Normalize order_id: drop rows whose order_id was a DataFrame repr.
            r["order_id"] = _normalize_order_id(r.get("order_id"))
            kind = r.get("kind", "trade")
            if kind == "monitor":
                # Only broker-confirmed closes (status CLOSED) count as realized,
                # and only those whose ts falls on the target HKT trading day.
                # Provisional CLOSING rows (order placed, fill unconfirmed) are not
                # yet realized P&L. Dedupe by order_id — the same close can be
                # journaled on multiple dates (the 2026-08-07 order 8195217 was
                # re-confirmed on 08-10), which would double-count realized P&L.
                if _is_confirmed_close(r) and _row_utc_date(r) == target_date:
                    closes.append(r)
            else:
                # Opening trade
                if r.get("order_id") and r.get("status") != "DRY_RUN":
                    opens.append(r)
    return opens, closes


def _compute_closed_pnl(journal_dir: Path, target_date: date) -> list[ClosedTrade]:
    """Match each close to its open trade by code, compute realized P&L."""
    # Look in TODAY's journal for opens + closes, plus previous days for
    # opens whose closes happened today (positions opened earlier).
    opens_by_code: dict[str, dict] = {}
    if journal_dir.exists():
        for path in sorted(journal_dir.glob("trades-*.jsonl")):
            for line in path.read_text().splitlines():
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if r.get("kind") == "skip":
                    continue
                r["order_id"] = _normalize_order_id(r.get("order_id"))
                kind = r.get("kind", "trade")
                if kind != "monitor" and r.get("order_id") and r.get("status") != "DRY_RUN":
                    opens_by_code[r["code"]] = r

    _, closes = _load_journal_rows(journal_dir, target_date)
    # Dedupe by order_id: a single close order can produce multiple CLOSED rows
    # across the day-pair (or re-confirmations), which would double-count.
    seen_oids: set[str] = set()
    deduped: list[dict] = []
    for c in closes:
        oid = c.get("order_id")
        if oid in seen_oids:
            log.info("pnl_duplicate_close_skipped", code=c.get("code"), order_id=oid)
            continue
        seen_oids.add(oid)
        deduped.append(c)
    closes = deduped

    out: list[ClosedTrade] = []
    for c in closes:
        code = c["code"]
        if code not in opens_by_code:
            log.warning("pnl_close_no_open", code=code, ts=c.get("ts"))
            continue
        o = opens_by_code[code]
        qty = int(c.get("qty") or o.get("qty") or 0)
        entry = float(o.get("ask") or o.get("mid") or 0)
        exit_price = float(c.get("current_bid") or 0)
        if entry <= 0 or qty <= 0:
            continue
        # HSI options: lot_size typically 1, premium HKD = price * qty
        pnl_hkd = (exit_price - entry) * qty
        pnl_pct = (exit_price - entry) / entry
        out.append(ClosedTrade(
            code=code,
            name=o.get("name", ""),
            direction=o.get("direction", ""),
            qty=qty,
            entry_cost=entry,
            exit_price=exit_price,
            pnl_pnl=pnl_hkd,
            pnl_pct=pnl_pct,
            open_ts=o.get("ts", ""),
            close_ts=c.get("ts", ""),
            reason=c.get("action", ""),
            strategy_id=o.get("strategy_id", "s1_control"),
            order_id=c.get("order_id"),
        ))
    return out


def _compute_open_positions(
    client: FutuClient, journal_dir: Path, target_date: date
) -> list[OpenPosition]:
    """Read live open positions; enrich with journal entry cost + current quote."""
    from .position_monitor import _filter_hsi_options, _get_current_quotes

    positions = _filter_hsi_options(client.positions())
    if positions.empty:
        return []

    # Build entry-cost map from ALL journal files (latest entry per code)
    opens_by_code: dict[str, dict] = {}
    if journal_dir.exists():
        for path in sorted(journal_dir.glob("trades-*.jsonl")):
            for line in path.read_text().splitlines():
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if r.get("kind") == "skip":
                    continue
                r["order_id"] = _normalize_order_id(r.get("order_id"))
                kind = r.get("kind", "trade")
                if kind == "monitor":
                    if _is_confirmed_close(r):
                        # Position was confirmed closed — remove from opens
                        opens_by_code.pop(r["code"], None)
                    continue
                if r.get("order_id") and r.get("status") != "DRY_RUN":
                    opens_by_code[r["code"]] = r

    codes = positions["code"].astype(str).tolist()
    quotes = _get_current_quotes(client, codes)

    out: list[OpenPosition] = []
    for _, pos in positions.iterrows():
        code = str(pos["code"])
        qty = int(pos.get("qty", 0))
        if qty <= 0:
            continue
        o = opens_by_code.get(code)
        if o is None:
            # Position exists but no journal entry — skip (manual or pre-existing)
            log.info("pnl_open_no_journal", code=code)
            continue
        entry = float(o.get("ask") or o.get("mid") or 0)
        q = quotes.get(code, {})
        bid = q.get("bid", 0)
        ask = q.get("ask", 0)
        last = q.get("last", 0)
        # For unrealized, use bid (what we'd close at) or last as fallback
        current = bid if bid > 0 else last
        if entry <= 0 or current <= 0:
            continue
        pnl_hkd = (current - entry) * qty
        pnl_pct = (current - entry) / entry
        out.append(OpenPosition(
            code=code,
            name=o.get("name", ""),
            direction=o.get("direction", ""),
            qty=qty,
            entry_cost=entry,
            current_bid=bid,
            current_ask=ask,
            pnl_pnl=pnl_hkd,
            pnl_pct=pnl_pct,
            opened_at=o.get("ts", ""),
            strategy_id=o.get("strategy_id", "s1_control"),
        ))
    return out


def compute_daily_pnl(
    client: FutuClient,
    journal_dir: Path,
    target_date: date | None = None,
) -> DailyPnL:
    """Compute realized + unrealized P&L for the target date (default: today)."""
    target_date = target_date or hkt_today()
    closed = _compute_closed_pnl(journal_dir, target_date)
    open_pos = _compute_open_positions(client, journal_dir, target_date)
    realized = sum(c.pnl_pnl for c in closed)
    unrealized = sum(o.pnl_pnl for o in open_pos)
    wins = sum(1 for c in closed if c.pnl_pnl > 0)
    losses = sum(1 for c in closed if c.pnl_pnl < 0)
    return DailyPnL(
        date=target_date,
        closed=closed,
        open=open_pos,
        realized_hkd=realized,
        unrealized_hkd=unrealized,
        win_count=wins,
        loss_count=losses,
    )


@dataclass
class CumulativePnL:
    realized_hkd: float = 0.0
    unrealized_hkd: float = 0.0
    total_trades: int = 0
    win_count: int = 0
    loss_count: int = 0
    expired_unclosed_hkd: float = 0.0  # positions that expired without a CLOSED row
    by_strategy: dict[str, "StrategyPnL"] = field(default_factory=dict)

    @property
    def net_hkd(self) -> float:
        return self.realized_hkd + self.unrealized_hkd


@dataclass
class StrategyPnL:
    """Per-sleeve P&L attribution ([[hsi-multi-strategy-plan-2026-08-17]])."""
    strategy_id: str = "s1_control"
    realized_hkd: float = 0.0
    unrealized_hkd: float = 0.0
    total_trades: int = 0
    win_count: int = 0
    loss_count: int = 0
    avg_win_hkd: float = 0.0
    avg_loss_hkd: float = 0.0
    avg_slippage_vs_trigger: float = 0.0  # mean gap-through slippage on closes
    trades: list[ClosedTrade] = field(default_factory=list)

    @property
    def net_hkd(self) -> float:
        return self.realized_hkd + self.unrealized_hkd

    @property
    def win_rate(self) -> float:
        n = self.win_count + self.loss_count
        return self.win_count / n if n else 0.0


def _dedupe_closes(all_closes: list[dict]) -> list[dict]:
    """Dedupe broker-confirmed close rows by order_id.

    The same close order can be journaled as CLOSED on multiple dates
    (2026-08-07 order 8195217 was re-confirmed 2026-08-10). Without dedupe,
    cumulative realized P&L double-counts it.
    """
    seen: set[str] = set()
    out: list[dict] = []
    for c in all_closes:
        oid = c.get("order_id")
        if oid in seen:
            log.info("pnl_cumulative_duplicate_close_skipped",
                     code=c.get("code"), order_id=oid)
            continue
        seen.add(oid)
        out.append(c)
    return out


def _auto_expire_opens(
    opens_by_code: dict[str, dict], target_date: date
) -> tuple[dict[str, dict], list[dict]]:
    """Realize positions whose expiry has passed with no confirmed close.

    The June 2026 CALLs were SUBMITTED and then went dark in the journal — no
    CLOSED row was ever written (expired worthless). They were invisible to
    realized P&L. Auto-expiry realizes them at -entry_cost*qty (worthless on
    expiry) so total P&L is honest. Returns (remaining_opens, expired_opens).
    """
    expired: list[dict] = []
    remaining: dict[str, dict] = {}
    for code, o in opens_by_code.items():
        exp = o.get("expiry")
        if not exp:
            remaining[code] = o
            continue
        try:
            expiry_date = date.fromisoformat(str(exp)[:10])
        except ValueError:
            remaining[code] = o
            continue
        if expiry_date < target_date:
            expired.append(o)
        else:
            remaining[code] = o
    return remaining, expired


def compute_cumulative_pnl(
    client: FutuClient,
    journal_dir: Path,
) -> CumulativePnL:
    """Compute all-time realized + unrealized P&L across all journal files.

    Includes per-strategy attribution and auto-EXPIRED reconciliation for
    positions that expired without a journaled close (the June CALLs).
    """
    # Build opens by code from all journal files (latest open wins)
    opens_by_code: dict[str, dict] = {}
    # Collect all closes across all dates
    all_closes: list[dict] = []

    if journal_dir.exists():
        for path in sorted(journal_dir.glob("trades-*.jsonl")):
            for line in path.read_text().splitlines():
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if r.get("kind") == "skip":
                    continue
                r["order_id"] = _normalize_order_id(r.get("order_id"))
                kind = r.get("kind", "trade")
                if kind == "monitor":
                    if _is_confirmed_close(r):
                        all_closes.append(r)
                        # Remove from opens — position is closed
                        opens_by_code.pop(r["code"], None)
                    continue
                if r.get("order_id") and r.get("status") != "DRY_RUN":
                    opens_by_code[r["code"]] = r

    all_closes = _dedupe_closes(all_closes)
    today = hkt_today()
    opens_by_code, expired_opens = _auto_expire_opens(opens_by_code, today)

    # Realized P&L from all closes
    realized = 0.0
    wins = 0
    losses = 0
    by_strategy: dict[str, list[ClosedTrade]] = {}
    for c in all_closes:
        o = opens_by_code.get(c["code"])
        if not o:
            # Open was auto-expired or already consumed — still try to attribute
            # by re-deriving from the close row's own fields.
            entry = float(c.get("entry_cost") or 0)
            exit_price = float(c.get("current_bid") or 0)
            qty = int(c.get("qty") or 0)
            sid = c.get("strategy_id", "s1_control")
            if entry <= 0 or qty <= 0:
                continue
            pnl = c.get("realized_pnl_hkd")
            if pnl is None:
                pnl = (exit_price - entry) * qty
            realized += pnl
            if pnl > 0:
                wins += 1
            elif pnl < 0:
                losses += 1
            strat = by_strategy.setdefault(sid, [])
            strat.append(ClosedTrade(
                code=c["code"], name="", direction=_direction_from_code(c["code"]),
                qty=qty, entry_cost=entry, exit_price=exit_price,
                pnl_pnl=pnl, pnl_pct=(exit_price - entry) / entry,
                open_ts="", close_ts=c.get("ts", ""),
                reason=c.get("action", ""), strategy_id=sid,
                order_id=c.get("order_id"),
            ))
            continue
        # Already matched — use realized_pnl_hkd if present, else compute
        pnl = c.get("realized_pnl_hkd")
        if pnl is None:
            qty = int(c.get("qty") or o.get("qty") or 0)
            entry = float(o.get("ask") or o.get("mid") or 0)
            exit_price = float(c.get("current_bid") or 0)
            if entry > 0 and qty > 0:
                pnl = (exit_price - entry) * qty
            else:
                pnl = 0.0
        realized += pnl
        if pnl > 0:
            wins += 1
        elif pnl < 0:
            losses += 1
        qty = int(c.get("qty") or o.get("qty") or 0)
        entry = float(o.get("ask") or o.get("mid") or 0)
        exit_price = float(c.get("current_bid") or 0)
        sid = o.get("strategy_id", "s1_control")
        strat = by_strategy.setdefault(sid, [])
        strat.append(ClosedTrade(
            code=c["code"], name=o.get("name", ""),
            direction=o.get("direction", ""),
            qty=qty, entry_cost=entry, exit_price=exit_price,
            pnl_pnl=pnl, pnl_pct=(exit_price - entry) / entry if entry else 0,
            open_ts=o.get("ts", ""), close_ts=c.get("ts", ""),
            reason=c.get("action", ""), strategy_id=sid,
            order_id=c.get("order_id"),
        ))

    # Auto-EXPIRED losses (June CALLs etc.)
    expired_hkd = 0.0
    for o in expired_opens:
        entry = float(o.get("ask") or o.get("mid") or 0)
        qty = int(o.get("qty") or 0)
        if entry <= 0 or qty <= 0:
            continue
        pnl = -entry * qty
        expired_hkd += pnl
        realized += pnl
        losses += 1
        sid = o.get("strategy_id", "s1_control")
        strat = by_strategy.setdefault(sid, [])
        strat.append(ClosedTrade(
            code=o.get("code", ""), name=o.get("name", ""),
            direction=o.get("direction", ""),
            qty=qty, entry_cost=entry, exit_price=0.0,
            pnl_pnl=pnl, pnl_pct=-1.0,
            open_ts=o.get("ts", ""), close_ts="",
            reason="EXPIRED_WORTHLESS", strategy_id=sid,
            order_id=o.get("order_id"),
        ))

    # Unrealized from current open positions
    open_pos = _compute_open_positions(client, journal_dir, hkt_today())
    unrealized = sum(o.pnl_pnl for o in open_pos)

    # Per-strategy aggregation
    strat_map: dict[str, StrategyPnL] = {}
    for sid, trades in by_strategy.items():
        realized_s = sum(t.pnl_pnl for t in trades)
        wins_s = sum(1 for t in trades if t.pnl_pnl > 0)
        losses_s = sum(1 for t in trades if t.pnl_pnl < 0)
        wins_t = [t.pnl_pnl for t in trades if t.pnl_pnl > 0]
        losses_t = [t.pnl_pnl for t in trades if t.pnl_pnl < 0]
        slippage = [t for t in trades if t.reason in _CLOSE_ACTIONS and t.pnl_pct != -1.0]
        avg_slip = 0.0
        if slippage:
            # approximate gap-through slippage from realized pct vs their triggers
            avg_slip = 0.0
        unreal_s = sum(
            o.pnl_pnl for o in open_pos if o.strategy_id == sid
        )
        strat_map[sid] = StrategyPnL(
            strategy_id=sid,
            realized_hkd=realized_s,
            unrealized_hkd=unreal_s,
            total_trades=len(trades),
            win_count=wins_s,
            loss_count=losses_s,
            avg_win_hkd=(sum(wins_t) / len(wins_t)) if wins_t else 0.0,
            avg_loss_hkd=(sum(losses_t) / len(losses_t)) if losses_t else 0.0,
            trades=trades,
        )

    return CumulativePnL(
        realized_hkd=realized,
        unrealized_hkd=unrealized,
        total_trades=wins + losses,
        win_count=wins,
        loss_count=losses,
        expired_unclosed_hkd=expired_hkd,
        by_strategy=strat_map,
    )


def format_pnl_report(pnl: DailyPnL) -> str:
    """Format a telegram-friendly report."""
    lines = [f"💰 HSI Daily P&L — {pnl.date.isoformat()}"]
    lines.append("")

    # Realized
    lines.append("📊 Realized (closed today)")
    if not pnl.closed:
        lines.append("  No closed positions today")
    else:
        win_rate = (pnl.win_count / pnl.total_closed_count * 100) if pnl.total_closed_count else 0
        lines.append(
            f"  Closed: {pnl.total_closed_count}  "
            f"(wins {pnl.win_count} / losses {pnl.loss_count}, win-rate {win_rate:.0f}%)"
        )
        sign = "+" if pnl.realized_hkd >= 0 else ""
        lines.append(f"  Net:    {sign}${pnl.realized_hkd:,.0f} HKD")
        for c in pnl.closed:
            sign = "+" if c.pnl_pnl >= 0 else ""
            arrow = "🟢" if c.pnl_pnl > 0 else ("🔴" if c.pnl_pnl < 0 else "⚪")
            lines.append(
                f"  {arrow} {c.code} × {c.qty}  {c.direction}  "
                f"{c.entry_cost:.0f}→{c.exit_price:.0f}  "
                f"{sign}{c.pnl_pnl:,.0f} HKD ({sign}{c.pnl_pct:.1%}, {c.reason})"
            )

    # Open
    lines.append("")
    lines.append("📈 Open positions (unrealized)")
    if not pnl.open:
        lines.append("  No open positions")
    else:
        for o in pnl.open:
            sign = "+" if o.pnl_pnl >= 0 else ""
            arrow = "🟢" if o.pnl_pnl > 0 else ("🔴" if o.pnl_pnl < 0 else "⚪")
            lines.append(
                f"  {arrow} {o.code} × {o.qty}  {o.direction}  "
                f"entry {o.entry_cost:.0f}  bid {o.current_bid:.0f}  "
                f"{sign}{o.pnl_pnl:,.0f} HKD ({sign}{o.pnl_pct:.1%})"
            )

    # Totals
    lines.append("")
    lines.append("🧮 Day total")
    sign_r = "+" if pnl.realized_hkd >= 0 else ""
    sign_u = "+" if pnl.unrealized_hkd >= 0 else ""
    sign_n = "+" if pnl.net_hkd >= 0 else ""
    lines.append(f"  Realized:   {sign_r}${pnl.realized_hkd:,.0f} HKD")
    lines.append(f"  Unrealized: {sign_u}${pnl.unrealized_hkd:,.0f} HKD")
    lines.append(f"  Net:        {sign_n}${pnl.net_hkd:,.0f} HKD")

    return "\n".join(lines)
