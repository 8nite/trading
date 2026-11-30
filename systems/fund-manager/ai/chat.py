"""
Telegram Chat Interface for the AI Trading Agent

Provides a Telegram bot that proxies messages to the TradingAgent.
Supports:
- Direct question → agent response
- Streaming responses (real-time thinking visible)
- Trade recommendation formatting
- News summary commands
- Mode forcing (/analyze for PlanExecute, /quick for React)

Uses python-telegram-bot for polling-based message handling.
Falls back to manual HTTP polling if library not available.

Usage:
    python -m ai.chat              # Start polling bot
    python -m ai.chat --webhook    # Webhook mode (needs public URL)

Environment:
    TELEGRAM_BOT_TOKEN  — Bot token from @BotFather
    TELEGRAM_CHAT_ID    — Allowed chat ID (security)
"""

import json
import os
import sys
import time
import threading
import logging
from datetime import datetime, timezone
from typing import Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from db.log_setup import get_logger

log = get_logger(__name__)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
BOT_POLL_INTERVAL = float(os.getenv("BOT_POLL_INTERVAL", "2.0"))

# Rate limiting: max messages per minute per chat
RATE_LIMIT_MAX = int(os.getenv("BOT_RATE_LIMIT", "10"))
RATE_LIMIT_WINDOW = 60  # seconds


# ---------------------------------------------------------------------------
# Telegram API helpers (no external library dependency)
# ---------------------------------------------------------------------------

def _telegram_api(method: str, data: dict, timeout: int = 15) -> dict:
    """Call Telegram Bot API directly."""
    import urllib.request
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/{method}"
    req = urllib.request.Request(
        url,
        data=json.dumps(data).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except Exception as e:
        log.error(f"Telegram API {method} failed: {e}")
        return {"ok": False, "error": str(e)}


def send_telegram(text: str, parse_mode: str = "HTML",
                  reply_to_message_id: int = None) -> Optional[int]:
    """Send a message via Telegram. Returns message_id or None."""
    data = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text,
        "parse_mode": parse_mode,
    }
    if reply_to_message_id:
        data["reply_to_message_id"] = reply_to_message_id

    result = _telegram_api("sendMessage", data)
    if result.get("ok"):
        return result["result"]["message_id"]
    else:
        # Fallback: try without parse_mode
        if parse_mode == "HTML" and "can't parse" in str(result.get("description", "")):
            data["parse_mode"] = ""
            result = _telegram_api("sendMessage", data)
            if result.get("ok"):
                return result["result"]["message_id"]
        log.warning(f"Failed to send message: {result.get('description', 'unknown')}")
        return None


def escape_html(text: str) -> str:
    """Escape text for Telegram HTML parse mode."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ---------------------------------------------------------------------------
# Bot State
# ---------------------------------------------------------------------------

class BotState:
    """Thread-safe bot state."""

    def __init__(self):
        self.running = True
        self.last_update_id = 0
        self.message_log: list[tuple[float, int]] = []  # (timestamp, chat_id)
        self.lock = threading.Lock()

    def check_rate_limit(self, chat_id: int) -> bool:
        """Check if a chat_id has exceeded rate limit."""
        now = time.time()
        with self.lock:
            # Clean old entries
            self.message_log = [(ts, cid) for ts, cid in self.message_log
                              if now - ts < RATE_LIMIT_WINDOW]
            # Count recent messages from this chat
            recent = sum(1 for ts, cid in self.message_log if cid == chat_id)
            if recent >= RATE_LIMIT_MAX:
                return False
            self.message_log.append((now, chat_id))
            return True


# ---------------------------------------------------------------------------
# Command Handlers
# ---------------------------------------------------------------------------

def format_trade_response(result: str, question: str) -> str:
    """Format agent response for Telegram, adding emoji and structure."""
    # Escape for HTML
    text = escape_html(result)

    # Add header with mode
    if "analyze" in question.lower() or "recommend" in question.lower():
        header = "📊 <b>Analysis</b>\n\n"
    elif "buy" in question.lower() or "sell" in question.lower():
        header = "💼 <b>Trade Analysis</b>\n\n"
    elif "risk" in question.lower() or "portfolio" in question.lower():
        header = "⚠️ <b>Risk Assessment</b>\n\n"
    elif "news" in question.lower():
        header = "📰 <b>News Summary</b>\n\n"
    else:
        header = "🤖 <b>AI Trading Assistant</b>\n\n"

    # Truncate if too long (Telegram limit is 4096 chars)
    if len(text) > 3800:
        text = text[:3800] + "\n\n...(truncated for Telegram)"

    return header + text


def handle_command(cmd: str, args: str) -> str:
    """Handle bot commands like /help, /news, /positions, etc."""
    cmd = cmd.lower()

    if cmd == "/start" or cmd == "/help":
        return f"""🤖 <b>FundManager — Trading Assistant</b>

<b>Account & Positions:</b>
/positions — List open positions
/account — Account summary
/sleeves — Per-sleeve P&L attribution
/sleeves run — Dry-run sleeve order preview (no orders placed)
/sleeves run live — ACTUALLY place sleeve orders via Alpaca (use with care)

<b>Risk & Circuit Breakers:</b>
/risk — Portfolio risk assessment
/cbstatus — Circuit breaker state (drawdown, VIX, kill switch)
/tailrisk — Scan held positions for fragile tail-risk signatures
/halt [reason] — Set manual kill (no new entries)
/resume — Clear manual kill

<b>Hedging:</b>
/hedge [method] [pct] — Compute hedge ratio (default: spy_short 50%)
   /hedge spy_short — beta-weighted SPY short at 50% (typical)
/hedge spy_short 100 — full neutralization
/hedge sector 50 — sector ETF shorts at 50%
/hedge buy — acknowledge the most recent recommendation
/hedge skip — discard

<b>Macro & Events:</b>
/brief — Daily macro brief (upcoming CPI/FOMC/NFP/PCE/PPI)
/event [name] — On-demand analysis (CPI, FOMC, war, ...)
/regime — Current FRED regime + cross-asset snapshot

<b>Position Management:</b>
/reduce [ticker] [pct] — Plan a partial close (default 100%)

<b>Research:</b>
/news [tickers] — Latest news headlines
/screen [sector] — Screen top candidates
/analyze [ticker] — Full analysis (PlanExecute mode)
/quick [question] — Quick answer (React mode)
/clear — Reset conversation history

<b>Just ask:</b> "Should I buy AAPL?", "Analyze NVDA", "What's the market sentiment?"

<i>All trades are paper only. Not financial advice.</i>"""

    elif cmd == "/positions":
        from ai.tools.stock_tools import _list_positions_impl
        data = _list_positions_impl()
        if data.get("error"):
            return f"❌ Error: {data['error']}"
        positions = data.get("positions", [])
        if not positions:
            return "📭 <b>No open positions</b>"
        lines = ["📊 <b>Open Positions</b>\n"]
        for p in positions:
            pl_emoji = "🟢" if p["unrealized_pl"] >= 0 else "🔴"
            lines.append(
                f"{pl_emoji} <b>{p['ticker']}</b>: {p['qty']} shares @ ${p['entry_price']:.2f}\n"
                f"   Current: ${p['current_price']:.2f} | P&L: ${p['unrealized_pl']:+.2f} ({p['unrealized_plpc']:+.1f}%)"
            )
        return "\n".join(lines)

    elif cmd == "/account":
        from ai.tools.stock_tools import _account_summary_impl
        data = _account_summary_impl()
        if data.get("error"):
            return f"❌ Error: {data['error']}"
        return f"""💰 <b>Account Summary</b>

Equity:        ${data['equity']:,.2f}
Buying Power:  ${data['buying_power']:,.2f}
Cash:          ${data['cash']:,.2f}
Day P&L:       ${data['daily_pnl']:+,.2f} ({data['daily_pnl_pct']:+.2f}%)"""

    elif cmd == "/risk":
        from ai.tools.stock_tools import _portfolio_risk_impl
        data = _portfolio_risk_impl()
        if data.get("error"):
            return f"❌ Error: {data['error']}"
        return f"""⚠️ <b>Risk Assessment</b>

Circuit Breaker: {data.get('circuit_breaker', 'Unknown')}
Max Heat:        {data.get('max_heat', 0)*100:.0f}%
Risk/Trade:      {data.get('risk_per_trade', 0)*100:.1f}%
VIX Threshold:   {data.get('vix_threshold', 0)}"""

    elif cmd == "/news":
        from ai.tools.stock_tools import _news_impl
        tickers = [t.strip().upper() for t in args.split(",") if t.strip()] if args else None
        data = _news_impl(tickers, 8)
        headlines = data.get("headlines", [])
        if not headlines:
            return "📰 No recent news headlines found."
        lines = ["📰 <b>Latest News</b>\n"]
        for h in headlines:
            emoji = {"bullish": "🟢", "bearish": "🔴", "neutral": "⚪"}.get(h["sentiment"], "")
            t_str = f" [{', '.join(h['tickers'])}]" if h.get("tickers") else ""
            lines.append(f"{emoji} {escape_html(h['title'][:150])}{t_str}")
        return "\n".join(lines)

    elif cmd == "/screen":
        from ai.tools.stock_tools import _screen_impl
        sector = args.strip() if args else "all"
        data = _screen_impl(50, sector, 8)
        candidates = data.get("candidates", [])
        if not candidates:
            return f"🔍 No candidates found for sector={sector}"
        lines = [f"🔍 <b>Top Candidates</b> (sector={sector})\n"]
        for c in candidates:
            score = c.get("fundamental_score", 0)
            lines.append(
                f"• <b>{c['ticker']}</b> — {c.get('name', '?')} | "
                f"Score: {score:.0f} | PE: {c.get('pe_ratio', '?')}"
            )
        return "\n".join(lines)

    elif cmd == "/clear":
        from ai.agent import get_agent
        get_agent().clear_history()
        return "🧹 Conversation history cleared."

    elif cmd == "/sleeves":
        # /sleeves            → attribution report
        # /sleeves run        → dry-run sleeve order preview
        # /sleeves run live   → actually place orders (use with care)
        # /sleeves run cancel → discard (no-op, just acknowledges)
        parts = args.split() if args else []
        if parts and parts[0].lower() == "run":
            import subprocess
            subcmd = parts[1].lower() if len(parts) > 1 else "preview"
            if subcmd == "cancel":
                return "🛡 <b>Sleeve order cancelled.</b>  No orders placed."
            live = subcmd == "live"
            cmd_list = [
                "/home/herbert/financial-assistance/algo-trading/.venv/bin/python3",
                "/home/herbert/financial-assistance/scripts/run_sleeves.py",
                "--orders-only",
            ]
            if live:
                cmd_list.append("--place-orders")
                warn = (
                    "⚠️ <b>LIVE order placement requested.</b>\n"
                    "The sleeve engine will aggregate candidates and place real "
                    "orders via Alpaca. This will spend real (paper) money.\n\n"
                )
            else:
                warn = (
                    "🔍 <b>DRY-RUN order preview</b> (no orders placed).\n"
                    "Pass <code>/sleeves run live</code> to actually place.\n\n"
                )
            try:
                result = subprocess.run(
                    cmd_list,
                    capture_output=True, text=True, timeout=180,
                    cwd="/home/herbert/financial-assistance/algo-trading",
                )
                # Filter to lines that look like order lines (start with "  •")
                # or summary lines (start with "===" or "Order" or "Position" etc.)
                order_lines = []
                capture = False
                for line in result.stdout.split("\n"):
                    if line.startswith("===") or "Order Preview" in line:
                        capture = True
                    if capture:
                        order_lines.append(line)
                if not order_lines:
                    # Fall back: show last 20 lines
                    order_lines = result.stdout.strip().split("\n")[-20:]
                return warn + "<code>" + "\n".join(order_lines) + "</code>"
            except Exception as e:
                return f"❌ Sleeve run failed: {escape_html(str(e))}"
        from sleeves import format_sleeve_status
        return format_sleeve_status()

    elif cmd == "/cbstatus":
        from risk.circuit_breakers import format_status
        return format_status()

    elif cmd == "/tailrisk":
        from risk.circuit_breakers import format_tail_risk_report
        return format_tail_risk_report()

    elif cmd == "/halt":
        from risk.circuit_breakers import set_manual_kill
        reason = args.strip() or "manual /halt"
        set_manual_kill(reason=reason)
        return f"⛔ <b>Manual kill set.</b>\nReason: <i>{escape_html(reason)}</i>\n\nThe engine will refuse new entries until <code>/resume</code>."

    elif cmd == "/resume":
        from risk.circuit_breakers import clear_manual_kill
        clear_manual_kill()
        return "▶️ <b>Manual kill cleared.</b> Engine will resume new entries on next pass."

    elif cmd == "/reduce":
        # /reduce [ticker] [pct]  — Plan a partial close
        from ai.tools.stock_tools import _list_positions_impl
        positions = _list_positions_impl().get("positions", [])
        if not positions:
            return "📭 No open positions."
        parts = args.split() if args else []
        ticker = parts[0].upper() if parts else None
        pct = 100
        if len(parts) > 1:
            try:
                pct = float(parts[1].rstrip("%"))
            except ValueError:
                pass
        if not ticker:
            return "Usage: <code>/reduce TICKER [pct]</code>  e.g., <code>/reduce AAPL 50</code>"
        pos = next((p for p in positions if p["ticker"] == ticker), None)
        if not pos:
            return f"❓ <b>{ticker}</b> not in current positions."
        shares_to_close = max(1, int(pos["qty"] * pct / 100))
        est_proceeds = shares_to_close * pos["current_price"]
        return (
            f"📉 <b>Reduce Plan: {ticker}</b>\n\n"
            f"  Current: {pos['qty']} shares @ ${pos['current_price']:.2f}\n"
            f"  Reduce by: {pct:.0f}% → <b>{shares_to_close} shares</b>\n"
            f"  Estimated proceeds: <code>${est_proceeds:,.2f}</code>\n"
            f"  Remaining: {pos['qty'] - shares_to_close} shares\n\n"
            f"<i>To execute: place a market sell order for {shares_to_close} shares of "
            f"{ticker} via the Alpaca UI. Bot does not auto-execute.</i>"
        )

    elif cmd == "/brief":
        from macro.events import daily_brief
        return daily_brief(lookahead_days=1)

    elif cmd == "/event":
        if not args:
            return "Usage: <code>/event [NAME]</code>  e.g., <code>/event CPI</code>, <code>/event FOMC</code>, <code>/event war</code>"
        if args.strip().lower() == "alert":
            # Manually trigger the pre-event hedge alert
            from macro.events import pre_event_hedge_alert
            msg = pre_event_hedge_alert()
            if msg is None:
                return "🛡 No high-impact event in pre-event window (12h)."
            return msg
        from macro.events import on_demand_event
        return on_demand_event(args)

    elif cmd == "/regime":
        from signals.macro import get_macro_signal, get_macro_risk_adjustment
        from signals.cross_asset import get_cross_asset_context
        try:
            signal = get_macro_signal()
            adj = get_macro_risk_adjustment()
            ctx = get_cross_asset_context()
        except Exception as e:
            return f"❌ Regime fetch failed: {escape_html(str(e))}"
        risk_label = "RISK_ON" if adj > 0.8 else "RISK_OFF" if adj < 0.5 else "NEUTRAL"
        regime = getattr(signal, "regime", "unknown")
        details = getattr(signal, "details", {})
        # Format cross-asset context compactly
        risk_regime = getattr(ctx, "risk_regime", "unknown")
        dollar_regime = getattr(ctx, "dollar_regime", "unknown")
        yield_curve = getattr(ctx, "yield_curve_signal", "unknown")
        return (
            f"🌐 <b>FundManager — Macro Regime</b>\n\n"
            f"<b>FRED regime:</b> <code>{regime}</code>\n"
            f"<b>Risk adjustment:</b> <code>{adj:.2f}</code> ({risk_label})\n"
            f"<b>Cross-asset:</b>\n"
            f"  Risk regime: <code>{risk_regime}</code>\n"
            f"  Dollar: <code>{dollar_regime}</code>\n"
            f"  Curve: <code>{yield_curve}</code>\n"
            f"<b>Details:</b> <i>{details}</i>"
        )

    elif cmd == "/hedge":
        # /hedge [method] [pct]
        # /hedge buy | skip
        parts = args.split() if args else []
        if parts and parts[0].lower() in ("buy", "skip"):
            # The /hedge buy|skip lifecycle is handled out-of-band; the
            # bot presents a recommendation and the human decides via
            # the daily brief or direct message. We acknowledge here.
            action = parts[0].lower()
            if action == "buy":
                return (
                    "🛡 <b>Hedge execution</b>\n\n"
                    "The most recent hedge recommendation is queued for the "
                    "next cron pass. To execute immediately, run from the "
                    "command line:\n"
                    "<code>scripts/compute_hedge.py --send-telegram</code>\n\n"
                    "<i>(Bot-side execution is not wired in this build — "
                    "hedge orders are placed via the next scheduled run or "
                    "manually via the Alpaca UI.)</i>"
                )
            return "🛡 Hedge recommendation discarded."
        # Default: compute a fresh recommendation
        method = "spy_short"
        hedge_pct = 0.5
        for tok in parts:
            tl = tok.lower()
            if tl in ("spy_short", "sector"):
                method = tl
            else:
                # Accept "50", "50%", "0.5" — all mean 50% partial hedge.
                try:
                    raw = float(tl.rstrip("%"))
                    if raw > 2.0:
                        # Treat as percentage (e.g. "100" = 100% = 1.0)
                        val = raw / 100.0
                    else:
                        val = raw
                    if 0 <= val <= 2:
                        hedge_pct = val
                except ValueError:
                    pass
        try:
            from risk.hedge import compute_hedge
            rec = compute_hedge(method=method, hedge_pct=hedge_pct)
            return rec.format_telegram()
        except Exception as e:
            return f"❌ Hedge computation failed: {escape_html(str(e))}"

    return None  # Not a command


# ---------------------------------------------------------------------------
# Message Processing
# ---------------------------------------------------------------------------

def process_message(text: str, chat_id: int, message_id: int) -> Optional[str]:
    """Process an incoming message and return response."""
    text = text.strip()
    if not text:
        return None

    # Check for commands
    if text.startswith("/"):
        parts = text.split(maxsplit=1)
        cmd = parts[0]
        args = parts[1] if len(parts) > 1 else ""
        return handle_command(cmd, args)

    # Route to agent
    from ai.agent import get_agent
    agent = get_agent()

    # Determine mode from question content
    mode = None
    if text.lower().startswith("analyze") or text.lower().startswith("recommend"):
        mode = "planexecute"

    # Send "thinking" indicator for complex queries
    if mode == "planexecute" or len(text) > 50:
        send_telegram("⏳ <i>Analyzing...</i>", reply_to_message_id=message_id)

    try:
        result = agent.run(text, force_mode=mode)
        if isinstance(result, str):
            return format_trade_response(result, text)
        else:
            # Streaming — collect all text parts
            parts = []
            for chunk in result:
                if isinstance(chunk, dict):
                    if chunk.get("type") == "text":
                        parts.append(chunk["content"])
                    elif chunk.get("type") == "phase":
                        log.info(f"Phase: {chunk['content']}")
                elif isinstance(chunk, str):
                    parts.append(chunk)
            full = "".join(parts)
            return format_trade_response(full, text) if full else "No analysis generated."
    except Exception as e:
        log.error(f"Agent error: {e}")
        return f"❌ <b>Error</b>: {escape_html(str(e))}"


# ---------------------------------------------------------------------------
# Bot Main Loop
# ---------------------------------------------------------------------------

def run_polling_bot():
    """Run the bot in polling mode (long polling Telegram API)."""
    state = BotState()
    log.info(f"Starting trading bot polling (interval={BOT_POLL_INTERVAL}s)")

    # Connection test
    test = _telegram_api("getMe", {})
    if test.get("ok"):
        bot_name = test["result"]["username"]
        log.info(f"Connected as @{bot_name}")
    else:
        log.error(f"Failed to connect: {test.get('description', 'unknown')}")
        return

    consecutive_errors = 0

    while state.running:
        try:
            # Get updates
            data = {
                "offset": state.last_update_id + 1,
                "timeout": int(BOT_POLL_INTERVAL),
                "allowed_updates": ["message"],
            }
            result = _telegram_api("getUpdates", data, timeout=BOT_POLL_INTERVAL + 5)

            if not result.get("ok"):
                consecutive_errors += 1
                if consecutive_errors > 5:
                    log.error("Too many consecutive API errors, pausing...")
                    time.sleep(30)
                    consecutive_errors = 0
                continue

            consecutive_errors = 0

            for update in result.get("result", []):
                state.last_update_id = update["update_id"]

                msg = update.get("message")
                if not msg:
                    continue

                chat_id = msg["chat"]["id"]
                message_id = msg["message_id"]
                text = msg.get("text", "")

                # Security: only respond to configured chat ID (unless in debug mode)
                if os.getenv("BOT_ALLOW_ALL_CHATS", "") != "1":
                    if str(chat_id) != TELEGRAM_CHAT_ID:
                        log.warning(f"Ignored message from chat {chat_id}")
                        continue

                # Rate limit
                if not state.check_rate_limit(chat_id):
                    send_telegram("⚠️ Rate limited. Please wait a moment.", reply_to_message_id=message_id)
                    continue

                log.info(f"Message from {chat_id}: {text[:80]}")

                # Process
                response = process_message(text, chat_id, message_id)
                if response:
                    send_telegram(response, reply_to_message_id=message_id)

        except KeyboardInterrupt:
            state.running = False
            break
        except Exception as e:
            log.error(f"Polling error: {e}")
            time.sleep(5)

    log.info("Bot stopped.")


# ---------------------------------------------------------------------------
# CLI Entry
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="AI Trading Telegram Bot")
    parser.add_argument("--test", help="Send a test message and exit")
    parser.add_argument("--chat", action="store_true", help="Local terminal chat mode (no Telegram)")
    args = parser.parse_args()

    if args.test:
        response = process_message(args.test, int(TELEGRAM_CHAT_ID), 0)
        if response:
            msg_id = send_telegram(response)
            print(f"Sent message {msg_id}: {response[:200]}...")
        sys.exit(0)

    if args.chat:
        # Local chat mode
        from ai.agent import get_agent
        agent = get_agent()
        print("🤖 AI Trading Assistant (local mode)")
        print("Type /help for commands, 'quit' to exit.\n")

        while True:
            try:
                q = input("> ").strip()
                if q.lower() in ("quit", "exit", "q"):
                    break
                if not q:
                    continue

                # Check commands
                if q.startswith("/"):
                    parts = q.split(maxsplit=1)
                    cmd_result = handle_command(parts[0], parts[1] if len(parts) > 1 else "")
                    if cmd_result:
                        print(cmd_result)
                        continue

                response = process_message(q, 0, 0)
                if response:
                    # Strip HTML for terminal
                    import re
                    clean = re.sub(r'<[^>]+>', '', response)
                    print(clean)
                    print()
            except (KeyboardInterrupt, EOFError):
                break
        print("\nGoodbye.")
        sys.exit(0)

    # Default: polling bot
    run_polling_bot()
