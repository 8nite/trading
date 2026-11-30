---
title: MT4 quarantine lane 2026-10-27 (dashboard side)
date_modified: 2026-10-27
tags: [mt4, quarantine-lane, ea, pnl, oversight]
status: active
related: [mt4-signal-fix-2026-08-21]
---

# MT4 quarantine lane — dashboard side 2026-10-27

Upstream canonical record: `~/signal-algo-trade/memory/mt4-quarantine-lane-2026-10-27.md`.
Server tags losing-pattern flow (`QUARANTINE_LANES="XAUUSD:LONG,BTCUSD:LONG"`);
EA v3.16 places it under magic **26032602** (live stays **26032601**) at ~half lots.

Dashboard integration (this repo only):

- `lib/mt4.ts` — `ReconRow.lane: live|quarantine` (from `signal.quarantine`)
  + `magic` passthrough; `/mt4-signals` recon table gained a Lane column
  (`Q` badge) + quarantine count in the summary strip.
- `lib/pnl.ts` — `SystemPnl.quarantine?: {total7d,total30d,winRate30d,count30d}`
  on the MT4 leg (positions carry `quarantine` from server sync derivation).
  Combined totals unchanged (account truth); lane split is advisory.
- `ea/SignalTrader.mq4` — canonical EA source bumped v3.15→v3.16, served via
  key-gated `GET /api/ea` (`EA_VERSION`); terminal watcher picks it up
  (MetaEditor compile happens on the terminal PC).
- Tests: lane case in `tests/oversight.test.ts`; full suite 200 green, `tsc` clean.

Deployed with dashboard image `mt4-quarantine-lane-20261027`
(`/api/ea?info=1` → v3.16 `e20f9d88`, `/api/health` 200, social warn pre-existing).
EA rollout order respected: signal-api image first (serves `quarantine_magic_number`
+ tagged signals), then dashboard (serves EA v3.16). Old EA + new server is
safe (no magic → live lane); new EA + old server degrades to live-only
(missing config key → default magic, untagged signals → live).
