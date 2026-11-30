---
title: Cronjobs
tags:
  - memory
  - project
  - cronjobs
aliases:
  - Project Cronjobs
---

# Cronjobs

> [!info]
> This note records the scheduled cronjobs configured for this project.

## Daily 1pm ET / 13:00 ET Cronjob

- **Schedule**: Monday to Friday at 13:00 ET (server local time)
- **Method**: System crontab invoking `scripts/trading-cron.sh`
- **Tool**: opencode CLI (`/home/herbert/.opencode/bin/opencode run`)
- **Model**: `opencode/deepseek-v4-flash-free` (variant `max`)
- **UPDATED 2026-05-31**: Added 4 new pipeline steps (news scraper, signal pipeline, structured journals, AI agent review)
- **UPDATED 2026-06-27**: Added fundamentals refresh step (P1: SEC filings → LLM summaries)
- **Full pipeline** (in order):
  1. 📰 **News scraping** — Yahoo Finance RSS → `market-learning/memory.md` (2 min timeout)
  2. 🏛 **Fundamentals refresh (P1)** — `signals.fundamentals --refresh-watchlist` — pulls latest 10-K/10-Q/8-K for current Alpaca positions + recent signals, LLM-summarizes, persists to `fundamental_research` (3 min timeout, capped at `FUNDAMENTALS_LLM_MAX_PER_RUN=10` LLM calls)
  3. 📊 **Signal pipeline** — `main.py run` (ETL + signals/engine.py + debate + trade execution) (10 min timeout)
  4. 🧠 **market-learning** skill — macro intelligence, sector tailwinds/headwinds
  5. 📈 **adaptive-trading** skill — Alpaca account check, stock screening, trade execution
  6. 📬 **telegram-notify** skill — Daily Trading Report
  7. 📋 **Structured journal conversion** — `trade_schema.py` converts markdown journals to JSON
  8. 🤖 **AI Agent review** — Position + risk assessment via AI agent
  9. 🕸️ **Graphify** — knowledge graph rebuild (only if memory files changed)

## Crontab Entry

```cron
0 13 * * 1-5 /home/herbert/financial-assistance/scripts/trading-cron.sh
```

Note: 13:00 server local time (EDT/ET). The server timezone is America/Toronto (EDT), so this is 1:00 PM ET = 17:00 UTC.

## Regulatory Shadow Collection (weekdays 17:35 ET)

- **Schedule**: Monday to Friday at 17:35 America/Toronto, after the US
  equity close.
- **Method**: System crontab invokes `scripts/regulatory-shadow-cron.sh`.
- **Scope**: CFTC COT for COMEX Gold and NYMEX WTI Physical plus metadata-only
  SEC Schedule 13D filings for the Fund Manager candidate universe.
- **Boundary**: The wrapper never invokes Fund Manager scoring, debate, orders,
  positions, or risk logic. It writes only the local regulatory audit and the
  authenticated dashboard `regulatory-shadow` ingest collections.

### Crontab entry

```cron
35 17 * * 1-5 REGULATORY_SHADOW_ENABLED=1 /bin/bash /home/herbert/financial-assistance/scripts/regulatory-shadow-cron.sh >> /home/herbert/financial-assistance/logs/regulatory-shadow.log 2>&1
```

### Guardrails and rollback

- `REGULATORY_SHADOW_ENABLED=1` arms collection. The wrapper captures this
  value before sourcing `.env`, so replacing it with `0` is a reliable,
  immediate no-op kill switch.
- It requires `INGEST_API_KEY`, takes
  `.cron_locks/regulatory-shadow.lock` with non-blocking `flock`, and runs the
  collector under a 180-second timeout with a 30-second kill-after grace.
- The script logs to `logs/regulatory-shadow.log`; local immutable provenance
  is `~/.financial-assistance/regulatory-shadow/runs.jsonl`.
- The pre-install crontab backup is mode 600:
  `~/cron-backups/crontab-pre-regulatory-shadow-20260907T153114-0400.txt`.
  Restore that file only when removing this schedule is explicitly intended.

See [[regulatory-shadow-data-2026-09-06]] and
[[regulatory-shadow-integration-proposal-2026-09-07]].

## Wrapper Script (`scripts/trading-cron.sh`)

The wrapper manages the full lifecycle:
- **Lock**: `flock` on `.cron_locks/trading-cron.lock` — non-blocking, prevents concurrent runs
- **Timeout**: 45m for main run, 10m for graphify update — with SIGTERM → SIGKILL after 30s
- **Retry**: 1 retry attempt on failure/timeout
- **Stale cleanup**: Kills opencode processes >2h old from previous failed runs
- **Log rotation**: Auto-rotates at 50MB, keeps last 5 rotated logs
- **Graphify**: Only runs if memory files changed since last run

```bash
/usr/bin/timeout --signal=TERM --kill-after=30s 45m \
  $OPENCODE run --dangerously-skip-permissions \
  -m "$MODEL" --variant "$VARIANT" \
  "Run the market-learning skill: /market-learning. Then run the adaptive-trading skill: /adaptive-trading. Then notify me via Telegram with a summary of the market insights and trading decisions made today: /telegram-notify." \
  >> "$LOG" 2>&1
```

### Known Issues & History

- **2026-05-14**: Session hung at "Check graphify install" (model tried bash tool unavailable in opencode). No END marker written — cleanup trap fired. Next day's run proceeded.
- **2026-05-15/18**: Opencode started but got stuck at `> planner · deepseek-v4-pro` without executing skills. Sessions eventually timed out. Resolved by model fix.
- **2026-05-19**: Both attempts timed out (exit=124 then exit=137). Stale opencode process was killing performance.
- **2026-05-19 Fix**: Changed model from `opencode-go/deepseek-v4-pro` (variant high) to `opencode/deepseek-v4-flash-free` (variant max), which correctly loads and runs all Claude Code skills. Also improved stale process cleanup.
- **2026-05-21**: Model name was wrong (`opencode/qwen3.6-plus-free` was not a valid model). Both attempts failed immediately with exit=1. Script fixed to use correct model name.
- **2026-05-22**: First clean successful run after model fixes: completed in ~9 minutes.

## Daily Trading Report (Telegram)

See `AGENTS.md` section "Daily Trading Report — Telegram Format" for P&L Summary formatting rules.

## Verification

Check `crontab -l` to confirm the entry is still installed.

Related: [[MEMORY|Memory Index]]

## Algo-Trading System Review (Tue & Fri 16:30 ET)

- **Schedule**: Tuesday and Friday at 20:30 UTC (4:30 PM ET)
- **Method**: System crontab invoking `algo-trading/scripts/algo-trading-review.sh`
- **Tool**: Claude (`/home/herbert/.local/bin/claude -p`)
- **Prompt**: `/home/herbert/financial-assistance/algo-trading/scripts/review-prompt.txt`
- **Logs**: `/home/herbert/financial-assistance/logs/algo-trading-review.log`
- **Memory output**: `memory/trading-journal/system-reviews/YYYY-MM-DD.md`
- **Steps**: Read logs → Query MongoDB → Check Alpaca → Check AV Proxy quota → Analyze issues → Suggest improvements → Send Telegram → **Write to memory**

### Review Workflow

The review analyzes the algo-trading system health over the prior period:
- Log errors, warnings, anomalies
- Signal generation consistency and BUY threshold effectiveness
- Portfolio concentration risk and position-level P&L
- Infrastructure health (MongoDB reconnects, AV Proxy quota, listener uptime)
- Tuning opportunities with actionable suggestions

### Memory Persistence (Added 2026-05-12)

Starting May 12, 2026, the review writes findings to `memory/trading-journal/system-reviews/` as an Obsidian markdown note. This feeds the graphify knowledge graph so future trading sessions can learn from system-level issues without re-reading raw logs.

The note format includes:
- **System Health** — metrics table with status indicators
- **Run History** — last 7 days of signal generation
- **Portfolio Status** — equity, deployment, concentration and bleeding alerts
- **Issues Found** — grouped by severity (Critical/Moderate/Latent)
- **Tuning Action Items** — prioritized table with status tracking
- **Decisions Applied** — log of tuning changes since last review

Related: [[../../algo-trading/scripts/review-prompt.txt|Review Prompt]], [[../trading-journal/system-reviews|System Reviews]]

## Weekly Thesis Review (Fri 18:00 ET)

- **Schedule**: Friday at 18:00 ET (22:00 UTC)
- **Method**: System crontab invoking `scripts/cron-thesis-review.sh`
- **ADDED 2026-06-27**: AI Berkshire × FundManager port
- **Script**: `algo-trading/tools/thesis_review.py`
- **Logs**: `/home/herbert/financial-assistance/logs/thesis-review.log`
- **Output**:
  - Updated Health Score block in each `memory/trading-journal/thesis/{TICKER}.md`
  - Sell-overlay signal file at `memory/market-signals/thesis_review_signals.json` (tickers with health ≤ 4)
- **Engine integration**: `signals/engine.py` reads the overlay before order placement; any ticker in the overlay has new BUYs blocked with `status=blocked_thesis`
- **Backfill grace**: thesis files with `status: backfilled` frontmatter get a 30-day grace before the SELL signal is emitted (prevents auto-closing freshly-retro-apply'd positions)

### Cost Controls

- `THESIS_REVIEW_USE_LLM=false` (default) — fast rule-based scoring (TBD = falsified). Safe for weekly cron.
- `THESIS_REVIEW_USE_LLM=true` — uses DeepSeek V4 Pro (opencode-go, variant=max) for richer scoring. ~60s per holding.
- `THESIS_REVIEW_LLM_MAX=10` (default) — cap LLM calls per run.

### Crontab Entry

```cron
0 22 * * 5 /home/herbert/financial-assistance/scripts/cron-thesis-review.sh
```

22:00 UTC = 18:00 EDT / 17:00 EST.

## Weekly Factor Research (Sat 10:00 ET)

- **Schedule**: Saturday at 10:00 ET (14:00 UTC)
- **Method**: System crontab invoking `scripts/cron-factor-research.sh`
- **ADDED 2026-06-28**: QuantMind × FundManager port
- **Script**: `algo-trading/research/cli.py` (`python -m research --refresh`)
- **Logs**: `/home/herbert/financial-assistance/logs/factor-research.log`
- **Pipeline**: arXiv API → PDF download (pymupdf) → text clean → LLM extract via `llm_router` → MongoDB `factor_research` collection
- **Output**: structured `Factor` records (one per paper) with name, signal construction, reported Sharpe, regime notes, confidence
- **Debate wiring**: `_get_factor_research_context()` in `signals/agents/debate.py` injects top-5 most relevant factors as `=== FACTOR RESEARCH (recent arXiv q-fin.* papers, cited) ===` block
- **Renaissance adjustment**: +0.05 per matching factor with reported_sharpe > 0.5 (capped at +0.10); -0.05 per factor flagging stress/crash regime

### Cost Controls

- `FACTOR_RESEARCH_LLM_MAX_PER_RUN=8` (default) — cap LLM calls per run
- `LLM_DAILY_COST_CAP_USD=10.0` (global, router-enforced)
- `FACTOR_RESEARCH_CACHE_TTL_DAYS=30` — re-extraction window
- `FACTOR_RESEARCH_DEFAULT_DAYS_BACK=14` — discovery window
- `FACTOR_RESEARCH_MAX_RESULTS=20` — hard cap on papers per run
- `FACTOR_RESEARCH_CATEGORIES=q-fin.PM,q-fin.ST,q-fin.CP,q-fin.GN,q-fin.MF,q-fin.TR,q-fin.EC` — broad q-fin.*

### Crontab Entry

```cron
0 14 * * 6 /home/herbert/financial-assistance/scripts/cron-factor-research.sh
```

14:00 UTC = 10:00 EDT / 09:00 EST.

### Health Formula

```
health = 10 − (⚫×3) − (🔴×2) − (🟡×1) − (red_line_breach×5)
floored at 1
```

| Health | Action |
|---|---|
| 9-10 | Add |
| 7-8 | Hold |
| 5-6 | Hold with vigilance |
| 3-4 | Trim 50% |
| 1-2 | Sell (emitted to overlay) |
