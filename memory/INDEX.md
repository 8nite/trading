---
title: Trading Dashboard — Memory Index
date_modified: 2026-12-10
tags: [index, dashboard, nextjs, trading, k8s, oversight, data-quality, exposure, news-impact, news-benefit, hsi-decisions, hsi-positions, hsi-profitability, s5-explore, eod-flatten, stockanalyst, mt4-backtest, wti-flip, practitioner-techniques, market, marketglance, ai-team, ai-team-review, ai-team-settle-snapshot, ai-team-adjudicator, ai-team-errors, antv-infographic, hsi-trades, hsi-multi-strategy, mt4-lot-sizing, market-execution, fund-manager, day-trade-guard, hsi-futures, v07x, social-gates-v3, mission-wrapup, unknown-position, hsi-m4-promotion, fm-m4-promotion, m4-final-report, fm2-core, regulatory, shadow-data, cftc, schedule-13d, mirofish-top-layer, mirofish-opencode, fm-funnel, fm-research, system-workflows, cron-audit, nightly-healer, polymarket, prediction-market, paper-trading, mirror, shadow, autoresearch, phil-ports, aws, iam, lightsail, egress, monitoring, deepcopy-relay, deepcopy-forensics, quarantine-lane, garch, mapie, vectorbt, kronos, spx500-r-gate, polymarket-paper-trades, hsi-mt4-paired, polymarket-paper-earn, jev, systemone, mirofish-paper-decisions, decision-engine, history-learner]
status: active
related: [build-2026-07-20, k8s-deploy-2026-07-22, statement-analysis-2026-07-21, master-account-martingale-deepcopy-study-2026-08-17, mt4-lot-sizing-and-market-execution-fix-2026-08-20, oversight-v2-2026-07-22, news-impact-2026-07-23, hsi-decisions-tab-2026-07-24, hsi-positions-fix-2026-07-28, stockanalyst-prices-fix-2026-07-29, mt4-backtest-guide-2026-08-01, awesome-systematic-trading-study, awesome-systematic-trading-port-g1-verdicts-2026-08-01, tradingchart-stdev-sourcekey-bug-2026-08-01, practitioner-techniques-research-2026-08-02, market-overview-glance-2026-08-04, ai-team-dashboard-2026-08-04, ai-team-fixes-2026-09-09, antv-infographic-overview-pie-2026-08-05, hsi-trades-table-fields-fix-2026-08-12, fund-manager-day-trade-guard-2026-08-20, hsi-futures-econ-news-upgrade-2026-08-21, mt4-signal-fix-2026-08-21, orphaned-decision-engine-2026-08-21, social-gates-v3-2026-08-22, mission-trading-systems-2026-08-22, mission-m1-data-foundations-2026-08-23, hsi-iv-proxy-and-snapshots-2026-08-23, remote-engine-replica-2026-08-25, mt4-social-unknown-position-close-2026-08-24, hsi-m3-calibration-sweeps-2026-08-26, fm-m3-calibration-sweeps-2026-08-27, m3-ranking-recommendations-2026-08-26, m4-mt4-promotions-2026-08-27, hsi-m4-promotion-2026-08-27, fm-m4-promotion-2026-08-27, m4-final-report-and-memory-2026-08-27, fm2-core-harness-readiness-2026-08-31, regulatory-shadow-data-2026-09-06, mirofish-fm-live-pilot-2026-09-08, system-workflows-pipelines-2026-09-19, cron-audit-nightly-healer-2026-09-19, polymarket-dashboard-2026-09-19, autoresearch-adoption-2026-09-23, ai-team-review-2026-10-03, ai-team-snapshot-settle-asof-2026-10-03, ai-team-adjudicator-2026-10-03, phil-ports-2026-10-03, hsi-explore-scaleup-2026-10-09, wti-flip-backtest-2026-10-10, mirofish-opencode-finish-reason-fix-2026-10-10, ai-team-errors-fix-2026-10-13, hsi-profitability-review-2026-10-13, hsi-profitability-review-2026-10-19, mirofish-scheduler-seed-repair-2026-11-26, aws-iam-and-polymarket-egress-hk-2026-10-03, k8s-monitoring-2026-10-16, deepcopy-relay-cutover-2026-10-24, polymarket-live-health-fix-2026-10-24, polymarket-live-results-2026-10-24, polymarket-live-halt-2026-10-25, polymarket-mirror-panel-2026-10-26, mt4-quarantine-lane-2026-10-27, shadow-tracks-garch-mapie-vectorbt-kronos-2026-10-27, polymarket-mirror-settle-2026-10-28, spx500-r-gate-and-sizing-2026-10-28, deepcopy-follower-forensics-2026-10-28, polymarket-paper-trades-2026-10-29, hsi-mt4-paired-2026-10-29, polymarket-paper-earn-2026-10-31, mt4-profitability-overhaul-2026-11-14, polymarket-health-check-2026-11-19, mirofish-paper-decisions-2026-11-26, mirofish-fm-thin-seed-fix-2026-12-01, mt4-multifactor-history-learner-2026-12-05, mirofish-gateway-opencode-401-fix-2026-12-08, mirofish-polymarket-proxy-outage-2026-12-08, mirofish-gateway-cap-starvation-fix-2026-12-10, dashboard-desk-overview-and-health-fixes-2026-12-10, polymarket-paper-window-pnl-2026-12-10]
---

# Trading Dashboard

FM2 core harness readiness, including the frozen 13:00 ET replay clock,
completed-session cutoff, realistic fills/financing, and `core_state` schema
gate, is recorded in [[fm2-core-harness-readiness-2026-08-31]].

Next.js 14 app overseeing all trading subsystems. **Live at https://trading-dashboard.nexvision.cc** (k8s ns `trading`, TLS, password-protected). Local dev at http://192.168.50.69:3010/.

**Monorepo (2026-09-10)**: repo pushed to `https://github.com/8nite/trading-dashboard` (private, `main`). Subsystems vendored source-only under `systems/` (hsi, fund-manager, fund-manager-backtest, mt4-signal, tradingchart); host dirs remain canonical. See [[monorepo-restructure-2026-09-10]] and `systems/README.md`.

**Public-release scrub (2026-11-30)**: committed Mongo URIs, signal-api keys, MT4 EA keys, a Telegram bot token, and the AWS key/account IDs were scrubbed from the tree, `.gitignore` was hardened, and history was reset to one commit before publishing. See [[public-release-scrub-2026-11-30]].

| Section | Path | Upstream | Status | Refresh |
|---|---|---|---|---|
| Overview | `app/page.tsx` | health + actions + P&L rollup + 5 cards | ✅ live | 30s health badge (SWR) |
| MT4 Signals | `app/mt4-signals/page.tsx` | `signal-api.nexvision.cc` REST | ✅ live | server-rendered |
| HSI Options | `app/hsi-options/page.tsx` + `decisions/` | Mongo (host-pushed) / local files (dev) | ✅ live | server-rendered |
| Stocks (US) | `app/stocks/page.tsx` | Mongo snapshot (host-pushed) / SQLite (dev) | ✅ live | server-rendered |
| Fund Manager | `app/fund-manager/page.tsx` + `news-impact/` + `research/` | MongoDB `algo_trading` (in-cluster) | ✅ live | server-rendered |
| Regulatory Shadow | `app/fund-manager/regulatory-data/` | Host public-data collector → dashboard Mongo | ✅ live, shadow-only | weekdays 17:35 ET |
| MiroFish Top | `app/mirofish/` + `/api/opportunities` | FM score/sizing + HSI paper entry gate + Polymarket paper advisor + stored review hooks | ✅ live | server-rendered + 30s advisor cache |
| News | `app/news/page.tsx` | MongoDB `news_articles` + `news_scores` | ✅ live | server-rendered |
| Polymarket (paper + live) | `app/polymarket/page.tsx` + `lib/polymarket.ts` | `~/prediction-market` engine REST (in-cluster svc `polymarket`, fallback public host) — read-only, paper P&L in rollup, live pilot outcome counts + committed notional + halt/slot (no settled P&L; recon owns dollar-truth), mirror shadow counts+funnel, MiroFish paper advisor status, legs in exposure | ✅ live (`polymarket-parity-20261129`; engine `v4.59-taker-floor`, `ENGINE_TAKER_MIN_PRICE_CENTS=45`, `ENGINE_LIVE_PARITY_MODE=1`, `ENGINE_FEE_MODEL=v2_live`, `ENGINE_TWAP_BENCHMARK_MODE=1`, `ENGINE_PAPER_MIRROR_LIVE=1`) | server-rendered |

## Architecture (2026-07-22 rebuild)

- **Deployed on k8s** (ns `trading`): Deployment + Service + Ingress (nginx) + Certificate (letsencrypt-production) + CronJob (alerts every 5m)
- **Data access**: Mongo-first for HSI/Stocks (host cron pushes via ingest API → `trading_dashboard` Mongo), direct HTTPS for MT4, in-cluster Mongo for FM/News
- **Oversight layer**: `lib/health.ts` (unified health model), `lib/actions.ts` (action-items engine), `lib/pnl.ts` (cross-system P&L rollup), `lib/alerts.ts` (Telegram alerts), `lib/dataquality.ts` (schema+plausibility validators), `lib/exposure.ts` (cross-system open-position rollup), `lib/fm-oversight.ts` (FM calibration report + decision-journal cards)
- **API layer**: `/api/health`, `/api/actions`, `/api/pnl`, `/api/quality`, `/api/exposure`, `/api/mt4`, `/api/ingest/[type]`, `/api/alerts/evaluate`, `/api/login`, `/api/opportunities`
- **Auth**: password middleware (env `DASHBOARD_PASSWORD`), httpOnly cookie session; public paths: `/api/health`, `/api/ingest/*`, `/api/alerts/*`
- **Request dedup**: `lib/cache.ts` wraps upstream fetchers in React `cache()` → overview 2.1s (was 5.8s)
- **Charts**: dependency-free SVG sparklines (`components/Sparkline.tsx`) — equity curve, P&L series; AntV Infographic donut for Earnings/Portfolio pie (`components/EarningsPortfolioPie.tsx`, see [[antv-infographic-overview-pie-2026-08-05]])
- **Health badge**: `components/HealthBadge.tsx` (SWR, 30s poll) in nav

## k8s deployment

- Image: `registry.nexvision.cc/8nite/trading-dashboard:paper-window-pnl2-20261210` (Polymarket paper 7d/30d P&L tiles via engine equity-daily; prior: `desk-overview-20261210`)
- Manifests: `k8s/deployment.yaml` (namespace → secret → deployment → service → cert → ingress → cronjob)
- Secrets: `kubectl get secret dashboard-secret -n trading -o jsonpath='{.data}'`
- Wildcard DNS: `*.nexvision.cc` → 172.93.53.224 (no manual DNS needed)
- Mongo (in-cluster): `mongodb-service.mongodb.svc.cluster.local:27017` (user `dashboard`, readWrite `trading_dashboard`, read `algo_trading`/`HSIFuture`)
- New Mongo collections: `hsi_iv` (IV history, keyed by timestamp), `hsi_sentiment` (news sentiment, keyed by timestamp) — populated by push-hsi.py
- HSI trades-table field mapping + closed-trade/realized-PnL handling: see [[hsi-trades-table-fields-fix-2026-08-12]]

## Host→k8s data sync (crontab)

| Source | Script | Cron | What it pushes |
|---|---|---|---|
| HSI | `scripts/push-hsi.py` | `35 2,3 * * 1-5` (HKT 15:35, DST-safe) | 30d trades + state JSON + IV tail + sentiment tail → `hsi_trades`, `hsi_state`, `hsi_iv`, `hsi_sentiment` |
| Stocks | `scripts/push-stocks.sh` | `0 19 * * *` (after daily collection) | top-200 + quotes → `stocks_snapshots` |
| Social | `scripts/pull_social.py` | `*/30 13-22 * * 1-5` | StockTwits SVC → `social_snapshot/_daily/_messages` |
| HSI Social | `scripts/pull-hsi-social.py` | `*/30 1-8 * * 1-5` | guba HK lexicon sentiment → `hsi_social_*` |
| MT4 social trades | `scripts/social-signals.py` | `15,45 13-22 * * 1-5` | **DRYRUN** (`SOCIAL_TRADING_DRYRUN=1` — disarmed 2026-11-14; `OPEN`s also forced `Quarantine=true` in `signal-api`) → signal-api + `social_trades` + `decision_traces` |
| MT4 Context Sync | `scripts/mt4-context-sync.py` | `*/15 * * * *` (`cron_t7a7kgl0mxb6a8ww`, ai-manager) | Yahoo RSS News sentiment + StockTwits + macro event risk + 5 Yahoo benchmarks + latest MiroFish → `signal-api` `/api/v1/context` & dashboard `mt4_context` |
| MT4 MiroFish 4h | `scripts/mt4-mirofish.py` | `20 */4 * * *` (`cron_gnzafzgqmxb6a8x2`, ai-manager) | `:5001` 4h crowd simulation (skips FX weekends) → `signal-api` `/api/v1/context` + dashboard `mt4_mirofish` + advisory hooks |
| Regulatory shadow | `scripts/regulatory-shadow-cron.sh` | `35 17 * * 1-5` (ET) | CFTC COT + SEC 13D metadata → `regulatory_shadow_*`; **SHADOW ONLY** |

Keys: `INGEST_API_KEY=***REDACTED` (host→dashboard push), `ALERTS_API_KEY=***REDACTED` (CronJob→alerts)

## Oversight detectors (lib/actions.ts)

Auto-detected action items (surfaced on overview + sent to Telegram):
- SPX500 collector error spam (400 no strategy configured) — **RESOLVED then OVERRIDDEN 2026-07-29**: first removed SPX500 from signal-api env vars (finishing the 7/27 rollback); then user re-deployed SPX500 with the `i_min_sl=12→1200` tick-unit fix (the real starvation bug). SPX500 is now a live 5th strategy. Backtest expects PF ~0.50 (losing); override is active with a 20-trade P&L rollback gate. See signal-algo-trade memory: `spx500-collector-400-fix-2026-07-29`, `spx500-gate-override-2026-07-29`. Dashboard specs list + data-quality filter re-include SPX500.
  - **Detector REMOVED 2026-07-30** (`lib/actions.ts`): the `mt4-spx500-collector-spam` rule fired on any agent message matching `/SPX500|no strategy configured/i`, which falsely tripped once SPX500 was live again (its regex matched healthy SPX500 agent messages). SPX500 stale-symbol special-case (`info` downgrade + "intentionally offline" text) also removed; SPX500 now treated like any other symbol. Deployed as image `spx500-warning-fix-20260730`. Real ERROR-level SPX500 agents still surface via the generic `mt4-unhealthy-agents` detector.
- Signal execution gaps (≥3 expired without acknowledgement) — **fixed 2026-08-21**: removed 50-row cap, counts all in-window signals; **de-noised same day** (`mt4-recon-noise-20260821`): CLOSE-action expiries + CANCELLED-with-reason excluded (see [[mt4-signal-fix-2026-08-21]])
- WTI rolling WR < 25% over 20 trades
- EA open_price=0 bug — **corrected 2026-08-21**: states historical/unrecoverable, no longer claims "v2.09 push pending"
- Circuit breaker tripped/halted
- HSI no-trade limbo (>7d, 0 fills)
- Stale/down data sources
- Data-quality degradation (schema/plausibility check failures per source)
- Exposure concentration (single symbol >25% of its system's gross)
- Social trade state staleness (>2h info, >6h warning, never-pushed info) — added 2026-08-19
- Fund Manager same-day round trips (`fm-day-trade`, critical severity, routes to Telegram) — added 2026-08-20 (see [[fund-manager-day-trade-guard-2026-08-20]])
- **Stuck-pending age** (`mt4-stuck-pending`, named constant `STUCK_PENDING_HOURS=24`, escalates to critical at 2×) — added 2026-08-21 (see [[mt4-signal-fix-2026-08-21]])
- **Per-symbol starvation** (`mt4-symbol-starvation`, `STARVATION_WARN_DAYS=7` / `STARVATION_CRIT_DAYS=21`, absent-from-last-100 counts as starved) — added 2026-09-30 with USDINDEX learn-mode deploy; feeds AI-team `mt4.starvation-loosen` auto-fix (see [[mt4-starvation-learn-mode-2026-09-30]])
- **Publish failure** (`mt4-publish-failure`, fires when `publish_failures > 0`, severity warning) — added 2026-08-21
- **EA silent** (`mt4-ea-silent`, uses consumer age_seconds from healthz, not log absence — H2-safe) — added 2026-08-21

## Data-quality layer (lib/dataquality.ts) — added 2026-07-22

Generalizes the one-off accuracy fixes into a declarative validator framework. Composes on top of the health report (freshness/reachability) and adds two check classes the health model doesn't cover:
- **Schema validity**: required fields present + correctly typed (catches upstream shape changes)
- **Plausibility**: value ranges (equity>0, topScore∈[0,100], win-rate∈[0,1], pnl finite-or-null, not sentinel "—" when data exists)

Per source → `SourceQuality { level: trusted|stale|degraded|down, checks: CheckResult[], reason }`. Worst of (health level, check level) wins; reachability dominates. Surfaced as the "Data Quality" panel on overview + `/api/quality`. Failures feed `dq-<source>` action items.

## Cross-system exposure rollup (lib/exposure.ts) — added 2026-07-22

Aggregates OPEN positions across MT4 signal-api + HSI + Fund Manager into a common `Leg` shape, normalized by asset class (fx/index/crypto/equity/commodity/option). Produces per-system gross/net qty + notional (USD where defensible — equities with price only; FX reported in lots to avoid fabricated notional), cross-system top symbols, and concentration flags (>25% of system gross).

**Honest gap**: the DeepCopy follower account (master 11632704, the grid/martingale clone) is the highest tail-risk system but is NOT a connected data source. It surfaces as an explicit "not connected" badge on the exposure panel **only when `DEEPCOPY_ENABLED` env is set** (changed 2026-08-19 — was always-on warning, now conditional). **Relay cutover 2026-10-24**: the v1 client-side polling EA (`DeepCopy_REST.mq4`, deleted from repo root) is retired — statement forensics (186 copies) proved 4 policy bugs (dead min-lots gate, 0.01→0.04 oversizing, stale-leg copying, same-master re-copies); all policy moved server-side (thin `DeepCopy_Relay.mq4` v2.00 + `copyEngine.ts` + `relay_copies` journal + `relay_configs` + `/api/relay/*`). See [[deepcopy-relay-cutover-2026-10-24]] (canonical record: `~/nodejs/mt4-safe-algo/memory/`). 2026-11-03: follower exits now mirror-master-only (own TP/SL/hold disabled, `equityStopPct=5` sole safety net; policy loads from Mongo each sync, no redeploy). Connecting the relay journal here is the next highest-leverage oversight move.

## News Impact sub-tab (app/fund-manager/news-impact/) — added 2026-07-23

Nested route under Fund Manager with shared layout + tab bar (`components/FundTabs.tsx`). Shows how news sentiment drives daily trading decisions:
- **Day strip**: last 14 days colored by avg sentiment score
- **Decision formula explainer**: `final = 0.50·fund + 0.20·news + 0.30·tech` (from deployed `strategy_versions`)
- **Signals table per day**: ticker, decision, score breakdown, **news contribution** (`news × 0.20`)
- **Drill-down** (`?ticker=X`): full LLM debate (Buffett/Graham/Bridgewater/Citadel/Renaissance votes + confidences + reasonings), risk flags, scored news articles (compound × decay_weight)
- **News impact ranking**: all tickers scored that day by |contribution|
- Reads from `news_scores` (per-ticker/day aggregates), `signals` (debate + scores), `run_logs` (macro context), `strategy_versions` (weights + thresholds)
- Graceful degradation: missing signals → "no signals generated"; empty days → empty state

## Regulatory Data shadow sub-tab (app/fund-manager/regulatory-data/) — added 2026-09-06

Point-in-time CFTC COT (COMEX Gold / NYMEX WTI Physical) and SEC Schedule 13D
metadata are collected outside Fund Manager and posted through the dedicated
`regulatory-shadow` ingest type. Dashboard collections are immutable for runs
and canonical observations, while `regulatory_shadow_status:latest` is a
replaceable read model. The page is explicitly **SHADOW ONLY — NOT USED FOR
TRADING**. COT availability is collector first-seen time; scheduled release
time is labelled estimated. SEC availability is `acceptanceDateTime`. No
filing-text ownership/intent parsing in phase one.

Deployed 2026-09-07 as
`registry.nexvision.cc/8nite/trading-dashboard:regulatory-shadow-20260907`.

## FM funnel durability, news provenance, shadow research — 2026-09-18

Host (`~/financial-assistance/algo-trading`, code only, nothing deployed):
`signals/workflow.py` session lease + `fm_funnel` per-ticker outcomes +
`fm_entry_intents` broker-accepted-only entry accounting (unknown-timeout stays
reserved until broker-truth reconcile); engine records every evaluation,
abstains on missing news, blocks entries when the ETL refresh fails while
still reviewing holdings; deterministic `client_order_id` + fresh-quote gate
in `execution/orders.py`; batch-stamped eligible universe in
`etl/candidates.py`; news `fetch_status` vs no-news distinction, immutable
`first_seen_at`, citation IDs; date-aligned FRED changes; opt-in
(`FM_RESEARCH_ENABLED=1`) frozen snapshot + 5/63/252 uncalibrated views and
next-open horizon-matched evaluation vs SPY (accuracy, not P&L, never
promotion-eligible). Dashboard: read-only Research & Workflow tab
(`app/fund-manager/research/`, `lib/fm-research.ts`, `components/FmResearch.tsx`).
Regime cash buffer is permissive on infra outage (sibling-check convention).
Offline gate: 871 passed; 5 failures pre-existing on clean HEAD under the
offline env (phase2 ×2, order-state, hardening, import-smoke endpoint set).
See [[fm-funnel-news-research-2026-09-18]].
The initial live run inserted two COT observations and four metadata-only
13D filings. SEC is honestly `partial` because `SMLR` was absent from SEC's
ticker directory; no CIK was substituted. The guarded host cron runs weekdays
at 17:35 ET. See [[regulatory-shadow-data-2026-09-06]] and the
[canonical research proposal](../../financial-assistance/memory/regulatory-shadow-integration-proposal-2026-09-07.md).

## FM MiroFish live pilot — added 2026-09-08

Gateway restarted and dashboard deployed, but **no valid live forecast or
attributed order yet**. A validated, delivered SPY T+1 bear forecast may reduce
new whole-share BUY sizes by at most 10% on the paper account, during the next
confirmed NYSE session only. Invalid numbers, missing delivery/calendar, live
broker mode, and fractional quantities leave sizing unchanged. Kill switch:
`FM_MIROFISH_SIZING_ENABLED=0`. Real max-alias diagnostic passed (95 input /
80 output tokens); real Labor Day skip and dashboard audit delivery passed.
The September 8 16:45 ET run failed graph extraction before simulation.
Extractor/ontology fixes passed a real four-chunk graph build. A separate
simulation handoff bug was then fixed in sidecar `mirofish-fm-live:20260908-r6`;
a final-synthesis token exhaustion was fixed with a bounded 16k allowance plus
a GET-only `--resume-synthesis` recovery. The approved synthesis-only retry
produced the first valid live forecast (t1 prob_up 0.48, −8 bps), canonically
delivered and verified in Mongo; mildly bearish t1 makes new paper BUYs
eligible for the ≤10% reduction from 2026-09-09.
See [[mirofish-fm-extractor-repair-2026-09-08]].
See [[mirofish-fm-live-pilot-2026-09-08]] and
[[mirofish-fm-live-verification-2026-09-08]]; approved exception: PLAN §9a.

## MiroFish paper decision wiring — 2026-11-26

User approved MiroFish as a real decision input for Fund Manager, HSI Options,
and Polymarket paper/mirror engines. The dashboard top layer remains an
advisory review queue; bounded influence lives inside each engine's validated
consumer. See [[mirofish-paper-decisions-2026-11-26]].

- **FM**: native BUY/STRONG_BUY only; ≤0.02 reduce-only score tilt plus ≤10%
  surviving-BUY size reduction. Exact NYSE-calendar freshness; attribution on
  workflow/signal/sizing/order records.
- **HSI**: provenance-complete rehearsal emits `hsi-mirofish-rehearsal/v1`.
  Paper risk-off/high-vol gate shrinks larger sleeves and blocks quantity-one
  entries as `MIROFISH_BLOCK`; REAL/stale/dry-run/partial input is neutral.
- **Polymarket**: new `polymarket-mirofish/v1` 4h BTC+ETH artifact every 4h;
  paper directional micro-bet P(Up) adjusts ≤3¢. Maker/arb/risk/live paths do
  not read it. Authenticated host→engine POST through the HK proxy.
- **Reliability**: expected-slot watchdog every 15m checks all three producers,
  retries one missed start per session, and surfaces slot state on `/mirofish`
  and overview actions. Weekends/exchange holidays clean-skip.

## Daily news-benefit pilot — added 2026-10-09

One LLM call/day (`muse-spark#high` via `scripts/ai-team/news-benefit.sh`,
guarded `NEWS_BENEFIT_ENABLED=0`, cron `0 17 * * 1-5`): top-50 FM candidates
+ last-24h `news_articles` → validated benefit|harm rows (reason ≤140ch,
invalidation, article ids) in upstream `news_benefit` (`_id {date}:{ticker}`,
upsert), T+1/T+5 outcomes vs yfinance closes in `news_benefit_outcomes`.
Analyzer/validator/resolver: `algo-trading/signals/news_benefit.py` (+7
pytest). Dashboard: `lib/fm-research.ts` reads latest date + hit-rate,
`components/FmResearch.tsx` "News beneficiaries" panel, advisory-only,
dashboard table only, both sides. Execution-shaped fields rejected at
validation (mirrors `mirofish-top` allowlist). No live LLM run yet; two-week
shadow vs VADER baseline before promotion talk.
See [[news-benefit-pilot-2026-10-09]].

## MiroFish evaluation rerun + /mirofish honesty — 2026-10-09

- `fm_mirofish_evaluate.py` re-ran over all 21 resolved outcomes (was frozen
  09-04 at n=1): t1 n=9 brier 0.2482 vs zero-baseline 0.2656 (slight +skill,
  dir 66.7%), t5 n=9 brier 0.2407 vs 0.2366 (slightly worse), t20 n=3
  dir 100% but brier worse than baseline — inconclusive everywhere, far from
  §9 promotion gates. No code change (read-only run).
- `/mirofish` now shows heartbeat age + gateway `ready_detail` + last-ok /
  last-error dates on the FM card and rehearsal age on HSI
  (`app/mirofish/page.tsx`, `tests/mirofish-honesty.test.ts`). Live-render
  verified via dev + tunnel. Full suite 174 pass, `tsc` clean.
- 2026-10-08 freeze: Z.AI balance exhausted (live probe: code 1113
  "Insufficient balance"). Forecast cron `FM_MIROFISH_ENABLED=0`; resolver +
  heartbeat armed. Gateway 1113-reason fix live (18 tests). Re-arm only after
  recharge + manual 200 probe. See `MIROFISH-FM-PLAN.md` deviations log.
- 2026-10-09 (Z.AI retired, opencode-go migration): per user direction the
  gateway upstream is now `opencode run` CLI
  (`opencode-go/muse-spark-1.3-contributor`, effort low→#high, high/max→#xhigh;
  `GATEWAY_UPSTREAM=opencode` default, `=zai` dormant fallback). Sidecar
  `.env`/runner/aliases/caps unchanged. 23 gateway tests pass, e2e 200 probe
  green. Forecast cron re-armed (`=1`) — today's 16:45 run is the first full
  pipeline test on the new upstream.

## HSI Options Decisions sub-tab (app/hsi-options/decisions/) — added 2026-07-24

Nested route under HSI Options (`components/HsiTabs.tsx`). Answers **"why no action every day"** — every July run is `NO_EDGE` (final_prob 0.50–0.51 inside the 0.45–0.55 no-trade band). Mirrors the news-impact pattern.
- **Day strip** (14d): traded / signal-gated / no-action
- **"Why no action?" verdict**: plain-language per day (no-edge range + closest-to-firing gap, OR gated signals, OR action taken)
- **Avg signal blend** + **"How the decision is made"** explainer (9-signal weighted formula, thresholds, gate list)
- **ProbChart**: final_prob across the day with the 0.45–0.55 band shaded (fixed 0..1 SVG, not Sparkline)
- **Runs table** + **drill-down** (`?date=&ts=`): 9-signal breakdown (prob × weight × contrib × signed pull) + nearest IV/news-sentiment context
- **Skip-reason rollup** (14d): counts by reason_code + avg final_prob
- **Upstream change** (`~/financial-assistance/hsi`): `journal_decision()` writes `kind:'decision'` rows (full 9-signal probs + weights) to `trades-*.jsonl` each run → auto-pushed to Mongo `hsi_trades`; `push-hsi.py` now also pushes `hsi_iv` + `hsi_sentiment` collections (fixed empty IV/sentiment on live). Runs from working tree → next HKT cron auto-picks-up.
- See [[hsi-decisions-tab-2026-07-24]]

## Strategy porting plan — awesome-systematic-trading → Pine (2026-08-01)

Studied 22 strategies from `paperswithbacktest/awesome-systematic-trading` for porting as
**Pine scripts** in `~/signal-algo-trade` (instruments: XAUUSD, BTCUSD, USDINDEX, WTI, SPX500).
Framework unchanged. **Status: 10/10 ported — ALL FAIL G1 backtest, nothing promoted.**

- **Tracker + waves + per-strategy rules**: [`STRATEGY-PORT-PLAN.md`](../STRATEGY-PORT-PLAN.md) (repo root)
- **Full 22-strategy applicability study** (entry/exit/sizing/data/gotchas/portability): [`awesome-systematic-trading-study.md`](awesome-systematic-trading-study.md)
- **Verdict**: 7 grade-A (single-symbol, OHLC-only), 1 grade-B (crude→equity cross-signal), 14 grade-C (data-blocked, skip). Top Sharpe portable: BTCUSD intraday seasonality (0.892).
- **G1 backtest verdicts (all FAIL)** + root causes + tradingchart interpreter fixes: [`awesome-systematic-trading-port-g1-verdicts-2026-08-01.md`](awesome-systematic-trading-port-g1-verdicts-2026-08-01.md)
- **Active (shadow old S&R breakout)**: WTI trend, BTCUSD seasonality, SPX500 payday, XAUUSD TSMOM.
- **Research (releases/pine/)**: SPX500 turn-of-month, SPX500 January barometer (SPX500 taken by payday).
- **Definition of done** per strategy: backtest on tradingchart via calibration ladder in [`mt4-backtest-guide-2026-08-01.md`](mt4-backtest-guide-2026-08-01.md).
- **2026-08-01 rework + PROD-protection**: all 4 "active" ports were FAILED (G1) research files sitting in `signal-api/strategy/` — they were moved to `releases/pine/<SYM>/v2026-08-01-*/` so the next deploy cannot silently shadow the validated S&R files (see [[STRATEGY-PORT-PLAN]] "PROD-protection rule"). Engine bug fixed (`ta.stdev` family null): [[tradingchart-stdev-sourcekey-bug-2026-08-01]]. WTI skewness IE=0 was that engine bug; port verified correct but stays FAIL on data depth (98 daily bars).

## Market at a Glance (overview market-first redesign) — 2026-08-04

Overview now opens with a 5-group market grid (Crypto/FX/Commodities/Indices/Stocks) via `components/MarketGlance.tsx` (SWR 30s) + `/api/market` (`lib/market.ts`). FX is now a **quote-only** watchlist on signal-api: `COLLECTOR_INSTRUMENTS` gained `EURUSD,USDJPY,GBPUSD` (deployment.yaml patched); `INSTRUMENTS` unchanged → no FX strategies. `scripts/push-stocks.sh` rewritten (single python block) and now emits `marketQuotes` (`MARKET_SYMBOLS=SPY,QQQ,IWM,GLD`). SPY/QQQ show "no price rows" locally until the k8s `0 19 * * *` push-stocks cron runs. See [[market-overview-glance-2026-08-04]].

## AI Team data-bug fixes — 2026-09-09

Deployed `ai-team-fixes-20260909-r1`: FM exposure `openCount` 0→9
(`getFundPositions` reads `qty` with `shares` fallback — FM ledger writes
`qty`) and /api/market SPY/QQQ null since 08-04 fixed (ingest `stocks`
branch now persists `marketQuotes`; `push-stocks.sh` falls back to FM-venv
yfinance because the stockAnalyst SQLite has NO benchmark-ETF price rows).
Backfill push delivered 4 marketQuotes; breadth unavailable 2→0.
See [[ai-team-fixes-2026-09-09]].

## /ai-team error audit + health SWR — 2026-09-10

`/api/health` now serves stale-while-revalidate (`stale:true` marker) — the 4s
compute-deadline synthetic `down` only covers cold start. Ends the probe
failures + `/api/quality` down cascade + AI precheck "compute deadline exceeded"
noise. Full page-error audit (fixed vs open) in [[health-swr-fix-2026-09-10]].

Follow-up deploy `quality-cache-20260910-r1`: `/api/quality` gained the same
30s TTL + single-flight cache as `/api/actions` (cold fan-out 6–13s → 0.5s
cached; env `QUALITY_CACHE_TTL_MS`). Host AI-team precheck hardened same day
(`-m 45 --retry 2 --retry-delay 2`, was `-m 20` — the bare `unreachable` files
at 05:00 ET) and the HSI decision reads its quote from `hsif_snapshots.jsonl`
(`/api/market` carries no HSI). See
[[ai-team-precheck-hsi-fixes-2026-09-10]] (financial-assistance memory).

## AI Team tab (app/ai-team) — added 2026-08-04

Daily AI briefs for the three trading systems, surfaced in a new dashboard tab:
- **Host side**: `~/financial-assistance/scripts/ai-team/` (mt4-daily.sh, fm-brief.sh
  morning/main/eod, hsi-daily.sh) — wraps the existing AI crons unchanged, then emits
  a compact brief (headline + ≤5 bullets + metrics + behavior status + health checks +
  anomalies + fix log + pending approvals) to `POST /api/ingest/brief` (INGEST_API_KEY).
- **Registry contract**: `scripts/ai-team/registry.md` — per-system expected behavior,
  baselines (calibration + 14d rolling), fix allowlist with risk tiers
  (safe/risky/manual_only), blast-radius cap 3 risky/run, idempotency + verification.
- **Long-form detail** → each system's memory: `memory/ai-team/YYYY-MM-DD[-phase].md`.
- **Self-healing**: safe fixes auto-apply; risky auto-apply + retro approval; manual_only
  needs dashboard Approve/Reject (24h expiry). First real run found `signals.jsonl`
  50MB log-spam issue + XAUUSD 11d drought (see [[ai-team-dashboard-2026-08-04]]).
- Mongo collections: `ai_briefs` (id `{system}|{phase}|{date}`), `ai_approvals`,
  `ai_fix_audit`. Deployed image: `ai-team-20260804b`.
- Gotchas: INGEST_API_KEY needed in shell env for manual runs (now in
  `~/financial-assistance/.env`); empty `phase` must normalize to null; retag image on
  digest change (IfNotPresent caches same-tag images).

## AI Team LLM decision jobs — 2026-08-08

One scheduled LLM decision job per system (mt4 10:15 / FM 13:15 / HSI 05:00 ET,
Mon–Fri), all `opencode-go/muse-spark-1.3-contributor` (switched from `deepseek-v4-flash` 2026-09-24, variant `max`→`xhigh`), advisory-only BUY/SELL/HOLD advice
(CALL/PUT native for HSI). BINDING rules in `scripts/ai-team/decision-rules.md`
(block rule → HOLD). Data: `ai_precheck` now pulls `/api/market` + `/api/exposure`
(newly key-gated in middleware). Emit via `emit-brief.py --kind decision` → `POST
/api/ingest/decision` → Mongo `ai_decisions` ({system}|{date}); surfaced in
`/ai-team` tab. Agent failure → deterministic all-HOLD fallback. Tested with 6
simulated cases (scripts/ai-team/test/ harness, all PASS) + live e2e emit; deployed
image `llm-decisions-20260808`. See [[ai-team-llm-decisions-2026-08-08]].

## Phil ports — 2026-10-03

Seven patterns ported from `bennyjo/phil` (Apache-2.0) to FM/HSI/MT4
oversight; Polymarket excluded per scope. FM: `signals/calibration_score.py`
(Brier vs 0.5) + `signals/replay.py` walk-forward + funnel `skip_reason`
taxonomy + candidates audit lane + debate traps. HSI:
`src/hsi/calibration_score.py` + `scripts/replay_policy.py` + 3 new skip
codes. Dashboard: `lib/fm-oversight.ts` optional `score`, `lib/threshold-replay.ts`,
`lib/watch-calendar.ts`, alerts per-key cooldown + daily budget, `validateLedgerRows()`.
AI-team: `registry.md` §proposals/§evidence/§strategy-rev, `proposals.md`,
`DEEP-RETRO.md`, HSI band doc fixed to [0.47,0.53]. See [[phil-ports-2026-10-03]].

## Infra
- Dev server: `npm run dev` (port 3010, 0.0.0.0); needs `rm -rf .next` after `next build`
- **Dev server dies at end of each bash tool call** — start it and run the Playwright verification in the SAME bash invocation (nohup + ss-wait + python inline). `curl 127.0.0.1:3010` unreliable (000); trust Playwright/dev log.
- Playwright: `executable_path="/usr/bin/google-chrome"` + `--no-sandbox --disable-dev-shm-usage --disable-gpu`; remote CDP `192.168.50.161:9223` unreachable.
- Mongo tunnel (dev): `kubectl port-forward -n mongodb svc/mongodb-service 27017:27017`
- Mongo user `dashboard` — pw lives in local .env / k8s `dashboard-secret` (never inline credentials in docs)
- signal-api admin key: lives in local .env / k8s `dashboard-secret` (never inline credentials in docs)

## Accuracy fixes (2026-07-22)
1. News tickers column: reads `ticker`+`additional_tickers` (was `n.tickers ?? n.symbols` — always empty)
2. Circuit breaker: unknown states → amber (was default green — dangerous)
3. Stocks latest quote: `ORDER BY date DESC` (was arbitrary first-row)
4. Stocks `asOf`: honest "—" when no data (was fallback to today — masked staleness)
5. HSI open positions: content+age validation (was filename heuristic — counted 6w-old file)
6. HSI timezone: local-midday anchor (was UTC-midnight boundary bug)
7. MT4 overview card: warn when stale (was always "ok")
8. Mongo positions: no silent total-fallback; news_scores aggregation (was full-collection scan)
9. MT4 fetch: 8s timeout + no error-body leak (was unbounded)
10. Stocks: single shared SQLite connection (was 3 per render)

## Source-of-truth links
- [[build-2026-07-20]] — original build session
- [[k8s-deploy-2026-07-22]] — k8s deployment + oversight rebuild
- [[oversight-v2-2026-07-22]] — data-quality + exposure layers
- [[news-impact-2026-07-23]] — news impact sub-tab (decision attribution)
- [[hsi-decisions-tab-2026-07-24]] — HSI decisions sub-tab (why no action)
- [[mt4-signal-fix-2026-08-21]] — oversight classification + detector fixes (D20-D26, stuck-pending, publish-failure, EA-silent)
- [[dashboard-oversight-panels-2026-08-22]] — E1 panels: HSI exit-quality, FM calibration+lessons, MT4 denials+TradingState badge, AI Team decision-journal cards (f092c88)
- [[orphaned-decision-engine-2026-08-21]] — documents `app/api/mt4/decisions/` + `calculateOrderDecision` + DeepCopy EAs as NON-FUNCTIONAL (no consumer, cookie-gated, action hardcoded OPEN, no DeepCopy EA deployed)
- [[hsi-positions-fix-2026-07-28]] — HSI open positions reconstruction (state files are sidecars, use the journal)
- [[mt4-health-false-down-fix-2026-08-13]] — MT4 false critical: health check counts legacy unobserved agents (collector/executor, superseded by SignalTrader v3.02) as unhealthy → only observed agents count now; real outage caught by no-agents + stale bars
- [[mt4-quarantine-lane-2026-10-27]] — quarantine lane (losing-pattern flow under magic 26032602, ~half lots): recon Lane column + `SystemPnl.quarantine` advisory split; EA v3.16 via `GET /api/ea`; server-first rollout, old-EA/new-server safe
- [[deepcopy-follower-forensics-2026-10-28]] — follower 11646258 vs master 11632704 forensics: 186 DC copies −$144.20 actual vs +$387.65 clean-rebuild (0.03 flat, age≤900s, one-per-symbol, max8, never-re-copy); P1 attach-burst / P2 Sep-02→14 divergence / P3 Sep-12→Oct-15 34d outage / P4 resume-burst; exits OK (follower closes ≤ master, median 5.3h early)
- [[spx500-r-gate-and-sizing-2026-10-28]] — SPX500 sizing-invariant R-gate: detectors re-denominated in R multiples (netR < −4, overrun < −1.5R), 12th SPX500 fan-out leg; upstream halved size + $40 cap + 2h cooldown live as `signal-api:spx500-sizing-20261028`
- [[mt4-profitability-overhaul-2026-11-14]] — MT4 profitability overhaul (`signal-api:mt4-profitability-20261114` + `trading-dashboard:mt4-profitability-20261114`): WTI Major-only (`i_min_signal=150`) + trend bias + `0.5x/$40/3h` cooldown; BTCUSD SHORT-only; `i_use_fb` false-breakout early `CLOSE`; `social-svc` disarmed (`DRYRUN=1` + forced quarantine); EA v3.17 synth-fill signal execution + `SyncPositions` + synth flat-bar skip + H1 lookback `720`/`>=30`
- [[mt4-forward-fixes-2026-12-04]] — MT4 forward-test fixes (`signal-api:mt4-forward-fixes-20261204` + `trading-dashboard:mt4-forward-fixes-20261204`): WTI & quarantine kept active for forward-test data; `hasPublishedSameBarOpen` dedup; `min(balance, equity)` lot sizing; `USDINDEX` SL `20→250pt` + RR `1.0→1.5` + `0.5x/$35/3h` caps; `close_non_managed_orders=false`; EA v3.18 (`synthAnchor+150` fix, H1 poll, `MODE_STOPLEVEL`/spread-vs-SL/free-margin guards); `/mt4-signals` 90d curve + per-symbol 30d/90d table
- [[risk-snapshots-dual-writer-fix-2026-08-13]] — risk_snapshots dual-writer: EOD job wrote ISO-string timestamps → Mongo type-order silently excluded them from getEquityCurve; fixed to BSON dates (algo + backtest), dashboard now per-day EOD-preferred curve, historical docs migrated
- [[intraday-snapshot-job-2026-08-13]] — hourly market-hours snapshot job (13-19 UTC cron → scripts/snapshot_intraday.py: equity snapshot + auto-exit stop scan); dashboard Equity card now shows latest snapshot of any source; decision-latency profile: tech=weekly bars (entry price can be ~1w stale, unchanged), fund=nightly, signals=1/day
- [[social-v2-hsi-traces-fm-mt4-2026-08-14]] — social v2: HSI guba HK social (xueqiu blocked), decision traces (every trade/block attributable to input vector + config snapshot), FM social overlay (SOCIAL_OVERLAY=1, crowd blocks BUY, spike ±0.05), MT4 social engine armed LIVE (dryrun=0)
- [[live-entry-price-iex-2026-08-13]] — limit entry price now from Alpaca IEX latest trade/quote (SIP blocked on subscription, IEX verified working; ~20 calls/day trivial vs per-minute rate limits); weekly latest_close kept as fallback; entry_source persisted on order docs
- [[stockanalyst-prices-fix-2026-07-29]] — StockAnalyst daily prices job queue-clog fix (failure-bonus → exponential backoff; abortable timeout; 429 propagation)
- [[mt4-backtest-guide-2026-08-01]] — MT4 signal backtest robustness guide (pointer; canon in `~/signal-algo-trade/memory/backtest-robustness-guide.md`)
- [[tradingchart-stdev-sourcekey-bug-2026-08-01]] — engine fix: ta.stdev/variance/bb/cci null (lost _sourceKey in inner callFunc); made WTI skewness IE=0; verified no prod regression
- [[practitioner-techniques-research-2026-08-02]] — real-trader Pine-module candidates (NR7, IBS, RSI(2), Wen intraday momentum, ATR-sizing, COT/funding-rate); complement to academic list. Free CFTC/Binance endpoints verified.
- [[statement-analysis-2026-07-21]] — grid/martingale analysis, clone EA
- `PLAN.md` — original architecture plan
- Upstream: `~/financial-assistance/memory/MEMORY.md`, `~/signal-algo-trade/memory/LATEST-SUMMARY.md`

## Subsystem canonical locations + memory entry points

Every system this dashboard oversees has a canonical home where its code AND
its memory live. **Before touching (or debugging) a system, read its upstream
memory first** — the answer is usually already documented there. Dashboard
memory (`./memory/`) records only dashboard-side integration; system internals
belong upstream.

**2026-10-28 move**: the canonical trees now live under `upstream/` in
this repo — `signal-algo-trade`, `financial-assistance`, `prediction-market`
(first wave), then `tradingchart`, `mirofish`, `mt4-safe-algo` (relay engine),
`work-assistance` (second wave). `~` keeps compat symlinks, so old paths
still resolve for host crons/scripts. The sandbox boundary follows the repo
— `upstream/` is directly readable/editable. Git tracks code-only per tree
(CSVs/logs/node_modules/binaries/graphs ignored); `mt4-safe-algo` keeps its
own repo (8nite/mt4-safe-algo, with history) and stays out of this index.

**2026-10-29 MONOREPO UNITE → `8nite/trading` (private, squash import `a11b5b2`)**:
all 7 upstream trees + dashboard + `systems/` united in ONE repo; nested `.git`
dirs removed (histories stay read-only on old remotes: trading-dashboard,
financial-assistance, prediction-market, mt4-safe-algo, stockAnalyst).
Unified root `.gitignore`: secrets/envs/keys, datasets (*.csv except
signal-algo-trade/backtest-ledger.csv, *.db/*.parquet/*.joblib), node_modules,
venvs, logs, graphify-out, `artifacts/`, broker statements, compiled binaries —
~52MB tracked. `**/k8s/secret.yml` NEVER committed (only `secret.example.yml`);
the real AV keys + Mongo URI in old `systems/*/k8s/secret.yml` + financial-assistance
`algo-trading*/k8s/secret.yml` history + the PAT formerly embedded in the
financial-assistance remote URL must be ROTATED. Old local `.git` backed up at
`/tmp/opencode/trading-migration-backup/` (algo-trading.git had no remote).
This checkout's `origin` now = `8nite/trading`.

| System | Canonical code home | Memory entry point (read first) |
|---|---|---|
| MT4 Signals (signal-api, EA, social engine) | `upstream/signal-algo-trade` | `upstream/signal-algo-trade/memory/LATEST-SUMMARY.md` (rolling latest; `backtest-robustness-guide.md` for backtests) |
| Fund Manager | `upstream/financial-assistance/algo-trading` | `upstream/financial-assistance/algo-trading/memory/` (dated docs; host-level `upstream/financial-assistance/memory/MEMORY.md`) |
| HSI Options | `upstream/financial-assistance/hsi` | `upstream/financial-assistance/hsi/memory/` (`sleeve-registry.md` for sleeves; host-level HSI docs under `upstream/financial-assistance/memory/hsi-*`) |
| Polymarket paper engine | `upstream/prediction-market` | `upstream/prediction-market/memory/INDEX.md` (entry: README + plan + engine/api/k8s map; fixes in `fixes-2026-09-19.md`) |
| Host crons / shared scripts | `upstream/financial-assistance` | `upstream/financial-assistance/memory/MEMORY.md` + `project_cronjobs.md` |
| Backtest engine (Pine runner) | `upstream/tradingchart` | `upstream/signal-algo-trade/memory/backtest-robustness-guide.md` for method; runs via `scripts/run-generic-backtest.mjs` |
| MiroFish forecast gateway | `upstream/mirofish` | `PILOT.md` + `upstream/financial-assistance/memory/` for FM integration |
| DeepCopy relay engine | `upstream/mt4-safe-algo` (own repo 8nite/mt4-safe-algo — edit + commit there) | `memory/` in that tree; dashboard side see [[deepcopy-relay-cutover-2026-10-24]] |
| k8s monitoring manifests | `upstream/work-assistance/monitoring` | [[k8s-monitoring-2026-10-16]] |

## Key gotchas (do not rediscover)
- **Pilot-recon halt never self-clears (fixed 2026-12-10, engine `v4.60-recon-clearhalt`, see [[dashboard-desk-overview-and-health-fixes-2026-12-10]])**: `pilot_recon.py` set `live_halt` on mismatch but GREEN never called `clear_halt()` — a stale pre-v4.58 false halt blocked live sends (and showed `dq-polymarket` degraded) forever while recon printed GREEN every 6h. GREEN now clears only recon-set (`pilot-recon mismatch` prefix) halts; operator/R1 halts still need a human. Same sweep: host crontab ingest key rotated stale → social-signals pushes 401 since 12-01 (fixed in crontab; `pull_social` argv key was the live one), `/api/*` unauth now 401 JSON not login HTML, concentration flags skip <3-leg systems.
- **MiroFish Polymarket producer host-IP outage + tunnel workaround (2026-12-08, see [[mirofish-polymarket-proxy-outage-2026-12-08]])**: host DHCP rotated `74.12.32.136 → 184.146.79.166`, so the Lightsail firewall (port 8888 pins old /32) + Tinyproxy `Allow` both dropped host-originated HK-proxy traffic → 20 missed producer slots (fail-closed, live feeds in-cluster unaffected). Temporary workaround live: localhost SSH tunnel `:8889→:8888` + `PM_MIROFISH_HK_PROXY` cron override (same HK egress `18.166.252.24`, nothing bypassed). Permanent fix needs human/AWS creds: allow-list new IP in Lightsail + Tinyproxy, then revert cron/crontab/tunnel script. Standing risk: residential DHCP can rotate again — watchdog flags it per-slot.
- **MiroFish GLM gateway `opencode-go` model & 401 fail-fast (2026-12-08, see [[mirofish-gateway-opencode-401-fix-2026-12-08]])**: `glm_gateway.py` runs `GATEWAY_UPSTREAM=opencode` (`~/.opencode/bin/opencode run`), NOT Z.AI. `opencode-go/muse-spark-1.3-contributor` began returning `Upstream returned 401` on 2026-12-08, stalling `ontology/generate`; default `OPENCODE_MODEL` switched to `opencode-go/glm-5.3` (`#low`/`#high`/`#max` only — `#xhigh` returns `Variant unavailable`), with streaming fail-fast on repeated 401 retries and no empty-200 on exit-0 JSON errors.
- **MT4 4-factor decision engine + R-multiple history learner (2026-12-05, see [[mt4-multifactor-history-learner-2026-12-05]])**: `signal-api` blends PA 35% + Market 25% + News 20% + MiroFish 20% with a 90d/21d-half-life empirical-Bayes history score (up to 45% weight); negative-EV/cooldown flow routes to quarantine lane `26032602` at 0.25x/`$12` cap instead of dropping. `USDINDEX` tick-size snap (`SnapLevelsToTickSize` + EA `v3.19` `NormalizeToTickSize`) fixed `OrderSend 130`; host `mt4-context-sync.py` (`*/15`) + `mt4-mirofish.py` (`20 */4`) feed `/api/v1/context`.
- **MiroFish sidecar gone → restored (2026-11-27, see [[polymarket-advisor-sidecar-down-2026-11-27]])**: disk cleanup removed the shared sidecar container + pinned image; producer failed and advisor expired to baseline. Fixed by rebuilding `mirofish-fm-live:20260908-r6`, `run-sidecar.sh start`, rerunning the 4h producer; advisor ACTIVE again. After any disk cleanup smoke `run-sidecar.sh status`. Paper equity is still up daily — don't confuse "all SETTLEs credit $0 after TRIM exits" with "not profiting". The GLM proxy on :8488 is not a substitute for the MiroFish graph API on :5001.
- **Paper trade badge `LOST` with positive profit (2026-11-26, see [[polymarket-paper-status-trim-fix-2026-11-26]])**: a risk-cap TRIM sold the whole book before settlement, so the tape SETTLE credits `$0`; `buildPaperTrades` read that as a loss. `CLOSED` when sells cover the entry, partial trims stay `LOST`. Also: `.dockerignore` must exclude vendored `upstream/**/.venv` + `node_modules` + DB files or the dashboard build context exceeds 4 GB and fills the disk.
- **Polymarket paper 7d/30d P&L + equity retention (2026-12-10, engine `v4.62-equity-retention`, see [[polymarket-paper-window-pnl-2026-12-10]])**: raw equity curve newest-20k spans <1d (~31k pts/day) and 14d retention deleted day-lasts, so window P&L was silently $0. Engine gained `?daily=1&days=N` (last pt/day) and prune now preserves day-lasts indefinitely; dashboard `paperWindowPnl` nulls any window the series doesn't span. 7d exact immediately; 30d tile goes live ~2026-12-26 when preserved span ≥29d (pre-Nov-26 history already pruned, unrecoverable).
- **Polymarket taker price floor v4.59 (2026-12-01, upstream `taker-price-floor-v4.59-2026-12-01`)**: `ENGINE_TAKER_MIN_PRICE_CENTS=45` blocks all sub-45¢ micro-bets (`technique: "price_floor"` tape row) — structural favorite-longshot bleed (0-9¢ printed −9.99¢/share; 45-49¢ +2.64¢/share). Expect dashboard paper flow to drop ~88% (≈800 bets/day, only ≥45¢ fills): thin flow is the floor working, not a fetch stall. Volume below that + no `price_floor` tape rows = investigate.
- **Polymarket pilot-recon respects tape retention v4.58 (2026-12-01, upstream `pilot-recon-retention-2026-12-01`)**: leg-4 demanded a SHADOW twin for every live fill but v4.56 prunes non-SETTLE/WARN `engine_tape` older than 14d → Oct-2026 pilot fills lost twins ~11-30 and recon false-halted 5 runs straight. Fixed: fills older than retention+1d skip (fail-closed on missing ts). Standing rule: anything joining a pruned table must use a retention-scoped window. Dashboard halt/slot display inherits this — a halt citing `no shadow twin for live fill` on fills older than retention is stale-script output, not a live fault.
- **Polymarket paper realism v4.55 (2026-11-28, upstream `paper-realism-v4.55-2026-11-28`)[truncated 3880 chars]
- **Polymarket blank paper tab = bad live image pin (2026-11-26, see [[polymarket-bad-image-tag-2026-11-26]])**: engine Deployment + fetch CronJob were live-set to nonexistent `polymarket-v4.53-mirofish` (dashboard-style prefix) while yaml pins stayed correct `v4.53-mirofish` → engine `Init:ErrImagePull`, paper tables stuck on fallback, Alertmanager criticals. Fix: re-pin live images to the yaml tag, delete the stuck `Forbid` fetch Job. `/api/health` stayed `ok` for one 30s TTL from the dashboard cache — don't trust it alone during an engine-down incident.
- **Shadow eval tracks read-only, no live wiring (2026-10-27, see [[shadow-tracks-garch-mapie-vectorbt-kronos-2026-10-27]])**: HSI GARCH(1,1) ann vol 0.1955 (rv20 pct 0.525, MID) + MAPIE SplitConformal-90 coverage 0.935/width 0.051 (MAPIE 1.x: `MapieRegressor` GONE, use `SplitConformalRegressor`/`TimeSeriesRegressor`); shadow gate (width > 2σ → HOLD) over-fires, needs walk-forward Brier calibration before any `decision.py` use. Vectorbt sweeps re-ran `via=vectorbt` 2026-10-27 (identical to pandas fallback, fast path wired for the real port); Polymarket tape edge ladder was effectively inactive (24,072 @5sh vs 9 @10/15sh) — no ladder-EV claims without fill→settlement join. Kronos verdict `hold_shadow`: 10-origin walk-forward MAE 744.5/hit 0.28 loses to naive 340.8/0.50 (single-origin win was luck on n=5). M4 gates apply to all tracks.
- **MT4 quarantine lane (2026-10-27, see [[mt4-quarantine-lane-2026-10-27]])**: losing-pattern flow (`QUARANTINE_LANES="XAUUSD:LONG,BTCUSD:LONG"`) is tagged for EA quarantine magic **26032602** (live stays **26032601**) at 0.5x lots — never blocked. Lane is a pure function of symbol+direction server-side; position lane derives from executing magic at sync. Risk cap + EA blocking are per-lane; CLOSE spans both. Pre-v3.16 EAs (no magic in sync) read as live.
- **DeepCopy follower forensics (2026-10-28, see [[deepcopy-follower-forensics-2026-10-28]])**: follower 11646258 Block B (186 closed DC copies 08-18→10-28) printed −$144.20 vs +$387.65 clean replay (47 trades, 0.03 flat on master 0.03–0.05 signals, age≤900s, one-per-symbol, max8, never-re-copy); drag = P2 below-min/missed-winner divergence + P3 34d zero-open outage (feed/EA down, ~30 valid signals missed) + stale attach/resume bursts + 127 below-min copies/50 oversizes/13 re-copies (persistent policy bugs now server-side per relay cutover); exits are healthy (follower always closes ≤ master). Replay uses master prices, no slippage/fees — directionally valid, not fill-exact.
- **DeepCopy follower blow-up after relay cutover (2026-12-09, see `upstream/mt4-safe-algo/memory/deepcopy-account-blowup-2026-12-09.md`)**: follower 11646258 went $2,167.42 (10-28 statement) → **$131.25** (−94%) while the master made +0.68%. Cause was live policy, not the engine: `equityStopPct` set to 0 after the 11-04 fire, `maxConcurrent: 0` (unlimited), lot band still `0/0` until 11-10 20:36 (so master 0.01 starter legs were copied at 0.04-0.05 = 4-5x), own exits off since 11-03 → peak **94 legs / 3.62 lots on ~$2,900** (~560x the master's lots-per-equity). **2026-11-19: 53 legs stopped out by the broker** (no CLOSE command) + 179 `err=134` OPEN retries. Relay is now **frozen** (`minMasterLots: 99` on the live build + `closeOnly: true` for the next, closes still flow) with the pre-Aug-2026 profile loaded: **flat 0.03 lots** (`hardMaxLots` 0.03), band `[0.03,0.07]`, `maxConcurrent: 40`, mirror-only exits (v1 held legs a median 95.6h — the 8p/3p soft exits were a relay-era experiment), `equityStopPct: 0`. Pairs verified 28/28 (pre-migration follower = relay = master). Resume = fund ≥$2,000, then `minMasterLots: 0.03` + `closeOnly: false`.
- **SPX500 sizing-invariant R-gate (2026-10-28, see [[spx500-r-gate-and-sizing-2026-10-28]])**: SPX500 detectors re-denominated in R multiples — net trip `net < -$30` → `netR < -4`, catastrophic `single < -$40` → stop overrun `< -1.5R` (normal full stop ≈ 1.0R no longer fires); PF < 0.5 unchanged; <15/20 joinable falls back to legacy dollar gate labelled "dollar fallback". Root cause was a sizing artifact: 2026-09-06 tick-value fix moved SPX500 0.07 → ~0.5 lots (~$8 → ~$59 risk/trade) so normal variance tripped fixed-dollar gates; sizing-invariant recompute PF 0.67 / net −2.16R (losing stretch, not edge death). Upstream live same day: `EA_SYMBOL_RISK_MULT="SPX500:0.5"` (halved size), `EA_SYMBOL_RISK_CAP_USD="SPX500:40"`, `EA_LOSS_COOLDOWN="SPX500:2h"` as `signal-api:spx500-sizing-20261028`; dashboard `KNOWN_MT4_DENIAL_CODES` updated for `COOLDOWN_ACTIVE`. Item IDs unchanged.
- **AI-team snapshot ↔ dashboard API shapes (fixed 2026-10-13, see [[ai-team-errors-fix-2026-10-13]])**: `/api/exposure` keys systems by DISPLAY label (`MT4 Signals`, not `mt4`) with per-symbol aggregates in `topSymbols` (no per-system `legs`); `/api/market` groups are `{id,label,quotes[]}` with `changePct`; `/api/health` `sources` is a LIST of `{id,status,detail}`. Upstream `snapshot.py` previously assumed `legs`/`items`/`change_pct`/dict-sources and emitted false flat-book/ABSENT on every run. `emit-brief.py` accepts both UTC and ET business dates (nightly heal runs 20:xx ET = 00:xx UTC).
- **Client poll cadence = 60s, `/api/market` has a 60s server TTL** (2026-09-30): the uncached 30s MarketGlance tick fanned out to 8 signal-api `bars/history?limit=60` calls (~115KB, ~0.5s+) per poll per tab — 16 upstream calls/min/tab with zero coalescing. HealthBadge also 30s→60s (its 1s local age ticker →10s; health thresholds are hours-scale so nothing is lost). Knob: `MARKET_CACHE_TTL_MS`.
- **Polymarket infra unstick (2026-11-19, see [[polymarket-infra-unstick-2026-11-19]])**: fetch cron wedged 37h (3rd hang-class occurrence) → `activeDeadlineSeconds: 1500` on the fetch CronJob (any `Forbid` cronjob must carry a deadline); pilot-recon re-pinned off pruned `v4.49-recon-final` → `v4.52-fills-gas` (registry prunes ~13 tags — image pins must track the live engine tag); watchdog gained `/api/status` fetch-freshness alert (>30m) + Telegram via `dashboard-secret` (was log-only, which is why the outage ran unseen); engine 11-18 SIGTERM restart recorded by forensics, cause undetermined (events expired — on recurrence grab events within 1h). All live-verified; go-live verdict unchanged (NO).
- **Polymarket canonical location = `upstream/prediction-market` in this repo since 2026-10-28** (moved from `~`, compat symlink kept so host crons/scripts still resolve). Engine, fetcher, terminal UI, k8s manifests, strategy — all edits/fixes happen there. This dashboard is a read-only oversight consumer (`lib/polymarket.ts`, `app/polymarket/`). See [[polymarket-dashboard-2026-09-19]], [[polymarket-live-health-fix-2026-10-24]]. All outbound k8s engine traffic routes through the Hong Kong AWS Lightsail egress proxy (`18.166.252.24:8888`), see [[aws-iam-and-polymarket-egress-hk-2026-10-03]]. Full-tunnel HK VPN (UDP 1194, client file `./hk-client.ovpn`, gitignored) runs on the same host — see [[openvpn-hk-2026-10-03]].
- **Polymarket live pilot P&L on dashboard (2026-10-24, tag `c`)**: `/polymarket` gained a cash-reconciled **Live realized P&L** panel — `realized = (pUSD − 200.171523 funded) + open-window ledger cost`, from 1 public ERC20 balanceOf + public Gamma settlement per window + engine ledger (no keys, no venue auth; mirrors recon legs 1b+2). Fills table now 50 rows in a scroll box with per-fill WON/LOST/OPEN badges; overview card carries the realized line. New dep `undici@^6` (v8 broke the node:20-alpine docker build at page-data collection; v6 verified on node:20 + HK proxy → Gamma 200). `k8s/deployment.yaml` gained explicit `HTTP(S)_PROXY` consumed ONLY by the P&L module (Next fetch ignores env proxies — all other traffic untouched). Deployed `polymarket-live-20261024c` (`sha256:e26814a…`), pod 0 restarts, health all ok (social warn pre-existing). 196 vitest green. Verified live: realized ≈ **−$1.53** on 29 closed (8W/21L, 27.6%) + $1.85 open in one 15m window; pUSD 196.79 vs 200.17 funded. Tag `d`: P&L budget 2.5s→8s + parallel fetch (cold path measured ~4.6s, always timed out) + overview decoupled + `[polymarket-pnl]` server log breadcrumbs. Tag `e`: undici-own-fetch fix — the pod log proved POST bodies corrupted through the mixed v6-agent/built-in-fetch combo (`invalid hex string` on the identical payload that works direct); version-matched `undici.fetch` + `ProxyAgent` everywhere in the module, verified live `ok` line in pod logs. Tag `f`: honesty redesign of the whole live board — every label re-verified against `engine/live_exec.py` + live data ("rejected (depth)" → "rejected pre-venue" + live depth/other split; "failed / terminal" → "venue kills / failures" + FOK-kill split, all POST_FAILED carry no order id = $0 moved; table Notional → "Order $ (limit×size)" + "— not sent" for id-less rows; W/L relabelled "closed bets"; today labelled UTC; MATCHED footnoted as manual shakedown). `classifyFill()` + test. Deployed `polymarket-live-20261024f` (`sha256:d79192f…`), pod 0 restarts. 197 vitest green. Tag `g`: `serverComponentsExternalPackages: ["undici"]` + Dockerfile copy (webpack was silently bundling undici and corrupting proxied POST bodies). Tag `h`: Suspense streaming for P&L + fills + overview row (cold Gamma fan-out no longer blocks first paint). Tag `i`: bounded Gamma batches (8) + 25s budget — the shared nano proxy truncates bodies under 38-way parallel load. Tag `j`: fixed `0x0x` ERC20 selector typo (the actual P&L blocker all along — every lib failure traced to it, proven by reproducing outside Next). Tag `k`: ledger counts use engine totals (100-row table cap had hidden 14 rows). Deployed `polymarket-live-20261024k` (`sha256:172948f…`). Browser-verified real render (agent-browser, authed dev): **−$12.71 realized, 10W/29L (26%), $0 open**; WON/LOST badges; "100 of 114". 198 vitest green. OBSERVED 2026-10-24 ~23:0xZ: engine pod recreated with `ENGINE_LIVE_TRADING_ENABLED=0` + `AUTO_PILOT=0` (operator kill switch — not agent-applied); dashboard correctly shows DISABLED. Operator halt confirmed 2026-10-25 ~00:58Z after the first real session closed **−$12.71** (10W/29L, −EV entries, no exit leg); resume gated on upstream R1–R5. See [[polymarket-live-results-2026-10-24]], [[polymarket-live-halt-2026-10-25]].
- **Polymarket engine fetch timeout = 10s (2026-10-17)**: engine p95 ~4.6s baseline clipped the old 4s `TIMEOUT_MS` → intermittent "polymarket unreachable" on slow responses (2026-10-16 19:50Z dual-path timeout while the engine logged 200s). Page renders unaffected (cold path still bounded by 2.5s `PAGE_BUDGET_MS`, flight warms cache behind). Knob: `POLYMARKET_TIMEOUT_MS`.
- **Polymarket go-live gates (2026-10-26 refresh)**: EOA posting is DEAD on the venue (CLOB v2 migration rejects all EOA makers — proven live); the pilot now runs through the deposit wallet `0x34D4F74Ab7cAA5761076b479B1Bdda2B96d4Dd25` (beacon derivation, controlled by pilot EOA, deployed + verified 3x 2026-10-26, FUNDED 2026-10-24: 200.171523 pUSD in wallet (swap+transfer+wrap, ~$0.17 total cost), 17 approvals set + verified, L2 creds re-derived sig-3, AUTH OK, secret rotated. Engine stayed on `v4.28-tick-diet` image-wise; anchor is now 2026-10-23 23:35 UTC (key-copy initContainer deploy, which also fixed the direct secret mount being unreadable-or-refused). Gate-2 re-verdicted green-conditional 2026-10-23 (6,578 intents/767w, pilot fill-rate 100%/99.8%, equity-delta retention ~90%/~85% — edge-sensitive caveat stands). Gate-4 pilot envelope migrated to the 5-share venue floor (sig-3 default, neg_risk auto) — 42 tests green, engine redeploy deferred until creds are live. Gate-1 REDEFINED 2026-10-24 (operator): stability (zero unplanned restarts / 7d) vs planned rollout downtime (green-zone ≤10min gap, clean recovery, latency back in 15min — Recreate kills the pod on every apply by design); prior forced-green override retired. Current: pilot HALTED 2026-10-25 ~00:58Z (operator, upstream `live-halt-and-resume-plan-2026-10-25`): first real session 2026-10-24 closed −$12.71 (10W/29L, 60 money-moved fills, $0 open, winners auto-redeemed); wallet ~$187.46 pUSD, funds stay put. Resume gated on R1–R5 (loss-halt feed, proven cap — cap sweep FAILED all caps 2026-10-25, TRIM-exit port REJECTED). Dashboard live panel frozen accordingly (see [[polymarket-live-halt-2026-10-25]]). Prior state for the record: Gate-5 ran 1-at-a-time then auto-pilot ON 2026-10-24 (114 ledger rows); the 10-22 restart + 10-23 23:35Z deploy were planned green-zone. Detail: upstream checklist status log (`~/prediction-market/memory/real-money-pilot-checklist-2026-09-30.md`) + Phase 2 of `gate0-live-key-runbook-2026-10-03.md`. Relayer gotchas: WAF fingerprints urllib (use curl_cffi/chrome); credential whitespace must be stripped.
- **Polymarket mirror shadow panel (2026-10-26, image `polymarket-mirror-20261026`)**: `/polymarket` gained a read-only **Mirror shadow** card (paper-as-live oversight of upstream `mirror-shadow-lane`, engine `v4.49-mirror-lane`, `ENGINE_PAPER_MIRROR_LIVE=1`): recording badge, accepts/gated-out/today/total + skip-funnel chips + newest-25 verdicts, honesty footnote (no-kill path, settled P&L via `mirror_live.py`, counts+funnel only). `getPolymarketMirrorSummary()` (30s TTL + single-flight + 2.5s budget) degrades to muted note on pre-mirror engine. 199 vitest green. See [[polymarket-mirror-panel-2026-10-26]].
- **Polymarket mirror settle check (2026-10-28, ad-hoc read-only, see [[polymarket-mirror-settle-2026-10-28]])**: mirror lane (`ENGINE_PAPER_MIRROR_LIVE=1`, engine `v4.50-mirror-slotfix`) settled 34 MIRROR_ACCEPT out of 15,916 verdicts at **9W/25L, −$12.15 (−21% ROI)** — replicates the live 10-24 −EV (10W/29L, −$12.71). Gate-5 gates proven working by the funnel but selectivity ≠ edge. **Do NOT resume live on gates alone; R-gates need an entry-edge (price→prob calibration) fix.** Open infra (upstream-owned): `polymarket-fetch` CronJob stuck 29h `ImagePullBackOff` (pinned `v4.47-auto-cooldown`, pruned) + `concurrencyPolicy: Forbid` blocks all fetches — bump fetch image to `v4.50-mirror-slotfix` + delete stuck job (needs operator go). FIXED 2026-10-28 ~18:55Z (operator go-ahead): fetch cron bumped to `v4.50-mirror-slotfix`, stuck job deleted, next run OK (~7m, 75 markets); upstream `~/prediction-market/k8s` still pins the old tag — next upstream apply reverts unless bumped there too.
- **Lightweight monitoring live in ns `monitoring`** (2026-10-16, no helm): Prometheus (7d/4GiB, 8Gi PVC, 4/4 targets up, 10/10 rules healthy) + kube-state-metrics + node-exporter + engine-exporter (median ~1.4s/p95 ~4.6s baseline) + event-exporter (PVC + stdout, survives 1h TTL) + alertmanager (routing unverified). Rules cover trading-ns restarts/CrashLoop, OOM-vs-SIGKILL, probe/engine-down, latency 2s/5s, node pressure. `NodeMemoryLow` blipped `pending` at install but re-checked `inactive` (16.2% used) — transient, never fired; rule expression sane. Manifests live at `upstream/work-assistance/monitoring/` (tracked code-only since 2026-10-28). 2026-10-17: `TradingPodRestart` excludes `created_by_kind="Job"` (forensics DNS-retry pages) + pod-filtered terminated-reason annotation; forensics script retries API reads (see upstream checklist). 2026-10-21: Job exclusion hardened with a left-side pod-name regex (`pod!~"polymarket-(fetch|forensics|watchdog|shadow-recon)-.*|dashboard-alerts-.*"` in `~/work-assistance/monitoring/40-prometheus-config.yaml`) — a watchdog retry-then-success fired a false Telegram ~10m AFTER its Job was GC'd, because `unless` on `kube_pod_info` fails open on retained samples once the pod series is gone. See [[k8s-monitoring-2026-10-16]].
- **k8s cluster is a REMOTE VPS** (mail.nexvision.cc, 172.93.53.224) — cannot see host filesystem. HSI/Stocks data MUST be pushed via ingest API.
- **Mongo in-cluster**: `mongodb-service.mongodb.svc.cluster.local:27017` — no port-forward needed on k8s
- **signal-api `/healthz`**: `bars` nested inside `runtime`; use `h.runtime.bars`
- **Deploy drill**: `kubectl set image` then `kubectl apply -f k8s/deployment.yaml` REVERTS the image (yaml pins the tag) — always bump the yaml tag first, then apply once. And on a saturated node a fresh pod restart-loops (`/api/health` cold fan-out > probe timeouts, kills wipe the SWR warm cache) — the relaxed probes (readiness 15s timeout, liveness 120s initial delay) are load-bearing, do not tighten without a faster cold path.
- **EA auto-deploy**: `ea/SignalTrader.mq4` is the canonical EA source served by key-gated `GET /api/ea` (version from `EA_VERSION`); `ea/Watch-SignalTrader.ps1` runs on the terminal PC (compile via metaeditor, restart target instance only). Bumping the EA = edit file + rebuild/redeploy dashboard; the watcher picks it up by sha.
- **Stock Analyst SQLite**: document store `documents(id, type, data-json, updated_at)`; use `json_extract()`
- **Mongo `algo_trading`**: real equity in `risk_snapshots` (not `metrics_snapshots`); field names: `ticker`, `shares`, `createdAt`, `fundamental_score`. **`positions_value` is `long_market_value + short_market_value`** (fixed 2026-07-29 — was wrongly `portfolio_value − buying_power`, which on margin accounts is ~−1× equity; see [[positions-value-fix-2026-07-29]]). **Two writers**: ~17:00 intraday snapshot (`log_portfolio_snapshot`, full fields) + ~20:30 EOD (`write_snapshot source=eod`, equity/daily_pnl only). Both must write BSON **Date** timestamps — a string timestamp silently drops the doc from dashboard queries (Mongo type-order); see [[risk-snapshots-dual-writer-fix-2026-08-13]]
- **Better-sqlite3**: native module, needs `serverComponentsExternalPackages` + manual copy in Dockerfile for standalone
- **Next.js dev + build collision**: `rm -rf .next` between dev and build
- **better-sqlite3 on k8s**: the image copies it from builder; if it breaks, ensure `serverComponentsExternalPackages: ["better-sqlite3"]` is set
- **Telegram creds**: configured in k8s `dashboard-secret` (token from `~/.claude/skills/telegram-notify/scripts/send_telegram.py`). Alerts fire every 5m via CronJob.
- **Telegram policy (2026-09-30)**: max 1 summary/day/system — dashboard sends a per-system digest at/after 18:00 ET (`lib/alerts.ts`, `ALERT_DIGEST_HOUR_ET`), detail stays in dashboard; HSI per-run signals off (`--notify-mode never`), gateway/cron-failure/orphan/FM-alert cooldowns all 24h. HSI `daily_pnl.py` is the HSI daily message. See [[telegram-daily-digest-2026-09-30]].
- **HSI real fills have NO `kind` key** (execution.py never sets it; pnl.py defaults to 'trade'). Skip/monitor/decision/reconcile rows set explicit `kind` → `isRealTrade = kind is undefined/null/"" or ==='trade'`.
- **HSI "0 fills" data-quality check is decision-based** (changed 2026-07-30): the `fired signals filled` check in `lib/dataquality.ts` fails ONLY when a `kind:'decision'` row fired CALL/PUT with `trade_blocked` falsy but produced no fill (`HSISummary.firedSignals30d`). A no-edge stretch (all HOLD / 0 fired signals, 0 fills) correctly passes. Previous "trade files (30d) > 0" check flagged any 0-fill-30d state when a file existed → cried wolf every legitimate NO_EDGE month (the `dq-hsi` action item). `isFiredSignal = kind==='decision' && direction∈{CALL,PUT} && !trade_blocked`. Window = 30d (same as `totalTrades30d`); works within Mongo's 31d push window, no pipeline change.
- **HSI cron cadence**: every 15 min during HKT market hours (~28 runs/day), NOT 3×/day as the hsi-cron.sh comment claims. Lunch (12:00 HKT) skipped in-script.
- **`+` in ISO timestamps**: URLSearchParams encodes `+`→`%2B`; Next.js decodes it back. In-page links work. Manually-typed URLs with literal `+` break (decoded as space). Use `dayUrl()` helper.
- **HSI decision rows**: `kind:'decision'` rows carry full 9-signal probs + weights per run. Skip rows carry only `final_prob`/`confidence`/`reason_code`. Pre-upgrade days show skip-only fallback.
- **Alpaca client paper flag**: `get_trading_client()` must derive paper mode from `ALPACA_BASE_URL` (`_paper_mode()`); a bare `ALPACA_PAPER` getenv with "false" default sent paper keys to the live API (401 on every order) — see [[fund-manager-order-sync-2026-08-13]]. Fund manager order docs go stale vs Alpaca; `sync_orders()` reconciles hourly + re-prices stale limits.
- **Fund manager trading logic (host: ~/financial-assistance/algo-trading)**: signal pass daily 13:00 ET via `fm-brief.sh main → trading-cron.sh → main.py run` (root .env shadows algo-trading/.env — vars set there win); sell side + trailing stops + risk-on thresholds live since 2026-08-13 — see [[fund-manager-deploy-sell-trail-2026-08-13]]. Universe knobs: TOP_CANDIDATES, SIGNAL_TOP_N, MAX_BUYS_PER_DAY. **2026-09-03**: held tickers now get real news scores (old "skip news (quota)" was a stale Alpha Vantage-era guard — news is free yfinance+VADER). Single-name cap is now macro-aware: `dynamic_position_cap()` = MAX_POSITION_PCT × FRED regime mult × 0.8 pre-event tighten (high-impact NFP/CPI/PCE/FOMC within 24h), floor 2%. **2026-09-03**: regime cash buffer (`check_cash_buffer` in run_all_checks: EXP 20/TRANS 30/TIGHT 40/STAG+REC 50% min cash, ledger-scoped like heat) + auto SPY-short hedge (`maintain_hedge` in daily pass: RECESSION 100%/STAGFLATION 50% of book beta, else flat; GTC, skips net-long SPY). **Futures verdict 2026-09-03**: MES favored on margin (SPAN ~$1.5k vs ~$12k Reg-T for 31 SPY) but blocked twice — installed alpaca SDK 0.43.2 has no futures order path, and 1 MES ($38.7k) = 162% of today's $24k beta exposure. `_futures_migration_signal()` logs the switch prompt once target ≥ 0.75 MES (~$29k). **ETF fallback ladder (verified 2026-09-03, ERs from ProShares factsheets)**: hedge = SPY short (x1, exact −1x, ETB borrow ~0) by default; SH long (−1x, 0.89% ER, beta −1.00 — no margin/borrow needed) when shorting constrained; SDS −2x / SPXU −3x (0.89–0.90% ER) tactical only — daily-reset decay, never holdings (see [[profitability-impl-round2-2026-08-14]] §leverage + `artifacts/research/fm-improvement-2026-08-27/03-leverage-and-convexity.md` §3.3: gated SPXU −8%..+1% 2013–2025; Alpaca maintenance 2x-LETF 50% / 3x-LETF 75%). Futures rejected by math: 1 ES=$387k (16× book beta), 1 MES=$38.7k (1.6×) — SPY shares (31 full / 15 half) fit.
- **Fund manager fractional shares (legacy)**: all current entry paths size whole shares (`math.floor` live, `np.floor` backtest, `int()` stock_tools) — but a pre-engine **notional buy** (qty=None, e.g. MPTI 2026-05-06 filled 68.785252441) can leave fractional lots. Sells intentionally close the **exact broker qty** (flooring would orphan <1-share dust, rounding up risks rejection). Dashboard history trims shares display to 4dp.
- [[ai-team-board-fixes-2026-08-05]] — board errors audit: .env quoting fix, briefs-today count fix, stale-brief verification
- [[ea-version-reporting-2026-08-06]] — SignalExecutor v2.10 sends ea_version on all API messages; signal-api persists per-consumer + GET /api/v1/consumers; MT4 page EA Version column
- [[ai-team-followups-2026-08-06]] — compactor cron daily 04:00Z; open_price=0 check scoped to 24h window; journal.py HKT tz fix
- [[hsi-no-trade-limbo-v07u-2026-08-06]] — 4-week all-HOLD limbo root cause + v07u fix (cap floor, band 0.53/0.47, conviction gate 0.03, spread 0.60)
- [[hsi-multi-strategy-plan-2026-08-17]] — HSI losing-streak diagnosis (−4.3k true, slippage −26..−84%, accounting gaps) + 6-phase fix: parallel sleeves S1–S4 with per-strategy attribution, exit-quality fixes, 3-month replay, dashboard per-strategy P&L + IV pct
- [[profitability-research-round2-2026-08-14]] — round-2 research: frequency economics (breakeven math, Alpaca/CFD costs, sample-size rules), HSI options edge (IV-percentile gate, 30–45 DTE 20–30Δ spreads, 50%-profit/21-DTE management, intraday momentum alternative), FM signal calibration (rank-transform, Platt, quarterly rank-IC weights), social-sentiment edge (events-only, price confirmation, bearish-tilt)
- [[profitability-impl-round2-2026-08-14]] — round-2 SHIPPED: HSI v07v (intraday session-momentum 10th factor + IV gate + hsi_history max_count fix), social engine gates v2 (price confirmation ≥0.5×ATR, cost floor 5×spread, FOMC/CPI ±24h blackout, dryrun state-wipe fix), WTI 0300-1100 ET overlap session filter deployed live (PF 1.94→3.68 IS / 0.78→1.24 OOS; NY-only rejected)
- [[social-gates-v3-2026-08-22]] — social engine gates v3: contrarian z-gate (block crowded-spike fades when vol z + polarity z both ≥|2|), band hysteresis (alert on band transitions not level crossings; persisted rows carry {band, as_of}), as_of stamps on all emitted traces/state rows, per-gate env kill switches (SOCIAL_CONTRARIAN_GATE/SOCIAL_HYSTERESIS, default ON). 25 pytest cases. NOTE: bearish-tilt weighting was removed 2026-08-22 — never wired into social-signals.py (guba scores feed HSI sentiment via pull-hsi-social.py only). GO-LIVE VERIFIED 2026-08-22: supervised cron-exact run — all 4 symbols legitimately held by band hysteresis (plateau), 0 publishes, traces + social_trades state confirmed in Mongo; ingest routes drop the emitted `as_of` field (known friction).
- [[mission-trading-systems-2026-08-22]] — **MISSION WRAP-UP**: full cross-repo change list (HSI realism v2/combine v07y/exit-quality/sleeves · MT4 risk gate + bar-gap fix + long-history harness · FM calibration/journal/risk-debate/ladder · social gates v3 · E1 panels), flag/variant inventory with current live states, 20-line rollback runbook, deploy record for image `mission-20260822`, orphan-process check. Deployed 2026-08-22. **GO-LIVE 2026-08-22 evening** (see doc's Go-Live section): MT4 `RISK_GATE_ENABLED=true` (healthz verified ACTIVE), FM `.env` journal+debate ON (calibration stays OFF per negative Platt slope), HSI `settings.yaml` combine→relative/smoothing ON (=v07y) + exit_quality ON, social publishing LIVE via cron (`SOCIAL_TRADING_DRYRUN=0`, supervised run: 4 traces, dryrun:false, 2 open trades). Rollback one-liners for all four in the doc.
- [[mission-m1-data-foundations-2026-08-23]] — **M1 kickoff**: preservation record at `artifacts/backtests/preservation-record/` (WTI CSV/IV/models hashes, FM default-DB count table 753/753/753+1400+1805, git baselines, configmap resourceVersion 23655685, crontab) + disk housekeeping 17G→20G free (22 targets; manifest sum 5.44 GiB ≈ 5.83 GB — corrected from an earlier 5.81-GiB mislabel in the 021 fix; kept ~/.npm/_npx for dukascopy warm cache). Evidence: artifacts/backtests/m1-report.md.
- [[wti-m1-backfill-2026-08-23]] — **M1 WTI gap closed**: `$MERGED`=`signal-algo-trade/WTI_GMT+0_NO-DST_M1_merged.csv` (2025-03→present, ~492k rows, originals byte-preserved); toolchain `scripts/wti-backfill/` (idempotent backfill/validate/seam/holes2026 CLI + 43 pytest); jetta delta-decode semantics; engine `WTI`→merged file in csv-loader.js (+restart; backup beside it); seam −4.81→−0.60 documented, NO adjustment; 3 volume bases coexist by design. Report: artifacts/backtests/m1-report.md §W1–W8. **VAL-DATA-021 fix (holes disclosure) 2026-08-24**: full 2026-region inventory in §W3a — 45/99 weekdays holed Apr–Aug 2026 (~16,020 min elapsed / 44 days 15,963 min strict), merge innocence byte-proven, disclosure only (no duka backfill of the 2026 region).
- [[hsi-iv-proxy-and-snapshots-2026-08-23]] — **M1 IV proxy + models snapshot**: `build_iv_proxy.py` (Parkinson+GK blend, 10-session window — 21d default can't reach r≥0.6, monotone window-decay evidence in artifacts), OLS-calibrated vs daily-mean real IV on 2026-05-12..2026-08-21 → n=54 r=0.6085 (bar met un-relaxed); NEW `data/processed/iv_proxy_history.jsonl` (2480 rows, 2016..2026, iv_history.jsonl untouched); sim_replay `--iv-series` flag-gated (default byte-identical, md5-proven control run); models snapshot tar+manifest taken before ANY mission full_backtest (restorable 6/6). Report: m1-report.md §I1–I8. Commits fa `51a78b4`, td `8b6caff`.
- [[hsi-baselines-1y-2026-08-24]] — **M2 HSI 1y baselines**: sim_replay 365d×S1/S2/S4×3 seeds (realism v2+exit-quality+IV proxy) → **no sleeve promotes** (all-seed PF>1.3 bar): S1 0.23–0.24, S2 0.11–0.14, S4 0.69–3.02 seed-flipping (n=7–8; prior 63d S2 1.92/S4+305 was favorable-window+flat-slip artifact); full_backtest 1y as-found 0 trades due to `settings.yaml` afb81c8 defect (`trading_window:` mis-nested under `exit_quality:` → gate refuses EVERY entry, LIVE runner affected since 08-21 — one-line re-indent fix is M4-sanctioned only), corrected-window variant via artifacts-resident runtime-injection wrapper: 108 trades / 52.8% hit / Sharpe 1.27 / PF 1.45 (hit replicates 07-13 doc's 52.6%); models snapshotted+restored every run (`metrics.json` hash stable). Report: hsi-baseline-1y.md (+ .json), runs under m2-hsi-baseline/.
- [[hsi-trading-window-fix-2026-08-24]] — **LIVE FIX**: afb81c8 mis-nesting restored — `exit_quality:` section relocated to true top level (after logging:), returning `trading_window`/`stops_by_dte`/`max_hold_days`/`dte_urgency`/`run_times_hkt` to `strategy:` with ZERO value changes (parsed leaf-diff proven). Dry check exit 0 (`next_window` populated again), unwrapped full_backtest 1y = 108 trades / PF 1.45 / Sharpe 1.27 (matches wrapper run), models snapshot+restore verified. Record + before/after hashes: artifacts/backtests/m2-hsi-baseline/trading-window-fix.md. Gotchas: settings.yaml top-level insertions must be EOF-appended or parsed-diff verified; VAL-HSI-002/-020 pytest failures are pre-existing date-dependent (A/B-proven), not from this change. Wrapper in m2-hsi-baseline/ now obsolete.
- [[mission-m2-baseline-consolidation-2026-08-25]] — **M2 closing QA**: all three baseline reports verified against JSON/ledger/live state; drift fixed (MT4 §5 monthly MTM −8,396→**−8,444.08**, BTCUSD bars placeholder 7,141); joint serialization audit 45 M2 heavy runs → OVERLAPS: 0 (`artifacts/backtests/m2-serialization-audit.json`); safety invariants re-proven live (configmap rv 23655685, crontab, FM DB 753/753/753+1400+1805, engine diff = WTI carve-out only, settings.yaml delta = v07y flip + sanctioned 579e8b6). Nightly-cron M1-source hash drift explained (post-window appends only). Reports carry consolidation notes — extend, don't rewrite.
- [[mt4-social-unknown-position-close-2026-08-24]] — **LIVE FIX (publisher)**: CLOSE publish 409 `denial_code=UNKNOWN_POSITION` is now TERMINAL — ledger trade marked CLOSED (`close_reason=unknown-position-orphan`, trace decision `close-orphan`, not counted in publish_failures); other denial codes + 5xx/timeouts keep M1 retriable-OPEN semantics. Ends the since-Friday time-stop→409→retry loop whose 2 phantom ledger rows gated ALL new OPEN publishes. Self-heals on next cron run; pytest 84 green.
- [[live-verify-round3-2026-08-25]] — **LIVE VERIFY round 3**: sig_20260825T004502 never-executed root-caused (EA HTTP/log stream dark 23:55Z–04:00Z = terminal-side outage; zero WARN in offerability window proves no silent skip); MT4 tick feeds dead Mon morning, user fixed ~15:45Z Tue; consumer age_seconds = "since last account change" NOT last sync; /api/v1/logs row cap 1000 prunes INFO history; post-install WARN inventory 16/0 ERROR; zombie-ACTIVE three-way verified live. **WINDOW WATCH Tue night: fresh OPEN sig_20260826T001503 delivered in 44s but REJECTED by a NEW v3.10 bug — staleness guard compares UTC signal_time against BROKER TimeCurrent() (+3h) so every fresh signal computes age≈10850s > 300s threshold and is rejected+recorded; one-line clock-normalization fix + recompile/reinstall required before ANY social/engine execution can pass.**
- [[ea-v311-staleness-clock-fix-2026-08-26]] — **EA v3.11 FIX APPLIED (source)**: staleness guard now computes `(int)(TimeGMT() - signal.signalTime)` — ONE clock domain (UTC vs UTC); TimeCurrent() was broker UTC+3, inflating every fresh signal ~+10800s → mass false rejection (field-proven sig_20260826T001503). EA_VERSION+#property → "3.11" together, version-history entry added, backup .bak-v310-round3 (md5-verified), diff = exactly 4 hunks. Trace table + install note + harness rebuilt in /tmp/mt4-mission/ (prior copies wiped) from handoff/flow records; harness 97 PASS / 0 FAIL ×2. Awaiting user compile+install (`Starting v3.11` first log; /healthz ea_version=3.11 gates VAL-EA-085 re-check + the Wed-window headline test). Dedup ring holds sig_20260826T001503 for 72h — it will NOT re-fire; next FRESH social signal is the test.
- [[ea-v312-bar-upload-deadlock-fix-2026-09-02]] — **EA v3.12 FIX APPLIED (source)**: `UploadLatestClosedBar` now detects new bars via open-time advancement `latestClosed > g_lastUploaded[idx]` instead of `barCount > g_lastBarCount[idx]`. In MT4, `iBars()` stops increasing once the chart buffer fills up to "Max bars in chart" (5,000 bars), causing `barCount > g_lastBarCount` to evaluate false and deadlocking live uploads. Synth-fill fallback also decoupled from strict `latestClosed == g_lastUploaded[idx]` equality. EA_VERSION+#property → "3.12", backup .bak-v311 created, diff verified. Awaiting user compile+deploy in MT4 terminal.
- [[live-verify-round7-2026-08-27]] — **LIVE VERIFY round 7 (Tue-Wed window watched live, ZERO publishes)**: gate PASS (v3.11 healthy, bars fresh, terminal restart held); all 20 publisher runs executed but entry gates held everything — 13 runs hysteresis-plateau on quasi-static overnight sentiment (30m snapshot), 00:15Z plateau release denied by price-confirmation (USDINDEX) and SL-floor (WTI), 17:15Z CLOSE attempt → 409 UNKNOWN_POSITION orphan-close (correct). 52 spike=True / 0 OPEN publishes. Fresh-execution set (VAL-EA-086/087/092, VAL-CROSS-001/002/017/028, 088-conditional) still unverified — no signal was ever OFFERED to the EA; next window Thu 17:15Z–02:45Z. Standing passes re-stamped (085/089/090/091/096/104); sig_20260825T004502 expired 00:45Z Aug 27 (no naming log = absence-of-offer during documented outage, not silent skip). Evidence: evidence/live-verify/round7-window-evidence.json.
- [[live-verify-round5-interim-2026-08-26]] — **LIVE VERIFY round 5 INTERIM (returned early on blocker)**: standing passes re-stamped (v3.11 gate, config keys, suites 46/84/go-green, recon baseline); tonight's sig_20260826T001503 rejection documented as correct bounded-retry under v3.10's clock bug (fixed binary installed 02:28Z, signal unpollable >24h clamp). **MT4 TERMINAL OUTAGE from 07:56Z Aug 26**: first 4 CFD symbol cycles stalled ~07:21Z (post Config/Instruments refresh), then full EA silence; zero recovery for 3h. Live-fire detector proofs captured: mt4-stale-symbols + mt4-ea-silent + mt4-unhealthy-agents ALL fired naming the real incident. **USER ACTION REQUIRED: restart MT4 terminal before Wed 17:15Z window**; round 6 = gate check + VAL-EA-086/087/092 + VAL-CROSS-001/002/017(/028) only. Watcher script now durable at evidence/live-verify/r5_watch2.sh (/tmp wiped mid-round again).
- [[live-verify-round4-2026-08-26]] — **LIVE VERIFY round 4: EA v3.11 IS INSTALLED** (install window 00:16–02:28Z Aug 26; /healthz + consumers both 3.11, Config-loaded Poll=5s lines post-install). Pre-signal sweep PASSED: WARN inventory 20/0 ERROR (baseline 0/0), all failure-shaped at WARN not INFO; 00:15Z stale-rejection WARN confirmed as v3.10's last gasp (age=10850s on a 44s-old signal — bug now fixed); engine drought = generation absence since Aug 24 (signals=0 traces, session_skips correct, zero REJECTED post-install → no wrongful refusal); poll-clamp proven live (48h-TTL sig past 24h clamp gets zero dispositions while EA polls); dashboard recon sums (22/13/13/2=50) + Social panel LIVE + specs real values; mt4-stuck-pending firing on the one legitimately-stuck legacy signal. Caveats: TTL-expiry emits NO server log line by design (sig_...004502 expires Wed 00:45Z silently — never re-offered post-install); consumer last_seen_at frozen during flat equity is a store-side quirk (persists only on change); CROSS-028 crafted-bar live ingest deliberately NOT run (would place a real order). Headline VAL-EA-086/087/092 + CLOSE path remain time-gated → next window **Wed Aug 26 17:15 UTC** (13:15 ET).
- [[mirofish-hsi-rehearsal-pilot-2026-08-18]] — MiroFish crowd-sim sidecar (~/mirofish) + nightly rehearsal driver + advisory risk gate for HSI
- [[mirofish-fm-forecast-pilot-2026-09-03]] — FM MiroFish SHADOW forecast pilot: GLM gateway (caps/telemetry, only holder of z.ai token), zep_local graph-memory shim (no Zep Cloud), MiroFish env knobs, after-close SPY snapshot+runner+resolver+evaluator, fm_mirofish_* Mongo collections + FM-page SHADOW-ONLY panel, guarded cron + ops SOP. Activation: sidecar .env only (no ZEP key needed).
- **droid login works over SSH but not in xterm**: xterm inherits a stale `DBUS_SESSION_BUS_ADDRESS` (`/tmp/dbus-*` from CRD, socket dead) so droid can't reach the Secret Service and reports `keyring_unavailable`. Fixed in `~/.bashrc`: repoint to `unix:path=/run/user/$(id -u)/bus` (SSH-profile bus) when the inherited address is dead. See [[droid-keyring-xterm-fix-2026-08-21]]

- [[remote-engine-replica-2026-08-25]] — **Remote tradingchart replica (VAL-REM-001 PASS)**: bit-faithful engine copy on herbert@192.168.50.232, node v22 tarball + tar-over-ssh ship (no sudo/node/git remotely), bound 127.0.0.1:3100 ONLY; 4-probe fidelity battery zero-diff after identical normalization (incl. WTI c5 + BTCUSD/USDINDEX H1 full-year). Start cmd needs NODE_OPTIONS=--max-old-space-size=8192 (default V8 heap OOMs WTI chunks) + MONGODB_DISABLED=1 (no mongod there) — restart/re-sync recipe in memory/remote-engine-replica-2026-08-25.md and artifacts/backtests/remote-replica/fidelity-report.md §7. M3 MT4 sweeps are sanctioned to run there (VAL-BT-003/REM-002): one heavy run at a time, m3cal- ledger tags, manifest before/after hashes.
- [[m3-mt4-calibration-sweeps-2026-08-26]] — **M3 MT4 calibration sweeps COMPLETE with traceability repair**: canonical 86-run set on the sanctioned replica, serialized, OVERLAPS: 0, authoritative 11,287-entry manifest verified before/after; every heavy log, ledger row, and summary has a unique ID, `executor=remote-replica port=3100`, and campaign `memStart`/`memEnd` evidence. SPX500 now has 25 canonical records, including twelve replayed collision slots; pre-repair evidence is retained under `repair-backup/`. BTCUSD signal=80 remains robust (full +21,294/PF1.23/n176, shifted-repl +23,579/1.23); XAUUSD/SPX500/WTI remain evidence-backed nulls. Driver now guards historical IDs as well as occupied directories.
- [[hsi-m3-calibration-sweeps-2026-08-26]] — **M3 HSI calibration sweeps COMPLETE**: 65 heavy runs local (47 sim_replay combos full-year frozen-data + 12 three-seed + 4 full_backtest variants), serialized OVERLAPS: 0; every full_backtest took its own models snapshot→restore cycle (live models byte-identical to mission start). S1/S2 evidence-backed nulls (best PF 0.305/0.331); **S4 delta repositioning −0.10Δ/−0.20Δ passes ALL seeds at PF 8.4–11.2** vs live −0.20/−0.30 which flips by seed (n=7–8 caveat); S4 reduce band destructive (block-at-0.75 is load-bearing); full_backtest **conviction gate dominates** (hit 51→62.5%, Sharpe 1.44→3.02), thresholds 0.52/0.54 inert under it. sim_replay gained flag-gated sweep axes + input pinning (fa commit `5a47573`, suite 44 green). Evidence: artifacts/backtests/calibration/hsi/.
- [[fm-m3-calibration-sweeps-2026-08-27]] — **M3 FM calibration sweeps COMPLETE + scrutiny repair**: 28 final fast-mode runs over the exact 2025-07-01→2026-06-30 window, all scratch-DB isolated with `BACKTEST_SKIP_DEBATE=1`; repaired injection now directly stubs both news aliases with a zero-news assertion, threshold routing follows the parameterized STRONG bar, and all six threshold variants were rerun. The full 40-entry timestamped log remains `OVERLAPS: 0`; protected sentinel counts 753/753/753 + 1400/1805 unchanged. Chandelier ATR×5 is +54.37%/PF 6.318 but n=22; `CHAN_MIN_GAIN=0.05` is +36.12%/PF 2.247/n=42; Rank-IC skipped at 18 labels vs the 200 minimum. Evidence: artifacts/backtests/calibration/fm/ and safety-snapshots/post/fm-db-counts.txt.
- [[m3-ranking-recommendations-2026-08-26]] — **M3 ranking refreshed 2026-08-27**: regenerated MT4/HSI/FM ranked tables + JSON from repaired sweeps, with n≥24/PF≥1 floors, explicit ineligible rows, MT4 shifted-window links, HSI exact unique seeds {42,43,44}, and FM debate-repeat caveat. Top candidates remain MT4 BTCUSD 0700–1700 ET (exp 148.3605/PF 1.2252/n96), HSI no eligible row (S4 lead n7 despite all-seed PF>1.3), and FM `chan-mingain005` (exp $578/PF 2.247/n42). Cross-system M3 audit now covers 196 intervals (86/70/40) and prints `OVERLAPS: 0`; artifacts: `artifacts/backtests/calibration/{mt4,hsi,fm}/ranked.*`, `final-report.md`.
- [[m3-scrutiny-round2-repairs-2026-08-27]] — **M3 scrutiny round 2 repairs**: HSI serialization audit now compares every interval with all earlier intervals (nested/containing overlaps cannot hide), with regression tests; FM default-DB pre/post count snapshots reconciled to the current read-only 18-collection state (`risk_snapshots=242`, sentinels 753/753/753 + 1400/1805), with the original TTL-expired 243 capture preserved in the reconciliation record; cross-system serialization evidence regenerated and consistent.
- [[m4-mt4-promotions-2026-08-27]] — **M4 MT4 no-promotion verdict**: the selected BTCUSD 0700–1700 ET candidate failed G1/G2 (n=4/8, PF=0.57/0.61) despite later G3/G4, replication, and stable neighbors passing; USDINDEX live defaults failed G1–G3 and its RR=1.0 neighbor failed the stable-region PF≥0.8 check. XAUUSD, SPX500, and WTI had no n≥24/PF≥1.0 ranked row. All 24 runs were serialized on remote replica `127.0.0.1:3100`, and no live Pine, ConfigMap, or release surface changed.
- [[hsi-m4-promotion-2026-08-27]] — **M4 HSI no-promotion verdict**: S1 and S2 best PFs were 0.305599 and 0.330767; S4 `short-20-l10` passed all seeds at PF 11.249501/8.363745/9.522514 but had n=7–8 and its two-leg credit spread was not representable by the live single-option selector. Settings, sleeve registry, and HSI cron lines remained unchanged; the supervised no-telegram runner check exited 0. Full evidence: `artifacts/backtests/calibration/verdicts/hsi-no-promotion.md`.
- [[fm-m4-promotion-2026-08-27]] — **M4 FM promotion confirmed by debate-on replay**: ranked `chan-mingain005` (PF 2.247, net $24,275.85, n=42) was rerun over the full 2025-07-01→2026-06-30 window in scratch DB `mission_m4fm_chan_mingain005_debate`, with `BACKTEST_SKIP_DEBATE` unset and 295/295 successful opencode calls. Matching metrics confirmed the recommendation; four FM flags were appended additively to the live `.env`, with rollback block, post safety snapshot, and next-day cron verification handoff documented in `artifacts/backtests/calibration/promotions/fm-chan-mingain005.md`.
- [[m4-final-report-and-memory-2026-08-27]] — **M4 final evidence package**: one debate-confirmed FM `chan-mingain005` promotion; MT4 and HSI evidence-backed no-promotion verdicts; 221-interval serialization audit with `OVERLAPS: 0`; seven-group post safety snapshot and bijective live-surface diff; final four-system liveness gate; durable full MT4 ledger copy under `artifacts/backtests/calibration/`; evidence-hygiene sweep and forward recommendations (longer WTI history, XAUUSD upstream corrupt-bar filter, local-engine MemoryHigh/replica policy, faithful HSI two-leg runner, FM rank-IC after ≥200 labels).
- [[mirofish-fm-forecast-pilot-2026-09-03]] — FM MiroFish shadow-forecast implementation record (gateway tests/live smoke, runner validation tests, snapshot fail-closed behavior, e2e + cleanup notes).
- [[regulatory-shadow-data-2026-09-06]] — **DEPLOYED SHADOW-ONLY**: standalone CFTC COT + SEC Schedule 13D metadata collector and Fund Manager Regulatory Data tab. Canonical data is immutable/replay-protected; COT first-seen vs estimated release and SEC acceptance timestamps preserve point-in-time provenance. Weekday 17:35 ET collection is armed. No score/debate/order/risk integration. The next possible research path is documented in the [canonical proposal](../../financial-assistance/memory/regulatory-shadow-integration-proposal-2026-09-07.md).
- [[fm-funnel-news-research-2026-09-18]] — FM funnel durability, news provenance, shadow research + evaluation (code, no deploy).
- [[system-workflows-pipelines-2026-09-19]] — full workflows/pipelines audit (dashboard routes+lib, k8s, ingest crons, MT4/EA v3.14, FM, HSI, social LIVE, MiroFish, AI-team, regulatory shadow, systems/ snapshots)
- [[cron-audit-nightly-healer-2026-09-19]] — cron-vs-pipeline verification + nightly-heal.sh day-end auto-fix sweep (20:00/20:20/20:40 ET Mon–Fri, phase=nightly → AI-team tab)
- [[mirofish-fm-live-pilot-2026-09-08]] — Bounded paper-only ≤10% BUY-reduction implementation. Follow-up safety repairs, real-service checks, and deployment: [[mirofish-fm-live-verification-2026-09-08]]. Tests: 78 Python + 96 dashboard, typecheck/build pass. Real `glm-5.3-max` succeeds; holiday skip delivered. First valid live forecast delivered 2026-09-08 (see repair memo); **natural order attribution remains unverified**, zero attributed orders so far.
- [[mirofish-fm-extractor-repair-2026-09-08]] — Graph extraction, simulation handoff, and final-synthesis repairs. Real graph passed; r6 sidecar deployed with instrumented Reddit/headless completion; synthesis-only `--resume-synthesis` recovery delivered the first valid live forecast (t1 prob_up 0.48, −8 bps; canonical Mongo identity verified). 245 backend/sidecar offline tests + 96 host/gateway tests pass. Gateway caps and frozen snapshot preserved.
- [[mirofish-top-layer-2026-09-09]] — MiroFish top layer (shared research supervisor, review-only hooks): `lib/mirofish-top.ts` per-system adapters, `mirofish-opportunity` ingest, `/api/opportunities` read model, `/mirofish` page. FM live-pilot / HSI shadow / MT4 context-only. 101 tests pass, build clean, not deployed.
- [[mirofish-health-fix-2026-11-14]] — MiroFish health verified + eval refreshed (FM t1 n=25 brier 0.2565, no edge, far from §9 gates): direction-consistency repair + tilt commit; gateway ready, sidecar 6d up, FM forecast/resolver/heartbeat armed, HSI OFF by design.
- [[ingest-fail-closed-auth-2026-11-25]] — ingest auth fail-closed (`!INGEST_KEY ||` deny-by-default, was bypass on missing env); rehearsal `poll(status_key)` + stale-seed fallback; HSI per-contract sleeve P&L pointer.
- [[mirofish-oasis-stall-fix-2026-09-05]] — **OASIS mid-sim stall SOLVED + cron REARMED**: first three production runs (r3–r5, Sep-4) froze in round 1 — root cause PROVEN by injected-crash repro: an exception outside an OASIS action handler's try/except kills the platform task SILENTLY and every agent spins forever in `Channel.read_from_send_queue`'s 0.1s poll (gateway log: clean 200 then silence, no error/retry). Pinned image `mirofish-fm-shadow:20260904-r5` bakes `backend/patches/apply_oasis_resilience.py` (platform dispatch per-message fault-tolerant + channel reads bounded 300s + stall watchdog); verified offline (injected crash hung unpatched forever → completes 12 rounds in 2.6s on r5). Same night: yfinance NaN same-day close → whole-SPY Alpaca IEX fallback in `fm_snapshot`; `ZEP_API_URL` must be BARE root (SDK appends `/api/v2`); Zhipu 429 burst latched the gateway daily HARD STOP (by design) → `MIROFISH_CONCURRENCY=6`; runbook: killed runner = flock on orphaned python child, kill wrapper AND child. Cron REARMED — first live run Monday 2026-09-07 16:45 ET (gate-5 verification).
- [[autoresearch-adoption-2026-09-23]] — autoresearch skill v2.2.2 installed (OpenCode global, 14 commands); Scope denylist + Verify blocklist rails (no hook parity on OpenCode); coverage loop 52.81→60.91% (+8.1pp, 8 keeps/0 discards, 115→148 tests, merged); VAL-OVERSIGHT-070 deflaked (cache-leg stubs + 20s timeout, was 5s wall-clock trip); 2 fm-oversight display quirks fixed+locked; blanket loop retired → per-PR regression gating. Loops dashboard-only, strategies never loop targets.
- [[ai-team-adjudicator-2026-10-03]] — adjudicator critic on tradable days (merge rules, rule 11, deployed adjudicator-20261003).
- [[ai-team-snapshot-settle-asof-2026-10-03]] — snapshot grounding + FM settle pilot + as_of clamp (PR2–PR4, deployed ...b).
- [[ai-team-review-2026-10-03]] — REVIEW decision state + run audit stamp (TradingAgents PR1): REVIEW vs HOLD distinction (§global rule 9), variant/rules_hash/run_settings per decision row, validator non-tradable semantics, CALL/PUT/REVIEW badges, DeepSeek header cleanup.
- [[equity-curves-2026-10-29]] — per-tab equity curves: shared `lib/equity.ts` + `components/EquityCurve.tsx`; MT4 (USD cumulative) / HSI (HKD cumulative) / Polymarket paper (absolute equity) tabs gained curves; FM already had one; live pilot + social honestly have no curve-able P&L; 2026-11-04 follow-up: FM curve since inception (`fm-equity-inception-20261104`, Yahoo period1/period2 SPX benchmark)
- **flock-guarded cron that restarts daemons leaks the lock via fd inheritance (hit 2026-10-09, found+fixed 2026-10-28)**: `scripts/mirofish/stack-watch.sh` held flock fd 200 across `exec`; the Oct-9 zep-local restart inherited it, orphaned when the watcher exited, and blocked every 5-min run for 19 days (process supervision dead, dashboard heartbeat stale — masked because the daily 16:45 forecast cron also pushes status). Fix: `200>&-` on daemon-spawning start commands; freed by restarting the holder (brief live zep-local restart, graphs reloaded 12→24). Rule: any lock-guarded cron that (re)starts daemons must close the lock fd for its children.
- **`NameError: _collect_refresh_tickers` (fixed 2026-10-28, 11-session streak)**: the `def` sat *below* the `if __name__ == "__main__":` block, so `--refresh-watchlist` crashed before any side effect (trading-cron.sh logged it non-fatal and continued). Fix: moved the def above the CLI block in both `algo-trading/signals/fundamentals.py` and the `algo-trading-backtest` mirror; verified end-to-end (`3 ok, 0 skipped/failed`). Note: both files plus `scripts/mirofish/stack-watch.sh` are UNTRACKED in the upstream financial-assistance repo — fixes live in the working tree (what cron executes) but have no commit; `git add` them or keep host-only by decision.
- [[hsi-pnl-windows-2026-10-29]] — HSI tab grid now 7d/30d/overall PnL (HKD, was $-mislabelled 7d-only); overall = strategy-attribution totalRealized; `mongoHSITrades` read window 31d→91d to match push-side 90d upserts (deployed 2026-10-29 `hsi-pnl-windows-20261029`)
- [[polymarket-paper-trades-2026-10-29]] — Polymarket paper per-window trades + open-positions tables (fills-1000 + tape-500 + positions, 30s TTL + single-flight; follow-up `c`: paired-only history + side-adjusted `mark_mid_cents` from engine `v4.51-pos-mark`; UNKNOWN replaces dishonest CLOSED-with-holding)
- [[hsi-mt4-paired-2026-10-29]] — paired entry+exit+profit history ported to HSI (`getHSIPairedTrades`, newest 50) + MT4 (`buildMT4TradeHistory` net=profit+commission+swap, open/floating split); FM already paired, Stocks watchlist untouched (deployed `hsi-mt4-paired-20261029`)
- [[polymarket-paper-earn-2026-10-31]] — paper earn visibility: open cost from authoritative `positions`, stale-open badge (24h past expiry), Unknown-legs table, Fees+gas column, engine `fills` gains `gas_usd` (`v4.52-fills-gas`); live entries-only footnote (no TRIM/HEDGE exits); paper budget 2.5s→8s with honest fallback (deployed `polymarket-paper-earn-20261031`)
- **Jev is Zen-only, not opencode-go (wired shadow-only 2026-11-05)**: model IDs `jev-1.13` / `jev-1.13-free` live on OpenCode Zen SystemOne endpoint `https://opencode.ai/inference/systemone/v1/systemone` (state+questions, not chat — `opencode run --model` can never serve it). Free tier answers keyless at cost 0 (verified live: HSI p_up 0.48/HOLD, SPY benefit 0.77/BUY). Upstream `signals/agents/llm_router.py` gained `JevProvider` + `call_jev` (free→paid fallback), default `JEV_ENABLED=0` = no-op, evals in `jev_calls` Mongo; `tests/test_jev.py` 11 pass. **Shadow join ARMED 2026-11-05**: `signals/jev_news_shadow.py` (same inputs as news-benefit, Jev verdict per covered ticker → `jev_news_shadow` + T+1/T+5 `jev_news_shadow_outcomes` for the 2-week Jev-vs-LLM-vs-VADER review) + wrapper `scripts/ai-team/jev-news-shadow.sh`, cron `30 17 * * 1-5` with `JEV_ENABLED=1 JEV_SHADOW_ENABLED=1` inline. Backfill 10-22→11-04: Jev T+1 5/16, T+5 4/10 vs LLM 6/11, 2/3 — no edge, no promotion; re-read at n≈100 via `compare` (auto-appended to wrapper log). Upstream memory: `upstream/financial-assistance/algo-trading/memory/jev-shadow-provider-2026-11-05.md`. Do not gate on Jev confidence until walk-forward Brier check; None = abstain, never touches sizing.
- **graphify --update manifest hazard (hit 2026-11-05, fixed same day)**: the update-runbook merge snippet blanks hashes for untouched files → next `detect_incremental` re-flags the whole corpus (124 phantom "new" here). After any merge, verify `pending: 0`; if not, backfill true md5s into empty-hash rows and re-check.
- **Uncommitted work gets reverted by persons unknown (hit 2026-11-06/07, committed 2026-11-07)**: `llm_router.py` lost `call_jev` before the Nov-6 17:30 cron (ImportError, one missed shadow day — backfilled, 0 articles, nothing lost), and these INDEX.md lines vanished by Nov-7. Suspect an autonomous tree-wide reset (healer with rollback powers?). Rule: commit shadow/oversight work the same session it's written; wrapper now preflights `call_jev` import and aborts loudly instead of dying mid-run.
- [[polymarket-health-check-2026-11-19]] — read-only go-live verdict: NO (gates unchanged since Oct-28; R1 unbuilt, R2 failed, R5 failing). Live: fetch cron blocked 37h 3rd time (HK-proxy drop, no `activeDeadlineSeconds`), pilot-recon `ImagePullBackOff` 5d (dead tag `v4.49-recon-final`), engine SIGTERM restart (Gate-1 clock reset), watchdog blind to fetch staleness. Wallet 187.463821 pUSD untouched, live halted, mirror at 757 accepts same strategy.
- [[polymarket-health-cron-2026-11-21]] — ai-manager autonomous health sweep (`cron_4dybbaqemwr5mt2l`, Tue/Thu 02:00 ET, `upstream/prediction-market` workdir, may fix in-session without asking).
- [[system-health-crons-2026-11-21]] — all 6 ai-manager health sweeps (Polymarket + Fund Manager `cron_9wv9x5wdmwr64dgw` + MT4 `cron_a6ew938mwr64dh2` + HSI `cron_52pz4e96mwr64dha` + MiroFish `cron_a73atf3emwr66cpq` + StockAnalyst `cron_sxqpo48kmwr66cpv`, Tue/Thu 02:00 ET, shared prompt pattern, `~/.ai-manager/manager.json` source of truth).
- [[fm-news-fallback-fix-2026-11-19]] — **FM news leg dead 17d (11-02→11-19), FIXED**: `yf.Ticker().news` raises `YFDataException` (Yahoo crumb/auth down — upgrading yfinance 1.4.1→1.6 does NOT help) instead of returning `[]`, so the query1 search-API fallback in `signals/news.py` never ran; 62 tickers `error` → engine abstained on new entries (runs `partial`, 0 signals 11-17→19, journal frozen since 11-02). Fix falls back on raise; live-verified (93 ok / 6 error — 6 are delisted/warrant names with zero Yahoo coverage, correctly abstaining; 606 articles refilled). Next 13:00 ET run should self-heal. Independent + fail-safe, NOT fixed: MiroFish empty-graph streak (0 scheduled events in quiet week → 0 typed entities; tilt freshness-gates stale → 0.0) and absent `fm_calibration_report` (CALIBRATION_MODE off by design).
- [[fm-daily-cron-migration-gap-2026-11-25]] — **FIXED + VERIFIED**: FM phase and shadow/research crontab lines were commented `[migrated to ai-manager]`, but ai-manager contained only the six health sweeps; the daily signal/news/decision pipeline had been dead since 2026-11-20 while hourly risk/exit snapshots continued. Restored ten weekday FM command jobs plus a date-guarded 2026-11-27 noon early-close job; regulatory-shadow remained active in crontab. A concurrent ai-manager writer (`cron_j23gvyhsmwwa8fq4`, created 15:32 UTC) then clobbered all FM jobs except morning via apparent stale read-modify-write; jobs were recreated with correct `days:[0..4]` mapping. Morning ran 08:00 ET; manual main run started 13:58 ET after the 13:00 job had been deleted. Verified: 32 candidates, 6 BUY signals all debate-vetoed, 0 stock orders, 1 SPY hedge-cover fill, news fresh, main wrapper exit 0, decision job exit 0 / overall HOLD, all 11 jobs present, dashboard overall ok. Evidence: `logs/fm-verify-20261125.json`. Remaining non-scheduling issues: known `deepseek-v4-flash` market-learning outage and NFG held re-eval gap.
- [[mirofish-scheduler-seed-repair-2026-11-26]] — **FIXED + VERIFIED**: (a) FM forecast ai-manager job (`cron_z7i97ahrmwwhc9bv`) never fired since the Nov-25 migration (runs:[]; Nov-25 16:45 slot missed while siblings ran; cause unexplained, scheduler code correct, job healthy — manual run exits 0 with Thanksgiving clean-skip, resolver 68/68); (b) HSI rehearsal had NO schedule since ~Nov-20 (crontab commented migrated, no ai-manager job) — restored as `cron_hj78mmg5mwx7nns2` (0 6 * * 1-5, key sourced at runtime from FA .env, no inline secret); (c) holiday thin-seed `prepare failed: no eligible entities` (headlines unwired + empty macro calendar Nov-19/20 → ~700B seed) fixed in `canonical_seed` with a labelled snapshot-derived instrument block (verified on the failing snapshots; normal-day seeds unchanged). Dashboard `fm-mirofish-stalled` (7d) already covers future gaps. Secret note: rotate INGEST_API_KEY (old commented crontab line embeds it).
