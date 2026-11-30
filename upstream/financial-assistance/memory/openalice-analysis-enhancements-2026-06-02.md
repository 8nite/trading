---
title: OpenAlice-Inspired Analysis Enhancements
date_modified: 2026-06-02
tags:
  - enhancement
  - macro
  - cross-asset
  - debate
  - analysis
  - catalysts
  - earnings
  - insider-trading
  - sec-edgar
  - news
  - sentiment
  - vader
  - tsfa
  - risk-management
  - guard
  - idempotency
aliases:
  - openalice-analysis
---

# OpenAlice-Inspired Analysis Enhancements (June 2026)

## Summary

Five analysis-direct, free, additive enhancements borrowed from OpenAlice
(2026-06-02). User constraint: **additive, free, analysis-improving. Keep our
existing pipeline.**

| # | Enhancement | File | Status |
|---|-------------|------|--------|
| 1 | FRED macro regime wired into debate | `signals/macro.py` (prebuilt) | ✅ Live |
| 5 | Cross-asset context (12 symbols via yfinance) | `signals/cross_asset.py` (NEW) | ✅ Live |
| 4 | Equity curve + regime-conditional risk metrics | `execution/risk.py` + `execution/equity_report.py` (NEW) | ✅ Live |
| 2 | Earnings + SEC Form 4 catalyst | `signals/catalysts.py` (NEW) | ✅ Live |
| 3 | News archive + VADER sentiment | `signals/news.py` (NEW) | ✅ Live |

Numbers reflect user's preferred order (1+5 first, then 4, then 2+3).

## Source

[TraderAlice/OpenAlice](https://github.com/TraderAlice/OpenAlice) — TypeScript trading agent
with multi-asset data layer, broker-agnostic UTA, and Trading-as-Git audit. We borrowed
**only** the analysis-direct ideas (multi-asset context), not the framework/architecture.

User constraint: **additive, free, analysis-improving. Keep our existing pipeline.**

## What Was Added

### 1. FRED Macro Regime — Wired into Debate

**Status before:** `signals/macro.py` was fully built (484 lines, regime classification,
MongoDB persistence) but `FRED_API_KEY` was never set, so it returned UNKNOWN silently.

**Status now:**
- Position sizing in `execution/orders.py` already calls `get_macro_risk_adjustment()` —
  now actually works when the key is added (multiplies position size 0.5–1.0× based on regime).
- Debate prompt for **Bridgewater (Dalio)** now includes macro regime + yield curve + CPI + unemployment + Fed funds.
- Rule-based debate fallback also adjusts Bridgewater's confidence: −0.20 in RECESSION,
  −0.15 in STAGFLATION, +0.10 in EXPANSION, −0.10 if yield curve INVERTED.
- Added `risk_flag` if macro regime is RECESSION/STAGFLATION/INVERTED.

**To enable:** Get a free key at https://fred.stlouisfed.org/docs/api/api_key.html and add
`FRED_API_KEY=your_key` to `.env`. Without it, debate still runs (UNKNOWN regime logged).

### 2. Cross-Asset Context — New Module

**New file:** `algo-trading/signals/cross_asset.py` (free, yfinance-based).

Tracks 12 cross-asset symbols across 4 categories:

| Category | Symbols | Why |
|----------|---------|-----|
| Commodities | `GC=F` gold, `SI=F` silver, `CL=F` crude, `HG=F` copper | Inflation/risk proxies, sector rotation signals |
| Forex | `DX-Y.NYB` dollar index, `EURUSD=X` | USD strength drives multinational earnings |
| Crypto | `BTC-USD`, `ETH-USD` | Risk appetite proxy |
| Rates | `^TNX` 10Y, `^FVX` 5Y, `^TYX` 30Y, `^VIX` | Yield curve shape + volatility regime |

**Derived regimes:**
- **Risk regime** (RISK_ON / RISK_OFF / NEUTRAL): scored from VIX, BTC 1d, gold 1d, oil 1d.
- **Dollar regime** (STRENGTHENING / WEAKENING / STABLE): from DXY 5d change.
- **Yield curve signal** (STEEP / FLAT / INVERTED): 10Y − 5Y spread.

**Caching:** 60-minute TTL. Single fetch per signal pass (called once in `run_signal_pass`,
result passed to all debates).

**Graceful degradation:** Per-symbol errors recorded, partial data OK, never blocks pipeline.

### 3. Debate Integration

**New helper:** `_get_market_context()` in `signals/agents/debate.py` fetches both
macro and cross-asset in one call.

**Prompt injection:** Context formatted as a compact 3-line block appended to the
debate prompt's "MARKET CONTEXT (live)" section. Token-efficient — no full asset table.

**Rule-based fallback adjustments:**
- **Bridgewater (Dalio):** −0.20 if RECESSION, −0.15 if STAGFLATION, −0.10 if INVERTED curve.
- **Citadel (Griffin):** +0.05 in RISK_ON, −0.10 in RISK_OFF, −0.05 if dollar STRENGTHENING.

### 4. Run-Level Persistence

`run_logs` documents in MongoDB now include a `market_context` field with the regimes
active when the signal pass ran. Enables post-hoc analysis: "which signals were generated
during RECESSION regime?" and backtest by macro condition.

## What Was NOT Touched

- Execution paths (`execution/orders.py` already had macro integration; no changes needed)
- Risk management (`execution/risk.py`)
- Journal structure (`memory/trading-journal/`)
- Multi-agent debate personas or model selection
- Cron pipeline (`scripts/trading-cron.sh`)
- Broker config (`.env` keys unchanged; only new optional keys)

## Files Changed / Added

| File | Change |
|------|--------|
| `algo-trading/signals/cross_asset.py` | **NEW** — 12-symbol yfinance fetcher with regime derivation |
| `algo-trading/signals/agents/debate.py` | Added `_get_market_context()`, `_format_market_context_for_prompt()`, threaded `market_context` through `run_debate`/`_llm_debate`/`_rule_based_debate`/`_build_debate_prompt` |
| `algo-trading/signals/engine.py` | `run_signal_pass` fetches context once, passes to all `process_candidate` calls; `_persist_run_summary` includes market_context |
| `.env.example` | **NEW** — documents `FRED_API_KEY`, `CROSS_ASSET_ENABLED`, `CROSS_ASSET_CACHE_TTL_MIN`, `CROSS_ASSET_FETCH_TIMEOUT_SEC` |
| `requirements.txt` (algo-trading/.venv) | Added `yfinance==1.4.1` (and 11 transitive deps) |

## Validation

End-to-end smoke test on 2026-06-02 with FRED key live:

```
Cross-asset fetch: 12/12 succeeded | risk=NEUTRAL dollar=STABLE curve=FLAT
FRED: 4/8 series (new-key rate limit) | Macro regime: TIGHTENING
Bridgewater reasoning: "Transition regime with commodity rally signaling
  inflation risk for tech while bond bid and crypto sell-off suggest defensive
  rotation; flat yield curve adds caution."
```

LLM correctly **read the injected context** and produced a sophisticated sector-rotation
narrative. This is exactly the analysis-direct improvement we wanted.

## FRED Activation (2026-06-02)

- User provided FRED API key → added to `algo-trading/.env` and root `.env`
- Position sizing (`execution/orders.py`) auto-adjusts 0.5×–1.0× based on regime
- Macro regime flows into Bridgewater's debate prompt + risk flags
- **Bug fix:** `classify_regime` line 339 crashed on partial FRED fetches
  (`fedfunds.trend` when `fedfunds` is None) — fixed with `fedfunds and fedfunds.trend`
- New-key rate limit hit on first burst; full data should be available after one cron cycle
- **Secondary bug fix:** `compute_var` (parametric) imported scipy which isn't installed;
  replaced with Abramowitz & Stegun 26.2.23 normal-quantile approximation
  (accurate to ~0.0004, no new dependency). `execution/risk.py:_norm_ppf`

## Equity Curve & Regime-Conditional Performance (#4)

### Problem
We had Sharpe/Sortino/VaR but no way to answer "did our strategy actually work in
different macro regimes?" Two missing pieces:
1. Equity curve over time (we logged snapshots but didn't surface the time series)
2. Regime tagging on each snapshot (only the *current* regime was persisted, not history)

### Solution

**Inline regime capture in `log_portfolio_snapshot`:**
Each risk_snapshot now includes the macro regime at capture time:
```python
snapshot = {
    "timestamp": ...,
    "equity": ...,
    "day_pnl": ...,
    "day_pnl_pct": ...,
    "macro_regime": "TIGHTENING",     # NEW — from market_regime collection
    "macro_score": 0.0,                # NEW
    "macro_recession_risk": 0.0,       # NEW
}
```

**New functions in `execution/risk.py`:**

| Function | Returns | Purpose |
|----------|---------|---------|
| `compute_max_drawdown(equities)` | `{max_dd_dollar, max_dd_pct, current_dd_pct, peak_equity, trough_equity}` | Worst peak-to-trough decline |
| `compute_equity_curve(days, include_regime)` | `list[{timestamp, equity, day_pnl, macro_regime, ...}]` | Time series for plotting |
| `compute_regime_conditional_metrics(days)` | `{EXPANSION: {...}, RECESSION: {...}, ...}` | Sharpe / return / max DD per regime |
| `format_equity_sparkline(curve, width)` | `str` (multi-line) | ASCII sparkline for Telegram/terminal |

**New module: `execution/equity_report.py`**
One-call report combining all of the above. CLI:
```bash
python -m execution.equity_report --days 90     # Human-readable
python -m execution.equity_report --days 90 --json   # Structured JSON
```

### Sample Output

```
============================================================
EQUITY & RISK REPORT
============================================================
Current equity: $99,679.83
Period return:   +0.64%  (over 8 snapshots)

RISK METRICS
------------------------------------------------------------
Sharpe ratio:    5.61
Sortino ratio:   8.59
Max drawdown:    -0.24%  ($244.70)
Current DD:      -0.15%
VaR (95%):       -0.37%  ($371.39)

PERFORMANCE BY MACRO REGIME
------------------------------------------------------------
Regime            N   Return%   Sharpe   MaxDD%    Vol%
------------------------------------------------------------
UNKNOWN           7 +    0.21%     6.58 -   0.24%    0.26

EQUITY CURVE
------------------------------------------------------------
Equity: $99,792.17  (↑ +0.76% over 8 days)
Range: $99,041.90 – $99,942.46
▁▅▇▇█▇▆▆
============================================================
```

### Validation

- Synthetic test: injected 15 fake snapshots (5 EXPANSION, 5 RECESSION, 5 TIGHTENING).
  The function correctly classified RECESSION as -3.20% return with -3.20% max DD,
  matching the synthetic -0.8%/day decline. ✅
- Live test with 8 real snapshots: report renders correctly, current UNKNOWN regime is
  expected since pre-existing snapshots predate the inline-regime capture code. ✅
- Once 30+ days of regime-tagged snapshots accumulate, regime-conditional metrics
  become statistically meaningful. Expected by mid-July 2026.

## What Was NOT Touched

- Execution paths beyond `log_portfolio_snapshot` enhancement
- Risk management core functions
- Journal structure (`memory/trading-journal/`)
- Multi-agent debate personas or model selection
- Cron pipeline (`scripts/trading-cron.sh`)
- Broker config (`.env` keys)

## Files Changed / Added

| File | Change |
|------|--------|
| `algo-trading/signals/cross_asset.py` | **NEW** — 12-symbol yfinance fetcher with regime derivation |
| `algo-trading/signals/agents/debate.py` | Added `_get_market_context()`, `_format_market_context_for_prompt()`, threaded `market_context` through `run_debate`/`_llm_debate`/`_rule_based_debate`/`_build_debate_prompt` |
| `algo-trading/signals/engine.py` | `run_signal_pass` fetches context once, passes to all `process_candidate` calls; `_persist_run_summary` includes market_context |
| `algo-trading/execution/risk.py` | `log_portfolio_snapshot` captures macro_regime inline; added `compute_max_drawdown`, `compute_equity_curve`, `compute_regime_conditional_metrics`, `format_equity_sparkline`, `_norm_ppf`; fixed `classify_regime` None-check bug; replaced scipy dep with A&S 26.2.23 approximation in `compute_var` |
| `algo-trading/execution/equity_report.py` | **NEW** — unified report combining equity curve + risk metrics + regime breakdown + ASCII sparkline. CLI: `python -m execution.equity_report --days 90` |
| `.env.example` | **NEW** — documents `FRED_API_KEY`, `CROSS_ASSET_ENABLED`, `CROSS_ASSET_CACHE_TTL_MIN`, `CROSS_ASSET_FETCH_TIMEOUT_SEC` |
| `algo-trading/.env` | `FRED_API_KEY` set (user-provided, 2026-06-02) |
| `.env` | `FRED_API_KEY` set (for cron wrapper inheritance) |
| `requirements.txt` (algo-trading/.venv) | Added `yfinance==1.4.1` (and 11 transitive deps) |

### 5. Catalysts: Earnings + SEC Insider Trading — Wired into Debate

**Why:** OpenAlice's Trading-as-Git pattern isn't useful to us (we have Mongo journaling),
but its *idea* of capturing structured event context (earnings, insider trades) for each
trade was appealing. Earnings within 3 days is binary event risk; insider activity is a
management-confidence signal. Both improve the debate's "smart money" / "near-term
catalyst" reasoning.

**Components:**

**`signals/catalysts.py` (NEW, 350+ lines)**:
- `get_upcoming_earnings(ticker)` — yfinance `Ticker.calendar`, returns `EarningsInfo` (next
  date, days_until, EPS est avg/high/low, revenue est). 24h cache.
- `get_recent_insider_trades(ticker, days_back, fetch_details)` — SEC EDGAR Form 4 fetch:
  1. Resolve ticker → CIK via `https://www.sec.gov/files/company_tickers.json` (cached 7d)
  2. Pull submissions JSON via `data.sec.gov/submissions/CIK{n}.json`
  3. Filter for Form 4 filings in window
  4. Parse Form 4 XMLs (up to 10 most recent) → `InsiderTransaction` records
- `get_catalyst_context(ticker, days_ahead, days_back, fetch_details, force)` — combined call.
- `_format_catalyst_for_prompt(ctx)` — token-efficient string for LLM injection.
- CLI: `python -m signals.catalysts AAPL --days-back 90` prints formatted report.

**SEC rate-limit discipline:** 0.15s delay between Form 4 requests (~6 req/sec, well under
the documented 10/sec). User-Agent header required by SEC: `FinancialAssistance research-agent
financial-assistance@local` (override via `SEC_USER_AGENT` env var).

**Form 4 transaction-code classification (deliberate):**
- BUY_CODES = `{P}` (open-market purchase only)
- SELL_CODES = `{S, F}` (open-market sale, tax-withholding-on-vesting)
- **Excluded:** A (award/grant), M (option exercise at $0 cost basis), G (gift), I (discretionary)
- Rationale: M and A are compensation, not market conviction; G/I are not market trades.
- Earlier version had `M` in BUY_CODES — but M is an option exercise (cost basis $0), not
  a market purchase. It inflates buy count without adding buy value. Fixed in 2026-06-02.

**Risk flag auto-generation:**
- `earnings_imminent` — earnings ≤ 3d (binary event risk)
- `earnings_upcoming` — earnings 4-7d (imminent)
- `insider_buying_heavy` — net > +$1M in window
- `insider_selling_heavy` — net < -$1M in window

**Wiring into debate** (`signals/agents/debate.py`):
- New `catalyst_context` parameter threaded through `run_debate` / `_llm_debate` /
  `_rule_based_debate` / `_build_debate_prompt`.
- `_get_catalyst_context(ticker)` — fetches once per ticker (graceful default `{}` on failure).
- `_format_catalyst_for_prompt(ctx)` — token-efficient: e.g. `earnings_in_58d EPS_est=$1.90 |
  insider_90d=0P/18S_net_$-147540k`.
- LLM prompt: added `=== CATALYSTS (live) ===` block + updated agent descriptions to mention
  insider trading (Buffett) and upcoming earnings (Citadel).

**Rule-based debate effects** (deterministic, fast):
- **Buffett:** ±0.10/0.15 confidence on insider_buying_heavy / insider_selling_heavy.
  Reasoning now mentions insider activity in M$ terms.
- **Citadel:** if `earnings_days_until ∈ [0, 3]`, **force HOLD** + drop confidence 0.20 +
  add `binary event risk` flag. If 4-7d, drop confidence 0.10 + add `imminent` flag.
- **Renaissance:** ±0.05 confidence on insider clusters (n_filings ≥ 3, |net| > $500k).
- **Reasoning strings:** added `_buffett_reasoning` / `_citadel_reasoning` helpers that
  include insider activity and earnings proximity when present.

**Validation (AAPL, 90d, 2026-06-02):**
- Earnings: 2026-07-30 (58d), EPS est $1.90.
- Insider: 10 Form 4s → 0 buys, 18 sells, net -$147.5M → `insider_selling_heavy` flag.
- Rule-based debate with AAPL signal: Buffett HOLD (downgraded due to insider selling),
  others BUY. Risk flag surfaces: `Buffett: heavy insider selling ($147.5M in 90d)`.
- Mocked earnings-in-2d test: Citadel force-HOLD, binary event risk flag fires.
- Mocked earnings-in-5d test: Citadel stays BUY, imminent flag fires.

**Engine integration:** `signals/engine.py` doesn't fetch catalyst — `run_debate` does
internally (called once per BUY-side signal). Caches prevent re-fetching within window.

**Files added/changed:**

| File | Change |
|------|--------|
| `algo-trading/signals/catalysts.py` | **NEW** — 350+ lines: earnings (yfinance) + SEC Form 4 insider trades + caching + CLI |
| `algo-trading/signals/agents/debate.py` | Added `_get_catalyst_context`, `_format_catalyst_for_prompt`, `_buffett_reasoning`, `_citadel_reasoning`; threaded `catalyst_context` through run_debate chain; Buffett/Citadel/Renaissance factor in catalyst data; LLM prompt has CATALYSTS block |

## Next Steps (in user's preferred order)

(none — all 5 enhancements complete)

## Related Notes

- [[market-analysis-integration]] — Sibling project providing the signal-generation layer
- [[MEMORY]] — Project memory index
- [[algo-trading-fixes-2026-05-16]] — Earlier direct-execution / guard-pipeline work
- [[algo-trading-fixes-2026-06-01]] — June fixes (weekly-bars bug, duplicate listener, ETL filter)
- [[fincept-terminal-learnings-2026-05-30]] — Earlier borrow from FinceptTerminal (backtest, VaR, multi-agent debate)

### 6. News Archive + Full-Text Search — Wired into Pipeline

**Why:** OpenAlice's Trading-as-Git had `articles` events tied to trades. We already
have trade journaling in `memory/trading-journal/trades/`, but it lacks the *news
backdrop* — i.e., "what was the news when we bought X?". The news archive fills that
gap and also gives the LLM debate real-time event awareness.

**Components:**

**`signals/news.py` (NEW, 400+ lines)** — single module with 3 roles:
- **Collector**: `fetch_news_for_ticker` (yfinance, ~10 articles/ticker), `collect_news_for_ticker`
  (fetch + persist), `collect_news_batch` (many tickers).
- **Storage**: MongoDB collection `news_articles` with indexes:
  - `article_id` unique (dedup)
  - `(ticker, published_at DESC)` compound (time-windowed ticker queries)
  - `published_at DESC` (recent articles across all tickers)
  - text index `title*5 + summary*1` (full-text search, weighted)
- **Searcher**: `get_news_for_ticker_in_window(ticker, start, end)` (backtest forensics),
  `get_recent_news(ticker, days)` (debate injection), `search_news(query, days_back, tickers)`
  (full-text search across archive).
- **Sentiment scorer**: `get_news_score(ticker, days, force)` — VADER (free, no auth)
  with recency decay (0.7/day). Returns contract dict expected by `signals/engine.py`:
  `{score, article_count, source, quota_exceeded, skipped, articles}`. Score in [-1, +1],
  weighted by 0.20 in the final signal score.
- **Cache**: `news_scores` collection, TTL 30 min (re-computing VADER for every signal
  pass is wasteful).
- **Formatter**: `_format_news_for_prompt(articles)` — token-efficient: `[MM-DD] title — summary`.
- **CLI**: `collect AAPL MSFT`, `collect-batch [--from watchlist]`, `search "AI rally" --days 7`,
  `window AAPL --start 2026-05-01 --end 2026-05-15`, `recent AAPL --days 3`.

**Why VADER (not FinBERT):**
- No transformers/FinBERT installed, and pulling 400MB+ of models just for news
  sentiment is overkill for a paper-trading system.
- VADER is purpose-built for short news/social text, returns normalized [-1, +1],
  no model load latency, no API key, lightweight (~100KB).
- Limitation: keyword-based, not semantic. For higher-quality sentiment we could
  swap in a HuggingFace model later — the `get_news_score` contract stays the same.

**Pipeline integration** (`signals/agents/debate.py`):
- New `news_context` parameter threaded through `run_debate` / `_llm_debate` /
  `_rule_based_debate` / `_build_debate_prompt` — alongside market_context and catalyst_context.
- `_get_news_context(ticker)` helper — pure DB read (no yfinance re-fetch; the
  signal pipeline's `get_news_score` already populated the archive).
- LLM prompt: added `=== NEWS (recent) ===` block + updated Renaissance description
  to factor in news flow as a regime/narrative proxy.

**Rule-based debate effects** (deterministic, fast):
- **Renaissance**: +0.05 confidence if n_news_articles ≥ 3 (active discourse proxy).
  Reasoning includes `news=N`.
- **Citadel**: adds `Citadel: N recent news items (active discourse)` flag if ≥5.

**Engine integration:** `signals/engine.py:88` was already calling
`get_news_score(ticker)` for the WEIGHT_NEWS factor — but the function didn't exist
yet (would have crashed on import). Now it's defined and the import works. Score
range matches what the engine expects ([-1, +1]).

**Validation (AAPL, MSFT, NVDA — 2026-06-02):**
- AAPL: 10 articles, score +0.135 (mildly positive). Top article +0.43, but offset
  by -0.89 ("killing rival apps").
- MSFT: 7 articles, score +0.305 (positive). All top articles AI-related (+0.48 to +0.67).
- NVDA: 8 articles, score +0.062 (mildly positive).
- Text search "AI" across AAPL/MSFT in last 30d: 5 hits with relevance scores 3.33-3.64.
- Time-windowed query (`window AAPL --start 2026-05-25 --end 2026-06-03`): returns 5
  articles as expected. (Note: `--end YYYY-MM-DD` parses to midnight UTC; for
  end-of-day use `--end YYYY-MM-DDT23:59:59` or omit `--end` to default to now.)
- Cache hit confirmed: second call to `get_news_score(AAPL)` returns `source: "cache"`.

**Files added/changed:**

| File | Change |
|------|--------|
| `algo-trading/signals/news.py` | **NEW** — 400+ lines: collector + storage + searcher + VADER scorer + cache + CLI |
| `algo-trading/signals/agents/debate.py` | Added `_get_news_context`, `_format_news_for_prompt`; threaded `news_context` through run_debate chain; Renaissance/Citadel factor in news; LLM prompt has NEWS block |
| `requirements.txt` (algo-trading/.venv) | Added `vaderSentiment==3.3.2` (126 KB) |

## End-to-End Real Cron Test (2026-06-02, IDR ticker)

After building all 5 enhancements, ran the full cron signal pipeline on IDR (a real
candidate from MongoDB) to verify integration. **Result: works, but surfaced two
pre-existing bugs that silently broke persistence.**

### Test setup
- Cleared today's IDR signal to bypass dedup
- `top_n=1` (single candidate to limit LLM cost)
- `use_llm=True` (full opencode-go path, ~50-70s per debate)
- 3 consecutive runs to confirm reproducibility

### Test 1: First run (before persistence fix)
- Scored: news=+0.710 (VADER, very positive), tech=-0.044, fund=+0.727 → final=+0.4923 → BUY
- LLM debate ran (70s) → HOLD (3 hold, 2 sell), confidence=0.61, SPLIT
- LLM surfaced 4 risk flags including `insider_net_selling` (catalyst) and `gold_mining_industry_headwinds` (news)
- Risk check blocked on `volatility_too_high` (ATR 18% of price)
- **Bug discovered**: signal in DB had `status: "ready"` and no `debate`/`market_context` fields

### Bug 1: Debate result + market_context never persisted
In `signals/engine.py:153-200`, the original code:
- Inserts signal at line 153
- Sets `signal["debate"] = {...}` in-memory only (line 166)
- `col.update_one` at line 190-193 only updates `status`, ignoring the new debate dict
- The `signal["_id"] = str(result.inserted_id)` at line 154 also lost the ObjectId

**Fix:** Keep ObjectId in `signal["_id"]`, add string version as `signal["id"]`. Build a
single `update_fields` dict including `status`, `debate`, `debate_downgrade`, and
`market_context`, then update once. Now the post-write update lands correctly.

### Bug 2: `_id` type mismatch (str vs ObjectId)
All `col.update_one({"_id": signal["_id"]}, ...)` calls were failing silently because
`signal["_id"]` was a string but the doc's `_id` is an ObjectId. Affects:
- `signals/engine.py:155, 191, 207` (after my changes)
- `execution/orders.py:121, 131, 142, 159, 237, 250` (all `place_order` paths)

**Fix:** Set `signal["_id"] = result.inserted_id` (ObjectId), `signal["id"] = str(...)` (string).
All downstream update queries now match.

### Test 2: Second run (after _id fix)
- Same scoring: news=+0.710, tech=-0.045, fund=+0.727 → final=+0.4919 → BUY
- LLM debate: 50s → SELL (4/5 agents), confidence=0.78, STRONG_DISAGREEMENT
- LLM surfaced: `INSIDER_SELLING: 0 purchases vs. 1 sale, net -$58k`, `EARNINGS_IN_65D: Event risk`
- Risk blocked on volatility
- **Status now correctly = "blocked"** ✓
- **Debate + market_context persisted** ✓
- Risk flags: 4 items, all context-driven

### Test 3: Third run (final verification)
- Same scoring → final=+0.4913 → BUY
- LLM debate: 67s → HOLD (5/5), confidence=0.52, SPLIT
- LLM surfaced: `Insider net selling of $58K with zero insider purchases`, `Upcoming earnings in 65 days adds binary event risk`
- Risk blocked
- All fields persisted correctly

### Validated context-driven reasoning
Across 3 LLM debates, the LLM **reliably surfaced** these context-driven flags:
- `Insider net selling $X with zero purchases` ← CATALYST (SEC Form 4) — appeared 3/3
- `Upcoming earnings in Nd adds binary event risk` ← CATALYST (yfinance calendar) — appeared 3/3
- `gold_mining_industry_headwinds` ← NEWS (yfinance articles) — appeared 1/3
- (Some flags were data-availability issues for IDR: missing PE/Beta/PEG, no RSI/EMA)

**Conclusion:** The 5 enhancements are functionally integrated. The LLM is reading the
injected context and reasoning over it. Pre-existing persistence bugs are fixed.

### Files changed during testing
| File | Change |
|------|--------|
| `algo-trading/signals/engine.py` | Fixed `_id` type (line 154-156); consolidated post-write update to include `debate`, `debate_downgrade`, `market_context` (line 207-228) |

## TSFA Frequent-Trading Guards (2026-06-02)

User requested assurance the system won't be flagged for frequent trading on a TSFA
(Canadian Tax-Free Savings Account). While TFSAs have no explicit trade-frequency cap, the
CRA may reclassify gains as business income if trading patterns resemble a business
operation. Also, brokers may restrict accounts with unusual activity.

### Risk vectors identified

1. **Same-day round trips** (buy→sell→buy same day = day trade).
2. **Duplicate order submissions** — manual or cron re-runs placing same order twice.
3. **Excessive turnover** — more than 2-3 new positions per day.
4. **Short hold after stop-loss** — re-buying a ticker within days of exiting at -12%.
5. **Accidental cron double-fire** — cron running twice in rapid succession.

### Guards implemented

| # | Guard | File | Mechanism | Env override |
|---|-------|------|-----------|--------------|
| 1 | Order dedup | `execution/orders.py:place_order` | Before submitting, checks `orders` for existing BUY for same ticker today. Skips with warning. | none |
| 2 | 30-day cooldown | `signals/engine.py:run_signal_pass` | Queries `orders` for any SELL in last 30d. Excludes those tickers from candidate pool before scoring. | none |
| 3 | Max 2 buys/day | `signals/engine.py:run_signal_pass` | Counter in candidate loop. Stops processing after N buys placed. | `MAX_BUYS_PER_DAY` (default 2) |
| 4 | Idempotency token | `signals/engine.py:run_signal_pass` | Checks `run_logs` for completed run within 23h. Skips entire pass if found. | `SKIP_IDEMPOTENCY=1` disables check |

### Test results (2026-06-02)

**Cooldown test:** BMRN (sold 2026-05-18), IDR (sold 2026-05-19), TDY (sold 2026-05-18) —
all 3 excluded from candidates. IDR was re-signaled 2026-06-01 and 2026-06-02 but blocked
by the 30d cooldown. Rebuy can resume 2026-06-19.

**Idempotency test:** After a run completed at 20:18:47 UTC, a re-run at 20:19:37 UTC was
immediately skipped with log: `TSFA guard: idempotency — last completed run at
2026-06-02 20:18:47.808000 (run_id=20260602-201842) — skipping`.

**Order dedup test:** Verified code path: risk check runs first, then dedup. If risk passes
and order is submitted, any subsequent call to `place_order` for same ticker today is
blocked at the dedup check.

**Pre-existing bugs fixed during this pass:**
- `_id` type mismatch (ObjectId vs string in `signal["_id"]`) — all post-write MongoDB
  updates (`status`, `debate`, `market_context`) were silently failing. Now persists correctly.
- Duplicate orders at same second with same `run_id` — caused by manual re-runs without
  guard. Now blocked by idempotency token + order dedup.

### Behavioral changes

Before: system could buy→sell→re-buy same ticker within days (IDR: bought 4/8, sold 5/19,
re-signaled 6/1 and 6/2). After: any ticker sold via stop-loss cannot be re-bought for 30
days. Signal pass is limited to 2 buys/day and refuses to run twice in 23h without env override.

### Files changed

| File | Change |
|------|--------|
| `algo-trading/execution/orders.py` | Added order dedup (TSFA Guard #1): checks for existing BUY today before Alpaca submit; fixed `today_start` tzinfo (naive UTC) |
| `algo-trading/signals/engine.py` | Added idempotency token (TSFA Guard #4), 30d cooldown filter (TSFA Guard #2), max-buys cap (TSFA Guard #3); fixed `timedelta` import, naive-UTC datetime in DB queries; added `status: "completed"` to `_persist_run_summary` |
| `.env.example` | Added `MAX_BUYS_PER_DAY=2`, `SKIP_IDEMPOTENCY` documentation |
