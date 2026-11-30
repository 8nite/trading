---
title: Jev Shadow Provider (SystemOne via LLM Zen)
date_modified: 2026-11-05
tags: [fm, jev, shadow, llm, calibration, systemone]
status: active
related: [llm-io-ladder-2026-08-21, signal-calibration-2026-08-21, decision-journal-2026-08-21]
---

# Jev Shadow Provider (SystemOne via LLM Zen)

## What

Shadow-only Jev client in `signals/agents/llm_router.py`: `JevProvider`,
`validate_jev_questions`, `call_jev`. Default `JEV_ENABLED=0` → no-op
returning None, zero network, zero behavior change. No existing caller
touched. Tests in `tests/test_jev.py` (11 pass, mocked; no live network).

## Why not chassis-model

Jev is NOT on `chassis-model` and NOT a chat model. It lives on LLM
Zen (Console): model IDs `jev-1.13` (paid, $0.042/M in, free out) and
`jev-1.13-free` (free, limited time, no end date), endpoint
`https://chassis-endpoint/inference/systemone/v1/systemone` (older docs:
`.../zen/v1/systemone`). `llm run --model llm/jev-1.13-free`
fails (`Model unavailable`) — wrong interface; SystemOne takes
`state` + typed `questions` (noul/choice/score), not messages.

## Verified live 2026-11-05 (keyless, cost 0)

- HSI state (blend 0.51, inside [0.47,0.53] band): `p_up=0.48`, HOLD.
- SPY state (up 0.8%, news positive): `benefit=0.77`, BUY conf 0.8
  (0.87/0.13/0.0). Same direction as spark POC, real distribution.
- Full round-trip through `call_jev` with `JEV_ENABLED=1` returns answers.

## Cautions (block promotion until cleared)

- Single anecdotes, not calibration. One HOLD came back confidence 1.0
  with zero mass elsewhere — peaked; do not gate on confidence until a
  walk-forward Brier check vs baseline (same bar as MiroFish t1).
- Free-tier training-use unstated (paid: not used for training). Keep
  sensitive flow on `jev-1.13`.
- Free window has no published end date. `JevProvider` already falls
  back free→paid (`JEV_FALLBACK_PAID=1` default, override to 0 to stay
  strictly free); paid cost is cents per 100k calls.
- `call_jev` returning None means abstain. Callers must never let it
  alter sizing/execution. Evals belong in `jev_calls` Mongo collection
  (agent, success, tokens, cost, latency_ms).

## Env knobs

`JEV_ENABLED=0` (arm), `JEV_ENDPOINT`, `JEV_MODEL_FREE/PAID`,
`JEV_TIMEOUT=30`, `JEV_FALLBACK_PAID=1`.

## Shadow join — ARMED 2026-11-05 (news lane, advisory-only)

- `signals/jev_news_shadow.py`: same inputs as `news_benefit` (top-50
  universe + last-24h `news_articles`), one Jev call per covered ticker
  (Noul benefit + Choice direction), tickers with no linked articles
  skipped honestly (zero spend). `collect` → `jev_news_shadow`;
  `resolve` → `jev_news_shadow_outcomes` (T+1 + T+5 vs yfinance closes,
  same `direction_correct` sign rule) — directly comparable to
  `news_benefit(_outcomes)` for the two-week review (Jev vs LLM vs VADER).
- Wrapper `scripts/ai-team/jev-news-shadow.sh` (lock/log pattern mirrors
  `news-benefit.sh`); cron `30 17 * * 1-5` with `JEV_ENABLED=1
  JEV_SHADOW_ENABLED=1` on the crontab line (no .env edit; keys come from
  crontab inline per `ai-team-common.sh`). First run 2026-11-05 17:00 ET.
- Smoke test 2026-11-05: universe 50, articles 0 → 50 honest skips, 0
  spend, exit 0. Nothing here touches scoring, debate, or sizing.
- `tests/test_jev_news_shadow.py`: 6 pass (mocked). Total Jev suite:
  23 pass with test_jev + test_news_benefit.

## Backfill results 2026-11-05 (10 weekdays 10-22→11-04, keyless, cost 0)

- Coverage thin: only LRCX + PLTR had ticker-tagged articles (2 rows/day;
  11-03/11-04 had zero fresh articles). n=26 Jev outcomes.
- Head-to-head, same dates: Jev T+1 5/16 (0.31), T+5 4/10 (0.40);
  LLM pilot T+1 6/11 (0.55), T+5 2/3 (0.67).
- High-conviction Jev (|noul−.5|>.2): 8/23 (0.35) — conviction adds nothing.
- Verdict: neither is an edge at this n; Jev trails the LLM and trails
  coin-flip. Standing hypothesis holds (news notes ≠ timing signal).
  NO promotion case. Keep the daily 17:30 cron running — live-window rows
  are cleaner than backfilled ones — and re-read at n≈100.
- **Auto re-read armed 2026-11-05**: `compare` subcommand prints the live
  head-to-head table (Jev vs LLM per horizon + high-conviction slice +
  total n); the wrapper appends it to the log every run. No manual query
  needed. Full-collection read 2026-11-05: LLM T+1 15/26 (0.577), T+5
  11/19 (0.579); Jev unchanged 5/16, 4/10.
