---
date_modified: 2026-11-20
tags: [graphify, tooling, memory-graph, learned-pattern, ops]
status: active
---

# Graphify Update Nov 20 (eod): settled exit-0, sleeve-engine first timeout, SPY-hedge correction

## Trigger

Background KB refresh for ended session `ses_e05d212dfffewCuO8F73MiQnzz`
(same session as the 11-20-main record, post-16:35-EST-stamp delta).
One file landed after the stamp, skimmed via shell (head/sed/grep):
`memory/ai-team/2026-11-20-eod.md` (16:39 EST, FM EOD brief, exit-0).
`market-learning/memory.md` diff re-verified routine Nov 16–20 Yahoo
roundup backfill only — deferred per routine-data rule.

## Distilled findings (new vs [[graphify-memory-update-2026-11-20-main]])

- NEW EOD settled exit-0 (16:30:01–16:33:43 EST): equity $95,508.64
  -$9.31 (-0.01%), positions_value $14,301.91 broker-sourced. CB clear
  (dd 1.51%, VIX 30.9→32.3→35.9 intraday, port vol 1.3%). Vol spike
  without portfolio damage (SPY hedge short gained into the decline).
- NEW sleeve-engine first exit-124 timeout (killed after 180s) after 11
  straight daily completions (11-05…11-19). 11-19 tags/attribution stand.
  Left to self-heal (no allowlist id covers a retry); ≥3-repeat → proposal
  (cron timeout bump or universe-limit reduction) with this streak as
  evidence. Non-fatal by design.
- Black-swan scan blind 8th straight session (vendor outage persists;
  exit-0 on partial data means the clean line is not backed by a full
  cross-asset check). Standing vendor issue, outside the fix allowlist.
- INGR −14.4% (broker $89.19 vs $104.21 entry), 3rd session past −12%
  stop, AUTO-EXIT skipped 14:00/15:00/16:00 scans thesis-intact
  (fund_score 0.414). `fm.position-close` trigger not met (no overlay
  SELL), no approval proposed. Value-sleeve loss ≈ whole-book unrealized.
- SPY-hedge correction to the 11-20 main brief: hedge is 3 shares short,
  not 1 (2 sh filled 11-10 + 1 sh filled 11-19); exactly reconciles
  Untagged (NFG − SPY short = $2,481; NFG P&L + SPY short = −$304.53).
- Mongo `current_price` staleness boundary: stored rows carry 11-17
  resync timestamps until a dry-run shows live broker marks; engine and
  attribution both use live broker prices (verified identical) — report
  path only, no data loss.
- Decisions: book unchanged into close (INGR/NFG/UTHR + SPY 3-share hedge
  short); no BUY (all main-phase candidates vetoed), no SELL (theses
  intact), no hedge change. Approvals/executions count=0, resync dry-run
  zero-drift, 0/3 blast-radius used.
- Clean secret handling (in-process config parse, results-only output,
  dry-run via project venv, no credential material in tool output).
  11-19 rotation action item still stands with the key owner.
- Inline semantic extraction (host-agent, no-key flow): new entities are
  continuations (sleeve-timeout-first, spy-3sh-correction,
  eod-settled-11-20, vix-35.9-flat-damage); edges to main + morning
  records below.

## Decision (stamp, narrow)

- One EOD record warranted: first sleeve-engine failure + SPY-hedge
  correction + settled EOD numbers; carries kept to one line each, not
  re-distilled.
- `memory/graphify-out/manifest.json` re-stamped directly for this
  record + `MEMORY.md` index row (md5 content hash, host-agent
  extraction — no headless extract on docs per host rule). ai-team brief
  itself stays unstamped per #2015 rule.
- `memory/graphify-out/consolidated.json` refreshed via
  `retain.py --consolidate` (local, deterministic);
  `memory/.last-graphify` touched.
- `MEMORY.md` index extended with this row.

## Related

- [[graphify-memory-update-2026-11-20-main]]
- [[graphify-memory-update-2026-11-20-morning]]
- [[graphify-memory-update-2026-11-19-eod-nightly]]
- [[fundmanager-calibration-policy]]
- [[MEMORY]]
