---
date_modified: 2026-11-17
tags: [graphify, tooling, memory-graph, learned-pattern, ops]
status: active
---

# Graphify Update Nov 17 (main): background KB refresh (no transcript)

## Trigger

Background KB refresh for ended session `ses_e15449f76ffeVA9n1LbeGmjI2K`.
No transcript source was provided — nothing skimmed, nothing invented.
Delta re-checked via shell reads (`tail`/`grep`, no secrets) against
`.last-graphify` (2026-11-17 08:06 EST). Three post-stamp artifacts found:
`memory/ai-team/2026-11-17-main.md` (main-phase brief, 76 lines, exit 1),
`memory/ai-team/decisions/2026-11-17.md` (advisory record, 181 lines),
`memory/market-learning/memory.md` (+Nov-17 Yahoo roundup).
`trading-journal/trades-structured.json` mtime-touched, content unchanged
(git clean — no delta). Morning leg already distilled in
[[graphify-memory-update-2026-11-17]].

## Distilled findings (new: main exit-1 + decisions HOLD + roundup)

- FM main phase exit=1 (NEW, 3rd consecutive session of this exact
  signature, 11-15/11-16/11-17): (a) deterministic signal outcome — run
  `20261117-180039-db3c5248` finished `signals=0` with 27/32 funnel rows
  `data_unavailable` (`engine.py:1007` RuntimeError, cron marks non-fatal);
  (b) `[main]` LLM stage failed twice (13:02:08 + 13:02:38 EST) with
  `Model unavailable: opencode-go/deepseek-v4-flash`, killing
  market-learning/adaptive/telegram stages. Phase exit comes from (b),
  not (a). **11th straight 0-signal run** on dead news (27/32 unchanged
  since 11-13/11-16).
- Funds safe: `[SYNC]` 0 reconciled / 0 broker-only (broker_matches=3
  INGR/NFG/UTHR), resync correctly skipped (trigger not met);
  approvals/executions empty (count=0, no error key); 0 llm_calls today
  ($0 spend — down model is the cron opencode-runner, not the debate
  router, so no failover trigger); no risky/manual_only fixes (0/3).
- Fresh risk snapshot resolves intraday: daily doc 18:01 UTC (equity
  **$96,118.72**, day_pnl **-$111.33**); CB live dd 0.91% / VIX 25.9 /
  port vol 1.4%; morning sleeve attribution stood (Momentum +$675 /
  Value -$866.25 / Untagged -$211.49).
- Decisions advisory all-HOLD (NEW): INGR 0.60 (held, +0.0670 far below
  0.35) / NFG 0.58 (held, re-eval missing output **29th session**, HOLD
  per missing-data rule) / UTHR 0.62 (held, engine BUY print +0.3680
  **6th straight session** skipped by system no-re-buy + watchlist-only +
  debate-veto). Fresh 11-02 TILE/CVSA tech-without-catalyst failure
  lessons (re-pulled live from Mongo, no carry-forward) describe the
  UTHR print exactly and reinforce HOLD. Cooldown/cancel windows verified
  fresh (last BUY FSS 08-20, 89d). Adjudicator uncontested.
- Market-learning Nov-17 Yahoo roundup appended: Anthropic IPO >$1.5T,
  NVDA earnings 8% swing, Tech mixed 25% bullish/0% bearish (8 arts),
  Financials bearish; consistent with defensive HOLD, no promotion.
- Carries incremented (report-only): news-outage 12th+ run / 357h stale
  + social 13-14h warn (quality `degraded`, FM slice `trusted`);
  Alpaca SIP 403 steady-state (yfinance fallback holds; GOOGM/GOOGN
  25<26 insufficient_bars); CB singleton timestamp 11-02 display-only;
  INGR 52% / NFG 42% concentration (no adds).
- Inline semantic extraction (host-agent, no-key flow): entities =
  {main-exit1-llm-stage-x3, 11th-0signal-dead-news, decisions-hold-1117,
  nfg-gap-x29, uthr-print-6th-skip, risk-96118-minus111,
  roundup-1117-anthropic-nvda}; edges =
  {llm-outage -causes-> phase-exit1 -distinct-from-> signal-partial;
  dead-news -causes-> 0signal-x11; uthr-print -blocked-by->
  {no-rebuy, watchlist-only, debate-veto} -reinforced-by->
  tile-cvsa-lessons}.

## Verified already-covered (dedup, no new note)

- Morning run-clean (exit 0, equity $96,228.85, CB clear VIX 22.8,
  zero-drift, singleton-read-healthy): distilled in
  [[graphify-memory-update-2026-11-17]].
- Proposals.md news-outage open, sleeve target-then-reject, SYNC-resync
  scope gap, HSI sms-reauth: per [[graphify-memory-update-2026-11-13]]
  series and [[graphify-memory-update-2026-11-12-eod]]; main brief adds
  count increments only.
- Routine `ai-team/2026-11-17-main.md`,
  `ai-team/decisions/2026-11-17.md`, `ai-team/2026-11-17-morning.md`
  stay deferred/unstamped in the main-graph manifest per the #2015 rule
  (unstamped semantic rows are re-queued, not dropped); durable facts
  live in this record + the morning record.

## Decision (stamp, narrow)

- One new topic file warranted: this run record (inline extraction above).
- `memory/graphify-out/manifest.json` re-stamped directly for this
  record + `MEMORY.md` index row (md5 content hash, host-agent
  extraction — no headless extract on docs per host rule).
- `memory/graphify-out/consolidated.json` refreshed via
  `retain.py --consolidate` (local, deterministic);
  `memory/.last-graphify` touched.
- `MEMORY.md` index extended with this row.

## Related

- [[graphify-memory-update-2026-11-17]]
- [[graphify-memory-update-2026-11-16-eod]]
- [[graphify-memory-update-2026-11-16-main]]
- [[graphify-memory-update-2026-11-16]]
- [[MEMORY]]
