---
title: FM shadow-research nightly pipeline
date_modified: 2026-09-18
tags: [fund-manager, research, cron, automation]
status: active
related: [fundmanager-deploy-sell-trail-2026-08-13]
---

# FM shadow-research nightly pipeline (fully automatic, owner-directed)

Weekday 18:05 ET cron runs `scripts/fm-research-cron.sh`: research snapshot +
theses (`research/market_brief.py`) → forecast evaluation
(`research/evaluation.py`) → automatic promotion-gate refresh
(`research/promotion.py`). Writes `fm_research_*` shadow collections only;
never scores, debates, or orders.

No human approval exists anywhere in this loop, by explicit owner decision
2026-09-18. The gate opens on statistics plus a two-refresh persistence rule
and feeds at most a ±0.03 short-horizon tilt; kill switch
`FM_RESEARCH_SIGNALS_KILL=1`. Earliest possible opening is months out (60
forecasts across 20 cohorts, twice).

First run 2026-09-18 exposed that stored fundamentals held only SEC
search-page URLs, so collection now force-refreshes tickers lacking a citable
Archives filing (cap 8/run, inside the existing LLM cap). First forecasts:
ALSN and INGR, 3 views each.

Dashboard surface: Fund Manager → Research & Workflow tab (read-only,
[[fm-funnel-news-research-2026-09-18]] in trading-dashboard memory).
