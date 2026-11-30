---
date_modified: 2026-11-18
tags: [graphify, tooling, memory-graph, learned-pattern, ops]
status: active
---

# Graphify Update Nov 18 (main): background KB refresh (no transcript)

## Trigger

Background KB refresh for ended session `ses_e11e57a7dffeom63xWYYEt5wcm`.
No transcript source was provided — nothing skimmed, nothing invented.
Delta re-checked via shell reads (`python3 -c` on `.ai-team/*.json`,
`head` on `memory/ai-team/2026-11-18-main.md`) against the 11-18-morning
record ([[graphify-memory-update-2026-11-18-morning]]). New post-stamp
artifacts: `.ai-team/brief-fm-main.json` (13:05 EST), FM prechecks +
`decision-fm.json` (13:15–13:18), `memory/ai-team/2026-11-18-main.md`.
Morning leg already distilled in the morning record; MT4 10:40 prechecks +
`decision-mt4-laya.json` covered here as NEW.

## Distilled findings (new: 11-18 main exit-1, 4th LLM-stage outage)

- **Main exit-1 (13:01–13:02 EST, 4th straight LLM-stage outage).**
  `opencode run -m opencode-go/deepseek-v4-flash` → `Model unavailable`
  ×2 attempts; market-learning synthesis / adaptive-trading /
  telegram-notify never ran. Graphify failed same model (exit 1, retries
  next run). Pre-news scrape DID run (Nov-18 Yahoo roundup present).
  11-15/11-16/11-17/11-18 streak — model infra, outside FM allowlist.
- **Signal pipeline exit-1 non-fatal partial (correct no-debate path).**
  Run 20261118-180035 (69.7s): 32 candidates, signals=0 — hold 2 /
  data_unavailable 27 / screened_out 3. News leg 100%
  `news_provider_unavailable` (3rd day same 27/32 shape); SIP-403 →
  yfinance weekly fallback (GOOGM/GOOGN 25<26 bars insufficient).
  No debate ran — correct, debate is per-signal.
- **Book unchanged, zero drift.** Risk snapshot 18:01:45 UTC: equity
  $95,979.21 / cash $80,485.58 / day_pnl −$22.23. `[SYNC] 0 reconciled,
  0 broker-only open`, AUTO-EXIT broker_matches=3 (INGR/NFG/UTHR);
  INGR −12.57% skip thesis-intact (fund_score 0.414) correct per rules.
  FM health `ok`/`trusted`; quality `degraded` (news 381h stale, social
  14h — non-FM sources). 0 llm_calls ($0), no failover trigger.
- **Decisions all-HOLD (INGR 0.60 / NFG 0.58 / UTHR 0.62).** NFG held
  re-eval missing output 30th session (held-list mention only — pipeline
  look needed, HOLD per missing-data rule); UTHR +0.4138 BUY print
  skipped by system itself (held no-re-buy guard working, fresh 11-02
  TILE/CVSA lessons describe this setup failing); concentration
  INGR 52% / NFG 42% report-only no-adds.
- **NEW MT4 laya-shadow (10:40 EST): HOLD all, ack-gap watch.**
  No laya score → HOLD per missing-data rule (XAUUSD/BTCUSD + rest);
  ack-discipline warns (USDINDEX 16, WTI 9, SPX500 4 expired-unacked
  >2h); stale_symbols=0 pass; 48h active SPX 9 / WTI 2 / DX 8 / BTC 3 /
  XAU 1.
- Inline semantic extraction (host-agent, no-key flow): entities =
  {fm-main-exit1-4th-llm-outage, signal-partial-0of32-news100,
  zero-drift-sync0-book-unchanged, decisions-hold-ingr-nfg-uthr,
  nfg-gap-30x-missing-reeval, uthr-buyprint-skipped-no-rebuy,
  mt4-laya-shadow-hold-ackgap}; edges = {llm-outage -kills->
  {market-learning, adaptive, telegram, graphify}; news-down -drives->
  data-unavailable-27of32 -blocks-> debate-correctly-absent;
  guard-no-rebuy -skips-> uthr-buy-print; missing-data -forces->
  {nfg-hold, laya-hold-all}}.

## Verified already-covered (dedup, no new note)

- 11-18 morning run-clean: distilled in
  [[graphify-memory-update-2026-11-18-morning]]; `MEMORY.md` row present.
- Routine `memory/ai-team/2026-11-18-main.md` + `.ai-team/brief-fm-main.json`
  stay deferred/unstamped in the main-graph manifest per the #2015 rule
  (unstamped semantic rows re-queue, not dropped); durable facts live here.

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

- [[graphify-memory-update-2026-11-18-morning]]
- [[graphify-memory-update-2026-11-17-nightly]]
- [[graphify-memory-update-2026-11-17-main]]
- [[MEMORY]]
