---
title: Social v2 — HSI guba social, decision traces, FM overlay, MT4 live
date_modified: 2026-08-14
tags: [social, hsi, guba, xueqiu, decision-traces, fund-manager, mt4, svc, fine-tuning]
status: active
related: [INDEX, social-trading-impact-2026-08-11]
---

# Social v2 — 2026-08-14

Four additions on top of [[social-trading-impact-2026-08-11]]:
1. **HSI HK social** (xueqiu was plan, guba is reality)
2. **Decision traces** — every trade/block/hold attributable to its input vector
3. **FM social overlay** — SVC as a post-aggregation nudge on FM signals
4. **MT4 social trading armed LIVE**

## 1. HSI HK social — eastmoney guba

- Xueqiu 403s datacenter IPs (`{"code":400016}` even after the cookie dance).
- **Winner: eastmoney guba** (`guba.eastmoney.com/list,hk00700[_N].html`) — server-rendered HTML embeds `var article_list={...}` JSON with ~84 posts/page: `post_id`, `post_title`, `post_type` (0=user, 1=news, 20=?), `post_publish_time`, `post_click_count`, `post_comment_count`. Reachable from this host, no auth.
- Parse: `html.find("var article_list=")` → next `};` → `json.loads`. `bar_name` (e.g. 腾讯控股) is on the outer object, NOT per-post.
- Sentiment: **lexicon on titles** (bull: 暴涨/利好/看多/增持/回购/反弹/涨… bear: 暴跌/利空/减持/跳水/割肉/跌…). v1 heuristic — noisy by design, documented. `bullish_bearish` field exists in the mobile API but is always 0 in HTML and the mobile API is IP-blocked ("系统繁忙").
- `scripts/pull-hsi-social.py` → `POST /api/ingest/hsi-social` → `hsi_social_snapshot` / `hsi_social_daily` (`00000:date`) / `hsi_social_messages`. Baseline cache `~/.trading-dashboard/hsi-social-baseline.json` (per-ticker daily counts + seen post_id set, pruned 2000).
- Default universe = 20 HK mega-caps (HSI index itself has NO guba board). `HSI_SOCIAL_WATCH` overrides.
- Cron: `*/30 1-8 * * 1-5` → `logs/pull-hsi-social.log`.
- UI: `/hsi-options` "Social Sentiment — HK boards (guba lexicon)" panel (polarity/vol/SVC + spike/crowd badges).
- First prod push: 20 tickers / 857 messages. vol=1.0 until 20d baseline accumulates.

## 2. Decision traces (fine-tuning hook)

- `POST /api/ingest/decision-trace` → Mongo `decision_traces` (bulkWrite upsert by `_id`).
- Trace shape: `{id, ts, system, symbol, decision, reason, inputs{...}, config{...}, outcome_ref, outcome}`.
- **MT4 engine** (`scripts/social-signals.py`): every evaluation traced — hold/no-spike, hold/svc-below-entry, blocked/{crowd,msgs,open-position,cooldown,daily-cap,no-bar,no-atr,sl-degenerate}, open/{svc-signal,dryrun,publish-error}, close/{time-stop,svc-flip,svc-decay}. Trades now carry `vol_ratio_at_entry`, `msgs_at_entry`, `atr_at_entry`, `config_at_entry` (full snapshot for back-analysis).
- **FM engine** (`signals/social.py::trace_line`): host JSONL `algo-trading/logs/decision-traces.jsonl` + Mongo push. Traced: blocked/{crowd}, hold/below-threshold, {decision}/signal-written (outcome_ref = signal id). Order docs now carry `social` + `final_score_base`.
- UI: `/social` "Decision Traces" table (last 150, inputs column per system).
- Config snapshot in every trace = thresholds at decision time → tune SVC_ENTRY/POLARITY_ENTRY/etc from data.

## 3. FM social overlay (host: ~/financial-assistance/algo-trading)

- `signals/social.py`: fetch dashboard `/api/social/summary` (NEW key-gated route, middleware API_KEY_PATHS) with INGEST key, 10m TTL.
- Rules (`SOCIAL_OVERLAY=1` in `~/financial-assistance/.env`): crowd → block BUY; spike+SVC>0 → final += 0.05; spike+SVC<0 → final −= 0.05. Core 0.50/0.20/0.30 formula untouched — attribution via `final_score_base` + `social` on signal + order docs.
- Dashboard `/api/social/summary` key-gated (INGEST/ALERTS key). `.env` gained `SOCIAL_OVERLAY=1`, `SOCIAL_BOOST=0.05`, `DASHBOARD_URL`.
- `/fund-manager/news-impact`: Social column + drill-down social row (svc/pol/vol + pre-social final when adjusted).

## 4. MT4 social trading LIVE

- Cron `15,45 13-22 * * 1-5` now sets `SOCIAL_TRADING_DRYRUN=0` (armed 2026-08-14).
- Safety unchanged: crowd blocked, cooldown + daily cap, dryrun state file starts clean.
- `SocialTradesPanel` shows LIVE badge when dryrun=false.
- Watch: first live evaluation next US-hours run; `logs/social-signals.log` + `social_trades` collection + traces.

## 5. Entry-gate recalibration (2026-08-14, same session — "not too hard to entry")

Root causes found:
1. **Engine recomputed vol from its own stale cache** — disagreed with the
   collector's published spike/svc (engine saw vol 1.98 / spike=False on the
   same day the collector wrote vol 18.75 / spike=True). The spike gate was
   effectively dead from the engine's viewpoint.
2. **Account-wide one-trade block was self-imposed and wrong** — the executor
   EA (SignalTrader.mq4 `HasManagedOpenTrade()`) filters by `OrderSymbol()`,
   i.e. one-trade-at-a-time is PER-SYMBOL. The engine's account-wide block
   meant the other strategies (S&R etc.) permanently locked social out.

Fixes (in `scripts/social-signals.py`):
- **Readings now come from the collector's snapshot** (`GET /api/social/summary`,
  key-gated) — one source of truth, gate decisions match the dashboard display.
  Local StockTwits recompute kept as fallback.
- **Per-symbol one-trade guard** (same symbol only), matching executor semantics.
- Gates loosened: `SVC_ENTRY 0.5→0.25`, `POLARITY_ENTRY 0.2→0.05`,
  `MIN_MSGS 30→20`, `COOLDOWN_HOURS 6→4`. Spike (≥3×, from collector) + crowd
  block unchanged (research core + fade protection). MAX_DAILY=2 unchanged.
- Verified with a synthetic-snapshot dryrun: XAUUSD (svc .60/pol .30/spike)
  passes all gates → would publish; WTI blocked by its own open position;
  non-spikes hold. All gates traced.
- Note: baseline is young (first days) → collector vols inflated (5-19×);
  spike frequency will normalize as the 20d baseline accumulates.
- No dashboard image redeploy needed (script runs host-side); cron unchanged
  (new defaults apply to the live runs).

## Deploy

- Image `registry.nexvision.cc/8nite/trading-dashboard:hsi-social-20260814b` (digest 6f1cf9a7…fa9), rolled out 1/1.
- Prod verified: `/api/social/summary` serves 85 tickers; hsi-social push 20 tickers ok.

## Gotchas

- Guba pages: page N = `list,hk00700_N.html`; page 1 = no suffix. ~5-10s/page → throttle 1.5s.
- post_id dedupe is REQUIRED (pages re-serve recent posts each run); prune seen-set at 2000.
- Vol-ratio day-equivalent uses min-frac floor 1/96; at UTC midnight the floor inflates vol ~10× — never run outside 01-08 UTC.
- `decision` field naming differs per system (mt4: open/blocked/hold/close; fm: hold/buy/strong-buy/sell/blocked).
- News-impact signals only show social after the NEXT FM signal pass (13:00 UTC) writes docs with the new fields.
