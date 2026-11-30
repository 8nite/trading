"""Deterministic, Alpaca-shaped broker used by the FM backtest harness.

The simulator deliberately models the small execution surface used by the
live FM code, rather than pretending that a submitted order is immediately
filled.  Orders are evaluated against the *next* bar:

* a buy limit is reachable only when ``low <= limit``;
* a sell limit is reachable only when ``high >= limit``;
* adverse slippage is applied, then bounded so the fill remains inside the
  bar and never crosses the customer's limit;
* buys are additive and sells may be partial;
* order ``filled_qty`` is cumulative and can be reconciled repeatedly;
* cash may become a margin debit, subject to a configurable gross limit; and
* debit financing is charged at valuation close using ACT/365 calendar days.

No method in this module talks to Alpaca or Mongo.  The harness injects this
object into the real execution modules and persists any desired evidence in
its scratch database.
"""

from __future__ import annotations

import logging
import math
import uuid
from dataclasses import asdict, dataclass
from datetime import date as Date
from datetime import datetime, time, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Callable, Optional
from zoneinfo import ZoneInfo

logger = logging.getLogger("backtest.broker")

SLIPPAGE_PCT = 0.001
COMMISSION = 0.0


class _OrderNotFound(Exception):
    status_code = 404


class SimAccount:
    """Subset of ``alpaca.trading.models.Account`` read by FM execution."""

    def __init__(
        self,
        equity: float,
        last_equity: float,
        buying_power: float,
        portfolio_value: float,
        cash: float,
        long_market_value: float = 0.0,
        short_market_value: float = 0.0,
    ):
        self.equity = equity
        self.last_equity = last_equity
        self.buying_power = buying_power
        self.portfolio_value = portfolio_value
        self.cash = cash
        self.long_market_value = long_market_value
        self.short_market_value = short_market_value


class SimPortfolioHistory:
    def __init__(self, timestamps: list, equities: list):
        self.timestamp = timestamps
        self.equity = equities


@dataclass
class SimPosition:
    symbol: str
    qty: float
    avg_entry_price: float
    current_price: float
    market_value: float
    unrealized_pl: float
    side: str = "long"
    cost_basis: float = 0.0
    stop_price: Optional[float] = None
    target_price: Optional[float] = None

    @property
    def _stop_pct(self) -> float:
        if self.stop_price and self.avg_entry_price > 0:
            return (self.avg_entry_price - self.stop_price) / self.avg_entry_price
        return 0.05

    @property
    def unrealized_plpc(self) -> float:
        if self.avg_entry_price > 0:
            return (self.current_price - self.avg_entry_price) / self.avg_entry_price
        return 0.0


@dataclass
class SimOrder:
    id: str
    status: str
    symbol: str
    qty: float
    side: str
    client_order_id: Optional[str] = None
    filled_qty: float = 0.0
    filled_avg_price: float = 0.0
    filled_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    limit_price: Optional[float] = None

    @property
    def type(self) -> str:
        return "limit" if self.limit_price is not None else "market"


@dataclass
class _PendingOrder:
    order_id: str
    symbol: str
    qty: int
    side: str
    order_type: str
    limit_price: Optional[float]
    stop_price: Optional[float]
    target_price: Optional[float]
    submitted_at: datetime


@dataclass
class _OrderRecord:
    id: str
    symbol: str
    qty: int
    side: str
    order_type: str = "market"
    order_class: Optional[str] = None
    status: str = "accepted"
    submitted_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    filled_qty: float = 0.0
    filled_avg_price: float = 0.0
    filled_at: Optional[datetime] = None
    stop_price: Optional[float] = None
    target_price: Optional[float] = None
    limit_price: Optional[float] = None
    client_order_id: Optional[str] = None
    cancel_reason: Optional[str] = None
    reject_reason: Optional[str] = None

    def __post_init__(self):
        if self.created_at is None:
            self.created_at = self.submitted_at

    @property
    def type(self) -> str:
        return self.order_type

    @property
    def side_value(self) -> str:
        return self.side


@dataclass
class _Holding:
    symbol: str
    shares: int
    avg_entry_price: float
    stop_price: Optional[float]
    target_price: Optional[float]
    entry_date: datetime
    last_price: float
    exit_date: Optional[datetime] = None
    exit_price: Optional[float] = None
    exit_reason: Optional[str] = None
    realized_pnl: float = 0.0


BarGetter = Callable[[str, datetime], Optional[dict]]


def _naive(dt: datetime) -> datetime:
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _money(value: float) -> float:
    return float(
        Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    )


def _market_open_utc(session_date: datetime) -> datetime:
    """Return the US-equity 09:30 ET open as an aware UTC event timestamp.

    PyMongo normalizes this to a UTC BSON Date when persisted.  Keeping the
    simulator event aware until persistence lets the core reconciler
    distinguish an authoritative broker timestamp from an untrusted local
    wall-clock value.
    """
    day = _naive(session_date).date()
    return datetime(
        day.year, day.month, day.day, 9, 30,
        tzinfo=ZoneInfo("America/New_York"),
    ).astimezone(timezone.utc)


class SimulatedBroker:
    """Alpaca-compatible, next-bar simulator with bounded margin."""

    def __init__(
        self,
        initial_equity: float = 100_000.0,
        get_bar: Optional[BarGetter] = None,
        slippage_pct: float = SLIPPAGE_PCT,
        commission: float = COMMISSION,
        margin_multiplier: float = 2.0,
        financing_rate: float = 0.0625,
        partial_fill_ratio: float = 1.0,
        calendar: Optional[list[dict]] = None,
        session_calendar: Optional[list[dict]] = None,
    ):
        if initial_equity <= 0:
            raise ValueError("initial_equity must be positive")
        if margin_multiplier < 1.0 or not math.isfinite(margin_multiplier):
            raise ValueError("margin_multiplier must be finite and >= 1")
        if not 0 < financing_rate < 1:
            raise ValueError("financing_rate must be in (0, 1)")
        if not 0 < partial_fill_ratio <= 1:
            raise ValueError("partial_fill_ratio must be in (0, 1]")

        self.initial_equity = float(initial_equity)
        self.cash = float(initial_equity)
        self.equity = float(initial_equity)
        self.last_equity = float(initial_equity)
        self.slippage_pct = float(slippage_pct)
        self.commission = float(commission)
        self.margin_multiplier = float(margin_multiplier)
        self.financing_rate = float(financing_rate)
        self.partial_fill_ratio = float(partial_fill_ratio)
        self.get_bar = get_bar or (lambda _symbol, _date: None)
        self.calendar = list(calendar if calendar is not None else session_calendar or [])

        self.holdings: dict[str, _Holding] = {}
        self.closed: list[_Holding] = []
        self.pending: list[_PendingOrder] = []
        self.orders: dict[str, _OrderRecord] = {}
        self._client_order_ids: dict[str, str] = {}
        self.equity_curve: list[dict] = []
        self.current_date: Optional[datetime] = None
        self.financing_total = 0.0
        self.financing_ledger: list[dict] = []

    # ------------------------------------------------------------------
    # Calendar and account
    # ------------------------------------------------------------------

    def set_calendar(self, rows: list[dict]) -> None:
        """Install explicit ``{date, close}`` rows for this scratch run."""
        self.calendar = [dict(row) for row in rows]

    def get_calendar(self, req=None) -> list[dict]:
        """TradingClient-shaped calendar read, never a weekday approximation."""
        start = getattr(req, "start", None) if req is not None else None
        end = getattr(req, "end", None) if req is not None else None
        start = start.isoformat()[:10] if hasattr(start, "isoformat") else None
        end = end.isoformat()[:10] if hasattr(end, "isoformat") else None
        rows = []
        for row in self.calendar:
            d = str(row.get("date", ""))[:10] if isinstance(row, dict) else ""
            if start and d < start:
                continue
            if end and d > end:
                continue
            # Return a copy, so a caller cannot mutate the broker's calendar.
            rows.append(dict(row))
        return rows

    @property
    def debit(self) -> float:
        return max(0.0, -float(self.cash))

    def _positions_value(self) -> float:
        return sum(h.shares * h.last_price for h in self.holdings.values())

    def _gross_value(self) -> float:
        return sum(abs(h.shares * h.last_price) for h in self.holdings.values())

    def _refresh_equity(self) -> None:
        self.equity = self.cash + self._positions_value()

    def _buying_power(self) -> float:
        # A bounded Reg-T-like gross limit.  This permits a debit when
        # margin_multiplier > 1 but never permits unlimited leverage.
        return max(0.0, self.equity * self.margin_multiplier - self._gross_value())

    def get_account(self) -> SimAccount:
        self._refresh_equity()
        positions_value = self._positions_value()
        return SimAccount(
            equity=round(self.equity, 2),
            last_equity=round(self.last_equity, 2),
            buying_power=round(self._buying_power(), 2),
            portfolio_value=round(self.equity, 2),
            cash=round(self.cash, 2),
            long_market_value=round(positions_value, 2),
            short_market_value=0.0,
        )

    def _position_view(self, holding: _Holding) -> SimPosition:
        mv = holding.shares * holding.last_price
        return SimPosition(
            symbol=holding.symbol,
            qty=float(holding.shares),
            avg_entry_price=holding.avg_entry_price,
            current_price=holding.last_price,
            market_value=mv,
            unrealized_pl=(holding.last_price - holding.avg_entry_price) * holding.shares,
            cost_basis=holding.shares * holding.avg_entry_price,
            stop_price=holding.stop_price,
            target_price=holding.target_price,
        )

    def get_all_positions(self) -> list[SimPosition]:
        return [self._position_view(h) for h in self.holdings.values()]

    def get_open_position(self, symbol: str) -> SimPosition:
        holding = self.holdings.get(symbol)
        if holding is None:
            raise Exception(f"position {symbol} does not exist")
        return self._position_view(holding)

    def get_portfolio_history(self, req=None) -> SimPortfolioHistory:
        days = None
        try:
            period = getattr(req, "period", None)
            if period:
                days = int(str(period).rstrip("Dd"))
        except (TypeError, ValueError):
            days = None
        curve = self.equity_curve[-days:] if days else self.equity_curve
        return SimPortfolioHistory(
            [row["date"] for row in curve],
            [row["equity"] for row in curve],
        )

    # ------------------------------------------------------------------
    # Clock/valuation
    # ------------------------------------------------------------------

    def set_date(self, date: datetime) -> None:
        """Advance to a replay date, processing financing before today's fills."""
        date = _naive(date)
        previous_date = self.current_date
        self.last_equity = self.equity
        # A debit carried from the previous valuation accrues over every
        # calendar day, including Saturday/Sunday and exchange holidays.
        if previous_date is not None:
            self._accrue_financing(date, (date.date() - previous_date.date()).days)
        self.current_date = date
        self._fill_pending_at_open(date)
        self._process_bracket_exits(date)
        self._mark_to_close(date)

    def _accrue_financing(self, date: datetime, calendar_days: int) -> float:
        if calendar_days <= 0 or self.debit <= 0:
            return 0.0
        debit_before = _money(self.debit)
        charge = _money(debit_before * self.financing_rate * calendar_days / 365.0)
        if charge:
            self.cash = _money(self.cash - charge)
            self.financing_total = _money(self.financing_total + charge)
        self.financing_ledger.append({
            "date": date,
            "calendar_days": calendar_days,
            "debit_before": debit_before,
            "rate": self.financing_rate,
            "charge": charge,
        })
        return charge

    def _mark_to_close(self, date: datetime) -> None:
        for holding in self.holdings.values():
            bar = self._bar_or_last(holding.symbol, date)
            if bar is not None and bar.get("close") is not None:
                holding.last_price = float(bar["close"])
        self._refresh_equity()
        self.equity_curve.append({
            "date": date,
            "equity": _money(self.equity),
            "cash": _money(self.cash),
            "debit": _money(self.debit),
            "buying_power": _money(self._buying_power()),
            "positions_value": _money(self._positions_value()),
            "open_positions": len(self.holdings),
            "realized_pnl_cumulative": _money(
                sum(h.realized_pnl for h in self.closed)
            ),
            "financing_cumulative": _money(self.financing_total),
        })

    # ------------------------------------------------------------------
    # Submission and cumulative reconciliation
    # ------------------------------------------------------------------

    @staticmethod
    def _side(req) -> str:
        value = getattr(req, "side", "")
        return str(getattr(value, "value", value)).split(".")[-1].lower()

    def submit_order(self, req) -> SimOrder:
        symbol = str(getattr(req, "symbol", ""))
        side = self._side(req)
        qty_raw = getattr(req, "qty", 0)
        try:
            qty = int(float(qty_raw))
        except (TypeError, ValueError):
            qty = 0
        client_id = getattr(req, "client_order_id", None)
        if client_id and client_id in self._client_order_ids:
            return self._as_sim_order(self.orders[self._client_order_ids[client_id]])

        limit = getattr(req, "limit_price", None)
        try:
            limit = float(limit) if limit is not None else None
        except (TypeError, ValueError):
            limit = None
        order_type = "limit" if limit and limit > 0 else "market"
        if side not in ("buy", "sell") or qty <= 0:
            return self._rejected_order(
                symbol, qty, side, order_type, client_id, "invalid_order"
            )

        # Reserve against current buying power at the limit/current mark.  A
        # sell is checked for ownership at fill time because it may be paired
        # with a same-day buy in a deliberately adversarial fixture.
        estimate = limit or self._reference_price(symbol)
        if side == "buy" and estimate > 0 and estimate * qty > self._buying_power() + 1e-9:
            return self._rejected_order(
                symbol, qty, side, order_type, client_id, "buying_power_exceeded"
            )

        order_id = str(uuid.uuid4())
        submitted_at = self.current_date or datetime.utcnow()
        stop = getattr(getattr(req, "stop_loss", None), "stop_price", None)
        target = getattr(getattr(req, "take_profit", None), "limit_price", None)
        oclass = getattr(req, "order_class", None)
        record = _OrderRecord(
            id=order_id,
            symbol=symbol,
            qty=qty,
            side=side,
            order_type=order_type,
            order_class=str(oclass).split(".")[-1].lower() if oclass else None,
            submitted_at=submitted_at,
            stop_price=float(stop) if stop is not None else None,
            limit_price=limit,
            client_order_id=str(client_id) if client_id else None,
        )
        if target is not None:
            # Keep the bracket target on the pending row; _OrderRecord only
            # needs the fields consumed by the live sync path.
            target = float(target)
            record.target_price = target
        self.orders[order_id] = record
        if client_id:
            self._client_order_ids[str(client_id)] = order_id
        self.pending.append(_PendingOrder(
            order_id=order_id,
            symbol=symbol,
            qty=qty,
            side=side,
            order_type=order_type,
            limit_price=limit,
            stop_price=record.stop_price,
            target_price=target,
            submitted_at=submitted_at,
        ))
        return self._as_sim_order(record)

    def _rejected_order(
        self, symbol, qty, side, order_type, client_id, reason
    ) -> SimOrder:
        order_id = str(uuid.uuid4())
        when = self.current_date or datetime.utcnow()
        record = _OrderRecord(
            id=order_id,
            symbol=symbol,
            qty=max(qty, 0),
            side=side,
            order_type=order_type,
            status="rejected",
            submitted_at=when,
            reject_reason=reason,
            client_order_id=str(client_id) if client_id else None,
        )
        self.orders[order_id] = record
        if client_id:
            self._client_order_ids[str(client_id)] = order_id
        return self._as_sim_order(record)

    @staticmethod
    def _as_sim_order(record: _OrderRecord) -> SimOrder:
        return SimOrder(
            id=record.id,
            status=record.status,
            symbol=record.symbol,
            qty=float(record.qty),
            side=record.side,
            client_order_id=record.client_order_id,
            filled_qty=float(record.filled_qty),
            filled_avg_price=float(record.filled_avg_price),
            filled_at=record.filled_at,
            created_at=record.created_at,
            limit_price=record.limit_price,
        )

    def get_order_by_id(self, order_id: str) -> _OrderRecord:
        record = self.orders.get(str(order_id))
        if record is None:
            raise _OrderNotFound(f"order {order_id} does not exist")
        return record

    def get_order_by_client_id(self, client_order_id: str) -> Optional[_OrderRecord]:
        order_id = self._client_order_ids.get(str(client_order_id))
        if order_id is None:
            for candidate in self.orders.values():
                if candidate.client_order_id == str(client_order_id):
                    order_id = candidate.id
                    break
        return self.orders.get(order_id) if order_id else None

    def cancel_order_by_id(self, order_id: str) -> None:
        record = self.get_order_by_id(order_id)
        if record.status in {"filled", "canceled", "cancelled", "rejected", "expired"}:
            return
        self.pending = [p for p in self.pending if p.order_id != record.id]
        record.status = "canceled"
        record.cancel_reason = "canceled_by_sync"

    def get_orders(self, req=None) -> list[_OrderRecord]:
        after = getattr(req, "after", None) if req is not None else None
        after = _naive(after) if isinstance(after, datetime) else None
        result = []
        for record in self.orders.values():
            if record.status in {"accepted", "partially_filled", "partial"}:
                continue
            if after and record.submitted_at and _naive(record.submitted_at) < after:
                continue
            result.append(record)
        return result

    def reconcile_order(
        self,
        order_id: str,
        cumulative_filled_qty: float,
        status: str = "accepted",
        filled_avg_price: Optional[float] = None,
        filled_at: Optional[datetime] = None,
    ) -> SimOrder:
        """Apply a cumulative broker report exactly once.

        This helper is useful for capability fixtures that exercise pending,
        partial, rejected, and out-of-order broker observations independently
        of OHLC replay.
        """
        record = self.get_order_by_id(order_id)
        try:
            cumulative = int(float(cumulative_filled_qty))
        except (TypeError, ValueError):
            cumulative = record.filled_qty
        cumulative = max(0, cumulative)
        if cumulative < record.filled_qty:
            # Do not regress cumulative truth; retain a visible degraded-like
            # status without inventing a fill.
            record.reject_reason = "decreasing_cumulative_fill"
            return self._as_sim_order(record)
        delta = cumulative - int(record.filled_qty)
        if delta:
            px = float(filled_avg_price or record.filled_avg_price or
                       self._reference_price(record.symbol) or 0)
            if px <= 0:
                record.reject_reason = "missing_fill_price"
                return self._as_sim_order(record)
            event_time = filled_at or self.current_date or datetime.now(timezone.utc)
            if event_time.tzinfo is None:
                event_time = event_time.replace(tzinfo=timezone.utc)
            self._apply_fill(record, delta, px, event_time)
        if status:
            normalized = str(getattr(status, "value", status)).split(".")[-1].lower()
            if normalized in {"rejected", "expired", "canceled", "cancelled"} and delta == 0:
                record.status = normalized
            elif normalized in {"filled", "reconciled"} and record.filled_qty >= record.qty:
                record.status = "filled"
            elif delta and record.filled_qty < record.qty:
                record.status = "partially_filled"
        return self._as_sim_order(record)

    # ------------------------------------------------------------------
    # Fill internals
    # ------------------------------------------------------------------

    def _bar_or_last(self, symbol: str, date: datetime) -> Optional[dict]:
        try:
            return self.get_bar(symbol, date)
        except Exception:
            return None

    def _reference_price(self, symbol: str) -> float:
        if self.current_date is not None:
            bar = self._bar_or_last(symbol, self.current_date)
            if bar and bar.get("close"):
                return float(bar["close"])
        holding = self.holdings.get(symbol)
        return holding.last_price if holding else 0.0

    def _limit_fill_price(self, pending: _PendingOrder, bar: dict) -> Optional[float]:
        low, high = float(bar["low"]), float(bar["high"])
        if low > high:
            return None
        if pending.limit_price is None:
            raw = float(bar["open"])
            if pending.side == "buy":
                return min(high, max(low, raw * (1 + self.slippage_pct)))
            return max(low, min(high, raw * (1 - self.slippage_pct)))
        limit = float(pending.limit_price)
        if pending.side == "buy":
            if low > limit:
                return None
            raw = float(bar["open"]) * (1 + self.slippage_pct)
            return min(high, limit, max(low, raw))
        if high < limit:
            return None
        raw = float(bar["open"]) * (1 - self.slippage_pct)
        return max(low, limit, min(high, raw))

    def _fill_pending_at_open(self, date: datetime) -> None:
        fill_time = _market_open_utc(date)
        remaining: list[_PendingOrder] = []
        for pending in self.pending:
            record = self.orders.get(pending.order_id)
            if record is None or record.status in {"canceled", "rejected", "expired", "filled"}:
                continue
            bar = self._bar_or_last(pending.symbol, date)
            if bar is None:
                remaining.append(pending)
                continue
            price = self._limit_fill_price(pending, bar)
            if price is None:
                # An unreachable limit stays pending.  A future bar may reach
                # it; this is materially different from a fabricated fill.
                remaining.append(pending)
                continue
            outstanding = max(0, pending.qty - int(record.filled_qty))
            fill_qty = outstanding
            if outstanding > 1 and self.partial_fill_ratio < 1.0:
                fill_qty = max(1, min(outstanding, int(math.floor(
                    outstanding * self.partial_fill_ratio
                ))))
            if fill_qty <= 0:
                remaining.append(pending)
                continue
            self._apply_fill(record, fill_qty, price, fill_time)
            if record.status != "filled":
                remaining.append(pending)
        self.pending = remaining

    def _apply_fill(self, record: _OrderRecord, quantity: int, price: float, date: datetime) -> int:
        quantity = int(quantity)
        if quantity <= 0:
            return 0
        price = float(price)
        if record.side == "buy":
            max_affordable = int(math.floor(
                max(0.0, self._buying_power()) / max(price, 0.01)
            ))
            quantity = min(quantity, max_affordable)
            if quantity <= 0:
                record.status = "rejected"
                record.reject_reason = "buying_power_exceeded"
                return 0
            cost = quantity * price + self.commission
            self.cash -= cost
            old = self.holdings.get(record.symbol)
            if old is None:
                self.holdings[record.symbol] = _Holding(
                    symbol=record.symbol,
                    shares=quantity,
                    avg_entry_price=price,
                    stop_price=record.stop_price,
                    target_price=record.target_price,
                    entry_date=date,
                    last_price=price,
                )
            else:
                total = old.shares + quantity
                old.avg_entry_price = (
                    old.avg_entry_price * old.shares + price * quantity
                ) / total
                old.shares = total
                old.last_price = price
                if record.stop_price is not None:
                    old.stop_price = record.stop_price
            self._record_fill(record, quantity, price, date)
            return quantity

        holding = self.holdings.get(record.symbol)
        if holding is None or holding.shares <= 0:
            record.status = "rejected"
            record.reject_reason = "no_position"
            return 0
        if quantity > holding.shares:
            quantity = holding.shares
            record.reject_reason = "oversell_clamped"
        proceeds = quantity * price - self.commission
        self.cash += proceeds  # first repays any negative cash debit
        holding.shares -= quantity
        holding.last_price = price
        record_pnl = (price - holding.avg_entry_price) * quantity - self.commission
        holding.realized_pnl += record_pnl
        if holding.shares == 0:
            holding.exit_date = date
            holding.exit_price = price
            holding.exit_reason = "liquidation"
            self.closed.append(holding)
            del self.holdings[record.symbol]
        self._record_fill(record, quantity, price, date)
        return quantity

    @staticmethod
    def _record_fill(record: _OrderRecord, quantity: int, price: float, date: datetime) -> None:
        prior = float(record.filled_qty)
        total = prior + quantity
        record.filled_avg_price = (
            ((record.filled_avg_price * prior) + price * quantity) / total
            if total else 0.0
        )
        record.filled_qty = total
        record.filled_at = date
        record.status = "filled" if total >= record.qty else "partially_filled"

    def _process_bracket_exits(self, date: datetime) -> None:
        for symbol in list(self.holdings):
            holding = self.holdings.get(symbol)
            if holding is None:
                continue
            bar = self._bar_or_last(symbol, date)
            if not bar:
                continue
            low, high = float(bar["low"]), float(bar["high"])
            stop_hit = holding.stop_price is not None and low <= holding.stop_price
            target_hit = holding.target_price is not None and high >= holding.target_price
            if not (stop_hit or target_hit):
                continue
            if stop_hit:
                price = max(low, float(holding.stop_price)) * (1 - self.slippage_pct)
                reason = "stop_loss"
            else:
                price = min(high, float(holding.target_price)) * (1 - self.slippage_pct)
                reason = "take_profit"
            self._close_holding(holding, price, date, reason)

    def _close_holding(self, holding: _Holding, price: float, date: datetime, reason: str) -> None:
        if holding.symbol not in self.holdings:
            return
        quantity = holding.shares
        self.cash += quantity * price - self.commission
        holding.exit_date = date
        holding.exit_price = price
        holding.exit_reason = reason
        holding.realized_pnl += (price - holding.avg_entry_price) * quantity - self.commission
        self.closed.append(holding)
        del self.holdings[holding.symbol]
        oid = str(uuid.uuid4())
        self.orders[oid] = _OrderRecord(
            id=oid,
            symbol=holding.symbol,
            qty=quantity,
            side="sell",
            order_type="stop" if reason == "stop_loss" else "limit",
            status="filled",
            submitted_at=date,
            created_at=date,
            filled_qty=quantity,
            filled_avg_price=price,
            filled_at=date,
            stop_price=holding.stop_price if reason == "stop_loss" else None,
            limit_price=holding.target_price if reason == "take_profit" else None,
        )

    # ------------------------------------------------------------------
    # Checkpoint and reporting
    # ------------------------------------------------------------------

    def force_close_all(self, date: datetime) -> None:
        for symbol in list(self.holdings):
            holding = self.holdings[symbol]
            bar = self._bar_or_last(symbol, date)
            close = float(bar["close"]) if bar and bar.get("close") else holding.last_price
            self._close_holding(holding, close * (1 - self.slippage_pct), _naive(date), "time_exit")
        self._refresh_equity()

    def state(self) -> dict:
        return {
            "current_date": self.current_date.isoformat() if self.current_date else None,
            "cash": self.cash,
            "equity": self.equity,
            "last_equity": self.last_equity,
            "holdings": [asdict(h) for h in self.holdings.values()],
            "closed_count": len(self.closed),
            "equity_curve": self.equity_curve,
            "orders": {oid: asdict(record) for oid, record in self.orders.items()},
            "pending": [asdict(order) for order in self.pending],
            "financing_total": self.financing_total,
            "financing_ledger": self.financing_ledger,
        }

    def load_state(self, state: dict) -> None:
        def coerce(value):
            if value is None or isinstance(value, datetime):
                return value
            return datetime.fromisoformat(value) if isinstance(value, str) else value

        self.current_date = coerce(state.get("current_date"))
        self.cash = float(state["cash"])
        self.equity = float(state["equity"])
        self.last_equity = float(state["last_equity"])
        self.holdings = {}
        for raw in state.get("holdings", []):
            raw = dict(raw)
            for key in ("entry_date", "exit_date"):
                raw[key] = coerce(raw.get(key))
            self.holdings[raw["symbol"]] = _Holding(**raw)
        self.orders = {}
        self._client_order_ids = {}
        for oid, raw in (state.get("orders") or {}).items():
            raw = dict(raw)
            for key in ("submitted_at", "created_at", "filled_at"):
                raw[key] = coerce(raw.get(key))
            record = _OrderRecord(**raw)
            self.orders[oid] = record
            if record.client_order_id:
                self._client_order_ids[record.client_order_id] = oid
        self.pending = []
        for raw in state.get("pending", []):
            raw = dict(raw)
            raw["submitted_at"] = coerce(raw.get("submitted_at"))
            self.pending.append(_PendingOrder(**raw))
        self.equity_curve = [
            {**row, "date": coerce(row.get("date"))}
            for row in state.get("equity_curve", [])
        ]
        self.financing_total = float(state.get("financing_total", 0.0))
        self.financing_ledger = [
            {**row, "date": coerce(row.get("date"))}
            for row in state.get("financing_ledger", [])
        ]

    def summary(self) -> dict:
        wins = [h.realized_pnl for h in self.closed if h.realized_pnl > 0]
        losses = [h.realized_pnl for h in self.closed if h.realized_pnl <= 0]
        realized = sum(h.realized_pnl for h in self.closed)
        return {
            "final_equity": _money(self.equity),
            "initial_equity": _money(self.initial_equity),
            "total_return_pct": round(
                (self.equity - self.initial_equity) / self.initial_equity * 100, 2
            ),
            "realized_pnl": _money(realized),
            "closed_trades": len(self.closed),
            "open_positions": len(self.holdings),
            "win_rate": round(len(wins) / len(self.closed), 4) if self.closed else 0.0,
            "avg_win": _money(sum(wins) / len(wins)) if wins else 0.0,
            "avg_loss": _money(sum(losses) / len(losses)) if losses else 0.0,
            "financing_total": _money(self.financing_total),
            "debit": _money(self.debit),
        }
