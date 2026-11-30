---
date_modified: 2026-11-11
tags: [graphify, tooling, memory-graph, learned-pattern, ops]
status: active
---

# graphify memory --update 2026-11-11 (morning): background KB refresh (no transcript, 11-11 morning brief distilled)

## Trigger

Background KB refresh for ended session `ses_e35f113d6ffeQrscVawtQtDTUa`
(no transcript source provided — nothing skimmed, nothing invented).
One undistilled artifact found since the 11-11 base record (stamped
2026-11-10 20:43): untracked `memory/ai-team/2026-11-11-morning.md`
(FM morning brief, run exit 0, 32s). All other working-tree diffs
carry forward per prior records (MEMORY.md backfill rows, proposals.md
11-04 news-outage entry, market-learning Oct-13 env-var correction +
Oct-29/30 Yahoo backfills, thesis timestamp-only refresh, trades
path-migration).

## Distilled findings (durable lessons only)

- `metrics_snapshots` has NO `created_at` field — always sort by `ts_dt`;
  sorting by `created_at` returns stale-looking rows. (Behavioral note
  from the 11-11 morning brief §1; query-pattern lesson.)
- Hedge-sleeve fills (e.g. SPY −2 short, `decision=HEDGE_SHORT`,
  `run_id=hedge`) land in `orders` (filled) but are NOT mirrored into
  `positions` (long-only since 08-26 resync) — broker-only WARN on the
  morning sync is expected/benign, report-only per
  `fm.order-lifecycle-watch`. Design question carried: SPY hedge stays
  invisible to sleeve attribution until mirrored.
- `morning-phase.log` 0 bytes is expected — cron writes to its own
  `fundmanager-cron.log`; the stdout wrapper is empty by design.
- Morning numbers: equity $95,989.03 → $96,003.05, drawdown 1.31%,
  VIX 18.4/18.5, Mongo==Alpaca 3/3 tracked, resync dry-run clean
  (`--apply` deferred to 13:00 main per 11-10 precedent, no writes).
  Next macro event PPI 11-13 08:30 ET (CPI 11-10 already released).
- Inline semantic extraction (host-agent, no-key flow): entities =
  {Nov11-morning-runclean, metrics-ts_dt-sort-lesson,
  hedge-broker-only-by-design, morning-log-empty-by-design};
  edges = {morning -confirms-> 11-10-baseline -carries-> PPI-watch,
  hedge-fill -explained-by-> orders-not-positions -report-only-> no-action}.

## Decision (stamp, narrow)

- One new topic file warranted: this run record (inline extraction above).
- `memory/graphify-out/manifest.json` re-stamped directly for this
  record + `MEMORY.md` index row (md5 content hash, host-agent
  extraction — no headless extract on docs per host rule).
- Untracked `memory/ai-team/` briefs/decisions (10-29→11-11) stay
  deferred/unstamped in the main-graph manifest per the #2015 rule.
- `memory/graphify-out/consolidated.json` refreshed via
  `retain.py --consolidate` (local, deterministic);
  `memory/.last-graphify` touched.
- `MEMORY.md` index extended with this row.

## Related

- [[graphify-memory-update-2026-11-11]]
- [[ai-team-precheck-hsi-fixes-2026-09-10]]
- [[MEMORY]]
