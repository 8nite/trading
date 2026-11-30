---
title: Social Trading Impact (StockTwits SVC) — dashboard feature
date_modified: 2026-08-11
tags: [dashboard, social, sentiment, stocktwits, svc, ingest, stocks, fund-manager]
status: active
related: [INDEX, news-impact-2026-07-23]
---

# Social Trading Impact — 2026-08-11

Social sentiment → "what to trade" analytics for the dashboard, built on the
research-backed **SVC signal**: sentiment polarity × volume-change predicts
next-day returns only when message volume spikes (Springer 2023 StockTwits
study; arXiv 2508.02089 WSB/BERTweet: +70% vs B&H in 2023, +84% in 2021).

## Research digest (free sources, verified live 2026-08-11)

| Source | Status | Notes |
|---|---|---|
| **StockTwits API** (`api.stocktwits.com/api/2/streams/symbol/X.json`) | ✅ free, no key | Finance-native "X". Message `entities.sentiment.basic` = Bullish/Bearish/**capitalized**; `symbols[0].sentiment_change` + `volume_change` per message; ids are monotonic timestamps; paginate with `&max=` |
| **GDELT DOC API** | ⚠ works, 1 req/5s, datacenter-IP rate-limited | `mode=TimelineTone` for news tone; keep OFF on this host |
| **Reddit JSON / old.reddit** | ❌ blocked from this host (datacenter IP) | works from residential IP — future option |
| **Bluesky firehose** | ❌ 403 from this host | free otherwise |
| **Mastodon search API** | ✅ free, no auth | noisy, optional |
| **X/Twitter API** | ❌ paid-only ($100/mo) | explicitly not used |

## Architecture (matches existing ingest pattern)

```
host cron (every 30 min, US mkt hours)  ──►  POST /api/ingest/social  ──►  Mongo trading_dashboard
scripts/pull-social.py                        social_snapshot (latest)
   StockTwits per ticker                       social_daily (_id SYM:YYYY-MM-DD)
   SVC = polarity × (dayEquivVol / 20dBase − 1) social_messages (recent posts)
   spike = volRatio ≥ 3 · crowd = polarity>0.5 & volRatio ≥ 5
   baseline: ~/.trading-dashboard/social-baseline.json (per-ticker daily counts,
   incremental via last_seen_id — never double count)
```

## Files

| File | Change |
|---|---|
| `scripts/pull-social.py` | Collector. Env: `SOCIAL_WATCH`, `SOCIAL_LIMIT` (120), `SOCIAL_THROTTLE` (2.5s), `SOCIAL_GDELT`/`SOCIAL_MASTODON` (default 0), `STOCKS_DB` |
| `app/api/ingest/[type]/route.ts` | +`social` branch (snapshot/daily/messages; messages via bulkWrite upsert by msg id) |
| `lib/social.ts` | `getSocialSummary/History/Messages`, `socialStats` |
| `lib/cache.ts` | `cachedSocialSummary` |
| `lib/health.ts` | +`social` source (stale >6h) |
| `components/NavLinks.tsx` | +Social tab |
| `app/social/page.tsx` | Stats strip, signal table (spikes→momentum/short reads), crowd row, |SVC| ranking, `?ticker=` detail (21d SVC/msgs sparklines + message stream), research footnote |
| `app/page.tsx` | Social Sentiment overview card |
| `app/stocks/page.tsx` | +Social column (SVC + spike/crowd badges) |
| `app/fund-manager/page.tsx` | +Social column on Top-20 Candidates |
| `.env.example` | +SOCIAL_* docs |

Cron added: `*/30 13-22 * * 1-5` → logs/pull-social.log, key inline like other push crons.

## Gotchas

- StockTwits sentiment labels are capitalized ("Bullish") — lowercase before compare.
- 2 pages fetched per ticker = ~60 msgs window; count them all, but cache only NEW ids for the daily baseline.
- Some analyst tickers 404 (EACO, MNESP) or 403 (IDR, low-volume) — handled, skipped.
- Univ. = stockAnalyst top-120 by score + SOCIAL_WATCH. HSI stocks have thin StockTwits coverage (expected; v2: HK social via xueqiu/weibo).
- UI truth: polarity alone ≈ same-day; SVC on spike ≈ next-day. Crowd flag = fade risk. Horizon 1–3d.

## MT4 instrument coverage — DONE 2026-08-11 (social-mt4-20260811)

StockTwits natively covers the strategy universe; collector maps MT4 symbols via
`MT4_SOCIAL` env (default `XAUUSD:XAUUSD, BTCUSD:BTCUSD.X, USDINDEX:DXY, WTI:USO`):

| MT4 | StockTwits | Class |
|---|---|---|
| XAUUSD | XAUUSD | FX (native "Gold U.S. Dollar") |
| BTCUSD | BTCUSD.X | Crypto |
| USDINDEX | DXY | Index ("US Dollar Index") |
| WTI | USO | ETF proxy (no direct WTI/CL symbol) |

- Collector: MT4 + watch base is **unconditional** — analyst top-N fills remaining
  `SOCIAL_LIMIT` capacity (bug: LIMIT slice used to cut the instruments alphabetically)
- Entries carry `mt4Symbol` (snapshot + social_daily); `meta.mt4` lists the mapping
- UI: `/social` "MT4 Signal Instruments" table (top of page) + `/mt4-signals`
  "Social Sentiment (per strategy)" section — SVC/polarity/vol/spike/crowd + read
- Verified prod: all 4 instruments flowing (e.g. USO pol +0.17)

## Deploy note

**Production k8s still runs the old image** — `/api/ingest/social` returns 400 until the
new image ships (docker build + kubectl, see `memory/k8s-deploy-2026-07-22.md`).
Cron will error harmlessly until then; baseline cache keeps accumulating on host runs? No —
**runs fail at push step only**, fetches still happen; data starts flowing after deploy.

## Deploy — DONE 2026-08-11

- Image `registry.nexvision.cc/8nite/trading-dashboard:social-20260811` (digest 2f9023e7…60fa)
- `k8s/deployment.yaml` image tag updated; `kubectl apply -f` + rollout — 1/1 ready
- Prod verified: `/api/health` social source ok; full-universe collector run pushed
  **87 tickers / 859 messages** (universe 120; ~33 OTC/listed 404s skipped); daily 87, messages 859
- First real signals: **UPWK SVC +1.44 @ 5.8× vol** (spike), URBN +0.30 @ 3.6× (spike), EXLS −0.24
- Host cron (`*/30 13-22 * * 1-5`) now feeding prod; log `logs/pull-social.log`
- MT4 health was already down pre-deploy (unrelated)
