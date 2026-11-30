---
title: FM news outage + fallback repair (2026-11-19)
date_modified: 2026-11-19
tags: [fund-manager, news, yfinance, outage, oversight]
status: active
related: [INDEX, fm-analysis-accuracy-plan-2026-09-05, fund-manager-day-trade-guard-2026-08-20]
---

# FM news outage + fallback repair (2026-11-19)

Dashboard showed `fund-manager: ok` (risk snapshots fresh) while the FM
signal leg was dead: `news_articles` stale since 11-02, 62 tickers
`YFDataException`, runs `partial` with 0 signals 11-17→19, decision journal
frozen since 11-02. Overall `stale` (news 409h) was the only visible flag.

Root cause + fix live in upstream code (host crons run it directly, no
dashboard deploy needed): `signals/news.py` never reached the query1
search-API fallback because `yf.Ticker().news` **raises** instead of
returning `[]`. Now falls back on raise; live-verified (fetch_status
93 ok / 6 error — the 6 are delisted/warrant names with zero Yahoo
coverage, correctly abstaining; 606 articles refilled). Full record:
`upstream/financial-assistance/algo-trading/memory/news-fallback-repair-2026-11-19.md`.

Expected self-heal: next 13:00 ET daily run returns `completed` with fresh
news scores; journal resumes. MiroFish empty-graph failures (quiet week, no
scheduled events) are independent and fail-safe (tilt → 0.0 on stale);
calibration artifact absent by design (`CALIBRATION_MODE` off).

See also: [[fm-funnel-news-research-2026-09-18]], [[INDEX]]
