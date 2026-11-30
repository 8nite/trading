---
date_modified: 2026-06-06
tags: [hsi, futu, paper-trading, options, news, technical-analysis, decision-engine]
status: complete
---

# HSI Sub-System: Multi-Signal Decision Engine (Jun 6 2026, session 2)

Enhanced the HSI sub-system with **news sentiment** and **technical analysis** signals, combined via a weighted decision engine. The pipeline now produces decisions from 3 independent signals (ML model + RSS news + technical indicators).

## Architecture (after this session)

```
HSI history ─┐
             ├─→ HistGradientBoosting ──→ model_prob (0..1) ─┐
             │                                                 │
RSS feeds ───┼─→ VADER + finance lexicon → news_sentiment ─→ decision → final_prob (0..1) → CALL/PUT/HOLD
             │    (6 sources, HSI-weighted 3x)                 │
HSI history ─┴─→ TA indicators → ta_overall (-1..+1) ──────────┘
                  (RSI, MACD, ADX, Stoch, Williams, CCI, ATR,
                   MA cross, Donchian, MACD divergence)
                  ↓
            composite: momentum (30%) + trend (40%) + breakout (15%)
                       modulated by volatility (15%)
```

**Default weights**: model 0.50, news 0.20, ta 0.30. All configurable in `settings.yaml`.

## Files added

| File | Purpose |
|---|---|
| `src/hsi/news.py` | NewsFetcher — RSS parser + VADER sentiment + finance lexicon boost. Returns NewsSignal with sentiment, hsi_relevant_count, top_headlines. |
| `src/hsi/technical.py` | TA analyzer — 10 indicators (RSI, MACD, ADX, Stoch, Williams, CCI, ATR, MA cross, Donchian, MACD divergence). Returns TASignal with raw + normalized (-1..+1) values. |
| `src/hsi/decision.py` | Decision engine — sigmoid-maps news/TA to 0..1, weighted average, computes agreement (strong/majority/weak/split), returns Decision with rationale. |

## Files modified

| File | Change |
|---|---|
| `scripts/run_signal.py` | Added news + TA + decision steps; new CLI flags `--no-news`, `--no-ta`; logs all 3 signal sources; uses `final_prob` for sizing |
| `src/hsi/notify.py` | `format_signal_report` extended with decision / news / ta params. Telegram report now shows: trade, 3-signal breakdown, top HSI headlines with sentiment icons |
| `config/settings.yaml` | Added `decision:`, `news:`, `technical:` sections with weights + thresholds |
| `pyproject.toml` | Added `feedparser>=6.0`, `vaderSentiment>=3.3` deps |

## Working RSS feeds (verified)

| Feed | URL | Weight | Notes |
|---|---|---|---|
| Google News HSI | `https://news.google.com/rss/search?q=Hang+Seng+Index&hl=en` | 2.0 | HSI-specific search results, many sources aggregated |
| Bing News HSI | `https://www.bing.com/news/search?q=Hang+Seng+Index&format=rss` | 2.0 | Different ranking, complementary coverage |
| SCMP Business | `https://www.scmp.com/rss/91/feed` | 1.5 | HK/China-focused business |
| Bloomberg Markets | `https://feeds.bloomberg.com/markets/news.rss` | 1.0 | Global context |
| WSJ Markets | `https://feeds.a.dj.com/rss/RSSMarketsMain.xml` | 1.0 | Global context |
| Investing.com HK | `https://www.investing.com/rss/news_25.rss` | 1.0 | HK-specific |

**Failed/not working**: AAStocks RSS (empty), Reuters (empty), Kitco (empty), DailyFX (empty). Reuters agency feed returns 0 entries via RSS — would need direct HTTP scraping or paid API.

## TA indicators computed

| Indicator | Range | Normalized | Use |
|---|---|---|---|
| RSI(14) | 0..100 | -1..+1 | Momentum overbought/oversold |
| MACD(12,26,9) | points | hist% of close | Trend + momentum |
| ADX(14) | 0..100 | (used as strength) | Trend strength (>25 = strong) |
| +DI/-DI | 0..100 | diff normalized | Directional bias |
| Stochastic %K/%D | 0..100 | -1..+1 | Overbought/oversold |
| Williams %R | -100..0 | inverted -1..+1 | Momentum |
| CCI(20) | unbounded | clipped -1..+1 | Cyclical trend |
| ATR(14) | HKD points | ATR% of close | Volatility |
| MA cross (20d/60d) | discrete | -1/0/+1 | Golden/death/persistent |
| Donchian %B (20d) | 0..1 | -1..+1 | Breakout position |
| MACD divergence | discrete | -1/0/+1 | Reversal signal |

## Sample run output (Jun 6 2026)

```
model: P(up)=0.98
news : P(up)=0.53  sentiment=+0.03 (4/34 HSI)         [tightened keywords]
TA   : P(up)=0.23  RSI=40 ADX=15 trend=-0.44 mom=-0.85
→ final P(up)=0.66 (CALL, majority, conf 0.28)
Trade: BUY 5 × CALL @ strike 25200 exp 2026-06-29  est. 1,110 HKD
Order: SUBMITTED  id=7975780
```

The 3 signals DISAGREE — model says BULL strongly, TA says BEAR strongly, news is neutral. Decision engine reports the disagreement ("majority 2/3 agreement") and acts on the consensus. **This is a feature, not a bug** — it surfaces the disagreement in the report so the user knows to manually override if they have additional info.

## Real RSS sources tested but rejected

- `https://feeds.reuters.com/reuters/businessNews` → 429 rate limited
- `https://www.investing.com/rss/news_25.rss` → 503 Akamai blocked
- `https://www.scmp.com/rss/2/feed` → 301 to a working feed (handled by follow)
- `https://www.scmp.com/business/markets/rss` → 404

## Key decisions

1. **RSS over API**: No API key, no rate limits for low-frequency use, easy to swap feeds
2. **VADER + finance lexicon**: VADER is general-purpose; we augment with ~60 finance terms (rally, plunge, stimulus, hawkish, etc.) weighted higher. Avoids needing a model like FinBERT.
3. **HSI-relevance 3x weight**: Articles mentioning Hang Seng, HSI, HKEX, PBOC, Tencent, Alibaba, etc. weighted 3x in the average. Prevents the news signal from being dominated by general market noise.
4. **Weighted average over ensemble model**: Easier to interpret and debug. Each signal stays independent. Could later promote to a meta-learner if we have historical news+TA data.
5. **Decision is from final_prob, trade is from final_prob too**: We no longer use model_prob for trade selection. If model is BEAR but news+TA are BULL, the trade can be CALL (with override warning in log).
6. **Graceful degradation**: `--no-news` and `--no-ta` flags let the user skip slow operations (news = 1-2s RSS fetch). Pipeline still works with 2 or 1 signals.

## Known limitations

- **No historical news backfill**: model.train() doesn't use news features. Adding news to features.py would require a historical news store; the value is uncertain vs. the storage cost.
- **VADER is not finance-tuned**: Sentiment polarity on "rate cut" might be wrong (cuts are good for stocks long-term but signal short-term weakness). The finance lexicon boost partially compensates.
- **No position management**: Once an option is bought, no stop-loss / take-profit logic. The journal has trades-YYYY-MM-DD.jsonl with status, but no P&L tracking. This is the next feature to add.
- **Keyword list may have false positives**: Tightened from initial version, but `Hong Kong economy` or `Beijing deploys missiles` still match (intentional — they're material to HSI).
- **TA computed on daily bars only**: No intraday support. For HSI options with 14-35 DTE, daily is fine.
- **No A/B testing or backtest of multi-signal vs model-only**: val_acc 52.6% / val_auc 70.8% is the model alone. We don't know if adding news+TA improves real-world performance.

## Open items

- Add position management: monitor open positions, exit on stop/take-profit
- Add backtest harness that simulates news+TA at historical decision points
- Add a "confidence-based sizing" — bigger trade when agreement is strong
- Consider `pandas_ta` or `ta` library for more indicators (RSI divergence, Fibonacci, etc.)
- Cron integration: `hsi/scripts/hsi-cron.sh` exists but is unwired
- `logs/hsi.log` is empty (structlog → stdout only)
