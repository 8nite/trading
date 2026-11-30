"""
FundManager — Alerting Rules (Phase G2).

Rule-based alerts on the metrics + state. On threshold breach, write to
`alerts_log` collection AND push to Telegram via the standard notify CLI.

Built-in rules:

- VIX spike: VIX intraday jump > ALERT_VIX_SPIKE (default 20%)
- Drawdown warning: drawdown ≥ DRAWDOWN_WARN_PCT
- Drawdown halt: drawdown ≥ DRAWDOWN_HALT_PCT
- Manual kill: emitted immediately when /halt is called
- Black swan: emitted when black_swan_scan finds ≥ 2 keyword hits
- Consecutive zero-signal days: ALERT_ZERO_SIGNAL_DAYS (default 2)

Each rule has a debounce window so the same alert isn't fired repeatedly.
The debounce state is persisted in `alerts_log` (dedup on rule_name + last 24h).
"""

from __future__ import annotations

import os
import subprocess
from datetime import datetime, timedelta, timezone

from db.log_setup import get_logger, log_event, new_trace
from db.mongo import get_collection
from observability.metrics import (
    metric_set, metric_inc, get_registry,
)

log = get_logger(__name__)

# ── Config ──────────────────────────────────────────────────────────────

ALERT_VIX_SPIKE = float(os.environ.get("ALERT_VIX_SPIKE", "0.20"))
ALERT_ZERO_SIGNAL_DAYS = int(os.environ.get("ALERT_ZERO_SIGNAL_DAYS", "2"))
ALERT_DEBOUNCE_HOURS = int(os.environ.get("ALERT_DEBOUNCE_HOURS", "24"))
TELEGRAM_SCRIPT = os.path.expanduser(
    "~/.claude/skills/telegram-notify/scripts/send_telegram.py"
)

ALERTS_COLLECTION = "alerts_log"


# ── Telegram helper ────────────────────────────────────────────────────


def send_telegram(text: str) -> bool:
    """Push a message to Telegram via the standard notify CLI.

    Best-effort: failures are logged but don't raise.
    """
    try:
        result = subprocess.run(
            ["python3", TELEGRAM_SCRIPT, text],
            capture_output=True, text=True, timeout=15,
        )
        if result.returncode != 0:
            log.warning(f"alert telegram send failed: {result.stderr}")
            return False
        return True
    except Exception as exc:
        log.warning(f"alert telegram exception: {exc}")
        return False


# ── Debounce ───────────────────────────────────────────────────────────


def _recent_alert(rule_name: str, hours: int = ALERT_DEBOUNCE_HOURS) -> bool:
    """Return True if this rule fired within the last `hours` hours (debounce)."""
    try:
        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
        doc = get_collection(ALERTS_COLLECTION).find_one(
            {"rule": rule_name, "ts_dt": {"$gte": cutoff}},
            sort=[("ts_dt", -1)],
        )
        return doc is not None
    except Exception as exc:
        log.warning(f"_recent_alert check failed: {exc}")
        return False


def _record_alert(rule: str, severity: str, message: str, details: dict) -> None:
    """Persist the alert + push to Telegram."""
    now = datetime.now(timezone.utc)
    doc = {
        "rule": rule,
        "severity": severity,
        "message": message,
        "details": details,
        "ts": now.isoformat(),
        "ts_dt": now,
    }
    try:
        get_collection(ALERTS_COLLECTION).insert_one(doc)
    except Exception as exc:
        log.warning(f"_record_alert persist failed: {exc}")
    metric_inc("alerts_fired", labels={"rule": rule, "severity": severity})
    log_event(log, 30, "alert_fired", rule=rule, severity=severity, **details)
    # Push to Telegram
    emoji = "🔴" if severity == "critical" else "🟡" if severity == "warning" else "ℹ️"
    send_telegram(f"{emoji} <b>FundManager Alert: {rule}</b>\n\n{message}")


# ── Rule checkers ─────────────────────────────────────────────────────


def check_drawdown_alerts() -> list[str]:
    """Emit warn/halt/kill alerts based on current drawdown."""
    from risk.circuit_breakers import (
        compute_drawdown, DRAWDOWN_WARN_PCT, DRAWDOWN_HALT_PCT, DRAWDOWN_KILL_PCT,
    )
    dd = compute_drawdown()
    metric_set("drawdown_pct", dd)
    fired: list[str] = []
    if dd >= DRAWDOWN_KILL_PCT and not _recent_alert("drawdown_kill"):
        msg = (
            f"Drawdown <code>{dd:.2%}</code> ≥ kill threshold "
            f"<code>{DRAWDOWN_KILL_PCT:.0%}</code>.\n"
            f"Engine is in KILL state. Manual /resume required."
        )
        _record_alert("drawdown_kill", "critical", msg, {"drawdown": dd})
        fired.append("drawdown_kill")
    elif dd >= DRAWDOWN_HALT_PCT and not _recent_alert("drawdown_halt"):
        msg = (
            f"Drawdown <code>{dd:.2%}</code> ≥ halt threshold "
            f"<code>{DRAWDOWN_HALT_PCT:.0%}</code>.\n"
            f"New entries blocked. Exits allowed."
        )
        _record_alert("drawdown_halt", "warning", msg, {"drawdown": dd})
        fired.append("drawdown_halt")
    elif dd >= DRAWDOWN_WARN_PCT and not _recent_alert("drawdown_warn"):
        msg = (
            f"Drawdown <code>{dd:.2%}</code> ≥ warn threshold "
            f"<code>{DRAWDOWN_WARN_PCT:.0%}</code>.\n"
            f"New entries will be sized at 50%."
        )
        _record_alert("drawdown_warn", "info", msg, {"drawdown": dd})
        fired.append("drawdown_warn")
    return fired


def check_vix_alerts(prev_vix: float | None = None) -> list[str]:
    """Alert if VIX has spiked > ALERT_VIX_SPIKE from previous close.

    Pulls current VIX; compares to `prev_vix` if provided, else falls back
    to the last value recorded in `risk_snapshots` collection.
    """
    from risk.circuit_breakers import get_current_vix
    cur = get_current_vix()
    if cur is None:
        return []
    metric_set("vix", cur)
    if prev_vix is None:
        # Try to get yesterday's close
        try:
            doc = get_collection("risk_snapshots").find_one(
                {}, sort=[("timestamp", -1)]
            )
            prev_vix = doc.get("vix") if doc else None
        except Exception:
            prev_vix = None
    if prev_vix is None or prev_vix <= 0:
        return []
    pct_change = (cur - prev_vix) / prev_vix
    if abs(pct_change) < ALERT_VIX_SPIKE:
        return []
    fired: list[str] = []
    direction = "spike" if pct_change > 0 else "drop"
    if not _recent_alert(f"vix_{direction}"):
        msg = (
            f"VIX {direction} <code>{pct_change:+.1%}</code>: "
            f"<code>{prev_vix:.1f}</code> → <code>{cur:.1f}</code>\n"
            f"Threshold: <code>{ALERT_VIX_SPIKE:.0%}</code>."
        )
        severity = "warning" if direction == "spike" else "info"
        _record_alert(f"vix_{direction}", severity, msg,
                      {"prev": prev_vix, "cur": cur, "pct_change": pct_change})
        fired.append(f"vix_{direction}")
    return fired


def check_zero_signal_alerts() -> list[str]:
    """Alert if the last N daily signal passes produced 0 signals."""
    from db.mongo import get_collection
    from datetime import timedelta
    cutoff = datetime.now(timezone.utc) - timedelta(days=ALERT_ZERO_SIGNAL_DAYS + 1)
    try:
        # Look at run_logs (signal pass output)
        runs = list(get_collection("run_logs").find(
            {"ts": {"$gte": cutoff.isoformat()}}
        ).sort("ts", -1).limit(ALERT_ZERO_SIGNAL_DAYS))
        # If all of the last N runs had 0 signals placed
        zero_runs = [r for r in runs if (r.get("n_signals_placed") or 0) == 0]
        if len(zero_runs) >= ALERT_ZERO_SIGNAL_DAYS and not _recent_alert("zero_signals"):
            msg = (
                f"Last <b>{len(zero_runs)}</b> signal passes produced <b>0 orders</b>.\n"
                f"Check signal thresholds + market regime."
            )
            _record_alert("zero_signals", "warning", msg,
                          {"n_zero_runs": len(zero_runs), "window_days": ALERT_ZERO_SIGNAL_DAYS})
            return ["zero_signals"]
    except Exception as exc:
        log.warning(f"check_zero_signal_alerts failed: {exc}")
    return []


# ── Main entry ────────────────────────────────────────────────────────


def check_and_alert() -> list[str]:
    """Run all alert rules. Return list of fired alert names.

    Safe to call on every cron (debounced) and on every Telegram poll.
    """
    trace_id = new_trace("alert_check")
    fired: list[str] = []
    try:
        fired.extend(check_drawdown_alerts())
        fired.extend(check_vix_alerts())
        fired.extend(check_zero_signal_alerts())
    except Exception as exc:
        log.warning(f"check_and_alert exception: {exc}")
    if fired:
        log_event(log, 20, "alerts_fired", n=len(fired), rules=fired)
    return fired


# ── CLI ────────────────────────────────────────────────────────────────


if __name__ == "__main__":
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="FundManager alerts")
    parser.add_argument("--check", action="store_true", help="Run all alert rules")
    parser.add_argument("--history", type=int, default=10, help="Show last N alerts")
    args = parser.parse_args()

    if args.check:
        fired = check_and_alert()
        if fired:
            print(f"Fired: {fired}")
        else:
            print("No alerts fired.")
    elif args.history:
        from db.mongo import get_collection
        docs = list(get_collection(ALERTS_COLLECTION).find().sort("ts_dt", -1).limit(args.history))
        for d in docs:
            ts = d.get("ts", "?")
            print(f"  {ts}  [{d.get('severity'):8}] {d.get('rule')}: {d.get('message')[:120]}")
    else:
        parser.print_help()
        sys.exit(1)
