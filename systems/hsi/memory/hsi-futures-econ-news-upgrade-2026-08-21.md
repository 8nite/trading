---
title: HSI Options v07x Upgrade — Futures Overnight Gap Factor, Econ Gate Demotion, Calendar Expansion & Chinese News Lexicon
date_modified: 2026-08-21
tags: [hsi, options, futures, overnight-gap, economic-calendar, news-sentiment, lexicon-zh, decision-blend, v07x]
status: active
related: [hsi-event-gating-upgrade, hsi-full-backtest-2026-07-13, hsi-decisions-tab-2026-07-24]
---

# HSI Options v07x Upgrade (2026-08-21)

## Summary
Comprehensive upgrade of the Hang Seng Index (HSI) daily option decision system from `v07w` to `v07x`. The upgrade tackles three core deficiencies discovered in live production:
1. **Lack of pre-open futures reaction**: The cash market opens at 09:30 HKT, but HSI futures trade until 03:00 HKT (AHT session) and reopen at 09:15 HKT. Moves during US sessions and European morning hours were ignored until the cash close.
2. **Probability dilution from `econ_events` factor**: `econ_events` was scored as a directional probability in the 10-factor blend, but in practice stayed at 0.50 (neutral) across 98%+ of trading days, artificially pulling final decision probabilities toward 0.50 and suppressing edge.
3. **Sparse HK/China news & calendar coverage**: The news subsystem relied on 4 English-only RSS feeds with VADER sentiment; economic calendar relied on US-heavy scrapers with zero HK/China recurring data points.

---

## 1. Phase 0: HSI Futures Overnight Gap Predictive Study

Ran empirical analysis (`scripts/study_gap.py`) on 10 years of HSI daily cash OHLC data (`N=2487` trading days from 2016-08 to 2026-08):
- **Overnight Gap Definition**: $\text{gap} = \frac{\text{Open}_t - \text{Close}_{t-1}}{\text{Close}_{t-1}}$
- **Information Coefficient (Spearman rank correlation)**:
  - Intraday return ($\text{Open}_t \to \text{Close}_t$): **$\text{IC} = +0.0599$ ($p = 0.0028$)** — highly statistically significant continuation.
  - Forward 1-day return: **$\text{IC} = +0.0602$ ($p = 0.0027$)**
  - Forward 4-day return: **$\text{IC} = +0.0435$ ($p = 0.0301$)**
- **Quantile Spread**: Top gap quintile (>+0.64%) averages +0.27% intraday gain with 56.4% win rate; bottom gap quintile (<-0.61%) averages -0.21% intraday drop with 44.2% win rate.
- **Conclusion**: Overnight gap provides real predictive power on 1d–4d option holding horizons and justifies a primary decision weight of **0.16**.

---

## 2. Phase 1: Futures Signal & 15m Poller

### Poller Architecture
- `scripts/poll_futures.py`: Queries Futu OpenD for active contract (e.g. `HK.HSI2608`) and cash index (`HK.800000`), persisting JSONL snapshots to `data/processed/hsif_snapshots.jsonl`.
- `scripts/hsi-futures-cron.sh`: Wrapper with file lock (`/tmp/hsif_poll.lock`) and 20s timeout.
- **Crontab**:
  - `*/15 * * * 1-5` (Mon-Fri 24h)
  - `*/15 17-23 * * 0` (Sun evening pre-open)

### Futures Signal Model (`src/hsi/futures.py`)
Computes directional probability (`prob_up` $\in [0.05, 0.95]$) from:
- **Overnight gap score**: $\text{logistic}(\frac{\text{gap\_pct}}{0.50\%})$ (0.70 weight)
- **Basis score**: relative discount/premium vs 20-day rolling mean (0.15 weight)
- **1-hour momentum**: trend leading into open (0.15 weight)
- Decays gracefully to 0.50 if snapshots are >12h stale.

---

## 3. Phase 2: Decision Blend Rebalancing & Econ Demotion

`econ_events` is removed from the probability blend and made **gate-only** (size multiplier reduction or execution block).

### Updated v07x Weights (Sum = 1.10)
| Factor | v07w Weight | v07x Weight | Role |
|---|---|---|---|
| `model` (LightGBM/XGBoost ensemble) | 0.28 | **0.28** | DTE-aligned ML probability |
| `ta` (Technical analysis) | 0.20 | **0.20** | Trend/momentum/oscillators |
| `macro` (Macro regime) | 0.12 | **0.12** | Yield curve, VIX, SPX momentum |
| `fundamental` (Valuation) | 0.08 | **0.08** | Dividend yield / yield gap z-score |
| `volatility` (IV term structure/skew) | 0.08 | **0.08** | IV rank, skew direction |
| `flow` (Put/Call volume & OI) | 0.08 | **0.08** | Institutional option positioning |
| `news` (Bilingual financial sentiment) | 0.08 | **0.08** | Scored HK/China news feeds |
| `intermarket` (DXY, HSCEI, USD/CNH) | 0.05 | **0.06** | Currency & mainland equity proxy |
| `intraday` (Early session momentum) | 0.05 | **0.04** | 30m / session return |
| `futures` (HSI futures overnight gap & basis) | *None* | **0.16** | Pre-open gap & AHT pricing |
| `econ_events` | 0.08 | **0.00 (Gate-only)** | Block / size reduction only |

---

## 4. Phase 3: Economic Calendar Expansion

`src/hsi/economic_calendar.py` expanded with deterministic rule-based generators:
- **HK Public Holidays & China Golden Weeks**: 2025–2027 calendar covering Lunar New Year, Ching Ming, Buddha's Birthday, Dragon Boat, SAR Day, Mid-Autumn, National Day, Chung Yeung, Christmas.
- **HK Recurring Releases**: Monthly CPI (21st-23rd), Retail Sales (1st-3rd), External Trade/Exports (25th-28th), Unemployment (17th-20th), Quarterly GDP.
- **China National Bureau of Statistics (NBS)**: Monthly CPI/PPI (9th-12th), Trade Balance/Customs (7th-14th), Industrial Production & Retail Sales (15th-17th), Official PMI (last day of month).
- **HKEX Option/Futures Expiry**: Penultimate business day of each month (`get_hsi_expiry_date`).
- **Blackout Audit (`scripts/audit_blackout.py`)**:
  - Total 2026 trading minutes: 45,880
  - Hard blocked: **0.00%** (0 min)
  - Size-reduced: **6.33%** (2,905 min)
  - Complies with the $\le 15\%$ market time restriction budget.

---

## 5. Phase 4: Chinese Financial Lexicon & HK News

- `src/hsi/lexicon_zh.py`: Built dictionary of Traditional & Simplified Chinese financial terms categorized into Bullish (+1.0 to +2.5) and Bearish (-1.0 to -2.5), along with negation words and intensifiers/diminishers.
- `src/hsi/news.py`:
  - 8 RSS Feeds: Google News HK (zh-Hant & en), RTHK Finance (zh & en), SCMP (Business & Economy), Bing News, Yahoo Finance.
  - Title deduplication via fingerprint hashing.
  - Hybrid scoring: Chinese tokenizer matching with VADER fallback for English.
  - Per-source sigmoid normalization.

---

## 6. Verification
- Module tests: `futures.py`, `economic_calendar.py`, `news.py`, `lexicon_zh.py`.
- End-to-end dry-run: `run_signal.py` runs with all 10 factors active (`futures=0.632, prob=0.507 HOLD`).
- Crontab poller confirmed producing snapshots in `data/processed/hsif_snapshots.jsonl`.
- Dashboard compiled cleanly on Next.js 14 (`bun run build`).
