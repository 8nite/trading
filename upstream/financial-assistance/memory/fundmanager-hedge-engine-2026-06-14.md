---
date_modified: 2026-06-14
tags: [fundmanager, hedging, beta, spy-short, sector-etf, telegram-bot, no-etf]
status: shipped
---

# FundManager Hedge Engine — Shipped 2026-06-14

## What was built

Two phases from the architecture-v2 doc were delivered in one session:

### Phase A — No-ETF constraint

- `.claude/skills/market-learning/SKILL.md` updated: when identifying sector
  tailwinds, name **specific stocks** (NVDA, MSFT) not sector ETFs (XLK).
  ETF fallbacks are explicitly disallowed.
- `.claude/skills/adaptive-trading/SKILL.md` updated: position type now
  includes `Hedge` action, instruments are single stocks, ETFs allowed only
  as **temporary hedges**. The skill now references the hedge CLI in
  section 4.1.

Rationale: direct ownership eliminates ETF expense ratio (~10-30 bps),
tracking error (~5-50 bps), and fund-flow noise. Diversification is earned
by holding 8-12 uncorrelated single names, not by buying a wrapper.

### Phase D — Hedge ratio calculator

`algo-trading/risk/hedge.py` (~440 lines) provides:

- `compute_hedge(method="spy_short"|"sector", hedge_pct=0.5)` —
  fetches current positions from Alpaca, computes 60-day betas vs SPY
  via OLS on daily returns, and returns a `HedgeRecommendation`.
- `HedgeRecommendation` dataclass with `format_telegram()` for HTML output
  and a `net_book_beta_after` computed property.
- Two methods:
  - **`spy_short`**: short a single SPY position to neutralize book beta
    (default 50% partial hedge).
  - **`sector`**: short per-sector SPDRs (XLK, XLE, XLF, etc.) based on
    the GICS sector of each long position.
- Sector mapping includes a normalization layer (yfinance uses different
  sector names than GICS) plus a static fallback map for known paper-account
  tickers.

`scripts/compute_hedge.py` (~95 lines) is a thin CLI wrapper:

```bash
scripts/compute_hedge.py                       # 50% SPY short
scripts/compute_hedge.py --pct 100             # full neutralization
scripts/compute_hedge.py --method sector       # sector ETF shorts
scripts/compute_hedge.py --json                # machine-readable
scripts/compute_hedge.py --send-telegram       # push to Telegram
```

Telegram bot (`algo-trading/ai/chat.py`):

- New `/hedge [method] [pct]` command. Accepts `spy_short`/`sector` and
  percentages as `50`, `50%`, or `0.5`. Default: `spy_short 50%`.
- `/hedge buy` / `/hedge skip` lifecycle stubs — execution is queued for
  the next cron pass (we did not auto-execute because the user explicitly
  said "we dont want high frequency trading" — recommendation only).
- `/help` updated to document the new command.
- LLM-callable tool `compute_hedge_recommendation` exposed in
  `ai/tools/stock_tools.py` for agent-driven hedge analysis.

## Verified live outputs (paper account, 2026-06-14)

Current state: 12 positions, $49,479 deployed, portfolio beta 0.82, book
beta-dollar $40,815.

### Method: SPY short, 50% (default)

```
🛡 <b>FundManager — Hedge Recommendation</b>
<i>Method: spy_short  |  Hedge: 50% of book beta</i>

Book state:
  Market value:       $49,479.31
  Portfolio beta:     0.82
  Book beta-dollar:   $40,814.62

Recommended hedge:
  • Short SPY — 27 shares ($20,027.25)
    Neutralize 50% of book beta via market index short

Result: net book beta 0.82 → 0.41
Est. borrow cost: $200.27/yr (at 1% APR on short notional)
```

### Method: SPY short, 100% (full neutralization)

```
Recommended hedge:
  • Short SPY — 55 shares ($40,796.25)

Result: net book beta 0.82 → 0.00
```

### Method: sector ETF shorts, 50%

```
Recommended hedge (6 legs):
  • Short XLI  — 34 shares ($5,990.12)   Industrials, 2 positions
  • Short XLP  — 27 shares ($2,317.14)   Consumer Staples, 2 positions
  • Short XLY  — 30 shares ($3,498.00)   Consumer Discretionary, 1 position
  • Short XLK  — 31 shares ($5,728.80)   Information Technology, 3 positions
  • Short XLV  — 14 shares ($2,153.34)   Health Care, 2 positions
  • Short XLF  — 20 shares ($1,066.80)   Financials, 1 position
```

## Implementation notes

- Beta is computed in-process via `yfinance.Ticker.history(period="90d")`
  and OLS regression. Matches the pattern in `signals/cross_asset.py:155`.
- All sector mappings (yfinance→GICS) live in `risk/hedge.py`. The static
  fallback map covers 25 tickers seen in the paper account; new tickers
  hit yfinance first.
- `HedgeRecommendation.format_telegram()` produces HTML-safe output for
  Telegram; same format used by both the CLI and the bot.
- The bot's `/hedge` command does **not** auto-execute. The user must
  either (a) wait for the next cron pass to place the recommended shorts,
  or (b) run the CLI directly. This matches the user's "we dont want high
  frequency trading" preference.

## What was NOT built (still in the architecture backlog)

- Phase B — Multi-sleeve framework (4 sleeves: Momentum, Catalyst, Value,
  MacroTilt). Designed but not implemented. Estimated 1-2 weeks.
- Phase C — Macro event layer (daily Investing.com brief + black-swan
  detector). Designed but not implemented. Estimated 1 week.
- Phase E — Telegram `/halt`, `/reduce`, `/sleeves`, `/regime` commands.
  Designed but not implemented.
- Phase F — Vol-targeting + drawdown circuit breakers.
- Phase G — Observability stack (Prometheus, structured alerts).

The hedge engine is the **first** of the seven architecture phases. It
gives the system a concrete new capability (analysis-only macro-aware
hedging) without committing to the full multi-sleeve rebuild.

## How to use

From the command line:
```bash
cd /home/herbert/financial-assistance
set -a; source .env; set +a
algo-trading/.venv/bin/python3 scripts/compute_hedge.py --send-telegram
```

From Telegram (after the bot is restarted):
```
/hedge                  # 50% SPY short
/hedge spy_short 100    # full neutralization
/hedge sector 50        # 50% sector ETF shorts
/hedge 0.25             # 25% partial hedge (light)
/hedge buy              # acknowledge the recommendation
/hedge skip             # discard
```

To execute the recommendation on Alpaca paper, place the recommended short
orders manually via the Alpaca UI (no auto-execution by design).
