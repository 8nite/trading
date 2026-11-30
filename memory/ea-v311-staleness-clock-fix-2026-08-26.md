---
title: EA v3.11 staleness-guard clock-domain fix (round 3 precompile)
date_modified: 2026-08-26
tags: [ea, mt4, signaltrader, v311, staleness, clock-skew, timegmt, broker-offset, live-verify]
status: active
related: [INDEX, live-verify-round3-2026-08-25, mt4-signal-fix-2026-08-21]
---

# SignalTrader.mq4 v3.11 — staleness-guard clock-domain fix

Feature `ea-staleness-clock-fix` (milestone `ea-precompile-fixes-2`), 2026-08-26.

## The bug (field-proven)

v3.10's entry-price staleness guard in `ExecuteSignal` computed
`TimeCurrent() - signal.signalTime`. But the two operands live in DIFFERENT
clock domains:

- `signal.signalTime` = UTC. Parsed in `ParseSignalObject` from the API's
  RFC3339 `signal_time`/`published_at`: `StringReplace('-','.')`, `'T'→' '`,
  strip trailing `Z`, then `StringToTime()` → **naive-UTC epoch**.
- `TimeCurrent()` = BROKER time (UTC+3 on this account).

Every fresh signal therefore showed an apparent age of ~+3h (~10800s), exceeded
`g_stalenessMaxAgeSeconds=300` and was rejected + RememberProcessed — blocking
ALL fresh social AND engine executions on the installed v3.10 build.

Field evidence (from /api/v1/logs alone — the loud-failure design paid off):
WARN `REJECTED stale signal sig_20260826T001503_67ad435c6eac for WTI:
age=10850s threshold=300s` at 00:15:53Z on a signal published 44s earlier;
the excess is exactly the +3h broker offset.

## The fix (one line class, one clock domain)

```mq4
if(signal.signalTime > 0 && (int)(TimeGMT() - signal.signalTime) > g_stalenessMaxAgeSeconds)
{
   int ageSec = (int)(TimeGMT() - signal.signalTime);
   ...same WARN shape... RememberProcessed(signal.id); return;
}
```

`TimeGMT()` returns UTC epoch seconds — the matching domain for the UTC-parsed
signal timestamp. Guard logic otherwise unchanged: same named constant (300s),
same WARN (id/symbol/measured age/threshold), same RememberProcessed+return,
same position before OrderSend. Drift guard compares prices only — untouched.

Compile-risk precedent: `TimeGMT()` already exists in-file at
`BrokerTimeToUTC()`: `return brokerTime - (int)(TimeCurrent() - TimeGMT());`
— same builtin, same purpose (broker→UTC normalization). Same-file precedent.

## Version + deliverables

- `EA_VERSION` and `#property version` bumped TOGETHER to `"3.11"` (VAL-EA-074);
  version-history entry documents the fix with field evidence.
- Backup BEFORE edits: `SignalTrader.mq4.bak-v310-round3`
  (md5 c4f2a9941350a9b501183825c92e475d = the installed-v3.10 source).
- Post-edit diff vs backup: exactly 4 hunks (property string, EA_VERSION,
  history comment block, guard comment + 2 code lines). File 2096 editor lines
  (`wc -l` 2095 — no trailing newline).
- Deliverables (rebuilt this round — `/tmp/mt4-mission/` had been wiped; see
  gotcha below): trace table `/tmp/mt4-mission/ea-trace-table.md` (zero
  unqualified "neither" rows; changed rows re-verified line-by-line),
  install note `/tmp/mt4-mission/ea-install-note.md` (8 VAL-EA-076 items,
  expected first log `Starting v3.11`), harness
  `/tmp/mt4-mission/ea-harness.py`. Copies in mission evidence dir
  `evidence/ea-precompile-fixes/ea-staleness-clock-fix/`.

## Gotchas learned this round

- **/tmp is wiped between milestones.** The original 1181-line ea-harness.py,
  trace table and install note from Aug-21 were gone. They were rebuilt from
  the surviving records (handoff JSONs, `validation/*/user-testing/flows/*.json`,
  evidence excerpts). Keep durable copies of mission deliverables under the
  mission's `evidence/` tree, not only in /tmp.
- **Rebuilt harness prints 97 checks vs the original 100** — same Group A
  VAL-EA-001..030 surface, slightly different internal granularity.
  Two consecutive runs: 97 PASS / 0 FAIL each (fresh store per run).
- Server contract details that bit during the rebuild (all pinned in the
  harness now): LONG needs SL BELOW entry (semantic validation → 400);
  CLOSE publishes are refused by the risk gate with 409 UNKNOWN_POSITION
  unless an OPEN position exists for that symbol (sync one first; ticket must
  be a STRING); instruments response carries a plain `symbols` name array;
  GET `/api/v1/signals/{id}` wraps as `{success,signal}`; ack responses carry
  `{success,ack:{acked_at,...}}`; Go marshals timestamps RFC3339Nano
  (fractional seconds optional); engine take_profit may carry a tiny zone
  buffer offset (+0.0075 on the 2057 fixture).
- Engine-signal generation via ingest REQUIRES `DEFAULT_SIGNAL_TTL=60m`
  (the crafted series' signal_time lands ~24min before its last bar).
- min_signal_interval (120s) is measured from the FIRST publish of that
  symbol/timeframe, not from suite start.

## Install state / what happens next

- Source ready; user must compile in MetaEditor + reinstall (mission pauses).
  Expected first log: `Starting v3.11`; `/healthz` should then report
  `runtime.agents.trader.ea_version="3.11"` (VAL-EA-085 re-check).
- The dedup ring holds `sig_20260826T001503_67ad435c6eac` for 72h — it will
  NOT re-execute after install even though it stays offerable. The headline
  test is the next FRESH social signal (Wednesday 13:15-local window, 17:15Z).
- After install, re-run the blocked time-gated list: VAL-EA-086/087/088/092/
  094-field/097/104, VAL-CROSS-001/002/004/015/017.
