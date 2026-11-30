"""Consecutive-loss cooldown — Phase 2 circuit breaker (hsi multi-strategy plan).

Blocks new entries in a direction after repeated same-direction stop-outs.
Rule (2026-08-17 plan): 3 same-direction CLOSED losses within the trailing
5 trading days → block that direction for 48h from the last loss. Journaled
as a kind='skip' reason_code=COOLDOWN so the block's opportunity cost is
measurable per strategy_id.

Data-derived (no state file): reads CLOSED loss rows straight from the
journal, so it survives restarts and needs no persistence.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .logging_setup import get_logger

log = get_logger(__name__)

# Close actions that represent a managed exit (loss is pnl < 0).
_CLOSE_ACTIONS = (
    "CLOSE_STOP",
    "CLOSE_TAKE",
    "CLOSE_TRAIL",
    "CLOSE_GIVEBACK",
    "CLOSE_DTE_URGENCY",
    "CLOSE_TIME_EXIT",
    "CLOSE_REPRICED",
)


def _direction_of(r: dict) -> str | None:
    """Direction from the journal row, falling back to the option code.

    Monitor/close rows historically carried no `direction` field — the CALL/PUT
    letter lives in the option code at index 12 (HK.HSI{YYMMDD}{C|P}{strike}).
    """
    d = r.get("direction")
    if d in ("CALL", "PUT"):
        return d
    code = str(r.get("code", ""))
    if len(code) >= 13 and code.startswith("HK.HSI"):
        letter = code[12]
        return "CALL" if letter == "C" else "PUT" if letter == "P" else None
    return None


def _is_closed_loss(r: dict) -> bool:
    """A broker-confirmed CLOSED row with realized loss for this position."""
    if r.get("kind") != "monitor":
        return False
    if r.get("status") != "CLOSED":
        return False
    if r.get("action") not in _CLOSE_ACTIONS:
        return False
    pnl = r.get("realized_pnl_hkd")
    if pnl is None:
        return False
    return float(pnl) < 0


def cooldown_status(
    journal_dir: Path,
    strategy_id: str,
    direction: str,
    today: date | None = None,
    *,
    min_losses: int = 3,
    window_days: int = 5,
    block_hours: int = 48,
) -> tuple[bool, str]:
    """Return (blocked, detail) for `direction` under `strategy_id`.

    blocked=True when the trailing `window_days` trading days contain at least
    `min_losses` CLOSED same-direction losses. The block lasts `block_hours`
    from the most recent such loss.
    """
    today = today or date.today()
    if journal_dir is None or not journal_dir.exists():
        return False, ""

    loss_dates: set[date] = set()
    for path in sorted(journal_dir.glob("trades-*.jsonl")):
        for line in path.read_text().splitlines():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if r.get("strategy_id", "s1_control") != strategy_id:
                continue
            if _direction_of(r) != direction:
                continue
            if not _is_closed_loss(r):
                continue
            d = r.get("date")
            if d:
                try:
                    ld = date.fromisoformat(str(d))
                except ValueError:
                    continue
                if ld <= today:  # no look-ahead — future rows never count
                    loss_dates.add(ld)

    if len(loss_dates) < min_losses:
        return False, f"{len(loss_dates)} < {min_losses} same-dir losses in window"

    # Sort desc; check the min_losses-th most recent loss is inside the window.
    recent = sorted(loss_dates, reverse=True)
    third_most_recent = recent[min_losses - 1]
    window_start = today - timedelta(days=window_days)
    if third_most_recent < window_start:
        return False, (
            f"losses spread beyond {window_days}d window "
            f"(oldest in-run {third_most_recent})"
        )

    last_loss = recent[0]
    block_until = last_loss + timedelta(days=block_hours // 24)
    if today > block_until:
        return False, f"block expired {block_until.isoformat()}"

    return True, (
        f"{len(recent)} {direction} losses in {window_days}d window "
        f"(last {last_loss}, block until {block_until})"
    )


def reentry_cooldown_status(
    journal_dir: Path,
    strategy_id: str,
    direction: str,
    now_dt: datetime | None = None,
    *,
    hours: float = 4.0,
    today: date | None = None,
) -> tuple[bool, str]:
    """Return (blocked, detail) for re-entry cooldown in `direction` under `strategy_id`.

    blocked=True when the most recent closed trade for `direction` under `strategy_id`
    occurred less than `hours` ago (per architecture A3 exit-quality).
    """
    if hours <= 0:
        return False, "re-entry cooldown window 0h (disabled)"
    if journal_dir is None or not journal_dir.exists():
        return False, "journal_dir missing"
    now_dt = now_dt or datetime.now(timezone.utc)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=timezone.utc)

    most_recent_close_ts: datetime | None = None
    most_recent_code: str = ""

    for path in sorted(journal_dir.glob("trades-*.jsonl"), reverse=True):
        try:
            lines = path.read_text().splitlines()
        except OSError:
            continue
        for line in reversed(lines):
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if r.get("strategy_id", "s1_control") != strategy_id:
                continue
            if _direction_of(r) != direction:
                continue

            is_close = False
            if r.get("kind") == "monitor" and r.get("status") in ("CLOSED", "CLOSING"):
                is_close = True
            elif r.get("status") == "CLOSED":
                is_close = True
            elif r.get("action") in _CLOSE_ACTIONS:
                is_close = True

            if is_close:
                ts_str = r.get("ts")
                if ts_str:
                    try:
                        close_dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                        if close_dt.tzinfo is None:
                            close_dt = close_dt.replace(tzinfo=timezone.utc)
                        if most_recent_close_ts is None or close_dt > most_recent_close_ts:
                            most_recent_close_ts = close_dt
                            most_recent_code = str(r.get("code", ""))
                    except (ValueError, TypeError):
                        pass
        if most_recent_close_ts is not None:
            break

    if most_recent_close_ts is None:
        return False, f"no prior closes found for {direction}"

    elapsed = now_dt - most_recent_close_ts
    cooldown_delta = timedelta(hours=hours)

    if elapsed < cooldown_delta:
        remaining_mins = (cooldown_delta - elapsed).total_seconds() / 60.0
        return True, (
            f"re-entry cooldown active for {direction} ({most_recent_code}): "
            f"closed at {most_recent_close_ts.isoformat()}, "
            f"{remaining_mins:.0f}m remaining in {hours:.1f}h window"
        )

    return False, f"re-entry cooldown expired (closed {most_recent_close_ts.isoformat()}, elapsed {elapsed})"