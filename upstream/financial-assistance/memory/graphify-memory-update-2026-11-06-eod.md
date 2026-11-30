---
date_modified: 2026-11-06
tags: [graphify, tooling, memory-graph, learned-pattern, ops, fund-manager, eod-phase]
status: active
---

# graphify memory --update 2026-11-06 (eod): FM EOD exit-0 green, sleeve path independent of broken main

## Trigger

Background KB refresh for ended session `ses_e4fb13b34ffeuM0wPCoR463Q5H`.
No transcript source was provided with this task — nothing skimmed, nothing
invented. Delta since the 13:17 EST 11-06 stamp (`memory/.last-graphify`) is one
new file: `ai-team/2026-11-06-eod.md` (FM EOD brief, 16:37 EST run).
Inline semantic extraction performed by the host agent below; manifest stamped
directly (no headless extract on docs per host rule).

## Distilled findings (source: [[ai-team/2026-11-06-eod]])

- EOD exit 0 (16:30:02→16:32:39 EST, ~2m37s) while the day's main phase was
  broken (signal `partial`, 0 signals, flash outage — see
  [[graphify-memory-update-2026-11-06-main]]). EOD sleeve pipeline is a separate
  path and succeeded independently: 37 candidates scored (24V/13M), 5 orders
  aggregated DRY-RUN (DTST +1.00, QDMI +0.72, PCTY +0.66, EXLS +0.59,
  AVNT +0.40), 0 submitted / 4 dry-run / 1 skipped, tags written.
- Risk snapshot flushed: equity $95,679.30, daily_pnl -$505.78 (-0.53%),
  positions_value $16,686.59 broker-sourced, cash $78,992.71. Sleeve attribution
  sums to the cent: Untagged 2 pos $9,624 (+$13.54) + Value 1 pos $7,062
  (-$961.73) = $16,687 deployed, -$948.19 unrealized. Drawdown 3.20%
  (morning 2.69%), VIX 25.6 (morning 27.1), no guard near trip.
- `fm.resync-positions --apply` applied (safe pattern: dry-run showed
  `missing_at_broker=[] broker_only=[] closed=[]`, then apply): 3 OPEN rows
  price-refreshed in place, ownership unchanged — INGR $91.72/-$961.73
  (-11.99%), NFG $73.43/-$434.03 (-8.68%), UTHR $562.02/+$447.57 (+9.71%).
  Pre-apply Mongo quotes were a day stale (11-05); risk snapshots were never
  wrong (broker values). Idempotent, broker-sourced rollback.
- Warns (report-only, outside FM allowlist): black-swan scan ran on Yahoo
  outage (`YAHOO! FINANCE IS CURRENTLY DOWN`, exit≠0 non-fatal) yet emitted
  "no signatures" — verdict on impaired data on a high-VIX day; news blind all
  run (`news_provider_unavailable` every ticker, 0.2 weight contributed
  nothing; dashboard news 96h stale, `overall=degraded` on news only, FM
  `trusted`); Alpaca SIP 403 on 100% fetches, yfinance fallback held (47–58
  bars); QDMI +0.72 rejected by design (weekly avg vol 6,519 < liquidity
  floor — funnel working); SMLR/NWSLL delisted per yfinance (universe hygiene).
- INGR stop-skip (-12.3%→-13.1% intraday) held into close on intact thesis
  (hourly AUTO-EXIT guard cites `fund_score=0.414`, 10-31 review health=10/ADD).
  Concentration unchanged: INGR ~52% / NFG ~42% of FM gross (pre-existing).
  Mongo==Alpaca verified (`--apply` run, `[RECON]` clean, `[TRAIL]`
  broker_matches=3, orders 58 rows 0 pending). LLM router $0.00 (2 `test`
  probes + 1 `empty_response` deliberate rows, not failure). CB doc
  `updated_at` 11-02 cosmetic (readings live, kill=no). NFP+PCE 08:30 ET macro
  suffix correct this run (9.0h ago — fixes the sign/window wart lineage).
- No-ops log (avoid false alarms): `eod-phase.log` 0 bytes is expected
  (`fundmanager-cron.sh` `log()` writes into `fundmanager-cron.log`);
  `signals` collection count 0 expected (signals live in
  run_logs/decisions/candidates); `strategy_versions` absent expected (active
  `__active__` → v1.1-test, threshold 0.35).
- Inline semantic extraction (host-agent, no-key flow): entities =
  {Nov06-FM-eod-exit0-green, sleeve-path-independent-of-main,
  resync-apply-3-OPEN-refreshed, attribution-sums-to-cent,
  blackswan-verdict-on-impaired-data, news-blind-carryover, SIP403-fallback-held,
  INGR-stop12-held-thesis, eod-log-0bytes-expected};
  edges = {main-broken -spares-> eod-sleeve-green, dry-run-clean
  -permits-> apply-price-refresh, Yahoo-outage -degrades-> blackswan-verdict,
  stale-quotes + broker-source -resolves-> apply-no-drift}.

## Decision (stamp, narrow)

- One new topic file warranted: this run record (inline extraction above).
- `memory/graphify-out/manifest.json` stamped directly for the new source
  brief + this record + `MEMORY.md` index row (md5 content hash, host-agent
  extraction — no headless extract on docs per host rule).
- `memory/graphify-out/consolidated.json` refreshed via
  `retain.py --consolidate` (local, deterministic);
  `memory/.last-graphify` touched.
- `MEMORY.md` index extended with this row.

## Related

- [[ai-team/2026-11-06-eod]]
- [[ai-team/2026-11-06-main]]
- [[ai-team/2026-11-06-morning]]
- [[graphify-memory-update-2026-11-06-main]]
- [[graphify-memory-update-2026-11-06-midday]]
- [[graphify-memory-update-2026-11-06-morning]]
- [[graphify-memory-update-2026-11-05-nightly-fm]]
- [[fundmanager-calibration-policy]]
- [[MEMORY]]
