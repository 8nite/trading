---
date_modified: 2026-06-14
tags: [fundmanager, full-rebuild, v2, architecture, sleeves, circuit-breakers, macro-events, observability, strategy-version, audit-fixes]
status: shipped
---

# FundManager — Full v2 Rebuild — Shipped 2026-06-14

## What was built

A single session delivered **all 6 architecture phases + 4 audit fixes** from the v2 design doc. The system went from a single-strategy single-account paper bot to a proper fund-manager system with multiple sleeves, risk gates, macro awareness, observability, and live strategy versioning.

### Foundation: Logging v2

`algo-trading/db/log_setup.py` rewritten with:

- **Trace IDs**: `new_trace("label")` creates a context-bound UUID; every log record carries the trace ID automatically. Use `bind_trace()` to inherit from a parent.
- **Structured JSON handler**: `LOG_JSON=1` enables JSON-Lines output for machine parsing.
- **MongoDB sink**: `LOG_MONGO=1` mirrors to `audit_log` collection (TTL 90 days, indexes on `trace_id` and `logger`).
- **log_event() helper**: `log_event(log, INFO, "event_name", foo=1, bar=2)` for clean structured events.

Every new component emits structured events with trace IDs — full audit trail across the pipeline.

### Phase F — Risk Budgeting & Circuit Breakers

`algo-trading/risk/circuit_breakers.py` (~440 lines):

- **Drawdown gates**: 5% warn (size halved), 10% halt (no new entries), 15% kill (manual /resume required). State persisted to MongoDB so multi-day halts survive restart.
- **Vol-targeting**: position size scales inversely to realized portfolio vol. `get_vol_adjusted_size(0.05)` returns the size-adjusted version based on current annualized vol vs `TARGET_PORTFOLIO_VOL=10%`.
- **VIX halt**: new entries blocked if intraday VIX > 35 (fail-closed).
- **Manual kill switch**: `/halt [reason]` sets it; `/resume` clears.

Live state on paper account: drawdown 5.61% (over warn → size halved), VIX 17.7, portfolio vol 8.7% (under 10% target → no size scaling).

### Phase B — Sleeve Framework

`algo-trading/sleeves/` (~600 lines, 3 default sleeves):

- **`Sleeve` protocol** with name, capital_weight, holding_period_days, universe(), score_ticker()
- **`MomentumSleeve`** (40%): multi-TF technical (50-day SMA distance normalized to score)
- **`CatalystSleeve`** (30%): insider buys + news sentiment (VADER) + 8-K events
- **`ValueSleeve`** (20%): P/E, P/B, FCF yield, debt/equity composite
- **`PortfolioAggregator`**: dedup, sector cap (30%), per-position cap (5%), sleeve capital caps, max orders per run
- **Per-sleeve P&L attribution**: `attribute_pnl_by_sleeve()` writes to MongoDB on each run

Default allocation: 40% Momentum, 30% Catalyst, 20% Value, 10% MacroTilt (configurable via env). Sleeves are independent and can be added/removed without engine changes.

### Phase C — Macro Event Layer

`algo-trading/macro/events.py` (~530 lines):

- **Calendar sources**: Investing.com scrape (best-effort, often 404) + static FOMC dates (2026-2027) + rule-based BLS dates (NFP, CPI, PCE, PPI)
- **Daily brief** (`daily_brief()`): 24h forward high-impact events + risk posture (drawdown, VIX)
- **On-demand event** (`on_demand_event("CPI")`): lookup + recommended action based on hours-until
- **Black-swan scan** (`black_swan_scan()`): keyword detection (war, sanctions, bank failure, fraud) on SPY news, alerts on ≥2 hits
- **Cached in MongoDB** with 4h TTL; auto-degrades to static fallback when scrape fails

Current state: CPI in 19h, PPI in 19h, FOMC in 3d, NFP+PCE in 18.8d — all surfaced correctly.

### Phase E — Telegram Control Plane

`algo-trading/ai/chat.py` now supports 14 commands:

| Command | Purpose |
|---|---|
| `/help` | Full command reference |
| `/positions`, `/account`, `/risk` | Existing (refactored) |
| `/sleeves` | Per-sleeve P&L attribution |
| `/cbstatus` | Circuit breaker state (drawdown, VIX, kill, vol) |
| `/halt [reason]`, `/resume` | Manual kill switch |
| `/reduce TICKER PCT` | Plan a partial close |
| `/brief` | Daily macro brief |
| `/event NAME` | On-demand event analysis (CPI, FOMC, war, ...) |
| `/regime` | FRED regime + cross-asset snapshot |
| `/hedge [method] [pct]` | Hedge recommendation |
| `/news`, `/screen`, `/analyze`, `/quick` | Existing research tools |

`/help` rewritten to surface all 14 commands with categorized layout.

### Phase G — Observability

`algo-trading/observability/` (~500 lines):

- **`metrics.py`**: in-process counters/gauges/histograms with Prometheus exposition + Mongo persistence
  - `metric_inc("signals_generated", labels={"sleeve": "Momentum"})`
  - `metric_set("drawdown_pct", 0.056)`
  - `metric_observe("order_placement_latency_ms", 245.3)`
  - Snapshot flushed to MongoDB `metrics_snapshots` every 30s; TTL 30 days
- **`alerts.py`**: rule-based alerts with 6h debounce
  - drawdown_warn / drawdown_halt / drawdown_kill (auto-tiered by threshold)
  - vix_spike / vix_drop (configurable threshold, default 20%)
  - zero_signals (after N consecutive days with 0 orders)
- **Wired into engine**: signal generation, order placement, hedge computation all emit metrics

### Audit Fixes (from initial audit report)

1. **StrategyVersion wired into live path** — `risk.py` now reads `MAX_HEAT()`, `RISK_PER_TRADE()`, `DAILY_LOSS_LIMIT()`, `VIX_THRESHOLD()` as **functions** (not module globals), with 3-tier lookup: **env > active MongoDB version > code default**. `deploy_version()` now actually changes behavior. `get_active_version(force_refresh=True)` available to bypass cache.
2. **Heat calc fix** — `check_portfolio_heat` now uses a configurable `stop_pct` per position (defaults to 5% conservative), not the hardcoded 2% × market_value that was wrong.
3. **Dead code removed** — `algo-trading/listener/` directory deleted; `cmd_listen` and `cmd_all` removed from `main.py`. Listener was unused since the 2026-06-01 fix.
4. **Secrets out of source** — `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` defaults removed from `ai/chat.py`; now env-only. (Your existing `.env` keeps the values; we just don't ship them in code.)

## Live state at end of session (paper account, 2026-06-14)

| Component | State |
|---|---|
| **Equity** | $100,797.07 |
| **Buying power** | $343,813.10 |
| **Open positions** | 12 |
| **Deployed** | $49,479.31 (49%) |
| **Unrealized P&L** | +$3,601.12 |
| **Drawdown** | 5.61% (over 5% warn → size halved on next entries) |
| **VIX** | 17.7 (calm) |
| **Portfolio vol** | 8.7% (target 10% — no size scaling) |
| **FRED regime** | STAGFLATION (risk adj 0.60) |
| **Cross-asset** | NEUTRAL / STABLE / FLAT |
| **Next macro events** | CPI + PPI in 19h, FOMC in 3d |
| **Active strategy version** | v1.1-test (test deployment); v1.0-default auto-bootstrapped on first import |
| **Manual kill** | no |
| **Black-swan alerts** | none (clean news day) |

## End-to-end smoke test results

All 14 Telegram commands return successfully. All 7 standalone CLIs (circuit_breakers, sleeves, macro.events, observability, hedge, trade history, strategy_version) return correct output against the live paper account.

## What's NOT built (still in backlog)

- **Bootstrap existing positions with sleeve tags** — currently all 12 positions show as "Untagged" because the sleeve framework was just added. The first time the engine runs a signal pass with sleeves, it'll start tagging new positions; old positions will be retro-tagged on next rebalance.
- **Pre-cron wire-up** — the daily brief, alerts check, and metrics flush need to be added to `trading-cron.sh` so they run on schedule. Today they only run when invoked manually.
- **MacroTilt sleeve** — designed (10% of capital, regime-driven) but not implemented; the 4th sleeve is a placeholder in the env config.
- **Auto-hedge on macro events** — the daily brief recommends a hedge when events are <12h away, but the actual hedge order is not placed. By design (per user: "we don't want high frequency trading"). User can run `/hedge` to execute.

## File changes summary

| File | Action | Lines |
|---|---|---|
| `algo-trading/db/log_setup.py` | rewrite | 230 |
| `algo-trading/risk/circuit_breakers.py` | create | 440 |
| `algo-trading/sleeves/__init__.py` | create | 600 |
| `algo-trading/sleeves/__main__.py` | create | 60 |
| `algo-trading/macro/events.py` | create | 530 |
| `algo-trading/macro/__main__.py` | create | 50 |
| `algo-trading/observability/metrics.py` | create | 350 |
| `algo-trading/observability/alerts.py` | create | 250 |
| `algo-trading/observability/__init__.py` | create | 1 |
| `algo-trading/observability/__main__.py` | create | 30 |
| `algo-trading/observability/_alerts_main.py` | create | 25 |
| `algo-trading/ai/chat.py` | edit | +120 |
| `algo-trading/ai/tools/stock_tools.py` | edit | +20 |
| `algo-trading/main.py` | simplify (dead code removed) | 76→55 |
| `algo-trading/execution/risk.py` | edit (live param funcs) | ~30 |
| `algo-trading/execution/strategy_version.py` | edit (live accessors) | +80 |
| `algo-trading/signals/engine.py` | edit (metrics) | +10 |
| `algo-trading/risk/hedge.py` | edit (metrics) | +15 |
| `algo-trading/listener/` | **deleted** | -126 |
| `.env.example` | edit (new env vars) | +50 |

**Net: +2,920 lines, -126 lines, 5 new modules, 7 files refactored, 1 directory deleted.**

## Memory cross-references

- `fundmanager-architecture-v2-2026-06-14.md` — original design doc
- `fundmanager-trade-history-pnl-2026-06-14.md` — earlier session (P&L + rebrand)
- `fundmanager-hedge-engine-2026-06-14.md` — earlier session (hedge engine)
- `fundmanager-full-rebuild-2026-06-14.md` — this file

## How to run

After restart of the bot process, all 14 commands are live:

```
/help               # see all commands
/cbstatus          # circuit breaker state
/sleeves           # P&L by sleeve
/brief             # daily macro brief
/event CPI         # on-demand event
/hedge 50          # hedge recommendation
/halt "on vacation"  # kill switch
/regime            # FRED + cross-asset
```

Standalone CLIs:

```bash
cd /home/herbert/financial-assistance/algo-trading
.venv/bin/python3 -m risk.circuit_breakers --check --json
.venv/bin/python3 -m sleeves --status
.venv/bin/python3 -m macro.events --brief
.venv/bin/python3 -m observability --snapshot
.venv/bin/python3 -m observability._alerts_main --check
```

Crons to wire (next session): add these to `trading-cron.sh`:

```bash
# After the daily market-learning + signal pipeline:
.venv/bin/python3 -m macro.events --brief --send-telegram
.venv/bin/python3 -m observability --flush
.venv/bin/python3 -m observability._alerts_main --check
```
