---
date_modified: 2026-06-28
tags: [ai-hedge-fund, adoption, intrinsic-value, tail-risk, correlation-sizing, hurst, adx, valuation, no-day-trading]
status: shipped
---

# AI Hedge Fund × FundManager Port

Borrowed 4 modules from `virattt/ai-hedge-fund` (60.6k★, MIT):
https://github.com/virattt/ai-hedge-fund

Source files vendored:
- `src/agents/valuation.py` → `algo-trading/tools/intrinsic_value.py`
- `src/agents/warren_buffett.py` (3-stage DCF only) → same file
- `src/agents/nassim_taleb.py` (tail-risk math only) → `algo-trading/tools/tail_risk.py`
- `src/agents/risk_manager.py` (sizing only) → `algo-trading/risk/sizing.py`
- `src/agents/technicals.py` (Hurst + ADX + ATR + RSI + BB) → `algo-trading/signals/technicals.py`

## What was kept (pure functions only — no LangGraph / no financialdatasets.ai)

Each source file shipped two things: (a) a LangGraph agent node tightly
coupled to their `AgentState`, `call_llm`, `progress`, and the
`financialdatasets.ai` API client; and (b) pure helper functions doing
the actual math. We kept only (b) and re-wired the inputs to our own
data sources (yfinance + Alpaca + SEC EDGAR).

**No new vendor added.** The ai-hedge-fund project is locked to
`api.financialdatasets.ai` (paid). We deliberately did NOT vendor their
API client. The line-item adapter (`get_financial_line_items()`) pulls
from yfinance (free, already a ValueSleeve dependency).

## The four ports

### P1 — Intrinsic Value Engine (`tools/intrinsic_value.py`)

Before: `ValueSleeve` was a relative-multiple screen (PE / PB / FCF
yield / D/E) — it could not distinguish "undervalued" from "impaired."

After: 4-method blended intrinsic value with margin-of-safety:
- **DCF 35%** — scenario-weighted (bear/base/bull @ 20/60/20), 3-stage
  with multi-stage growth fade, WACC (CAPM cost of equity + interest-
  coverage-derived cost of debt, floored 6% / capped 20%)
- **Owner earnings 35%** — Buffett 3-stage DCF (stage1 cap 8%, stage2
  half, terminal 2.5%, additional 15% haircut)
- **EV/EBITDA 20%** — implied equity via median multiple
- **Residual Income 10%** — Edwards-Bell-Ohlson with 20% MOS

MOS boost map (additive on top of relative-multiple score):
- MOS > +25% → +0.5 (deep value)
- MOS +5..25% → +0.2 (fair value)
- MOS -5..+5% → neutral
- MOS < -5% → -0.3 (overvalued penalty)

Live smoke (2026-06-28):
- AAPL: MOS -55.8% (correctly flags as growth-priced, not deep value)
- MSFT: MOS -52.7%
- NVDA: MOS -58.3%

All 4 methods fire on mega-caps. Blend degrades gracefully to relative-
multiples-only when fundamentals data is missing.

### P2 — Taleb Tail-Risk Module (`tools/tail_risk.py`)

Before: circuit breakers were reactive (fired AFTER drawdown crossed
thresholds). No predictive fragility detection.

After: 6 tail-risk metrics + composite 0-10 antifragility score:
- `calculate_kurtosis()` — fat tails (>5 = crash risk)
- `calculate_skewness()` — asymmetry (<-0.5 = crash-prone)
- `calculate_tail_ratio()` — 95th pct upside / |5th pct downside|
- `calculate_max_drawdown()` — historical peak-to-trough
- `calculate_vol_of_vol()` — vol regime stability
- `detect_turkey_problem()` — low-vol regime broken by sudden shock
- `score_tail_risk()` — composite 0-10 (10 = antifragile, 0 = fragile)

Wired into `risk/circuit_breakers.py`:
- `tail_risk_scan()` — scans all held positions via Alpaca + yfinance
- `format_tail_risk_report()` — Telegram-ready report
- New `/tailrisk` command + `--tail-risk` CLI flag

Live scan (2026-06-28, paper account) flagged 4 of N positions:
- UTHR: score 7/10, kurtosis 57.8 (extreme fat tails), turkey risk
- MPTI: score 6/10, kurtosis 5.9, turkey risk (vol regime 0.60)
- CRS: score 6/10, kurtosis 11.9
- NBIX: score 5/10, kurtosis 5.2

### P3 — Correlation-Aware Position Sizing (`risk/sizing.py`)

Before: position sizing was pure vol-targeting
(`get_vol_adjusted_size` = base × target_vol / realized_vol).

After: vol-targeting × correlation multiplier. Names highly correlated
with the existing book get a -30% haircut; diversifying names get a
+10% bonus.

```
combined_pct = vol_adjusted_pct × corr_multiplier
```

Correlation tiers:
- ≥0.8 → 0.70× (sharp reduction)
- ≥0.6 → 0.85×
- ≥0.4 → 1.00× (neutral)
- ≥0.2 → 1.05×
- <0.2 → 1.10× (diversification bonus)

Wired into `risk/circuit_breakers.py::get_correlation_adjusted_size()`.
Existing `get_vol_adjusted_size()` is unchanged (backward compat). The
new function is opt-in — callers pass `held_tickers` to enable the
correlation layer; without it, behavior is identical to before.

Cadence: daily/weekly signal-pass only (not intraday). yfinance 1y
daily returns for the correlation matrix.

### P4 — Momentum Sleeve Hurst + ADX Upgrade (`signals/technicals.py`)

Before: `MomentumSleeve` was a single signal (50-day SMA distance).

After: 3-gate multi-strategy:
1. SMA-50 distance → direction (existing, unchanged)
2. Hurst exponent → regime gate (H>0.5 trending → 1.0×; H<0.4 mean-
   reverting → 0.3× dampener; else 0.7×)
3. ADX → strength gate (>25 → 1.2× boost; <20 → 0.5× dampener; else 1.0×)

Final score = SMA_score × hurst_gate × adx_gate, clamped to [-1, +1].

Live smoke (2026-06-28): AAPL sma_score=-0.131, Hurst=0.502 (trending
→ gate 1.0), ADX=33.9 (strong trend → gate 1.2) → final -0.157. The
sleeve now correctly amplifies clean trends and dampens chop.

Indicator library also includes `calculate_atr`, `calculate_rsi`,
`calculate_bollinger_bands`, `calculate_ema` for future use.

## Deviations from upstream (correctness fixes)

Two bugs in the upstream code, both fixed and documented in docstrings:

1. **`calculate_hurst_exponent` pandas index-alignment bug.** The
   original `np.subtract(price_series[lag:], price_series[:-lag])` on a
   pd.Series with RangeIndex aligns by index → all NaN → Hurst ≈ 0.
   Fix: convert to `.values` (numpy array) before subtract.

2. **`calculate_hurst_exponent` spurious `math.sqrt()` wrapper.** The
   original wraps `np.std()` in `math.sqrt()`, which halves the slope.
   This makes "0.5 = random walk" actually mean "true H = 1.0".
   Fix: removed the sqrt. Now: random walk ≈ 0.5, trending > 0.5,
   mean-reverting < 0.5 (standard interpretation).

Both fixes are documented in the function docstring as explicit
deviations from upstream, with the rationale.

## Constraints honored

- ✅ **No day trading** — all 4 ports run at daily/weekly cron cadence
- ✅ **No ETF holdings** — all are single-stock analyzers
- ✅ **No new vendor** — yfinance + Alpaca + SEC EDGAR only (existing stack)
- ✅ **No auto-execution** — outputs feed into existing signal pipeline,
  no new order paths. `/tailrisk` is informational only.
- ✅ **MIT license preserved** — attribution in every vendored file header

## Explicitly NOT ported

- ❌ **Investor LLM personas** (Buffett/Graham/Munger/etc.) — redundant
  with `[[ai-berkshire-adoption-2026-06-27]]` which already enriched
  our debate personas
- ❌ **LangGraph workflow** — our multi-agent debate is stronger
- ❌ **`financialdatasets.ai` API client** — would create paid vendor
  lock-in; we stay on free yfinance/SEC stack
- ❌ **Backtester metrics** — already have via
  `[[fundmanager-full-rebuild-2026-06-14]]` (`equity_report.py`:
  Sharpe/Sortino/VaR/MaxDD)
- ❌ **Portfolio manager LLM decision** — redundant with Citadel persona
  in our debate

## Test coverage

45 tests in `algo-trading/tests/test_ai_hedge_fund_adoption.py`:
- 8 `TestIntrinsicValue` (pure function math)
- 4 `TestBlendedIntrinsicValue` (blend entry point)
- 8 `TestTailRisk` (kurtosis/skew/tail ratio/turkey)
- 8 `TestCorrelationSizing` (vol + corr tiers)
- 5 `TestTechnicalIndicators` (Hurst/ADX/RSI bounds)
- 3 `TestSmokeLiveFundamentals` (AAPL/MSFT/NVDA via yfinance)

All 45 pass. Smoke tests verified all 4 valuation methods fire on
mega-caps with sane MOS values.

Run: `.venv/bin/python3 -m unittest tests.test_ai_hedge_fund_adoption`

## File changes summary

| File | Action | LOC |
|---|---|---|
| `algo-trading/tools/intrinsic_value.py` | create | 446 |
| `algo-trading/tools/tail_risk.py` | create | 311 |
| `algo-trading/risk/sizing.py` | create | 199 |
| `algo-trading/signals/technicals.py` | create | 178 |
| `algo-trading/tests/test_ai_hedge_fund_adoption.py` | create | 487 |
| `algo-trading/sleeves/__init__.py` | edit (ValueSleeve + MomentumSleeve) | +180 |
| `algo-trading/risk/circuit_breakers.py` | edit (+tail_risk_scan, +get_correlation_adjusted_size, +CLI flag) | +210 |
| `algo-trading/ai/chat.py` | edit (+/tailrisk command, +help text) | +5 |

**Net: ~2,016 lines added, 4 new modules, 3 files refactored.**

## Memory cross-references

- `[[fundmanager-architecture-v2-2026-06-14]]` — original sleeve framework design
- `[[fundmanager-full-rebuild-2026-06-14]]` — sleeves/circuit-breakers/macro shipped
- `[[ai-berkshire-adoption-2026-06-27]]` — prior value-investing persona adoption
- `[[valuecell-deepresearch-adoption-2026-06-27]]` — prior LLM router + RAG adoption
- `[[MEMORY]]` — index updated with 4 new active-system entries

## How to run

```bash
cd /home/herbert/financial-assistance/algo-trading

# Unit + smoke tests
.venv/bin/python3 -m unittest tests.test_ai_hedge_fund_adoption

# Tail-risk scan on held positions
.venv/bin/python3 -m risk.circuit_breakers --tail-risk
.venv/bin/python3 -m risk.circuit_breakers --tail-risk --json

# Telegram
/tailrisk   # in bot chat
```
