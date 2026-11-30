"""Paper-mirror-live shadow lane (resume-plan R2 follow-up).

Evaluates every paper TAKER intent against the Gate-5 live gates WITHOUT
side effects: no arm/confirm/send, no repo slot/cooldown writes, no telegram,
no keys. Accepted intents persist to ``engine_mirror_fills`` (durable,
survives restarts) so the offline ``scripts/mirror_live.py`` Gamma-settlement
pass and the read-only ``/api/engine/mirror/*`` endpoints share one source.

Dynamic gates (slot / cooldown / per-window cap / daily cap) are evaluated
against the mirror ledger itself — never against the live tables — so the
shadow lane stays tick-faithful to what live WOULD have done even while the
real pilot is halted or idle.

Kill modeling stays offline (seeded Monte Carlo in ``mirror_live.py``):
confirm-step friction leaves no ledger row, so an online kill draw would be
unverifiable. The mirror ledger records venue-reachable accepts; kills are
applied distributionally at analysis time. Correct by design.

Env: ``ENGINE_PAPER_MIRROR_LIVE=1`` enables recording (default off).
"""

from __future__ import annotations

import collections
import datetime
import threading
import time
from typing import Any, Dict, Tuple

#: Failure modes that would have consumed the slot/cooldown budget live.
#: Kept for the funnel readout; the shadow lane never writes live tables.
MIRROR_VERSION = 3


def mirror_version() -> int:
    from engine.config import config
    return 4 if bool(getattr(config, "ENGINE_LIVE_PARITY_MODE", False)) else MIRROR_VERSION


def mirror_scope() -> str:
    from engine.config import config
    if bool(getattr(config, "ENGINE_LIVE_PARITY_MODE", False)):
        return ("Unified parity (v4): TAKER BUY + inventory-clamped TRIM SELL "
                "exits; multi-window slots; MiroFish parity")
    return ("TAKER entries only; hold to official settlement; "
            "paper TRIM/MINT exits excluded; no online FOK-kill model")

_MIRROR_LOCK = threading.Lock()
_MIRROR_QUEUE: collections.deque = collections.deque(maxlen=2048)


def mirror_enabled() -> bool:
    """True when the shadow lane records (runtime-config aware)."""
    from engine.config import config
    return bool(config.ENGINE_PAPER_MIRROR_LIVE)


def _utc_day(ts: float) -> str:
    return datetime.datetime.fromtimestamp(
        ts, datetime.timezone.utc).strftime("%Y-%m-%d")


def _window_end(window_id: str):
    from engine.live_exec import window_end_ts
    return window_end_ts(window_id)


def mirror_evaluate(intent: Dict[str, Any], repo) -> Tuple[bool, str]:
    """Static + dynamic gate check against the MIRROR ledger.

    Returns (accept, reason). ``reason`` is "" on accept, else the first
    failing gate (same vocabulary as live ``auto_skip`` notes so the funnel
    reads identically). Never raises — callers treat exceptions as skip.
    """
    from engine.config import config
    from engine.live_exec import auto_static_gate
    try:
        ok, reason = auto_static_gate(intent)
        if not ok:
            return False, reason
        size = int(intent.get("size", 0))
        limit = int(intent.get("price_cents", 0))
        ts = float(intent.get("ts", 0.0) or time.time())
        wid = str(intent.get("window_id", ""))
        tid = str(intent.get("token_id", ""))
        side = str(intent.get("side", "BUY")).upper()
        kind = str(intent.get("kind", "TAKER")).upper()
        parity = bool(getattr(config, "ENGINE_LIVE_PARITY_MODE", False))
        if parity and kind == "TRIM" and side == "SELL":
            try:
                held = int(repo.mirror_held_shares(wid, tid))
            except Exception as exc:
                return False, f"mirror held unreadable: {exc}"
            if held < 5:
                return False, f"trim held {held} < 5"
            intent["size"] = min(size, held)
            return True, ""
        # Dynamic gates read the MIRROR ledger (never live tables) and fail
        # closed: an unreadable risk state must never become an accept.
        try:
            per_window = repo.mirror_window_count(wid)
        except Exception as exc:
            return False, f"mirror state unreadable: {exc}"
        if per_window >= int(config.ENGINE_LIVE_MAX_TAKER_PER_WINDOW):
            return False, f"window cap {wid}"
        try:
            if repo.mirror_slot_held(wid, ts):
                return False, f"slot held {wid}"
        except Exception as exc:
            return False, f"mirror slot unreadable: {exc}"
        # No online cooldown gate: live cooldowns fire only on venue
        # confirm/send failures (FOK-kills), which leave no ledger row and
        # are modeled distributionally offline (18.3% seeded MC in
        # mirror_live.py). An online kill draw would be unverifiable, so
        # the shadow lane records the no-kill path; analysis applies kills.
        try:
            day = _utc_day(ts)
            notion = float(repo.mirror_notional_day(day))
            cap = float(config.ENGINE_LIVE_DAILY_NOTIONAL_CAP_USD)
            if notion + limit * size / 100.0 > cap:
                return False, f"daily cap {notion:.2f}"
            daily_bets = int(getattr(config, "ENGINE_LIVE_MAX_DAILY_BETS", 0) or 0)
            if daily_bets > 0 and hasattr(repo, "mirror_bets_day"):
                if int(repo.mirror_bets_day(day)) >= daily_bets:
                    return False, f"daily bets cap {daily_bets}"
        except Exception as exc:
            return False, f"mirror daily cap unreadable: {exc}"
        if hasattr(repo, "mirror_window_open_usd"):
            try:
                win_cap = float(getattr(config, "ENGINE_LIVE_MAX_WINDOW_USD", 200.0))
                win_open = float(repo.mirror_window_open_usd(wid))
                if win_open + limit * size / 100.0 > win_cap + 1e-9:
                    return False, f"window usd cap {win_open:.2f}"
            except Exception as exc:
                return False, f"mirror window usd unreadable: {exc}"
        try:
            gross = float(repo.mirror_gross_open_usd(ts))
            gross_cap = float(config.ENGINE_LIVE_MAX_GROSS_USD)
            if gross + limit * size / 100.0 > gross_cap + 1e-9:
                return False, f"gross cap {gross:.2f}"
        except Exception as exc:
            return False, f"mirror gross unreadable: {exc}"
        return True, ""
    except Exception as exc:  # noqa: BLE001 — never break paper
        return False, f"error: {exc}"[:160]


def _mirror_entry(intent: Dict[str, Any], accept: bool,
                  reason: str) -> Dict[str, Any]:
    ts = float(intent.get("ts", 0.0) or time.time())
    limit = int(intent.get("price_cents", 0))
    avg_raw = intent.get("avg_fill_cents")
    avg_fill = float(avg_raw) if avg_raw is not None else float(limit)
    size = int(intent.get("size", 0))
    paper_raw = intent.get("paper_size")
    paper_size = int(paper_raw) if paper_raw is not None else size
    return {
        "window_id": str(intent.get("window_id", "")),
        "token_id": str(intent.get("token_id", "")),
        "side": str(intent.get("side", "")).upper(),
        "kind": str(intent.get("kind", "")).upper(),
        "limit_cents": limit,
        "avg_fill_cents": avg_fill,
        "size": size,
        "paper_size": paper_size,
        "status": "MIRROR_ACCEPT" if accept else "MIRROR_SKIP",
        "reason": "" if accept else str(reason)[:300],
        "ts": ts,
    }


def mirror_record(intent: Dict[str, Any], accept: bool, reason: str) -> None:
    """Persist one mirror verdict row. Never raises (shadow never breaks fills)."""
    try:
        from engine.config import config
        from engine import storage as _storage
        repo = _storage.EngineRepository(config.ENGINE_DB_PATH)
        repo.save_mirror_fill(_mirror_entry(intent, accept, reason))
    except Exception:
        pass


def mirror_submit(intent: Dict[str, Any]) -> bool:
    """Enqueue a mirror evaluation off the hot broker lock."""
    try:
        with _MIRROR_LOCK:
            _MIRROR_QUEUE.append(dict(intent))
        try:
            from engine.appwiring import get_runtime
            rt = get_runtime(create=False)
            writer = getattr(rt, "_writer", None) if rt is not None else None
            if writer is not None:
                writer.mark_dirty(ledger=False, windows=False, mirror=True)
        except Exception:
            pass
        return True
    except Exception:
        return False


def drain_mirror_queue(repo) -> int:
    """Evaluate and persist any queued mirror intents on the writer thread."""
    with _MIRROR_LOCK:
        if not _MIRROR_QUEUE:
            return 0
        batch = list(_MIRROR_QUEUE)
        _MIRROR_QUEUE.clear()
    processed = 0
    for intent in batch:
        try:
            accept, reason = mirror_evaluate(intent, repo)
            repo.save_mirror_fill(_mirror_entry(intent, accept, reason))
            processed += 1
        except Exception:
            continue
    return processed
