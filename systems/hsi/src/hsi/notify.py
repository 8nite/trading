"""Telegram notification helper — uses the global send_telegram.py script."""
from __future__ import annotations

import html
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .pnl import CumulativePnL, DailyPnL

SEND_TELEGRAM = Path("/home/herbert/.claude/skills/telegram-notify/scripts/send_telegram.py")


def send(text: str) -> tuple[int, str]:
    """Send via the project skill. Returns (exit_code, stderr).

    The send_telegram.py script uses parse_mode=HTML, so any literal &<>
    in the message body must be escaped by the caller (see _esc).
    """
    if not SEND_TELEGRAM.exists():
        return (1, f"telegram script missing: {SEND_TELEGRAM}")
    result = subprocess.run(
        ["python3", str(SEND_TELEGRAM), "-"],
        input=text,
        text=True,
        capture_output=True,
        timeout=30,
    )
    return (result.returncode, result.stderr or "")


def _esc(s: str) -> str:
    """HTML-escape a dynamic string for Telegram's parse_mode=HTML."""
    return html.escape(str(s), quote=False)


def format_signal_report(
    prob_up: float, threshold: float, idea=None, account: dict | None = None,
    decision=None, news=None, ta=None, time_window_decision=None,
    vol_sig=None, flow_sig=None, intermarket_sig=None,
    futures_sig=None,
    event_gate=None, daily_pnl: DailyPnL | None = None,
    cumulative_pnl: CumulativePnL | None = None,
) -> str:
    """Compact report with signal breakdown + event gating."""
    lines = ["🔹 HSI Signal"]
    lines.append(f"P(up) = {prob_up:.3f}    threshold = {threshold}")

    # Trade idea
    if idea is None:
        if decision and decision.trade_blocked:
            lines.append(f"Trade: ⛔ BLOCKED — {decision.block_reason}")
        else:
            lines.append("Edge: none — no trade")
    else:
        size_note = ""
        if decision and decision.size_multiplier < 1.0:
            size_note = f"  ⚠ reduced {decision.size_multiplier:.0%}"
        lines.append(
            f"Trade: BUY {idea.qty} × {idea.direction} @ strike {idea.strike:.0f} "
            f"exp {idea.expiry}  est. {idea.est_cost_hkd:,.0f} HKD{size_note}"
        )
        if idea.delta is not None:
            if idea.spread_pct:
                lines.append(f"Delta: {idea.delta:+.2f}   Spread: {idea.spread_pct:.2%}")
            else:
                lines.append(f"Delta: {idea.delta:+.2f}")

    # Account
    if account:
        lines.append(
            f"Account: {account.get('cash', 0):,.0f} HKD cash / {account.get('total_assets', 0):,.0f} total"
        )

    # Economic event gate
    if event_gate is not None:
        if event_gate.blocked:
            lines.append(f"Events: ⛔ BLOCKED — {event_gate.reason}")
        elif event_gate.size_multiplier < 1.0:
            lines.append(f"Events: ⚠ size ×{event_gate.size_multiplier:.0%}")
        if event_gate.next_event:
            lines.append(f"  Next: {event_gate.next_event.name} at {event_gate.next_event.dt.strftime('%a %H:%M HKT')}")
        if event_gate.upcoming_24h:
            lines.append(f"  Upcoming 24h: {len(event_gate.upcoming_24h)} events")
            for ev in event_gate.upcoming_24h[:3]:
                lines.append(f"    [{ev.importance.name}] {ev.name} — {ev.dt.strftime('%a %H:%M HKT')}")

    # Time-window gate
    if time_window_decision is not None:
        tw = time_window_decision
        if tw.allowed:
            lines.append(f"Window: ✅ {tw.reason}")
        else:
            marker = "⛔ HELD" if idea is not None else "⛔"
            lines.append(f"Window: {marker} {tw.reason}  ({tw.current_hkt})")
            if tw.next_window:
                lines.append(f"  next open: {tw.next_window}  (use --force to override)")

    # Multi-signal breakdown
    if decision is not None:
        lines.append("")
        lines.append("Signals:")
        lines.append(f"  model   : P(up)={decision.model_prob:.2f}  (DTE-aligned)")
        if ta is not None and decision.ta_prob is not None:
            lines.append(
                f"  TA      : P(up)={decision.ta_prob:.2f}  "
                f"RSI={ta.rsi:.0f} ADX={ta.adx:.0f} trend={ta.trend:+.2f}"
            )
        if futures_sig is not None and getattr(decision, "futures_prob", None) is not None:
            lines.append(
                f"  futures : P(up)={decision.futures_prob:.2f}  "
                f"gap={futures_sig.overnight_gap_pct:+.2%} "
                f"basis={futures_sig.basis_pts:+.0f}pts"
            )
        if vol_sig is not None:
            spike_marker = " ⚡SPIKE" if vol_sig.iv_spike else ""
            lines.append(
                f"  vol     : P(up)={decision.vol_prob:.2f}  "
                f"IV={vol_sig.avg_iv:.1%} skew={vol_sig.iv_skew:+.1%} "
                f"p{vol_sig.iv_percentile:.0f}{spike_marker}"
            )
        if flow_sig is not None:
            lines.append(
                f"  PCR     : P(up)={decision.flow_prob:.2f}  "
                f"vol_ratio={flow_sig.pc_volume_ratio:.2f}"
            )
        if news is not None and decision.news_prob is not None:
            n_str = f"sentiment={news.sentiment:+.2f} ({news.hsi_relevant_count}/{news.article_count} HSI)"
            lines.append(f"  news    : P(up)={decision.news_prob:.2f}  {n_str}")
        if intermarket_sig is not None:
            lines.append(
                f"  intermkt: P(up)={decision.intermarket_prob:.2f}  "
                f"DXY={intermarket_sig.dxy_change_5d:+.2%} "
                f"CNH={intermarket_sig.usdcnh_change_5d:+.3%}"
            )
        lines.append(
            f"  macro   : P(up)={decision.macro_prob:.2f}"
        )
        lines.append(
            f"  fundam  : P(up)={decision.fundamental_prob:.2f}"
        )
        lines.append(
            f"  intraday: P(up)={decision.intraday_prob:.2f}"
        )
        lines.append(
            f"  → final P(up)={decision.final_prob:.2f} "
            f"({decision.direction}, {decision.agreement})"
        )

    # IV spike warning
    if vol_sig is not None and vol_sig.iv_spike:
        lines.append("")
        lines.append(f"⚡ IV SPIKE: {_esc(vol_sig.iv_spike_reason)}")

    # News headlines
    if news is not None and news.hsi_relevant_headlines:
        lines.append("")
        lines.append("Top HSI headlines:")
        for h in news.hsi_relevant_headlines[:3]:
            score = h.get("score", 0)
            arrow = "🟢" if score > 0.1 else ("🔴" if score < -0.1 else "⚪")
            title = _esc(h.get("title", ""))[:100]
            lines.append(f"  {arrow} [{score:+.2f}] {title}")

    # PnL summary
    if daily_pnl is not None or cumulative_pnl is not None:
        lines.append("")
        lines.append("📊 PnL Summary")
        if daily_pnl is not None:
            sr = "+" if daily_pnl.realized_hkd >= 0 else ""
            su = "+" if daily_pnl.unrealized_hkd >= 0 else ""
            sn = "+" if daily_pnl.net_hkd >= 0 else ""
            lines.append(
                f"  Today:    {sr}${daily_pnl.realized_hkd:,.0f} realized / "
                f"{su}${daily_pnl.unrealized_hkd:,.0f} unrealized / "
                f"{sn}${daily_pnl.net_hkd:,.0f} net"
            )
        if cumulative_pnl is not None:
            sr = "+" if cumulative_pnl.realized_hkd >= 0 else ""
            su = "+" if cumulative_pnl.unrealized_hkd >= 0 else ""
            sn = "+" if cumulative_pnl.net_hkd >= 0 else ""
            wr = f"W{cumulative_pnl.win_count}/{cumulative_pnl.total_trades}"
            lines.append(
                f"  All-time: {sr}${cumulative_pnl.realized_hkd:,.0f} realized ({wr}) / "
                f"{su}${cumulative_pnl.unrealized_hkd:,.0f} unrealized / "
                f"{sn}${cumulative_pnl.net_hkd:,.0f} net"
            )

    return "\n".join(lines)
