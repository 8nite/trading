---
date_modified: 2026-11-19
tags: [graphify, tooling, memory-graph, learned-pattern, ops]
status: active
---

# Graphify Update Nov 19 (eod + nightly): EOD settled exit-0, INGR −15.05% 5th day

## Trigger

Background KB refresh for ended session `ses_e0cbea752ffeqZgcwAuyCCSrqx`
(same session already distilled in [[graphify-memory-update-2026-11-19-main]]).
No transcript source was provided — nothing skimmed, nothing invented.
One file landed after the main stamp, skimmed via shell (head/tail):
`memory/ai-team/2026-11-19-eod.md` (16:30 EST, FM EOD brief, exit 0).
`memory/ai-team/decisions/2026-11-19.md` already distilled in main record —
not re-distilled. `market-learning/memory.md` diff re-verified routine
roundup backfill — deferred per routine-backfill rule. No MT4/HSI nightly
legs landed for 11-19 at stamp time — carried as missing, not invented.

## Distilled findings (new vs [[graphify-memory-update-2026-11-19-main]])

- EOD settled exit-0 (16:30–16:32 EST): equity $95,522.51, daily P&L −$279.95,
  positions MV $14,315.75 broker == Mongo (3 OPEN: INGR 77 / NFG 62.18 /
  UTHR 9). Sleeve attribution reconciles to rounding
  ($6,816.81 + $2,467.07 + $5,031.90 deployed; −$1,104.90 unrealized).
  CB clear (dd 1.53%, VIX 28.4 EOD vs 26.6 intraday). Resync dry-run zero-drift
  (broker_only=[SPY] known filled HEDGE_SHORT 1x @721.18, not drift).
- INGR stop violation 5th straight day past −12%: −15.05% EOD ($88.53 vs
  $104.21 entry, uPL −$1,207.36); auto-exit skipped by design (thesis intact,
  fund_score 0.414). NFG −7.80%, UTHR +9.14%. No position-close trigger met.
- News provider down all day (55 tickers `news_provider_unavailable`, latest
  article 408h stale, quality `degraded` on news alone); sleeve ran on
  technical/macro/fundamental legs. Black-swan scan warn (Yahoo leg down,
  2nd day — verdict degraded, not clean). SIP-403 steady-state, yfinance
  fallback covered. SMLR-delist hygiene note ×2d. Sleeve orders 39 scored /
  5 dry-run, 0 submitted.
- Inline semantic extraction (host-agent, no-key flow): new entities are
  continuations (EOD-settled streak, INGR-stop ×5d, news-outage, black-swan
  degraded ×2d, SPY-hedge-filled); edges to main + morning records below.

## Decision (stamp, narrow)

- One eod-nightly record warranted: this file (EOD numbers new; decisions +
  main legs already covered, not re-distilled).
- `memory/graphify-out/manifest.json` re-stamped directly for this
  record + `MEMORY.md` index row (md5 content hash, host-agent
  extraction — no headless extract on docs per host rule). ai-team briefs
  themselves stay unstamped per #2015 rule.
- `memory/graphify-out/consolidated.json` refreshed via
  `retain.py --consolidate` (local, deterministic);
  `memory/.last-graphify` touched.
- `MEMORY.md` index extended with this row.

## Related

- [[graphify-memory-update-2026-11-19-main]]
- [[graphify-memory-update-2026-11-19-morning]]
- [[graphify-memory-update-2026-11-19]]
- [[graphify-memory-update-2026-11-18-eod-nightly]]
- [[MEMORY]]
