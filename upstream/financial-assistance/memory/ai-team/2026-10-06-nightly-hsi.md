---
date_modified: 2026-10-07T00:45:00Z
tags: [ai-team, daily-brief, hsi, nightly, 2026-10-06, settlement, trail-harvest, stale-order]
status: completed
related: [brief-hsi-nightly, hsi-decision-cadence, no-trade-band, fired-unfilled, push-hsi, stale-order-review]
---

# HSI Nightly Heal Brief — 2026-10-06 (Tuesday live session)

Phase: nightly · System: hsi · Run ~20:40–20:45 EDT (2026-10-07T00:40–00:45Z).
Prechecks read: quality / actions / health / approvals / executions (all generated
2026-10-07T00:40Z). Daytime baseline: `brief-hsi.json` 04:37 EDT
(`status=warning`, `behavior_status=degraded`: 28/28 HOLD runs, trailing-stop
harvest +75 HKD, fresh explore PUT opened, stale CALL order carried) +
`decision-hsi.json` 05:03 EDT (overall HOLD ×3 legs incl. stale-order watch).
This note verifies the evening settlement against that baseline.
Brief JSON: `/home/herbert/financial-assistance/.ai-team/brief-hsi-nightly.json`

**Path note:** the task template names `memory/ai-team/2026-10-06-nightly.md`, but that
path belongs to the MT4 nightly record by repo convention (cf. 10-01/02/05, where the
plain `-nightly.md` is MT4 and HSI uses the `-hsi` suffix; FM's 10-06 record is
`2026-10-06-nightly-fm.md`). Per that precedent this HSI record lives at
`2026-10-06-nightly-hsi.md` and `memory_path` in the brief JSON points here —
nothing was overwritten.

**Verdict: status=warning · behavior_status=degraded** — the full HKT session settled
cleanly on mechanics (28/28 decision runs 01:00–07:45 UTC, zero gaps, 28/28 full
11-key-signal + 10-key-weight rows, 0 band violations, sidecars match journal,
push-hsi 03:35 landed, both daytime briefs emitted, 0 error-level HSI log lines,
all crons exit 0, pnl realized +75 / unrealized −18 / net +57), with one genuine
improvement vs yesterday (the 3-session-unquotable PUT was trailing-stop harvested
for +75 HKD broker-confirmed, and a fresh explore PUT was opened-and-filled same
session). `degraded` is carried for exactly one live warning: the stale explore
CALL order 8407749 (SUBMITTED 10-01, zero journal mentions again today) enters its
fourth live session Wednesday with expiry 10-09 now 3 days out. No fix applied
(nothing in the HSI allowlist triggered); the daytime manual_only approval was
consumed by the executor as a needs-agent no-op with no evidenced human action, so
it is carried as a fresh nightly pending approval (new ID, lineage noted).

## Behavior self-audit (expected vs actual, registry §hsi + nightly heal)

| Check (registry expectation) | Expected | Actual (nightly verify) | Verdict |
|---|---|---|---|
| Decision cadence (~28 runs, no missing hour) | ~28 runs 09:30–16:00 HKT | 28 decision rows 01:00–07:45 UTC every ~15 min, zero gaps; journal 68 rows (28 decision + 27 skip + 12 monitor + 1 trade) | pass |
| Signal completeness (full 9-signal probs + weights) | every decision row full | 28/28 carry 11-key signals + 10-key weights (stable superset; registry 9-signal wording stale, noted before) | pass |
| No-trade band [0.47, 0.53] | every HOLD in-band | 28/28 HOLD range 0.4949–0.5004, avg 0.4998; 0 out-of-band | pass |
| Fired→filled | fired (unblocked) signals produce fills | 0 s1_control fires (28 HOLD); explore PUT 8431470 fired-and-filled same session; dashboard `fired signals filled` = pass | pass |
| Old-PUT exit (10-05 NO_QUOTE warning) | — | Trailing-stop close of HK.HSI261009P24450000 ×1, +41.2% / +75 HKD realized, order 8429347 broker-confirmed. 10-05 noquote approval moot, not re-proposed | pass (resolved) |
| Fresh explore PUT | — | HK.HSI261016P24050000 ×1 @216 (order 8431470 SUBMITTED→filled), monitored same session, −11.6% / −18 unrealized at close; sidecar peak 218.0 matches journal | pass (live probe, within bands) |
| Fired-but-unfilled, carried | — | s5 explore CALL 8407749 (SUBMITTED 10-01 06:00 UTC) still open: 0 mentions of C24600000/8407749 in today's journal, no fill/cancel row, no monitor leg, no CALL sidecar — unfilled through a third live session | warn (carried, re-proposed) |
| State sidecars match journal | positions match journal | 261016 sidecar (peak 218.0, updated 06:15 UTC) matches journal; orphans `{}`; CALL correctly has no sidecar; intermarket_cache fresh | pass |
| push-hsi 03:35 landed | landed | log tail `3443 trades, 3 state files, 400 iv/sentiment, 63 skipped (checkpoint)` ✓ | pass |
| Daytime briefs emitted | hsi-daily + hsi-decision | `brief-hsi.json` 04:37 EDT (warning/degraded, 10 checks) + `decision-hsi.json` 05:03 EDT (overall HOLD) present; ingest POSTs 200; hsi-decision log `agent_rc=0 emit_rc=0` | pass |
| Log health | no new ERROR/FAIL/Traceback | 0 error-level lines dated 10-06 across hsi-cron/hsi/monitor/pnl; signal/monitor/pnl crons all exit 0; 07:45 closing-auction block normal EOD | pass |
| Dashboard prechecks (00:40Z) | — | quality `trusted` (all 7 incl. hsi 4/4); health `ok` (hsi 18 trades/30d, 2 open journal-view); actions 6 items (4 MT4-critical/warn + exposure info + open-price info); approvals 0; executions 0, all readable | pass |
| Open P&L | sane | pnl run 07:30 UTC: realized +75, unrealized −18, net +57; broker-confirmed open = 1 (PUT P24050000); dashboard open_positions=2 is journal-view (includes SUBMITTED CALL) | pass with stale-CALL warn |
| Approval-executor alive today | alive, no all-day death | 04:45 EDT run picked up hsi.appr-stale-call-2026-10-06 + reported ok (needs-agent); 10:15 run likewise for MT4 item. No `dashboard unreachable` streak | pass |
| Late pipeline (adjacent) | eod/shadow/research/pushes/social land | FM EOD snapshot 16:33 ($96,411.78 +$173.96) ✓; regulatory-shadow 17:35:15 completed ✓; fm-research pipeline done 18:13:38 ✓; push-stocks 19:00 (2026-10-06, 200 + marketQuotes 4) ✓; social-signals healthy thru 00:15Z (pushes ok, 0 open) ✓; futures-poll 20:30 live (HK.HSI2610 24272.0 pre_open) ✓ | pass |
| MT4 cross-check | healthy | precheck mt4 ok (5 strategies, 130 active, stale_symbols=0); signal-api /healthz: trader healthy v3.15, all 5 symbols fresh, risk gate ACTIVE | pass |

## What went wrong / anomalies vs baseline

1. **Stale fired-but-unfilled CALL into Wednesday (carried, re-proposed):** order 8407749
   (HK.HSI261009C24600000 ×1, est 190 HKD) SUBMITTED since 2026-10-01 06:00 UTC —
   placed into the closed holiday market, then untouched through three full live
   sessions (0 journal mentions on 10-02, 10-05, and again 10-06; no fill, no cancel,
   no monitor leg). Dashboard `open_positions=2` is journal-view (includes the
   SUBMITTED CALL); broker-confirmed open is 1 (PUT). A Wednesday-open fill could
   land far from the stale 190 HKD ask, and expiry 10-09 is now 3 days out. The
   daytime `hsi.appr-stale-call-2026-10-06` was approved-consumed by the executor at
   04:45 EDT and reported `executed:true`, but the executor result was `needs-agent`
   (no mechanical mapping, no order-state change evidenced, no human decision
   recorded). Carried as `hsi.appr-stale-call-2026-10-06-nightly`. Nothing
   auto-cancelled: order lifecycle is outside the HSI fix allowlist.
2. **ai-team-cron stderr spam (shared infra, report-only):** `ai-team-cron.log` tail is
   dominated by `ai-team-common.sh: line 204: errors: command not found` + `syntax
   error near unexpected token newline` + stray `mt4-symbol-starvation` /
   `SignalTrader` / `api-strategy-engine: command not found` lines. All of today's
   briefs still emitted (hsi daily 04:37 + decision 05:02, fm morning/main/eod/
   nightly, mt4 10:05), so this is cosmetic cron-harness noise, not a pipeline
   failure. Out of the HSI fix allowlist; no approval filed (would be spam) —
   flagged here for the owning agent. First nightly mention; watch whether it recurs.
3. **Benign knowns (not anomalies):** Alpaca SIP bar-feed denials with yfinance
   fallback (FM scope, recurring subscription-tier limit); `pull-social.log` HTTP 403
   bursts (social scope, retries then give-up per ticker); fm-mirofish forecast 502s
   (third day, sidecar/ingest unaffected); SMLR delisted 404s in sleeve universe.
   None touch HSI mechanics.

## Fix attempts

- `hsi.rebuild-state` (safe): **skipped** — trigger not met (sidecars consistent with
  journal: 261016 peak 218.0 matches, orphans {} empty, intermarket_cache fresh).
- `hsi.repush` (safe): **skipped** — trigger not met (dashboard hsi fresh: health ok,
  quality trusted 4/4, push-hsi 03:35 landed).
- Precheck executions queue: approvals count=0, executions count=0, both readable —
  nothing APPROVED-but-unexecuted to execute. No-op by check, not by assumption.
- Risky fixes applied: 0 (blast-radius cap untouched). No band/threshold nudge:
  distribution is not degenerate (28/28 HOLD inside a 0.0055-wide band is the
  no-trade policy working, not a funnel failure) and no backtest evidence was cited.

## Pending approvals (carried, 1)

- `hsi.appr-stale-call-2026-10-06-nightly` (manual_only, expires 2026-10-08T00:45Z):
  human confirm or cancel SIMULATE order 8407749. Lineage: 10-02 proposal → expired
  10-03 undecided → 10-05 proposal → expired 10-06T08:36:51Z undecided →
  10-06 daytime proposal → executor-consumed 04:45 EDT as needs-agent no-op (no human
  decision evidenced). Fourth live session Wednesday; DTE 3 to 10-09 expiry.

## Decisions

- No autonomous order action tonight (outside allowlist; SIMULATE venue anyway).
- 10-05 NO_QUOTE approval closed as moot (position harvested +75); not re-proposed.
- Tomorrow (Wed 10-07 HKT): watch fresh PUT P24050000 (−11.6% at close, DTE 10) for
  trail/quote behavior, and whether the stale CALL finally resolves or needs the
  human decision this approval requests.
