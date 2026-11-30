#!/bin/bash
# HSI gateway health-check + auto-restart helper.
#
# Sourced (not executed) by hsi-cron.sh / hsi-monitor-cron.sh / hsi-pnl-cron.sh
# before they touch the broker. Exposes two functions:
#
#   ensure_gateway [caller_name]
#       Health-check + one background restart attempt. Returns 0 if OpenD is
#       reachable, 1 if it could not be brought up. Logs every state change.
#
#   alert_gateway_down [caller_name]
#       Sends a Telegram alert the FIRST time a gateway-down condition is seen,
#       then stays quiet for GATEWAY_ALERT_COOLDOWN seconds (default 24h) so a
#       multi-hour outage does not spam every 15-min cron cycle (one msg/day max). No-op if
#       TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID are unset.
#
# Why this exists: OpenD used to run in a foreground terminal, so any host
# reboot killed it and every cron run for days silently hit ECONNREFUSED.
# The 2026-06-15..17 outage ran ~49h with 120 silent timeouts and 2 missed
# daily P&L reports. See memory/hsi-gateway-autorestart-2026-06-17.md.
#
# Contract: caller MUST have already defined log() and sourced hsi/.env.

# ── Tunables (overridable via env) ──────────────────────────────────────
FUTU_OPEND_BIN="${FUTU_OPEND_BIN:-/home/herbert/FutuOpenD/Futu_OpenD_10.7.6708_Ubuntu18.04/Futu_OpenD_10.7.6708_Ubuntu18.04/FutuOpenD}"
FUTU_STARTUP_WAIT="${FUTU_STARTUP_WAIT:-25}"   # seconds to wait for socket bind
FUTU_STARTUP_LOG="${FUTU_STARTUP_LOG:-/tmp/hsi-opend-start.log}"

# Telegram alert cooldown. First gateway-down in a quiet period alerts;
# subsequent downs within this window are suppressed. Resets after the gateway
# comes back up (so the next down is treated as a new incident).
GATEWAY_ALERT_COOLDOWN="${GATEWAY_ALERT_COOLDOWN:-86400}"   # 24 hours (one daily digest max)
GATEWAY_STATE_DIR="${GATEWAY_STATE_DIR:-/tmp/hsi-gateway-state}"
SEND_TELEGRAM_BIN="${SEND_TELEGRAM_BIN:-/home/herbert/.claude/skills/telegram-notify/scripts/send_telegram.py}"

# Health check: returns 0 if something is listening on the OpenD port.
# Uses ss (no extra deps on Ubuntu); the listener line is enough — the
# full SDK handshake is verified by the pipeline itself on first use.
gateway_is_up() {
    [ -n "${FUTU_OPEND_PORT:-}" ] || return 1
    ss -tln 2>/dev/null | grep -q ":${FUTU_OPEND_PORT}\b"
}

# Start OpenD in the background detached from the cron's process group so it
# outlives the cron run (and the shell that cron spawns). Returns the PID.
start_gateway() {
    if [ ! -x "$FUTU_OPEND_BIN" ]; then
        return 1
    fi
    # Requires login_account + one of (login_pwd_md5, login_pwd) in .env
    local args=(-lang=en)
    [ -n "${FUTU_LOGIN_ACCOUNT:-}" ] && args+=(-login_account="$FUTU_LOGIN_ACCOUNT")
    if [ -n "${FUTU_LOGIN_PWD_MD5:-}" ]; then
        args+=(-login_pwd_md5="$FUTU_LOGIN_PWD_MD5")
    elif [ -n "${FUTU_LOGIN_PWD:-}" ]; then
        args+=(-login_pwd="$FUTU_LOGIN_PWD")
    else
        return 1   # no creds → cannot start
    fi

    setsid nohup "$FUTU_OPEND_BIN" "${args[@]}" \
        > "$FUTU_STARTUP_LOG" 2>&1 < /dev/null &
    echo $!
}

# Main entry point. Caller name is used only for log readability.
ensure_gateway() {
    local caller="${1:-hsi}"

    if gateway_is_up; then
        return 0
    fi

    log "[gateway] ($caller) OpenD not listening on ${FUTU_OPEND_HOST:-127.0.0.1}:${FUTU_OPEND_PORT:-11111} — attempting restart"

    local pid
    pid=$(start_gateway)
    if [ -z "$pid" ]; then
        log "[gateway] ($caller) FAILED to start OpenD (binary missing or no creds in .env)"
        return 1
    fi
    log "[gateway] ($caller) started OpenD pid=$pid; waiting up to ${FUTU_STARTUP_WAIT}s for socket"

    local waited=0
    while [ "$waited" -lt "$FUTU_STARTUP_WAIT" ]; do
        if gateway_is_up; then
            log "[gateway] ($caller) OpenD reachable after ${waited}s (pid=$pid)"
            return 0
        fi
        # Bail early if the process already died (bad creds, segfault, etc.)
        if ! kill -0 "$pid" 2>/dev/null && ! pgrep -f "$FUTU_OPEND_BIN" >/dev/null 2>&1; then
            log "[gateway] ($caller) OpenD process died before binding (pid=$pid) — see $FUTU_STARTUP_LOG"
            return 1
        fi
        sleep 2
        waited=$((waited + 2))
    done

    log "[gateway] ($caller) OpenD did not bind after ${FUTU_STARTUP_WAIT}s (pid=$pid) — see $FUTU_STARTUP_LOG"
    return 1
}

# ── Alerting ───────────────────────────────────────────────────────────
#
# alert_gateway_down sends a Telegram alert the first time OpenD is down within
# a cooldown window, then stays quiet. Call this AFTER ensure_gateway() has
# already tried (and failed) to restart — the message tells the human the
# auto-restart did not recover the gateway, so manual intervention is needed.
#
# State files (under $GATEWAY_STATE_DIR):
#   down_since      — epoch seconds of the first down seen in this incident
#   last_alert      — epoch seconds of the last alert sent (for cooldown)
# Cleared when the gateway is back up (mark_gateway_up below).
alert_gateway_down() {
    local caller="${1:-hsi}"
    [ -n "${TELEGRAM_BOT_TOKEN:-}" ] && [ -n "${TELEGRAM_CHAT_ID:-}" ] || return 0
    [ -x "$SEND_TELEGRAM_BIN" ] || [ -f "$SEND_TELEGRAM_BIN" ] || return 0
    mkdir -p "$GATEWAY_STATE_DIR"

    local now last_alert down_since cooldown_s elapsed_since_alert
    now=$(date +%s)
    last_alert=$(cat "$GATEWAY_STATE_DIR/last_alert" 2>/dev/null || echo 0)
    down_since=$(cat "$GATEWAY_STATE_DIR/down_since" 2>/dev/null || echo 0)
    cooldown_s="${GATEWAY_ALERT_COOLDOWN:-86400}"
    elapsed_since_alert=$((now - last_alert))

    # First time we notice it down in this incident — stamp the incident start
    if [ "$down_since" -eq 0 ]; then
        down_since=$now
        echo "$down_since" > "$GATEWAY_STATE_DIR/down_since"
    fi

    # Suppress if we alerted within the cooldown window
    if [ "$elapsed_since_alert" -lt "$cooldown_s" ]; then
        return 0
    fi

    local mins_down host port msg
    mins_down=$(( (now - down_since) / 60 ))
    host="${FUTU_OPEND_HOST:-127.0.0.1}"
    port="${FUTU_OPEND_PORT:-11111}"

    msg=$(cat <<EOF
🔴 HSI gateway DOWN

OpenD on ${host}:${port} is unreachable and auto-restart did not recover it.
Cron '$caller' is skipping this run.

Down for: ~${mins_down} min
Host: $(hostname)
Time: $(ts 2>/dev/null || date '+%Y-%m-%d %H:%M:%S %Z')

Action: OpenD may need a manual restart, or the host rebooted.
EOF
)
    # Heredoc, never double-quote — $port etc. must expand, and the python
    # script reads the message from stdin so no shell-var-clipping risk.
    if python3 "$SEND_TELEGRAM_BIN" - <<EOF 2>>"$FUTU_STARTUP_LOG"
$msg
EOF
    then
        echo "$now" > "$GATEWAY_STATE_DIR/last_alert"
        log "[gateway] ($caller) DOWN alert sent (down ${mins_down}m)"
    else
        log "[gateway] ($caller) DOWN alert FAILED — see $FUTU_STARTUP_LOG"
    fi
}

# mark_gateway_up clears the incident state so the next outage is treated as a
# fresh incident (new alert). Call when the gateway is confirmed up.
mark_gateway_up() {
    if [ -d "$GATEWAY_STATE_DIR" ]; then
        rm -f "$GATEWAY_STATE_DIR/down_since" "$GATEWAY_STATE_DIR/last_alert"
    fi
}

# ── Generic cron failure alert ────────────────────────────────────────
# alert_cron_failure sends a Telegram alert when a cron's main Python script
# crashes or times out. Cooldown (24h) caps this at one message per day. Separate state dir from gateway alerts so the two don't interfere.
#
# Usage: call AFTER the main command exits non-zero:
#   alert_cron_failure "signal" "$SIGNAL_EXIT"
CRON_ALERT_STATE_DIR="${CRON_ALERT_STATE_DIR:-/tmp/hsi-cron-alert-state}"
CRON_ALERT_COOLDOWN="${CRON_ALERT_COOLDOWN:-86400}"  # 24 hours (one daily digest max)

alert_cron_failure() {
    local caller="${1:-hsi}"
    local exit_code="${2:-1}"
    local exit_desc="${3:-}"

    [ -n "${TELEGRAM_BOT_TOKEN:-}" ] && [ -n "${TELEGRAM_CHAT_ID:-}" ] || return 0
    [ -x "$SEND_TELEGRAM_BIN" ] || [ -f "$SEND_TELEGRAM_BIN" ] || return 0
    mkdir -p "$CRON_ALERT_STATE_DIR"

    local now last_alert elapsed_since_alert
    now=$(date +%s)
    last_alert=$(cat "$CRON_ALERT_STATE_DIR/last_alert_${caller}" 2>/dev/null || echo 0)
    elapsed_since_alert=$((now - last_alert))

    # Suppress if we alerted within the cooldown window
    if [ "$elapsed_since_alert" -lt "$CRON_ALERT_COOLDOWN" ]; then
        return 0
    fi

    # Decode exit code to human-readable cause
    local cause="unknown"
    case "$exit_code" in
        124|137)  cause="TIMEOUT (killed by timeout after ${MAIN_TIMEOUT:-5m})" ;;
        126)      cause="PERMISSION DENIED — script lost +x bit; run: chmod +x scripts/*.sh" ;;
        127)      cause="COMMAND NOT FOUND — Python or script path broken" ;;
        3)        cause="GATEWAY DOWN — OpenD unreachable and auto-restart failed" ;;
        *)        cause="FAILED (exit=$exit_code)" ;;
    esac
    [ -n "$exit_desc" ] && cause="$cause — $exit_desc"

    local msg
    msg=$(cat <<EOF
⚠️ HSI cron '$caller' FAILED

${cause}
Host: $(hostname)
Time: $(ts 2>/dev/null || date '+%Y-%m-%d %H:%M:%S %Z')

Check logs:
  ~/financial-assistance/hsi/logs/hsi-cron.log
  ~/financial-assistance/hsi/logs/hsi-monitor.log
  ~/financial-assistance/hsi/logs/hsi-pnl.log
EOF
)
    if python3 "$SEND_TELEGRAM_BIN" - <<EOF 2>/dev/null
$msg
EOF
    then
        echo "$now" > "$CRON_ALERT_STATE_DIR/last_alert_${caller}"
        log "[alert] ($caller) cron-failure alert sent (exit=$exit_code)"
    else
        log "[alert] ($caller) cron-failure alert FAILED to send"
    fi
}
