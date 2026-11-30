#!/bin/bash
# AI Team — shared helpers for the daily per-system AI wrappers.
# Used by: mt4-daily.sh, fm-brief.sh, hsi-daily.sh (sourced, not executed).
#
# Flow per wrapper:
#   1. ai_precheck <system>   → captures dashboard quality/actions/health + pending approvals
#   2. system's AI run        → agent reads registry.md + precheck JSONs, writes long-form
#                               memory, then writes brief JSON via the wrapper's emit step
#   3. ai_emit                → validate + POST brief to dashboard
set -o pipefail

# cron PATH lacks ~/.local/bin (rtk, opencode helpers) — export it so agent
# plugin checks (e.g. rtk.ts) resolve inside cron-spawned runs.
export PATH="/home/herbert/.local/bin:$PATH"

AI_TEAM_DIR="/home/herbert/financial-assistance/scripts/ai-team"
AI_STATE_DIR="${AI_TEAM_STATE_DIR:-/home/herbert/financial-assistance/.ai-team}"
AI_DASH="${DASHBOARD_URL:-https://trading-dashboard.nexvision.cc}"
AI_OPENCODE="/home/herbert/.opencode/bin/opencode"
AI_MODEL="opencode-go/muse-spark-1.3-contributor"
AI_VARIANT="xhigh"
AI_BRIEF_TIMEOUT=40m
AI_KILL_AFTER=15s
AI_LOG_DIR="/home/herbert/financial-assistance/logs"
AI_KEY="${INGEST_API_KEY:-}"

# ── Logging ─────────────────────────────────────────────────────────
ai_ts() { date '+%Y-%m-%d %H:%M:%S %Z'; }
ai_log() { mkdir -p "$AI_LOG_DIR"; echo "[$(ai_ts)] $*" >> "$AI_LOG"; }

# ── Env (keys come from crontab inline; .env as fallback) ───────────
ai_load_env() {
  if [ -z "$AI_KEY" ]; then
    set -a
    [ -f /home/herbert/financial-assistance/.env ] && source /home/herbert/financial-assistance/.env
    set +a
    AI_KEY="${INGEST_API_KEY:-}"
  fi
  # signal-api key (X-API-Key) for the mt4 consumers precheck. Lives in the
  # dashboard's .env.local — NOT in financial-assistance/.env, and there is no
  # signal-algo-trade .env (the old DATA_CTX instruction pointed at one).
  if [ -z "$SIGNAL_API_KEY" ]; then
    SIGNAL_API_KEY="$(grep '^SIGNAL_API_KEY=' /home/herbert/trading-dashboard/.env.local 2>/dev/null | head -1 | cut -d= -f2- | tr -d '\"')"
    export SIGNAL_API_KEY
  fi
}

# ── Lock (non-blocking) — exit 1 if held ────────────────────────────
ai_lock() {
  local lockfile="$1"
  mkdir -p "$(dirname "$lockfile")"
  exec 200>"$lockfile"
  if ! flock -n 200; then
    ai_log "[lock] held — skipping run"
    return 1
  fi
  return 0
}

# ── Pre-check: capture dashboard detectors + pending approvals ──────
ai_precheck() {
  local sys="$1"
  mkdir -p "$AI_STATE_DIR"
  if [ -z "$AI_KEY" ]; then
    ai_log "[precheck] INGEST_API_KEY missing — skipping precheck"
    for f in quality actions health approvals; do
      echo '{"error":"no-api-key"}' > "$AI_STATE_DIR/precheck-$sys-$f.json"
    done
    return 0
  fi
  # quality/actions are cold, heavy fan-outs (measured 12-17s; >20s under probe/
  # alerts-cron contention at 05:00 ET) — the old -m 20 wrote unreachable daily.
  # 45s + 2 retries (curl retries timeouts + 5xx by default).
  curl -sf -m 45 --retry 2 --retry-delay 2 -H "X-API-Key: $AI_KEY" "$AI_DASH/api/quality"      > "$AI_STATE_DIR/precheck-$sys-quality.json"    || echo '{"error":"unreachable"}' > "$AI_STATE_DIR/precheck-$sys-quality.json"
  curl -sf -m 45 --retry 2 --retry-delay 2 -H "X-API-Key: $AI_KEY" "$AI_DASH/api/actions"      > "$AI_STATE_DIR/precheck-$sys-actions.json"    || echo '{"error":"unreachable"}' > "$AI_STATE_DIR/precheck-$sys-actions.json"
  curl -sf -m 45 --retry 2 --retry-delay 2 -H "X-API-Key: $AI_KEY" "$AI_DASH/api/health"       > "$AI_STATE_DIR/precheck-$sys-health.json"     || echo '{"error":"unreachable"}' > "$AI_STATE_DIR/precheck-$sys-health.json"
  # Decision-job context: current market + open positions (key-gated, see middleware)
  curl -sf -m 45 --retry 2 --retry-delay 2 -H "X-API-Key: $AI_KEY" "$AI_DASH/api/market"       > "$AI_STATE_DIR/precheck-$sys-market.json"    || echo '{"error":"unreachable"}' > "$AI_STATE_DIR/precheck-$sys-market.json"
  curl -sf -m 45 --retry 2 --retry-delay 2 -H "X-API-Key: $AI_KEY" "$AI_DASH/api/exposure"     > "$AI_STATE_DIR/precheck-$sys-exposure.json"  || echo '{"error":"unreachable"}' > "$AI_STATE_DIR/precheck-$sys-exposure.json"
  curl -sf -m 45 --retry 2 --retry-delay 2 -H "X-API-Key: $AI_KEY" \
    "$AI_DASH/api/ai-team/approvals?system=$sys" > "$AI_STATE_DIR/precheck-$sys-approvals.json" \
    || echo '{"error":"unreachable"}' > "$AI_STATE_DIR/precheck-$sys-approvals.json"
  curl -sf -m 45 --retry 2 --retry-delay 2 -H "X-API-Key: $AI_KEY" \
    "$AI_DASH/api/ai-team/approvals?status=approved&unexecuted=1&system=$sys" > "$AI_STATE_DIR/precheck-$sys-executions.json" \
    || echo '{"error":"unreachable"}' > "$AI_STATE_DIR/precheck-$sys-executions.json"
  # MT4 only: signal-api consumer/EA state (needs the signal-api X-API-Key, not
  # the dashboard INGEST key). Deterministic precheck — the decision agent no
  # longer curls this itself ("no ADMIN key in env" / login-redirect noise).
  if [ "$sys" = "mt4" ] && [ -n "$SIGNAL_API_KEY" ]; then
    curl -sf -m 10 -H "X-API-Key: $SIGNAL_API_KEY" \
      "https://signal-api.nexvision.cc/api/v1/consumers" > "$AI_STATE_DIR/precheck-mt4-consumers.json" \
      || echo '{"error":"unreachable"}' > "$AI_STATE_DIR/precheck-mt4-consumers.json"
  fi
  ai_log "[precheck] $sys: quality/actions/health/market/exposure/approvals/executions captured"
  # Verified snapshot (PR2): code-built source-of-truth block for the agent.
  # Best-effort — a snapshot failure must never fail the precheck itself.
  python3 "$AI_TEAM_DIR/snapshot.py" --system "$sys" --state-dir "$AI_STATE_DIR" \
    >> "$AI_LOG" 2>&1 || ai_log "[precheck] $sys: snapshot builder failed (agent reads raw prechecks)"
}

# ── Emit: validate brief JSON + POST to dashboard ───────────────────
ai_emit() {
  local sys="$1" phase="$2" brief_file="$3"
  mkdir -p "$AI_STATE_DIR"
  python3 "$AI_TEAM_DIR/emit-brief.py" \
    --system "$sys" --phase "$phase" --brief-file "$brief_file" \
    --dashboard "$AI_DASH" --api-key "$AI_KEY" >> "$AI_LOG" 2>&1
  return $?
}

# ── AI run that produces the brief (shared prompt scaffold) ─────────
# Usage: ai_brief_agent <workdir> <system> <phase> <data-context> <memory-dir> <brief-out>
ai_brief_agent() {
  local workdir="$1" sys="$2" phase="$3" data_ctx="$4" memory_dir="$5" brief_out="$6"
  # Backticks in caller context would execute as command substitution inside
  # the unquoted <<EOF prompt heredoc below — neutralize to single quotes.
  data_ctx=$(printf '%s' "$data_ctx" | tr '`' "'")
  local date_str phase_str memory_path trading_date
  date_str=$(date +%F)
  trading_date=$(TZ="America/New_York" date +%F 2>/dev/null || echo "$date_str")
  phase_str="${phase:-main}"
  memory_path="$memory_dir/$date_str-$phase_str.md"

  cat > "$AI_STATE_DIR/prompt-$sys-$phase_str.txt" <<EOF
[CURRENT DATE: $trading_date (America/New_York trading date)]

You are the AI Team daily brief agent for system "$sys" (phase "$phase").

TASK:
1. Read /home/herbert/financial-assistance/scripts/ai-team/registry.md — it defines
   the brief schema, expected behavior per system, baselines, and the fix allowlist.
2. Read the pre-check data:
   - $AI_STATE_DIR/precheck-$sys-quality.json   (data-quality detectors)
   - $AI_STATE_DIR/precheck-$sys-actions.json   (action items engine)
   - $AI_STATE_DIR/precheck-$sys-health.json    (source health)
   - $AI_STATE_DIR/precheck-$sys-approvals.json (pending human approvals)
   - $AI_STATE_DIR/precheck-$sys-executions.json (APPROVED but not yet executed —
     execute these now if mechanically safe: perform the proposed action, verify,
     report outcome in fix_attempts with status applied/failed and matching id;
     do NOT re-propose them as new pending approvals)
3. Analyze the system data:
$data_ctx
4. WRITE LONG-FORM DETAIL to: $memory_path
   Markdown file with frontmatter (date_modified, tags, status, related), covering:
   behavior self-audit (expected vs actual per subsystem), what went wrong, anomalies
   vs baseline, every fix attempt with before/after state. This is the durable record.
5. WRITE THE BRIEF JSON to: $brief_out
   Strictly this schema (from registry.md §schema), with memory_path set to $memory_path:
   {
     "system": "$sys",
     "phase": "$phase",
     "date": "$date_str",
     "generated_at": "<ISO now>",
     "status": "ok|warning|error",
     "behavior_status": "ok|degraded|broken",
     "headline": "<=80 chars",
     "summary": ["<=5 bullets, dashboard-facing"],
     "metrics": {"<k>": <number|string>},
     "decisions": ["..."],
     "memory_path": "$memory_path",
     "errors": ["..."],
     "health_checks": [{"id","name","expected","actual","status":"pass|warn|fail","severity":"info|warning|critical","source":"dashboard-detector|ai-audit|mechanical"}],
     "anomalies": ["..."],
     "fix_attempts": [{"id","trigger","risk_level":"safe|risky|manual_only","action","status":"applied|failed|proposed|skipped","before_state","rollback_cmd","verification","applied_at","error"}],
     "pending_approvals": [{"id","system","reason","proposed_action","impact","risk_level":"risky|manual_only","expires_at":"<ISO+24h>"}]
   }
RULES:
- behavior_status is YOUR honest judgment: broken if any critical check fails or a
  subsystem deviated materially; degraded if any warning; else ok.
- Apply fixes ONLY via the allowlist in registry.md §fixes. safe → apply + log;
  risky → apply + add pending_approvals (retro review) + verify; manual_only →
  pending_approvals only. Blast-radius cap: max 3 risky fixes per run.
- A precheck file containing {"error":...} means that source is UNKNOWN, never
  empty. precheck-approvals/executions with "error" means the approval queue
  could not be read — do NOT assume "no pending approvals", do NOT re-propose
  items that may already be pending, and record the gap in errors.
- Use /usr/bin/python3 for any computation; do NOT modify any strategy config or
  thresholds beyond the allowlist.
- The JSON must be valid JSON written exactly to $brief_out. No markdown fences.
EOF

  ai_log "[brief-agent] $sys/$phase starting (timeout=$AI_BRIEF_TIMEOUT)"
  ( cd "$workdir" && /usr/bin/timeout --signal=TERM --kill-after=$AI_KILL_AFTER $AI_BRIEF_TIMEOUT \
    "$AI_OPENCODE" run --auto \
    -m "$AI_MODEL#$AI_VARIANT" \
    "$(cat "$AI_STATE_DIR/prompt-$sys-$phase_str.txt")" ) >> "$AI_LOG" 2>&1
  local rc=$?
  if [ $rc -ne 0 ]; then
    ai_log "[brief-agent] $sys/$phase exited $rc — emit-brief.py will fall back"
  fi
  return $rc
}

# ── LLM decision run (Muse Spark 1.3 Contributor) — per-system buy/sell/hold advice ──
# One decision job per system (mt4 / fund-manager / hsi) — NEVER mixed. The LLM
# is advisory-only: it reads current market + positions + trends, applies the
# BINDING rules in decision-rules.md, and emits a structured decision JSON.
# Usage: ai_decision_agent <workdir> <system> <data-context> <memory-dir> <decision-out>
ai_decision_agent() {
  local workdir="$1" sys="$2" data_ctx="$3" memory_dir="$4" decision_out="$5"
  # Backticks in caller context would execute as command substitution inside
  # the unquoted <<EOF prompt heredoc below — neutralize to single quotes.
  data_ctx=$(printf '%s' "$data_ctx" | tr '`' "'")
  local date_str memory_path trading_date
  date_str=$(date +%F)
  # Trading date in America/New_York (UTC-5; sufficient for date stamping)
  trading_date=$(TZ="America/New_York" date +%F 2>/dev/null || echo "$date_str")
  memory_path="$memory_dir/$date_str.md"

  cat > "$AI_STATE_DIR/prompt-$sys-decision.txt" <<EOF
[CURRENT DATE: $trading_date (America/New_York trading date)]

You are the AI Team LLM decision agent for system "$sys", running on
$AI_MODEL. You turn current market + positions + trends into per-symbol
BUY/SELL/HOLD recommendations. You are ADVISORY — you never execute trades.

TASK:
1. Read /home/herbert/financial-assistance/scripts/ai-team/decision-rules.md —
   they are BINDING. A rule that says "block" forces HOLD no matter what you think.
2. Read the data gathered for this run:
   - $AI_STATE_DIR/snapshot-$sys.md — VERIFIED SNAPSHOT: source of truth for
     every market figure/position (code-built from the files below; quote ONLY
     snapshot figures; a journal/log that disagrees is a conflict for 'errors')
   - $AI_STATE_DIR/precheck-$sys-quality.json   (data-quality detectors)
   - $AI_STATE_DIR/precheck-$sys-actions.json   (action items engine)
   - $AI_STATE_DIR/precheck-$sys-health.json    (source health)
   - $AI_STATE_DIR/precheck-$sys-market.json    (current market quotes/levels)
   - $AI_STATE_DIR/precheck-$sys-exposure.json  (open positions across systems)
   - $AI_STATE_DIR/precheck-$sys-approvals.json (pending human approvals)
   - $AI_STATE_DIR/precheck-$sys-executions.json (APPROVED but not yet executed —
     decision jobs do not execute fixes; note them for the next daily brief)
   Fetch any of these again if missing/unreachable (curl with the INGEST_API_KEY
   from the environment; /api/health is public).
3. Analyze the system data:
$data_ctx
4. WRITE LONG-FORM MEMORY to: $memory_path
   Markdown with frontmatter (date_modified, tags, status, related). Keep the
   decision process: what the market was doing, positions, trends, every rule
   considered with the numbers, and the final calls. This is the durable record.
5. WRITE THE DECISION JSON to: $decision_out
   Strictly the §output schema from decision-rules.md (system "$sys",
   date "$date_str", model "$AI_MODEL", memory_path "$memory_path").
   Every symbol/position in scope gets one "decisions" entry. Valid JSON only,
   no markdown fences.
RULES:
- HOLD is the default. Missing data = HOLD, never a guess.
- The VERIFIED SNAPSHOT ($AI_STATE_DIR/snapshot-$sys.md) is the source of
  truth for every market figure, position, and trend number. Quote only
  snapshot figures; a journal/log that disagrees goes to 'errors' as a
  conflict. A source listed ABSENT/WITHHELD that you need for a symbol means
  REVIEW that symbol (rule 9) — write 'REPORT ABSENT: <name>' in errors.
- REVIEW (not HOLD) when you cannot make a rule-grounded call for a symbol:
  missing/conflicting sources, model output ambiguous, or a block rule whose
  scope you cannot attribute. REVIEW needs a human look or re-run — say what is
  missing in rationale + risk_flags. A healthy no-edge read stays HOLD.
- precheck-approvals/executions containing {"error":...} means the approval
  queue is UNKNOWN (not empty). Weight that uncertainty toward HOLD/REVIEW and
  note it in errors — never assume no human review is pending.
- No fabricated numbers: quote only what you read; unknown = null.
- Never recommend martingale/averaging-down, and never override the system's own
  model (HSI), strategy signals (MT4), or TSFA guards (Fund Manager).
- Use /usr/bin/python3 for any computation (band distances, WR, counts).
- The JSON must be valid JSON written exactly to $decision_out.
EOF

  ai_log "[decision-agent] $sys starting (timeout=$AI_BRIEF_TIMEOUT, model=$AI_MODEL)"
  ( cd "$workdir" && /usr/bin/timeout --signal=TERM --kill-after=$AI_KILL_AFTER $AI_BRIEF_TIMEOUT \
    "$AI_OPENCODE" run --auto \
    -m "$AI_MODEL#$AI_VARIANT" \
    "$(cat "$AI_STATE_DIR/prompt-$sys-decision.txt")" ) >> "$AI_LOG" 2>&1
  local rc=$?
  if [ $rc -ne 0 ]; then
    ai_log "[decision-agent] $sys exited $rc — emit-brief.py will fall back"
  fi
  return $rc
}

# ── Adjudicator critic (risk triad, one cheap call, tradable days only) ──
# Second opinion on a fresh decision.json: one LLM pass as aggressive +
# neutral + conservative in a single prompt (TradingAgents risk-triad pattern,
# compressed). adjudicate.py merges: may add risk flags, flip missed block-rule
# violations to HOLD, note cross-system conflicts (never forces HOLD on
# conflict alone, never creates/upgrades tradable calls). Missing/failed critic
# degrades to skipped/uncontested inside adjudicate.py — never fails the job.
# Usage: ai_adjudicate <system> <decision-out>
ai_adjudicate() {
  local sys="$1" decision_out="$2"
  [ -f "$decision_out" ] || return 0
  local trading_date critic_out
  trading_date=$(TZ="America/New_York" date +%F 2>/dev/null || date +%F)
  critic_out="$AI_STATE_DIR/critic-$sys.json"
  rm -f "$critic_out"
  # Cross-system context for the critic (best-effort; fetch failure noted inline)
  python3 "$AI_TEAM_DIR/adjudicate.py" --system "$sys" --decision-file "$decision_out" \
    --state-dir "$AI_STATE_DIR" --dashboard "$AI_DASH" --api-key "$AI_KEY" --fetch-only \
    >> "$AI_LOG" 2>&1 || true
  cat > "$AI_STATE_DIR/prompt-$sys-critic.txt" <<EOF
[CURRENT DATE: $trading_date (America/New_York trading date)]

You are the AI Team risk critic for system "$sys" (model $AI_MODEL). A decision
agent just wrote $decision_out. Read it plus decision-rules.md (BINDING, especially
§adjudicator), $AI_STATE_DIR/snapshot-$sys.md (source of truth for figures),
and $AI_STATE_DIR/cross-$sys.json (today's OTHER-system tradable calls, if any).

TASK: argue all three risk sides in ONE pass, then adjudicate:
- AGGRESSIVE: where is upside left on the table by HOLDs? (observation only)
- NEUTRAL: is each tradable call rule-grounded and source-backed?
- CONSERVATIVE: which tradable call violates (or stretches) a BINDING block rule?
Then write ONLY this JSON to $critic_out (valid JSON, no fences):
{"verdict": "confirm|challenge",
 "notes": ["<=3, one line each"],
 "extra_risk_flags": {"SYM": ["<=2 flags"]},
 "missed_blocks": [{"symbol": "SYM|overall", "rule": "<binding rule id>", "detail": "<=200 chars with the actual value>"}],
 "cross_system": ["<=3 conflict notes, informational only"]}
RULES:
- missed_blocks ONLY for BINDING block rules the agent demonstrably violated
  (cite the rule id + the number that triggers it). Conflict with another system
  alone is NEVER a block — note it in cross_system instead.
- Never invent a tradable call, never upgrade HOLD/REVIEW, never invent numbers:
  quote only the decision/snapshot/cross files. Unknown = omit.
- Empty hands: {"verdict": "confirm", "notes": [], "extra_risk_flags": {}, "missed_blocks": [], "cross_system": []}.
EOF
  ai_log "[critic] $sys starting (timeout=$AI_BRIEF_TIMEOUT, model=$AI_MODEL)"
  ( cd /home/herbert/financial-assistance && /usr/bin/timeout --signal=TERM --kill-after=$AI_KILL_AFTER $AI_BRIEF_TIMEOUT \
    "$AI_OPENCODE" run --auto \
    -m "$AI_MODEL#$AI_VARIANT" \
    "$(cat "$AI_STATE_DIR/prompt-$sys-critic.txt")" ) >> "$AI_LOG" 2>&1
  if [ $? -ne 0 ]; then
    ai_log "[critic] $sys exited non-zero — adjudicate.py will mark skipped"
  fi
  AI_MODEL="$AI_MODEL" AI_VARIANT="$AI_VARIANT" python3 "$AI_TEAM_DIR/adjudicate.py" \
    --system "$sys" --decision-file "$decision_out" --state-dir "$AI_STATE_DIR" \
    --dashboard "$AI_DASH" --api-key "$AI_KEY" --critic-file "$critic_out" \
    >> "$AI_LOG" 2>&1 || ai_log "[critic] $sys merge non-zero (emit still proceeds)"
  return 0
}

# ── Emit: validate decision JSON + POST to dashboard ─────────────────
ai_emit_decision() {
  local sys="$1" decision_file="$2"
  mkdir -p "$AI_STATE_DIR"
  AI_MODEL="$AI_MODEL" AI_VARIANT="$AI_VARIANT" python3 "$AI_TEAM_DIR/emit-brief.py" \
    --system "$sys" --kind decision --brief-file "$decision_file" \
    --dashboard "$AI_DASH" --api-key "$AI_KEY" >> "$AI_LOG" 2>&1
  return $?
}
