---
date_modified: 2026-11-06
tags: [graphify, tooling, memory-graph, learned-pattern, ops, hsi, nightly-phase]
status: active
---

# graphify memory --update 2026-11-06 (nightly HSI): Friday gate-held, 28/28 IV-gated, book flat

## Trigger

Background KB refresh for ended session `ses_e4fb13b34ffeuM0wPCoR463Q5H`
(third pass; MT4 leg in [[graphify-memory-update-2026-11-06-nightly-mt4]],
FM leg in [[graphify-memory-update-2026-11-06-nightly-fm]]).
No transcript source was provided — nothing skimmed, nothing invented.
Delta since the 20:24 EST stamp (`memory/.last-graphify`) is the HSI
appendix in `ai-team/2026-11-06-nightly.md` (lines 227-321, "HSI nightly
heal", appended ~2026-11-07T01:42Z; brief mtime post-dates the stamp, so
its manifest row is re-stamped here). MT4 + FM sections already covered
by the two prior passes.
Inline semantic extraction by the host agent below; manifest stamped
directly (no headless extract on docs per host rule).

## Distilled findings (source: [[ai-team/2026-11-06-nightly]] HSI appendix)

- Friday HKT session settled gate-held, final verdict for the week (day
  session closed 08:45Z; next window Mon 09:35 HKT): 28 decisions
  02:00:56→08:45:34Z, 15-min cadence, no gaps; all 28 carry full v07y
  schema (11 signal keys + 10 weights, relative mode).
- All 28 fired CALLs (final_prob 0.5520–0.6027, avg 0.5660) stopped by
  the downstream IV gate: iv_pct 0.77–1.00 all session (1.00 at
  02:00Z/03:15Z pre-NFP), avg_iv 24.2–27.5% vs ~21% median;
  `iv_spike_detected` x16 pre-NFP. Zero submits, zero fills, journal
  kinds = decision+skip only, pnl `realized=0 unrealized=0 net=0 open_n=0`.
  Gate working as designed; `no_trade_signal` x28 is the expected
  IV-gate path, not a failure.
- Direction skew 4th straight 28/28-CALL session (11-03→11-06; 11-02 was
  14/14 split). Avg final_prob fell 0.614 (11-05) → 0.566 but stayed
  CALL-side all 28 runs. Conviction/prob split persists: 23/28
  confidences below the 0.150 gate (mean 0.1188) while finals stayed
  CALL-side. `hsi.band-nudge` trigger = degenerate ≥5 sessions +
  backtest support: NOT met (4/5, no backtest) → no action; if Monday
  11-09 runs 28/28 CALL a 5th straight time, re-evaluate per allowlist
  + §evidence (backtest required; speculative rewrites banned).
- Pipelines all PASS: push-hsi 03:35 (4087 trades), brief-hsi.json 04:37
  + decision-hsi.json 07:35 POSTs, signal/pnl exits 0, orphans `{}`,
  intermarket_cache fresh 03:45, restarts unchanged (polymarket 4 since
  11-02 baseline), queues empty (executions/approvals `count=0`).
- Report-only hygiene note (no allowlist entry, no fix from this brief):
  `unknown skip reason_code='IV_EXTREME' mapped to OTHER` — gate emits a
  code the journal writer doesn't know; mapping held, zero data loss
  (all 28 skips recorded). Subsystem may align the enum on a working day.
- Carried (not findings): news feed 100h stale (hsi source itself
  `trusted`, ~13.7h at precheck), Alpaca SIP 403 → yfinance fallback
  (FM-owned), ai-team-cron.sh script noise (MT4-owned). `hsi.rebuild-state`
  / `repush` / `band-nudge` / `threshold-change` / `restart-forensics`
  triggers unmet → skipped. Risky fixes 0/3, 0 approvals filed.
- Decisions: behavior degraded / warning per aggregate rule (warns only:
  skew ×4, IV-gate-all-day regime, conviction/prob split, cross-system
  news stale; settlement itself clean, book flat, $0 day). No autonomous
  config/threshold/strategy changes; live verification only.
- Inline semantic extraction (host-agent, no-key flow): entities =
  {Nov06-HSI-Friday-gate-held, 28fired-0fills-IV-gated, book-flat-$0-day,
  skew-28CALL-x4-watch, conviction-prob-split, band-nudge-4of5-not-met,
  IV-EXTREME-enum-note};
  edges = {IV-spike -blocks-> 28-CALL-fires -holds-> book-flat,
  skew-x4 -gates-> band-nudge -defers-> Monday-5th-check,
  news-stale -degrades-> precheck -not-> HSI-fault}.

## Decision (stamp, narrow)

- One new topic file warranted: this run record (inline extraction above).
- `memory/graphify-out/manifest.json` re-stamped directly for the amended
  source brief (content hash changed post-stamp) + this record +
  `MEMORY.md` index row (md5 content hash, host-agent extraction — no
  headless extract on docs per host rule).
- `memory/graphify-out/consolidated.json` refreshed via
  `retain.py --consolidate` (local, deterministic);
  `memory/.last-graphify` touched.
- `MEMORY.md` index extended with this row.

## Related

- [[ai-team/2026-11-06-nightly]]
- [[graphify-memory-update-2026-11-06-nightly-mt4]]
- [[graphify-memory-update-2026-11-06-nightly-fm]]
- [[graphify-memory-update-2026-11-05-nightly-hsi]]
- [[graphify-memory-update-2026-11-04-nightly-hsi]]
- [[fundmanager-calibration-policy]]
- [[MEMORY]]
