---
date_modified: 2026-10-06T00:45:00Z
tags: [ai-team, daily-brief, hsi, nightly, 2026-10-05, settlement, no-trade-band, fired-unfilled, no-quote]
status: completed
related: [brief-hsi-nightly, hsi-decision-cadence, no-trade-band, fired-unfilled, push-hsi, stale-order-review]
---

# HSI Nightly Heal Brief — 2026-10-05 (Monday live session)

Phase: nightly · System: hsi · Run ~20:41–20:45 EDT (2026-10-06T00:41–00:45Z).
Prechecks read: quality / actions / health / approvals / executions (all generated
2026-10-06T00:40Z). Daytime baseline: `brief-hsi.json` 04:36 EDT
(`status=warning`, `behavior_status=degraded`: 28/28 runs, 18 PUT leans all gated,
PUT exit bidless 3rd session, stale CALL order) + `decision-hsi.json` 05:03 EDT
(overall HOLD ×3 legs, stale-order watch carried). This note verifies the evening
settlement against that baseline.
Brief JSON: `/home/herbert/financial-assistance/.ai-team/brief-hsi-nightly.json`

**Path note:** the task template names `memory/ai-team/2026-10-05-nightly.md`, but that
path is already the MT4 nightly record (written 20:04 EDT) and `2026-10-05-nightly-fm.md`
is the FM record. Per the established collision precedent (`-fm`/`-mt4`/`-hsi` suffixes,
same as 2026-09-25/28/29/30 and 2026-10-01/02) this HSI record lives at
`2026-10-05-nightly-hsi.md` and `memory_path` in the brief JSON points here — nothing
was overwritten.

**Verdict: status=warning · behavior_status=degraded** — the full HKT session settled
cleanly on mechanics (28/28 decision runs 01:00–07:45 UTC, zero gaps, 28/28 full
11-key-signal + 10-key-weight rows, 0 out-of-band HOLDs, sidecars match journal,
push-hsi 03:35 landed, both daytime briefs emitted, 0 error-level lines in HSI logs
today, signal_exit=0, pnl exit 0 with telegram sent), but `degraded` is carried for
two live warnings: (1) the held PUT's exit quote missing a third straight session
(28/28 monitors NO_QUOTE bid=0, so +353 HKD / +194.0% is unrealized-only, DTE now 4
to 10-09 expiry); (2) the stale explore CALL order 8407749 (HK.HSI261009C24600000 ×1
@190 est, SUBMITTED 10-01) sat through a second full live session with zero
fill/cancel rows and zero journal mentions. No fix applied (nothing in the HSI
allowlist triggers); the two daytime manual_only approvals were consumed by the
executor as needs-agent no-ops with no evidenced human action, so both are carried
as fresh nightly pending approvals (new IDs, lineage noted).

## Behavior self-audit (expected vs actual, registry §hsi + nightly heal)

| Check (registry expectation) | Expected | Actual (nightly verify) | Verdict |
|---|---|---|---|
| Decision cadence (~28 runs, no missing hour) | ~28 runs 09:30–16:00 HKT | 28 decision rows 01:00–07:45 UTC every ~15 min, zero gaps; journal 84 rows (28 decision + 28 skip + 28 monitor, 0 trade/fill rows) | pass |
| Signal completeness (full 9-signal probs + weights) | every decision row full | 28/28 carry 11-key signals + 10-key weights; 0 missing | pass |
| No-trade band [0.47, 0.53] | every HOLD in-band | 10/10 HOLD in-band (range 0.4717–0.4872, avg fp 0.4694); 0 out-of-band | pass |
| Fired→filled | fired (unblocked) signals produce fills | 0 true fires: 18 PUT leans all gated downstream (18 IV-gate skips iv_pct 0.82–1.00 ≥ 0.75; 4 NO_EDGE; 6 expiry-concentration cap). Dashboard `fired signals filled` = pass | pass (see stale CALL warn below) |
| Fired-but-unfilled, carried | — | s5 explore CALL 8407749 (SUBMITTED 10-01 06:00 UTC) still open: 0 mentions of C24600000 in today's journal, no fill/cancel row, no monitor leg, no CALL sidecar — unfilled through a second live session | warn (carried, re-proposed) |
| State sidecars match journal | positions match journal | PUT sidecar (peak 618.0, +239.56%, giveback armed, updated 2026-10-05T01:00:05Z) matches journal peak; orphans `{}`; CALL correctly has no sidecar (no broker position); intermarket_cache fresh 03:45 | pass |
| push-hsi 03:35 landed | landed | mtime Oct 5 03:35:17 EDT; log `3403 trades, 3 state files, 400 iv/sentiment` ✓ | pass |
| Daytime briefs emitted | hsi-daily + hsi-decision | `brief-hsi.json` 04:36 EDT (warning/degraded) + `decision-hsi.json` 05:03 EDT (overall HOLD) present | pass |
| Log health | no new ERROR/FAIL/Traceback | 0 error-level lines in hsi-cron/hsi/monitor/pnl today; final runs `signal_exit=0`, `[pnl] OK`, telegram sent. 5 Tracebacks in hsi-monitor.log are all 2026-08-27 (`FutuError: position list failed: Network interruption`, recovered) — stale, not new | pass |
| Dashboard prechecks (00:40Z) | — | quality `trusted` (all incl. hsi 4/4); health `ok` (hsi 17 trades/30d, 2 open journal-view); actions 6 items (5 MT4 + exposure-concentration info); approvals 0; executions 0 | pass |
| Open P&L | sane | pnl run: realized +0, unrealized +353, net +353 HKD; broker-confirmed open = 1 (PUT P24450000, entry 182) | pass with exit-liquidity warn |
| Exit executability | closes fill when triggered | 28/28 monitor rows NO_QUOTE (bid=0, skipped); peak 618 never monetized; giveback 0.19 from +239.56% peak | warn (liquidity, by-design skip) |
| Approval-executor alive today | alive, no all-day death | 04:45 EDT run picked up both hsi approvals + reported ok (needs-agent); 10:30 + 13:15 runs likewise. Isolated unreachable-skips 10-02/10-04 only — no streak | pass |
| Late pipeline (adjacent) | eod/shadow/research/pushes/social land | FM EOD snapshot 16:33 ($96,260.54 +$170.61) ✓; regulatory-shadow 17:35 ✓; fm-research 18:05 ✓; push-stocks 19:00 (200 + marketQuotes 4) ✓; social-signals healthy thru 00:17Z ✓; futures-poll 20:30 live (HK.HSI2610 24266.0 pre_open) ✓ | pass |

## What went wrong / anomalies vs baseline

1. **PUT exit bidless third straight session (carried, re-proposed):** monitor shows
   28× NO_QUOTE (bid=0, "would close but bid=0 (no buyer); skipped") on
   HK.HSI261009P24450000. Peak 618.0 (+239.56% over entry 182) never monetized;
   current mark +353 (+194.0%). P&L unrealized-only. The 2026-10-02 tripwire for
   third-session persistence (set in the 10-02 nightly) has tripped — the daytime
   `hsi.appr-noquote-feed-2026-10-05` was approved 08:36Z, picked up by the executor
   04:45 EDT and reported `executed:true`, but the executor result was `needs-agent`
   (no mechanical mapping, no quote-feed change evidenced). Carried as
   `hsi.appr-noquote-feed-2026-10-05-nightly`.
2. **Stale fired-but-unfilled CALL into Tuesday (carried, re-proposed):** order 8407749
   (HK.HSI261009C24600000 ×1, est 190 HKD) SUBMITTED since 2026-10-01 06:00 UTC —
   placed into the closed holiday market, then untouched through two full live sessions
   (0 journal mentions on 10-02 and 10-05, no fill, no cancel, no monitor leg).
   Dashboard `open_positions=2` is journal-view (includes the SUBMITTED CALL);
   broker-confirmed open is 1 (PUT). A Tuesday-open fill could land far from the stale
   190 HKD ask. Daytime `hsi.appr-stale-call-2026-10-05` shares the same
   approved-then-needs-agent-no-op lineage (originals expire 2026-10-06T08:36:51Z but
   were already consumed/reported). Carried as
   `hsi.appr-stale-call-2026-10-05-nightly`. Nothing auto-cancelled: order lifecycle
   is outside the HSI fix allowlist.
3. **PUT-lean single-session distribution (expected, not degenerate):** 18 PUT + 10 HOLD
   with avg final_prob 0.4694 on a flat tape (futures closed 24015, −0.06%; cash
   24040.34, +0.28%). Conviction weak throughout (peak confidence 0.0671 vs 0.70
   floor; max edge distance 0.0131 < 0.03 gate); IV extreme all session (iv_pct
   0.82–1.00). One session, not ≥5-session degeneracy, so `hsi.band-nudge` (risky) is
   not triggered and no threshold change is proposed.
4. **Exposure-concentration info (report-only):** HSI CALL 50% / PUT 50% of HSI gross
   counts the SUBMITTED CALL at journal-view; broker-confirmed concentration is the
   single PUT. No action.
5. **Benign knowns / out-of-system shadows (no action):** ai-team-cron.log holds only
   MT4-brief-script unquoted-variable lines (`mt4-daily.sh:55`, `mt4-decision.sh:60`,
   `ai-team-common.sh:204`) — MT4-nightly scope, not in HSI allowlist → untouched.
   Closing-auction hard block at 07:45 UTC (`time_window_blocked`, next window Tue
   09:35 HKT) is by design. `pnl_cumulative_duplicate_close_skipped` (order 8195217)
   is dedup working. pull-social HTTP 403 retries and fm-mirofish forecast 502s are
   out-of-system with working fallbacks.
6. **No new deviations vs daytime baseline:** cadence, band, gates, sidecars, push,
   briefs, and logs all match the 04:36/05:03 EDT daytime picture; the two warns above
   were both already flagged intraday (now post-close confirmed).

## Fix attempts (allowlist only — 0 applied, cap 3 untouched)

| id | risk | status | before → after / verification |
|---|---|---|---|
| hsi.rebuild-state | safe | skipped (no-op, verified) | before: sidecars consistent with journal (PUT sidecar peak 618.0 exact-matches journal, orphans `{}`). after: unchanged. verification: positions match journal |
| hsi.repush | safe | skipped (no-op, verified) | before: dashboard hsi fresh (quality trusted 4/4, health ok, push-hsi 03:35 landed 3403 trades). after: unchanged. verification: /api/health hsi fresh |
| hsi.band-nudge | risky | not triggered | single-session 18 PUT/10 HOLD lean with weak conviction is not ≥5-session degeneracy with backtest support → no nudge |
| executions precheck | — | nothing to execute | approvals count=0, executions count=0 (00:40Z), both readable (no `error` gap); no APPROVED-but-unexecuted items |

Risky-fix count this run: 0/3. No rollback needed (nothing applied).

## Pending approvals (carried, unperformed — new nightly IDs, +24h)

1. `hsi.appr-stale-call-2026-10-05-nightly` (manual_only, expires 2026-10-07T00:45:00Z):
   human confirm-or-cancel of SIMULATE order 8407749 (BUY HK.HSI261009C24600000 ×1
   @190 est, SUBMITTED since 10-01, silent through two live sessions) ahead of the
   Tue 10-06 open; confirm broker order state vs journal. Impact: prevents a
   stale-price Tuesday fill far from the 190 HKD ask. Lineage: 10-02 approval
   (expired 10-03 undecided) → daytime 10-05 approval (approved 08:36Z, executor
   needs-agent no-op 04:45 EDT) → nightly carry.
2. `hsi.appr-noquote-feed-2026-10-05-nightly` (manual_only, expires 2026-10-07T00:45:00Z):
   human check of series quote feed for HK.HSI261009P24450000 and exit-handling
   decision (session-gate tolerance, limit-down tolerance, or manual close); the
   2026-10-02 third-session tripwire has tripped. Impact: cannot harvest +353 HKD
   unrealized winner; DTE 4 to 10-09 expiry. Lineage: daytime 10-05 approval →
   executor needs-agent no-op → nightly carry.

## Decisions

- Day settled clean mechanically: 28/28 runs, in-band decisions, gates held (IV +
  conviction + expiry-concentration + closing-auction), sidecars match, push landed,
  logs clean, pnl telegram sent.
- behavior_status `degraded` (exit-quote warn + stale-order warn; registry aggregate
  rule — not downgraded for familiarity).
- Nothing applied by the agent tonight (nothing appliable); two approved-but-
  unperformed human reviews carried with fresh IDs, not duplicated (queue verified
  empty, originals consumed).
- Tuesday watch: stale CALL at open, PUT quotability (DTE 4), IV persistence
  (0.82–1.00 all session).

## Quotes (evidence)

- `TRADING CRON END: 2026-10-05 03:45:32 EDT | signal_exit=0`
- `[2026-10-05 03:30:07 EDT] [pnl] OK` / `pnl_run_done: closed=0, open_n=1, realized=0, unrealized=353, net=353`
- `push-hsi mtime 2026-10-05 03:35:17 EDT: 3403 trades, 3 state files`
- `journal 2026-10-05: 84 rows (28 decision + 28 skip + 28 monitor), 0 trade rows`
- `PUT sidecar updated_at 2026-10-05T01:00:05Z: peak 618.0, giveback armed`
- `futures-poll 20:30: HK.HSI2610 last=24266.0 session=pre_open`
- `[2026-10-05 04:45:13 EDT] reported: hsi.appr-noquote-feed-2026-10-05 -> {"ok":true,...,"executed":true,...}` (and sibling stale-call report)
