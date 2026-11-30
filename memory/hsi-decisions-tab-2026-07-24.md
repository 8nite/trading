---
title: HSI Options Decisions tab — why no action every day
date_modified: 2026-07-24
tags: [hsi-options, decisions, attribution, journal, news-impact-pattern, mongo]
status: active
related: [INDEX, news-impact-2026-07-23]
---

# HSI Options Decisions sub-tab — 2026-07-24

Added `/hsi-options/decisions` sub-tab explaining **why the HSI system takes no action most days**, mirroring the fund-manager news-impact pattern (day strip / explainer / per-run table / drill-down).

## The core finding (the answer to "why no action everyday")

Every July run journals `kind:'skip'` / `reason_code: NO_EDGE` — `final_prob` 0.50–0.51, inside the no-trade band (PUT ≤0.45 / CALL ≥0.55). Zero real fills all month. The 9-signal blend is dead neutral; the system is correctly declining. `HSI_LIVE=1` is set, so it *would* trade if a signal fired.

## Upstream changes (`~/financial-assistance/hsi`) — journal-only, no execution logic touched

| File | Change |
|---|---|
| `src/hsi/decision.py` | Added `macro_prob` + `fundamental_prob` fields to `Decision` dataclass (were only in the rationale string); populated in `decide()` return |
| `src/hsi/journal.py` | New `journal_decision(journal_dir, *, variant, decision)` → appends `kind:'decision'` row per run with full 9-signal `signals{}` probs + `weights{}` + gates |
| `scripts/run_signal.py` | Call `journal_decision()` right after `decide()` (~line 414); imported `journal_decision` |

**Decision row shape** (verified): `{kind:'decision', ts, variant, direction, final_prob, confidence, agreement, trade_blocked, block_reason, size_multiplier, signals:{model,ta,macro,fundamental,volatility,flow,news,intermarket,econ_events}, weights:{...}}`. Rides free in `trades-*.jsonl` → pushed to Mongo `hsi_trades` by existing push-hsi cron (no extra push needed for decisions).

Upstream runs from the working tree, so the **next HKT 09:35/15:00 cron run auto-picks-up** the change — no deploy. Verified via `py_compile` + import + temp-dir shape test.

## Dashboard changes (`~/trading-dashboard`)

| File | Change |
|---|---|
| `app/api/ingest/[type]/route.ts` | `hsi` branch fans `body.iv[]` → `hsi_iv` (key `ts`) and `body.sentiment[]` → `hsi_sentiment` (key `timestamp`) |
| `scripts/push-hsi.py` | Pushes tail of `iv_history.jsonl` (400) + `news_sentiment.jsonl` (400) as `iv`/`sentiment` on the most-recent day's payload |
| `lib/hsi.ts` | Kind-aware: `isRealTrade()` (kind missing or 'trade') filters phantom skip/decision rows from trades table + `totalTrades30d`; new `getHSIDecisions({days})` (Mongo-first, file fallback); `getHSIIVHistory`/`getHSINewsSentiment` now Mongo-first via `mongoHSITimeSeries()` (file fallback) — **fixes empty IV/sentiment sections on live k8s** |
| `components/HsiTabs.tsx` | New client tab bar (Overview / Decisions) — copy of FundTabs |
| `app/hsi-options/layout.tsx` | New shared layout (h1 + tabs) |
| `app/hsi-options/page.tsx` | Removed `<h1>` (moved to layout) |
| `app/hsi-options/decisions/page.tsx` | New server-rendered page |

## Decisions tab sections

1. **Day strip** (14d) — pill colored by outcome: traded (green) / signal-fired-gated (amber) / no-action (neutral); shows run count
2. **"Why no action?" verdict** — plain-language per day: "No edge all day: N runs, final prob X–Y stayed inside [0.45–0.55]. Closest to firing: CALL (gap 0.038)." OR "N directional signals fired but none reached execution — blocked by: …" OR "Action taken"
3. **Average signal blend** — per-signal avg probs across the day (sorted by |avg−0.5|, most-neutral first)
4. **"How the decision is made"** — weighted formula `Σ(wᵢ·pᵢ)/Σwᵢ`, the 9 weights (model .14/ta .10/macro .18/fund .12/vol .10/flow .06/news .08/intermkt .08/econ .14), CALL≥.55/PUT≤.45, gate list (event blackout, conviction ≥.08, HKT windows 09:35–11:00 & 14:00–15:30, expiry DTE≥2, max 3 pos, daily loss 5000 HKD, 3-veto). Weights taken from decision rows when present, else static from config v07t.
5. **Day summary + ProbChart** — inline SVG of final_prob across the day with the no-trade band shaded (fixed 0..1 domain; band rect at 0.45–0.55)
6. **Runs table** — one row per run (time, direction, final, conf, agree, outcome badge, detail); built from decisions (canonical) with matching skip merged as outcome; falls back to skips for pre-upgrade days
7. **Drill-down (`?date=&ts=`)** — `SignalBreakdown`: 9 signals × weight × prob × contrib(w·p) × signed pull, sorted by |pull|; plus `ContextSnippets`: nearest IV + news-sentiment reading (≤30min) with top headline
8. **Skip-reason rollup (14d)** — counts by reason_code + avg final_prob + meaning

Reason-code meanings live in `REASON_MEANINGS` (NO_EDGE/CONVICTION_LOW/TIME_WINDOW/EVENT_BLOCK/EXPIRY_SAFETY/NO_LIQUID_OPTION/EXPIRY_CONC/MAX_POS/DAILY_LOSS/IDEMPOTENCY).

## Key implementation notes (do not rediscover)

- **Real fills carry NO `kind` key** (execution.py never sets it; pnl.py defaults kind='trade'). `isRealTrade = kind is undefined/null/"" or ==='trade'`. Monitor/reconcile/skip/decision rows all set explicit kinds → correctly excluded.
- **A signal run = 1 decision row + (0..N) skip rows.** Decision is canonical; `buildRuns()` merges the nearest skip (≤180s after decision, same run) as the outcome. The `skipIdx` pointer advances monotonically since both arrays are ts-sorted.
- **`+` in ISO timestamps**: URLSearchParams encodes `+`→`%2B` and Next.js decodes it back, so in-page `?ts=` links work. A manually-typed URL with a literal `+` breaks (decoded as space). The runs-table/day-strip links use `dayUrl()` → safe.
- **ProbChart domain is fixed [0,1]** (not auto-scaled like `Sparkline`), so the 0.45/0.55 band rect stays anchored.
- **IV/sentiment Mongo-first**: `mongoHSITimeSeries(coll, tsField, limit)` returns newest-N then reverses to ascending. `_id` = timestamp → idempotent across daily re-pushes.
- **Cadence**: cron every 15min during HKT market hours (~28 runs/day), NOT the 3×/day the hsi-cron.sh comment claims. Lunch (12:00 HKT) skipped in-script.

## Verification

- `npm run typecheck` clean · `npm run lint` clean · `npm run build` clean (`/hsi-options/decisions` in route table)
- Local dev (file fallback, Mongo unset): both pages 200; decisions tab renders verdict + explainer + runs + rollup against real skip data; injected synthetic decision rows → avg-signal blend, ProbChart, and `?ts=` drill-down (signal breakdown + context snippets) all render; synthetic rows removed, journal restored to 16 rows.
- Upstream: `py_compile` + import + temp-dir `journal_decision` shape test → SHAPE_OK.
- **Deployed**: image `hsi-decisions-20260724` built, pushed, rolled out to k8s `trading` ns; pod started clean (Next.js 14, 798ms ready).

## Not yet done (follow-ups)

- **Build + deploy image** `trading-dashboard:hsi-decisions-20260724` to k8s ✅ done 2026-07-24.
- **IV/sentiment populated**: push-hsi.py ran locally, pushed 302 IV + 99 sentiment rows to k8s Mongo (`hsi_iv`, `hsi_sentiment`). IV/sentiment sections on live will render on next page load.
- Decision rows only appear after the next weekday HKT cron run (upstream auto-picks-up); pre-that, live shows skip-only fallback (graceful).
- Decision rows only appear after the next weekday HKT cron run (upstream auto-picks-up); pre-that, live shows skip-only fallback (graceful).
