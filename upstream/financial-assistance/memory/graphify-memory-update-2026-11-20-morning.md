---
date_modified: 2026-11-20
tags: [graphify, tooling, memory-graph, learned-pattern, ops]
status: active
---

# Graphify Update Nov 20 (morning): run-clean exit-0, VIX 30.9 spike, INGR carry

## Trigger

Background KB refresh for ended session `ses_e0797daa5ffe2mFk2KNQztQjIg`.
No transcript source was provided — nothing skimmed, nothing invented.
One file landed after the 11-19 20:45 EST stamp (mtime 08:02 EST 11-20),
skimmed via shell (head/grep): `memory/ai-team/2026-11-20-morning.md`
(FM morning brief, phase exit-0). No other post-stamp deltas.

## Distilled findings (new vs [[graphify-memory-update-2026-11-19-nightly-fm-hsi]])

- NEW 11-20 FM morning run-clean: phase exit-0 (08:00:01 → 08:00:31 EST,
  macro brief sent 08:00:22, metrics flushed, alerts none, calibration
  off-legacy no-op). `morning-phase.log` 0 bytes stays EXPECTED
  (fundmanager-cron.sh writes its own log) — not an error.
- Drawdown 1.53% (was 1.24%), VIX 30.9 (was 22.3), unrealized −$1,099.56
  (−$225.41 day-over-day on INGR leg). Sleeve deployed $14,321
  (Momentum $5,032 / Untagged $2,472 / Value $6,817). All far from
  warn/halt thresholds — report-only, no action.
- INGR −15.05% intraday 11-19 19:00 EST (entry $104.21 → $88.53), 4th+
  session past −12% stop, auto-exit SKIPPED thesis-intact (fund_score
  0.414 unchanged). Morning scope report-only; watch item for main phase.
- Carries unchanged: news provider outage (27/32 data_unavailable 84%
  on 11-19 main partial, 0 signals by no-debate-correct), social snapshot
  ~10.8h stale, Alpaca SIP 403 → yfinance fallback standing (no data loss),
  SMLR-delist universe noise, CB Mongo singleton 11-02 writer-only
  artifact (read path live), SYNC-vs-resync SPY-hedge scope gap (hedge
  −2sh @746.46 + −1sh @721.18 excluded by design), INGR 52% / NFG 42%
  concentration as drawdown consequence.
- Orders 60 total (was 59; +1 = 11-19 SPY HEDGE_SHORT fill), all terminal
  (50 filled / 9 canceled / 1 expired), 0 non-terminal, no idempotency
  dupes. Positions zero-drift (broker_matches=3). No k8s restarts
  (polymarket recycle = classified clean Completed exit-0 pattern).
- Inline semantic extraction (host-agent, no-key flow): new entities are
  continuations (fm-morning-run-clean-11-20, vix-spike-30.9,
  ingr-carry-15pct); edges to morning/main/eod-nightly records below.

## Decision (stamp, narrow)

- One morning record warranted: first post-11-19-stamp FM leg with new
  numbers (VIX spike + drawdown up + orders 60); carries kept to one line
  each, not re-distilled.
- `memory/graphify-out/manifest.json` re-stamped directly for this
  record + `MEMORY.md` index row (md5 content hash, host-agent
  extraction — no headless extract on docs per host rule). ai-team brief
  itself stays unstamped per #2015 rule.
- `memory/graphify-out/consolidated.json` refreshed via
  `retain.py --consolidate` (local, deterministic);
  `memory/.last-graphify` touched.
- `MEMORY.md` index extended with this row.

## Related

- [[graphify-memory-update-2026-11-19-nightly-fm-hsi]]
- [[graphify-memory-update-2026-11-19-eod-nightly]]
- [[graphify-memory-update-2026-11-19-morning]]
- [[graphify-memory-update-2026-11-18-morning]]
- [[MEMORY]]
