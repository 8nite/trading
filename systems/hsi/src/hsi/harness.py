"""Pinned-input & forced-scenario test harness for the HSI options lab.

Provides deterministic, offline replay and scenario testing for:
  1. Decision engine (`hsi.decision.decide`) with pinned signal snapshots and time series.
  2. Position monitor (`hsi.position_monitor.monitor_positions`) with synthetic positions,
     marks, time-of-day sessions, and multi-step lifecycle sequences.
  3. Cooldown logic (`hsi.cooldown.cooldown_status`).

Design Principles:
  - 100% Deterministic: same inputs -> byte-identical outputs.
  - Zero pollution: all runs write to scratch directories (e.g. data/state/_scratch/),
    never memory/trades/ or production data/state/.
  - Black-box execution: no live FutuOpenD, market data, or network calls required.
"""
from __future__ import annotations

import json
import math
import shutil
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from .cooldown import cooldown_status, reentry_cooldown_status
from .decision import Decision, decide
from .journal import (
    SKIP_CONVICTION,
    SKIP_COOLDOWN,
    SKIP_EVENT_BLOCK,
    SKIP_EXPIRY_CONC,
    SKIP_EXPIRY_SAFETY,
    SKIP_NO_EDGE,
    SKIP_NO_LIQUID,
    SKIP_TIME_WINDOW,
    get_combine_mode,
    get_combine_smoothing,
    get_last_decision_prob,
    get_strategy_id,
    get_variant,
    hkt_today,
    journal_decision,
    journal_skip,
)
from .position_monitor import PositionAction, monitor_positions
from .time_window import HKT


# ── Mock Futu Infrastructure ──────────────────────────────────────────

class MockQuoteContext:
    """Mock Futu OpenQuoteContext for offline quote snapshots."""

    def __init__(self, quotes_map: dict[str, dict[str, float]] | None = None):
        self.quotes_map: dict[str, dict[str, float]] = quotes_map or {}

    def get_market_snapshot(self, codes: list[str]) -> tuple[int, pd.DataFrame]:
        rows = []
        for c in codes:
            q = self.quotes_map.get(str(c), {})
            rows.append({
                "code": str(c),
                "bid_price": float(q.get("bid", 0.0)),
                "ask_price": float(q.get("ask", 0.0)),
                "last_price": float(q.get("last", q.get("bid", 0.0))),
            })
        df = pd.DataFrame(rows) if rows else pd.DataFrame(columns=["code", "bid_price", "ask_price", "last_price"])
        return 0, df


class MockTradeContext:
    """Mock Futu OpenSecTradeContext for offline order list and execution."""

    def __init__(self, pending_order_ids: list[str] | None = None):
        self.pending_order_ids: list[str] = pending_order_ids or []

    def order_list_query(self, trd_env: str = "SIMULATE", acc_id: int = 9080221) -> tuple[int, pd.DataFrame]:
        rows = [{"order_id": str(oid)} for oid in self.pending_order_ids]
        df = pd.DataFrame(rows) if rows else pd.DataFrame(columns=["order_id"])
        return 0, df


class MockFutuClient:
    """Offline, deterministic mock of FutuClient."""

    def __init__(
        self,
        positions_df: pd.DataFrame | None = None,
        quotes_map: dict[str, dict[str, float]] | None = None,
        pending_order_ids: list[str] | None = None,
        expiries: list[str] | None = None,
        chain_df: pd.DataFrame | None = None,
        trd_env: str = "SIMULATE",
        acc_id: int = 9080221,
    ):
        self._positions_df = positions_df if positions_df is not None else pd.DataFrame(columns=["code", "qty"])
        self._quotes_map = quotes_map or {}
        self.placed_orders: list[dict[str, Any]] = []
        self.cancelled_orders: list[str] = []
        self.trd_env = trd_env
        self._acc_id = acc_id
        self._expiries = expiries or ["2026-08-28", "2026-09-29"]
        self._chain_df = chain_df if chain_df is not None else pd.DataFrame()
        self._quote_ctx = MockQuoteContext(self._quotes_map)
        self._trade_ctx = MockTradeContext(pending_order_ids)
        self.closed = False

    def ping(self) -> bool:
        return True

    def close(self) -> None:
        self.closed = True

    def positions(self) -> pd.DataFrame:
        return self._positions_df.copy()

    def set_positions(self, positions_df: pd.DataFrame) -> None:
        self._positions_df = positions_df.copy()

    def set_quotes(self, quotes_map: dict[str, dict[str, float]]) -> None:
        self._quotes_map = quotes_map
        self._quote_ctx = MockQuoteContext(self._quotes_map)

    def hsi_option_expiries(self) -> list[str]:
        return list(self._expiries)

    def hsi_option_chain_with_greeks(self, start: str, end: str) -> pd.DataFrame:
        return self._chain_df.copy()

    def account_info(self) -> dict[str, Any]:
        return {"cash": 1_000_000.0, "total_assets": 1_000_000.0, "acc_id": self._acc_id}

    def place_limit_order(self, code: str, side: str, qty: int, price: float) -> dict[str, Any]:
        oid = f"MOCK_ORD_{len(self.placed_orders) + 1:04d}"
        order = {"order_id": oid, "code": code, "side": side, "qty": qty, "price": price, "status": "SUBMITTED"}
        self.placed_orders.append(order)
        return order

    def cancel_order(self, order_id: str, side: str = "SELL") -> None:
        self.cancelled_orders.append(str(order_id))


# ── Synthetic Data Structures ──────────────────────────────────────────

@dataclass
class SignalSnapshot:
    """Pinned signal inputs for the 10-factor decision engine."""
    model_prob: float = 0.50
    ta_overall: float | None = None
    vol_prob: float | None = None
    flow_prob: float | None = None
    news_sentiment: float | None = None
    intermarket_prob: float | None = None
    macro_prob: float | None = None
    fundamental_prob: float | None = None
    intraday_prob: float | None = None
    futures_prob: float | None = None
    trade_blocked: bool = False
    block_reason: str = ""
    size_multiplier: float = 1.0
    iv_percentile: float | None = None

    def as_decide_kwargs(self) -> dict[str, Any]:
        return {
            "model_prob": self.model_prob,
            "ta_overall": self.ta_overall,
            "vol_prob": self.vol_prob,
            "flow_prob": self.flow_prob,
            "news_sentiment": self.news_sentiment,
            "intermarket_prob": self.intermarket_prob,
            "macro_prob": self.macro_prob,
            "fundamental_prob": self.fundamental_prob,
            "intraday_prob": self.intraday_prob,
            "futures_prob": self.futures_prob,
            "trade_blocked": self.trade_blocked,
            "block_reason": self.block_reason,
            "size_multiplier": self.size_multiplier,
        }


@dataclass
class SyntheticPosition:
    """Synthetic open option position specification."""
    code: str
    qty: int = 1
    entry_cost: float = 100.0
    opened_at: str | None = None  # ISO timestamp
    expiry: str = "2026-09-29"
    strategy_id: str = "s1_control"
    direction: str = "CALL"
    variant: str = "v07x"


# ── Decision Scenario Runner ───────────────────────────────────────────

class DecisionScenarioRunner:
    """Replays the HSI decision engine against pinned inputs deterministically."""

    def __init__(self, default_journal_dir: Path | None = None):
        self.journal_dir = default_journal_dir

    def run_decision(
        self,
        snapshot: SignalSnapshot,
        *,
        cfg: dict | None = None,
        weights: dict[str, float] | None = None,
        call_threshold: float = 0.53,
        put_threshold: float = 0.47,
        model_cap: float = 0.65,
        combine_mode: str | None = None,
        smoothing_enabled: bool | None = None,
        smoothing_span: int | None = None,
        prev_prob: float | None = None,
        journal_dir: Path | None = None,
        variant: str = "v07x",
        strategy_id: str = "s1_control",
        today: date | None = None,
    ) -> tuple[Decision, dict[str, Any] | None]:
        """Execute decision engine and optionally journal to isolated scratch directory."""
        jdir = journal_dir or self.journal_dir
        t_date = today or hkt_today()

        kw = snapshot.as_decide_kwargs()
        if cfg:
            s_cfg = cfg.get("strategy", {})
            dec_cfg = cfg.get("decision", {})
            call_threshold = float(s_cfg.get("signal_threshold", call_threshold))
            put_threshold = float(1.0 - s_cfg.get("signal_threshold", 1.0 - put_threshold))
            weights = weights or dec_cfg.get("weights")
            model_cap = float(dec_cfg.get("model_cap", model_cap))
            c_cfg = s_cfg.get("combine", {}) or {}
            if combine_mode is None:
                combine_mode = str(c_cfg.get("mode", "weighted"))
            sm_cfg = c_cfg.get("smoothing", {}) or {}
            if smoothing_enabled is None:
                smoothing_enabled = bool(sm_cfg.get("enabled", False))
            if smoothing_span is None:
                smoothing_span = int(sm_cfg.get("span", 3))

        c_mode = combine_mode or "weighted"
        s_enabled = bool(smoothing_enabled) if smoothing_enabled is not None else False
        s_span = smoothing_span if smoothing_span is not None else 3

        if cfg:
            row_variant = get_variant(cfg)
        else:
            row_variant = "v07y" if (c_mode == "relative" or s_enabled) else variant

        if prev_prob is None and s_enabled and jdir is not None:
            prev_prob = get_last_decision_prob(jdir, strategy_id=strategy_id, today=t_date)

        decision = decide(
            **kw,
            weights=weights,
            call_threshold=call_threshold,
            put_threshold=put_threshold,
            model_cap=model_cap,
            combine_mode=c_mode,
            smoothing_enabled=s_enabled,
            smoothing_span=s_span,
            prev_prob=prev_prob,
        )

        journal_row = None
        if jdir is not None:
            jdir.mkdir(parents=True, exist_ok=True)
            journal_decision(
                jdir,
                variant=row_variant,
                strategy_id=strategy_id,
                decision=decision,
                combine_mode=c_mode,
                smoothing_enabled=s_enabled,
                smoothing_span=s_span,
                iv_percentile=snapshot.iv_percentile,
                today=t_date,
            )
            # Read back the written row
            log_path = jdir / f"trades-{t_date.isoformat()}.jsonl"
            if log_path.exists():
                lines = log_path.read_text().splitlines()
                if lines:
                    journal_row = json.loads(lines[-1])

        return decision, journal_row

    def run_series(
        self,
        snapshots: list[SignalSnapshot | float],
        *,
        cfg: dict | None = None,
        weights: dict[str, float] | None = None,
        call_threshold: float = 0.53,
        put_threshold: float = 0.47,
        model_cap: float = 0.65,
        combine_mode: str | None = None,
        smoothing_enabled: bool | None = None,
        smoothing_span: int | None = None,
        journal_dir: Path | None = None,
        variant: str = "v07x",
        strategy_id: str = "s1_control",
        start_date: date | None = None,
    ) -> dict[str, Any]:
        """Replay a sequence of inputs and measure decision trajectory + flip counts."""
        cur_date = start_date or hkt_today()
        decisions: list[Decision] = []
        final_probs: list[float] = []
        directions: list[str] = []
        last_prob: float | None = None

        for i, item in enumerate(snapshots):
            d_today = cur_date + timedelta(days=i)
            if isinstance(item, (int, float)):
                snap = SignalSnapshot(model_prob=float(item))
            else:
                snap = item
            dec, _ = self.run_decision(
                snap,
                cfg=cfg,
                weights=weights,
                call_threshold=call_threshold,
                put_threshold=put_threshold,
                model_cap=model_cap,
                combine_mode=combine_mode,
                smoothing_enabled=smoothing_enabled,
                smoothing_span=smoothing_span,
                prev_prob=last_prob,
                journal_dir=journal_dir,
                variant=variant,
                strategy_id=strategy_id,
                today=d_today,
            )
            decisions.append(dec)
            final_probs.append(dec.final_prob)
            directions.append(dec.direction)
            last_prob = dec.final_prob

        # Count direction transitions (flips)
        flips = 0
        for i in range(1, len(directions)):
            if directions[i] != directions[i - 1]:
                flips += 1

        return {
            "decisions": decisions,
            "final_probs": final_probs,
            "directions": directions,
            "flip_count": flips,
            "mean_prob": float(sum(final_probs) / len(final_probs)) if final_probs else 0.5,
        }


# ── Monitor Scenario Runner ────────────────────────────────────────────

class MonitorScenarioRunner:
    """Replays position monitor close-decision paths against synthetic held positions & marks."""

    def __init__(self, scratch_dir: Path | None = None):
        self.scratch_dir = scratch_dir or Path(tempfile.mkdtemp(prefix="hsi_monitor_scratch_"))
        self.journal_dir = self.scratch_dir / "trades"
        self.state_dir = self.scratch_dir / "state"
        self.journal_dir.mkdir(parents=True, exist_ok=True)
        self.state_dir.mkdir(parents=True, exist_ok=True)

    def cleanup(self) -> None:
        """Remove scratch test directory."""
        if self.scratch_dir.exists():
            shutil.rmtree(self.scratch_dir, ignore_errors=True)

    def seed_journal_position(self, pos: SyntheticPosition, today: date | None = None) -> None:
        """Seed a SUBMITTED entry row in the scratch journal so position_monitor detects entry_cost."""
        t_date = today or date(2026, 8, 21)
        log_path = self.journal_dir / f"trades-{t_date.isoformat()}.jsonl"
        opened_ts = pos.opened_at or f"{t_date.isoformat()}T02:00:00+00:00"
        row = {
            "date": t_date.isoformat(),
            "ts": opened_ts,
            "kind": "trade",
            "variant": pos.variant,
            "strategy_id": pos.strategy_id,
            "status": "SUBMITTED",
            "action": "BUY",
            "code": pos.code,
            "qty": pos.qty,
            "ask": pos.entry_cost,
            "mid": pos.entry_cost,
            "est_cost_hkd": pos.entry_cost * pos.qty,
            "expiry": pos.expiry,
            "direction": pos.direction,
        }
        with log_path.open("a") as f:
            f.write(json.dumps(row) + "\n")

    def run_monitor_cycle(
        self,
        positions: list[SyntheticPosition],
        quotes: dict[str, dict[str, float]],
        *,
        cfg: dict | None = None,
        now_hkt: datetime | None = None,
        today: date | None = None,
        dry_run: bool = False,
        pending_orders: list[str] | None = None,
    ) -> list[PositionAction]:
        """Execute a single monitor cycle with synthetic positions and quotes."""
        t_date = today or (now_hkt.date() if now_hkt else hkt_today())

        # Seed open positions into scratch journal if missing
        for p in positions:
            self.seed_journal_position(p, today=t_date)

        # Build Mock Client
        pos_rows = [{"code": p.code, "qty": p.qty} for p in positions]
        pos_df = pd.DataFrame(pos_rows) if pos_rows else pd.DataFrame(columns=["code", "qty"])
        client = MockFutuClient(
            positions_df=pos_df,
            quotes_map=quotes,
            pending_order_ids=pending_orders,
        )

        actions = monitor_positions(
            client=client,  # type: ignore
            journal_dir=self.journal_dir,
            state_dir=self.state_dir,
            cfg=cfg,
            dry_run=dry_run,
            now_hkt=now_hkt,
            today=t_date,
        )
        return actions

    def run_monitor_sequence(
        self,
        position: SyntheticPosition,
        quote_steps: list[dict[str, Any]],
        *,
        cfg: dict | None = None,
        today: date | None = None,
        dry_run: bool = False,
    ) -> list[dict[str, Any]]:
        """Replay a multi-step time sequence for a position and track action evolution.

        Each item in `quote_steps` can define:
          - `bid`: float (required)
          - `ask`: float (optional, defaults to bid * 1.05)
          - `last`: float (optional, defaults to bid)
          - `now_hkt`: datetime (optional, advanced per step)
          - `step_name`: str (label for observation)
        """
        t_date = today or hkt_today()
        self.seed_journal_position(position, today=t_date)
        step_results = []

        base_time = datetime(t_date.year, t_date.month, t_date.day, 10, 0, tzinfo=HKT)

        for i, step in enumerate(quote_steps):
            bid = float(step["bid"])
            ask = float(step.get("ask", bid * 1.02 if bid > 0 else 0))
            last = float(step.get("last", bid))
            step_now = step.get("now_hkt", base_time + timedelta(minutes=i * 15))
            step_name = step.get("step_name", f"step_{i + 1}")

            quotes = {position.code: {"bid": bid, "ask": ask, "last": last}}
            actions = self.run_monitor_cycle(
                positions=[position],
                quotes=quotes,
                cfg=cfg,
                now_hkt=step_now,
                today=t_date,
                dry_run=dry_run,
            )
            act = actions[0] if actions else None

            # Load sidecar state
            safe_code = position.code.replace(".", "_").replace("/", "_")
            state_file = self.state_dir / f"{safe_code}.json"
            state_content = json.loads(state_file.read_text()) if state_file.exists() else {}

            step_results.append({
                "step": i + 1,
                "name": step_name,
                "now_hkt": step_now.isoformat(),
                "bid": bid,
                "pnl_pct": act.pnl_pct if act else 0.0,
                "action": act.action if act else "HOLD",
                "reason": act.reason if act else "",
                "reason_code": act.reason_code if act else "HOLD",
                "high_water": state_content.get("high_water"),
                "peak_price": state_content.get("peak_price"),
                "peak_pnl_pct": state_content.get("peak_pnl_pct"),
                "giveback_armed": state_content.get("giveback_armed", False),
                "trail_armed": state_content.get("trail_armed", False),
            })

        return step_results


# ── Built-in Canned Scenarios ──────────────────────────────────────────

def scenario_conflicted_signals(
    runner: DecisionScenarioRunner | None = None,
    cfg: dict | None = None,
    combine_mode: str | None = None,
    journal_dir: Path | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """Scenario: Conflicting signals (strong model/ta up vs strong macro/futures/fundamental down)."""
    runner = runner or DecisionScenarioRunner()
    t_date = today or date(2026, 8, 21)
    snapshot = SignalSnapshot(
        model_prob=0.85,
        ta_overall=0.85,
        vol_prob=0.80,
        flow_prob=0.80,
        intraday_prob=0.80,
        futures_prob=0.80,
        macro_prob=0.15,
        fundamental_prob=0.15,
        news_sentiment=0.0,
        intermarket_prob=0.50,
    )
    dec, row = runner.run_decision(
        snapshot,
        cfg=cfg,
        combine_mode=combine_mode,
        journal_dir=journal_dir,
        today=t_date,
    )
    # Exclude variable microsecond wall-clock ts if row exists for determinism checks
    clean_row = dict(row) if row else None
    if clean_row and "ts" in clean_row:
        clean_row["ts"] = f"{t_date.isoformat()}T01:30:00+00:00"
    return {
        "scenario": "conflicted_signals",
        "raw_prob": getattr(dec, "raw_prob", dec.final_prob),
        "final_prob": dec.final_prob,
        "direction": dec.direction,
        "confidence": dec.confidence,
        "combine_mode": getattr(dec, "combine_mode", "weighted"),
        "agreement": dec.agreement,
        "signals": {
            "model": dec.model_prob,
            "ta": dec.ta_prob,
            "macro": dec.macro_prob,
            "fundamental": dec.fundamental_prob,
            "futures": dec.futures_prob,
        },
        "row": clean_row,
    }


def scenario_oscillating_series(
    runner: DecisionScenarioRunner | None = None,
    cfg: dict | None = None,
    combine_mode: str | None = None,
    smoothing_enabled: bool | None = None,
    smoothing_span: int | None = None,
    journal_dir: Path | None = None,
    start_date: date | None = None,
) -> dict[str, Any]:
    """Scenario: Oscillating series crossing 0.53/0.47 threshold bands repeatedly."""
    runner = runner or DecisionScenarioRunner()
    series = [0.54, 0.46, 0.55, 0.45, 0.54, 0.46, 0.53, 0.47, 0.54, 0.46]
    res = runner.run_series(
        series,
        cfg=cfg,
        combine_mode=combine_mode,
        smoothing_enabled=smoothing_enabled,
        smoothing_span=smoothing_span,
        journal_dir=journal_dir,
        start_date=start_date or date(2026, 8, 21),
    )
    res["scenario"] = "oscillating_series"
    return res


def scenario_min_hold_throttle(
    runner: MonitorScenarioRunner | None = None,
    cfg: dict | None = None,
) -> dict[str, Any]:
    """Scenario: Position aged < 90 min evaluated for min-hold block vs bypass exits."""
    own_runner = runner is None
    m_runner = runner or MonitorScenarioRunner()
    test_cfg = dict(cfg or {})
    strat = dict(test_cfg.get("strategy", {}))
    strat["stops_by_dte"] = [
        {"dte_max": 999, "stop_loss_pct": 0.01, "take_profit_pct": 0.01, "trail_activate_pct": 0.25, "trail_pct": 0.20}
    ]
    test_cfg["strategy"] = strat
    test_cfg["exit_quality"] = {
        "enabled": True,
        "min_hold_minutes": 90.0,
        "bypass_loss_pct": -0.03,
        "bypass_gain_pct": 0.08,
        "noise_band": {"enabled": False},
        "giveback": {"enabled": False},
    }
    try:
        t_now = datetime(2026, 8, 21, 10, 0, tzinfo=HKT)
        opened_ts = (t_now - timedelta(minutes=30)).astimezone(timezone.utc).isoformat()

        pos = SyntheticPosition(
            code="HK.HSI260929C26000000",
            entry_cost=100.0,
            opened_at=opened_ts,
            expiry="2026-09-29",
            direction="CALL",
        )

        # (a) Neutral P&L (+1%) inside min-hold window -> wants CLOSE_TAKE (+1% >= 1%), but min-hold suppresses it
        act_a = m_runner.run_monitor_cycle([pos], {pos.code: {"bid": 101.0, "ask": 102.0}}, cfg=test_cfg, now_hkt=t_now)
        # (b) Loss bypass (-4% on premium, <= -3% bypass threshold and <= -1% stop)
        act_b = m_runner.run_monitor_cycle([pos], {pos.code: {"bid": 96.0, "ask": 97.0}}, cfg=test_cfg, now_hkt=t_now)
        # (c) Gain bypass (+9% on premium, >= +8% bypass threshold and >= +1% take)
        act_c = m_runner.run_monitor_cycle([pos], {pos.code: {"bid": 109.0, "ask": 110.0}}, cfg=test_cfg, now_hkt=t_now)

        return {
            "scenario": "min_hold_throttle",
            "neutral_action": act_a[0].action if act_a else "HOLD",
            "neutral_reason": act_a[0].reason if act_a else "",
            "neutral_reason_code": act_a[0].reason_code if act_a else "",
            "loss_bypass_action": act_b[0].action if act_b else "HOLD",
            "loss_bypass_reason_code": act_b[0].reason_code if act_b else "",
            "loss_bypass_pnl": act_b[0].pnl_pct if act_b else 0.0,
            "gain_bypass_action": act_c[0].action if act_c else "HOLD",
            "gain_bypass_reason_code": act_c[0].reason_code if act_c else "",
            "gain_bypass_pnl": act_c[0].pnl_pct if act_c else 0.0,
        }
    finally:
        if own_runner:
            m_runner.cleanup()


def scenario_noise_band(
    runner: MonitorScenarioRunner | None = None,
    cfg: dict | None = None,
) -> dict[str, Any]:
    """Scenario: Evaluates price move within noise-band vs significant breach."""
    own_runner = runner is None
    m_runner = runner or MonitorScenarioRunner()
    test_cfg = dict(cfg or {})
    strat = dict(test_cfg.get("strategy", {}))
    strat["stops_by_dte"] = [
        {"dte_max": 999, "stop_loss_pct": 0.005, "take_profit_pct": 1.50, "trail_activate_pct": 0.25, "trail_pct": 0.20}
    ]
    test_cfg["strategy"] = strat
    test_cfg["exit_quality"] = {
        "enabled": True,
        "min_hold_minutes": 0.0,
        "bypass_loss_pct": -0.03,
        "bypass_gain_pct": 0.08,
        "noise_band": {
            "enabled": True,
            "min_pct": -0.02,
            "max_pct": 0.03,
            "max_hold_hours": 3.0,
        },
        "giveback": {"enabled": False},
    }
    try:
        t_now = datetime(2026, 8, 21, 10, 30, tzinfo=HKT)
        opened_ts = (t_now - timedelta(hours=2)).astimezone(timezone.utc).isoformat()

        pos = SyntheticPosition(
            code="HK.HSI260929C26000000",
            entry_cost=100.0,
            opened_at=opened_ts,
            expiry="2026-09-29",
            direction="CALL",
        )

        # (a) Small price wiggle (-0.5% move, inside noise band [-2%, +3%], held 2h < 3h)
        act_a = m_runner.run_monitor_cycle([pos], {pos.code: {"bid": 99.5, "ask": 100.5}}, cfg=test_cfg, now_hkt=t_now)
        # (b) Large movement hitting stop (-50%, outside noise band)
        act_b = m_runner.run_monitor_cycle([pos], {pos.code: {"bid": 50.0, "ask": 51.0}}, cfg=test_cfg, now_hkt=t_now)

        return {
            "scenario": "noise_band",
            "in_band_action": act_a[0].action if act_a else "HOLD",
            "in_band_reason": act_a[0].reason if act_a else "",
            "in_band_reason_code": act_a[0].reason_code if act_a else "",
            "out_of_band_action": act_b[0].action if act_b else "HOLD",
            "out_of_band_reason": act_b[0].reason if act_b else "",
            "out_of_band_reason_code": act_b[0].reason_code if act_b else "",
        }
    finally:
        if own_runner:
            m_runner.cleanup()


def scenario_giveback_close(
    runner: MonitorScenarioRunner | None = None,
    cfg: dict | None = None,
) -> dict[str, Any]:
    """Scenario: Peak profit tracking & giveback close (arm >= +5%, giveback >= 40%)."""
    own_runner = runner is None
    m_runner = runner or MonitorScenarioRunner()
    test_cfg = dict(cfg or {})
    strat = dict(test_cfg.get("strategy", {}))
    strat["stops_by_dte"] = [
        {"dte_max": 999, "stop_loss_pct": 0.50, "take_profit_pct": 1.50, "trail_activate_pct": 0.99, "trail_pct": 0.50}
    ]
    test_cfg["strategy"] = strat
    test_cfg["exit_quality"] = {
        "enabled": True,
        "min_hold_minutes": 0.0,
        "bypass_loss_pct": -0.03,
        "bypass_gain_pct": 0.08,
        "noise_band": {"enabled": False},
        "giveback": {
            "enabled": True,
            "arm_threshold_pct": 0.05,
            "giveback_pct": 0.40,
        },
    }
    try:
        t_date = date(2026, 8, 21)

        # Case (a): Peak +3% (unarmed < 5%), pullback 50% (100 -> 103 -> 101.5) -> HOLD
        pos_a = SyntheticPosition(code="HK.HSI260929C_A", entry_cost=100.0, expiry="2026-09-29", direction="CALL")
        seq_a = m_runner.run_monitor_sequence(
            pos_a,
            [
                {"bid": 103.0, "step_name": "peak_3pct"},
                {"bid": 101.5, "step_name": "pullback_50pct"},
            ],
            cfg=test_cfg,
            today=t_date,
        )

        # Case (b): Peak +6% (armed >= 5%), pullback 45% to 103.3 -> CLOSE_GIVEBACK
        pos_b = SyntheticPosition(code="HK.HSI260929C_B", entry_cost=100.0, expiry="2026-09-29", direction="CALL")
        seq_b = m_runner.run_monitor_sequence(
            pos_b,
            [
                {"bid": 106.0, "step_name": "peak_6pct"},
                {"bid": 103.3, "step_name": "pullback_45pct_giveback"},
            ],
            cfg=test_cfg,
            today=t_date,
        )

        # Case (c): Peak +6% (armed >= 5%), pullback 30% to 104.2 -> HOLD
        pos_c = SyntheticPosition(code="HK.HSI260929C_C", entry_cost=100.0, expiry="2026-09-29", direction="CALL")
        seq_c = m_runner.run_monitor_sequence(
            pos_c,
            [
                {"bid": 106.0, "step_name": "peak_6pct"},
                {"bid": 104.2, "step_name": "pullback_30pct_holding"},
            ],
            cfg=test_cfg,
            today=t_date,
        )

        return {
            "scenario": "giveback_close",
            "case_a_unarmed": seq_a[-1],
            "case_b_armed_giveback": seq_b[-1],
            "case_c_armed_holding": seq_c[-1],
        }
    finally:
        if own_runner:
            m_runner.cleanup()


def scenario_reentry_cooldown(
    scratch_dir: Path | None = None,
) -> dict[str, Any]:
    """Scenario: Re-entry cooldown verification across directions."""
    s_dir = scratch_dir or Path(tempfile.mkdtemp(prefix="hsi_reentry_"))
    try:
        jdir = s_dir / "trades"
        jdir.mkdir(parents=True, exist_ok=True)
        today = date(2026, 8, 21)
        now_dt = datetime(2026, 8, 21, 11, 0, tzinfo=timezone.utc)

        # 1. Seed 3 consecutive daily CALL losses for legacy loss streak
        for i in range(1, 4):
            loss_date = today - timedelta(days=i)
            row = {
                "date": loss_date.isoformat(),
                "ts": f"{loss_date.isoformat()}T02:00:00+00:00",
                "kind": "monitor",
                "variant": "v07x",
                "strategy_id": "s1_control",
                "status": "CLOSED",
                "action": "CLOSE_STOP",
                "code": f"HK.HSI260828C2600000{i}",
                "direction": "CALL",
                "qty": 1,
                "entry_cost": 100.0,
                "current_bid": 50.0,
                "pnl_pct": -0.50,
                "realized_pnl_hkd": -50.0,
                "order_id": f"ORD_LOSS_{i}",
            }
            log_path = jdir / f"trades-{loss_date.isoformat()}.jsonl"
            with log_path.open("a") as f:
                f.write(json.dumps(row) + "\n")

        # 2. Seed a recent CALL close 1 hour ago for 4h re-entry cooldown
        close_row = {
            "date": today.isoformat(),
            "ts": (now_dt - timedelta(hours=1)).isoformat(),
            "kind": "monitor",
            "variant": "v07x",
            "strategy_id": "s1_control",
            "status": "CLOSED",
            "action": "CLOSE_GIVEBACK",
            "code": "HK.HSI260828C26000099",
            "direction": "CALL",
            "qty": 1,
            "entry_cost": 100.0,
            "current_bid": 103.3,
            "pnl_pct": 0.033,
            "realized_pnl_hkd": 3.3,
            "order_id": "ORD_CLOSE_GB",
        }
        today_log = jdir / f"trades-{today.isoformat()}.jsonl"
        with today_log.open("a") as f:
            f.write(json.dumps(close_row) + "\n")

        # Check legacy loss streak cooldown
        loss_streak_call_blocked, loss_streak_call_detail = cooldown_status(jdir, "s1_control", "CALL", today=today)
        loss_streak_put_blocked, loss_streak_put_detail = cooldown_status(jdir, "s1_control", "PUT", today=today)

        # Check 4h re-entry cooldown (1 hour after close -> blocked)
        reentry_call_blocked, reentry_call_detail = reentry_cooldown_status(
            jdir, "s1_control", "CALL", hours=4.0, now_dt=now_dt, today=today
        )
        # Check opposite direction PUT (not blocked)
        reentry_put_blocked, reentry_put_detail = reentry_cooldown_status(
            jdir, "s1_control", "PUT", hours=4.0, now_dt=now_dt, today=today
        )
        # Check 5 hours after close -> unblocked
        later_dt = now_dt + timedelta(hours=4.5)
        reentry_call_later_blocked, _ = reentry_cooldown_status(
            jdir, "s1_control", "CALL", hours=4.0, now_dt=later_dt, today=today
        )

        return {
            "scenario": "reentry_cooldown",
            "call_blocked": loss_streak_call_blocked or reentry_call_blocked,
            "call_detail": f"{loss_streak_call_detail}; {reentry_call_detail}",
            "put_blocked": loss_streak_put_blocked or reentry_put_blocked,
            "put_detail": f"{loss_streak_put_detail}; {reentry_put_detail}",
            "loss_streak_call_blocked": loss_streak_call_blocked,
            "reentry_call_blocked": reentry_call_blocked,
            "reentry_put_blocked": reentry_put_blocked,
            "reentry_call_later_blocked": reentry_call_later_blocked,
        }
    finally:
        if scratch_dir is None:
            shutil.rmtree(s_dir, ignore_errors=True)


def scenario_degenerate_guard(
    runner: DecisionScenarioRunner | None = None,
    cfg: dict | None = None,
    combine_mode: str | None = None,
    journal_dir: Path | None = None,
) -> dict[str, Any]:
    """Scenario: Guards against degenerate inputs (neutral, None signals, zero probabilities)."""
    runner = runner or DecisionScenarioRunner()
    snap_neutral = SignalSnapshot(
        model_prob=0.50,
        ta_overall=None,
        vol_prob=None,
        flow_prob=None,
        news_sentiment=None,
        intermarket_prob=None,
        macro_prob=None,
        fundamental_prob=None,
        intraday_prob=None,
        futures_prob=None,
    )
    dec, row = runner.run_decision(
        snap_neutral,
        cfg=cfg,
        combine_mode=combine_mode,
        journal_dir=journal_dir,
    )
    clean_row = dict(row) if row else None
    if clean_row and "ts" in clean_row:
        clean_row["ts"] = "2026-08-21T01:30:00+00:00"
    return {
        "scenario": "degenerate_guard",
        "final_prob": dec.final_prob,
        "direction": dec.direction,
        "agreement": dec.agreement,
        "is_nan": math.isnan(dec.final_prob),
        "row": clean_row,
    }


def scenario_s1_invariance(
    scratch_dir: Path | None = None,
) -> dict[str, Any]:
    """Scenario: Verifies s1 pinned input determinism and production state isolation."""
    s_dir = scratch_dir or Path(tempfile.mkdtemp(prefix="hsi_s1_inv_"))
    try:
        jdir = s_dir / "trades"
        runner = DecisionScenarioRunner(default_journal_dir=jdir)
        snap = SignalSnapshot(
            model_prob=0.62,
            ta_overall=0.40,
            vol_prob=0.51,
            flow_prob=0.55,
            macro_prob=0.58,
            futures_prob=0.60,
        )
        dec1, row1 = runner.run_decision(snap, strategy_id="s1_control", today=date(2026, 8, 21))
        # Simulate sleeve runs
        dec_s4, _ = runner.run_decision(snap, strategy_id="s4_ivsell", today=date(2026, 8, 21))
        dec_s2, _ = runner.run_decision(snap, strategy_id="s2_spread", today=date(2026, 8, 21))
        # Rerun s1
        dec2, row2 = runner.run_decision(snap, strategy_id="s1_control", today=date(2026, 8, 21))

        identical = (
            dec1.final_prob == dec2.final_prob
            and dec1.direction == dec2.direction
            and dec1.confidence == dec2.confidence
        )
        return {
            "scenario": "s1_invariance",
            "identical": identical,
            "final_prob_1": dec1.final_prob,
            "final_prob_2": dec2.final_prob,
            "direction": dec1.direction,
        }
    finally:
        if scratch_dir is None:
            shutil.rmtree(s_dir, ignore_errors=True)
