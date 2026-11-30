---
title: Daily news-benefit pilot — top-50 news → benefit/harm rows
date_modified: 2026-10-09
tags: [fund-manager, news, advisory, automation, research]
status: active
related: [mirofish-fm-live-pilot-2026-09-08, fm-funnel-news-research-2026-09-18, news-impact-2026-07-23]
---

# Daily news-benefit pilot (2026-10-09)

User asked for automated "will this news benefit the stock" analysis (Muse→META
was just one example). Daily pipeline: latest news in → benefit|harm rows per
top-50 ticker → dashboard Research tab. Advisory-only, dashboard table only,
both sides.

## Components

| Piece | Where | Notes |
|---|---|---|
| Analyzer + validator + resolver | `~/financial-assistance/algo-trading/signals/news_benefit.py` | Pure `validate_item/validate_payload/direction_correct/build_analyzer_input`; thin Mongo edges (`candidates` top-50, `news_articles` 24h); yfinance-close resolver |
| Wrapper | `~/financial-assistance/scripts/ai-team/news-benefit.sh` | Guard `NEWS_BENEFIT_ENABLED=0`; one `muse-spark#high` call; empty input = no LLM spend; resolves last 8 dates |
| Cron | `0 17 * * 1-5` guarded OFF | Log `financial-assistance/logs/news-benefit.log` |
| Reader | `trading-dashboard/lib/fm-research.ts` (`mapBenefit`, `benefits/benefitDate/benefitHitRate`) | Upstream `news_benefit` latest date + `news_benefit_outcomes` hit-rate; invalid rows dropped |
| Panel | `components/FmResearch.tsx` "News beneficiaries" | benefit/harm badges, magnitude sort, expiry = next close; honest empty state |
| Tests | `algo-trading/tests/test_news_benefit.py` (7), `tests/fm-research.test.ts` (+3) | Allowlist, bounds, dedupe, sign-match, truncation, render |

## Safety boundaries

- Rows never enter the 0.50/0.20/0.30 blend, debate, or sizing. No ingest
  surface (host writes upstream directly; dashboard reads upstream like
  fm-research). Expired/stale reads render the empty state.
- Ingest-shaped allowlist mirrors `lib/mirofish-top.ts`: `lots/shares/qty/
  order/market_buy/market_sell/exec/shell/http` rejected at validation.
- Kill switch: `NEWS_BENEFIT_ENABLED=0` (cron + wrapper both no-op).

## Validation 2026-10-09

- Host: 7 pytest pass; live `input` read 50 tickers + 20 articles; synthetic
  benefit+harm answer validates to 2 docs with stable `{date}:{ticker}` ids.
- Dashboard: 173 vitest pass (25 files), `tsc` clean, `npm run build` clean.
- First live run 2026-10-08 20:23 ET (EXIT=0): 4 rows (NVDA harm 0.65,
  PLTR benefit 0.55, GAP harm 0.50, ZBH benefit 0.30), resolver 0 matured
  (expected — rows need future sessions). Fixed one wrapper bug on the way
  (`cd $WORKDIR` so `signals.*` resolves).
- Armed: `NEWS_BENEFIT_ENABLED=1`, cron `0 17 * * 1-5`. Two-week shadow vs
  VADER `news_scores` baseline before promotion talk.
- Render proven 2026-10-09 via dev + Mongo tunnel: `/fund-manager/research`
  shows "News beneficiaries · 2026-10-08" with all 4 rows (NVDA/PLTR/GAP/ZBH).
  Note: dev without the `kubectl port-forward` tunnel renders the honest empty
  state (upstream unreachable) — `mongodb-0.nexvision.cc` (host writes) and
  in-cluster `mongodb-service` (dashboard reads) are the same cluster.
