---
title: AI team follow-ups — compactor daily, open_price check scoped, journal HKT fix
date_modified: 2026-08-06
tags: [ai-team, mt4, hsi, k8s, bugs-fixed, cron]
status: active
related: [ea-version-reporting-2026-08-06, ai-team-board-fixes-2026-08-05]
---

# AI team follow-ups applied (2026-08-06)

## 1. signals-compactor weekly → daily (k8s)

Store regrows ~1.5MB/hr (~2,650 lines/hr: EA poll heartbeats + bar ingests);
Sun-04:00Z weekly compaction couldn't keep up (manual compaction 2 days
running). Changed `schedule` in `~/signal-algo-trade/scripts/signals-compactor.yaml`
`0 4 * * 0` → `0 4 * * *`, applied to k8s. Safe: skips below 5MB/10k lines,
backs up + MD5-verifies, keeps 4 backups, prunes >1h-old log entries.

## 2. open_price=0 check scoped to last-24h (host registry)

EA re-syncs only a 24h closed-history window (`cutoff = TimeCurrent()-24h` in
SignalExecutor.mq4), and pre-v2.09 builds (before 2026-08-05) sent
open_price=0. All 230 flagged records are 2026-06-12 → 08-04 (verified via
positions API, none within last 24h) — pre-fix debt, cannot be backfilled from
the live EA. Updated `~/financial-assistance/scripts/ai-team/registry.md`
§mt4: check now scopes to `positions[].last_update_at` within 24h so the
brief agent stops false-flagging historical records.

## 3. journal.py HKT timezone fix (HSI)

`hsi/src/hsi/journal.py`: `date.today()` (host EDT) bucketed 09:00-11:45 HKT
morning runs into the PREVIOUS date's trades-*.jsonl (host EDT is +12h behind
HKT; at 09:00 HKT the EDT date is yesterday). Added `hkt_today()` =
`pd.Timestamp.now(tz="Asia/Hong_Kong").date()`, used in both `journal_skip`
and `journal_decision`. Verified: returns 2026-08-07 while host date is
08-06. Verify next trading day: all ~28 runs in trades-{hkt-date}.jsonl.

## Remaining open (unchanged)

XAUUSD overnight ack gap (EA offline 00:37-01:57Z — v2.10 live since ~15:36Z,
tonight is first test), BTCUSD 0 signals since H1 promotion, SPX500 silent 4d,
WTI concentration, FM external (investing.com 404, Alpaca SIP, dashboard
freshness), FM port-vol 412.7% anomaly.
