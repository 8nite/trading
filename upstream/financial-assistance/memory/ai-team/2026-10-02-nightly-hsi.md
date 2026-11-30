---
date_modified: 2026-10-03T00:42:33Z
tags: [ai-team, daily-brief, hsi, nightly, 2026-10-02, settlement, no-trade-band, fired-unfilled, no-quote, weekend-risk]
status: completed
related: [brief-hsi-nightly, hsi-decision-cadence, no-trade-band, fired-unfilled, push-hsi, stale-order-review]
---

# HSI Nightly Heal Brief — 2026-10-02 (Friday, first live session post-holiday)

Phase: nightly · System: hsi · Run ~20:42 EDT (2026-10-03T00:42Z).
Prechecks read: quality / actions / health / approvals / executions (all generated
2026-10-03T00:40Z). Daytime baseline: `brief-hsi.json` 04:38 EDT
(`status=warning`, `behavior_status=degraded`: 28/28 runs, 15 PUT leans all gated,
PUT exit bidless, stale CALL order) + `decision-hsi.json` 05:03 EDT (overall HOLD ×3
legs, stale-order watch carried). This note verifies the evening settlement against
that baseline.
Brief JSON: `/home/herbert/financial-assistance/.ai-team/brief-hsi-nightly.json`

**Path note:** the task template names `memory/ai-team/2026-10-02-nightly.md`, but that
path is already the generic nightly record (written 20:07 EDT). Per the established
collision precedent (`-fm`/`-mt4`/`-hsi` suffixes, same as 2026-09-25/28/29/30 and
2026-10-01) this HSI record lives at `2026-10-02-nightly-hsi.md` and `memory_path` in
the brief JSON points here — nothing was overwritten.

**Verdict: status=warning · behavior_status=degraded** — the full HKT session settled
cleanly on mechanics (28/28 decision runs, zero gaps, 28/28 full signal/weight rows,
0 out-of-band HOLDs, sidecars match journal, push-hsi landed, both daytime briefs
emitted, zero error-level lines in HSI logs), but `degraded` is carried for two live
warnings: (1) yesterday's fired-but-unfilled explore CALL (order 8407749,
HK.HSI261009C24600000 ×1 @190 est, SUBMITTED 10-01) sat through the entire live Friday
session with zero fill/cancel rows and zero journal mentions, and now carries weekend
gap risk into the Mon open — escalated to a manual_only pending approval; (2) the open
PUT's take-profit exit was unexecutable all session (26/28 monitor rows NO_QUOTE,
bid=0), so the +400 HKD (+219.8%) P&L is unrealized-only. No fix applied (nothing in
the HSI allowlist triggers); 1 weekend-review item proposed for human approval.

## Behavior self-audit (expected vs actual, registry §hsi + nightly heal)

| Check (registry expectation) | Expected | Actual (nightly verify) | Verdict |
|---|---|---|---|
| Decision cadence (~28 runs, no missing hour) | ~28 runs 09:30–16:00 HKT | 28 decision rows 01:01–07:45 UTC every ~15 min, zero gaps; journal 84 rows (28 decision + 28 skip + 28 monitor, 0 trade/fill rows) | pass |
| Signal completeness (full 9-signal probs + weights) | every decision row full | 28/28 carry signals (11 keys) + weights; 0 missing | pass |
| No-trade band [0.45, 0.55] | every HOLD in-band | 13/13 HOLD in-band (final_prob range 0.4555–0.5006, avg 0.4767); 0 out-of-band | pass |
| Fired→filled | fired (unblocked) signals produce fills | 0 true fires today: 15 PUT leans all gated downstream (13 NO_EDGE / 5 CONVICTION_LOW / 10 IV_EXTREME skips; 31 iv_gate_block log hits; 15:45 HKT closing-auction hard block). Dashboard `fired signals filled` = pass | pass (see stale CALL warn below) |
| Fired-but-unfilled, carried | — | s5 explore CALL 8407749 (SUBMITTED 10-01 06:00 UTC) still open: 0 mentions of C24600000 in today's journal, no fill/cancel row, no monitor leg, no CALL sidecar — unfilled through a full live session | warn (carried, escalated — weekend gap) |
| State sidecars match journal | positions match journal | PUT sidecar (peak 582.0, +219.78%, giveback armed, updated 03:00 UTC) matches journal peak; orphans `{}`; CALL correctly has no sidecar (no broker position) | pass |
| push-hsi 03:35 landed | landed | mtime Oct 2 03:35:39 EDT; log `3363 trades, 3 state files, 400 iv/sentiment` ✓ | pass |
| Daytime briefs emitted | hsi-daily + hsi-decision | `brief-hsi.json` 04:38 EDT (warning/degraded) + `decision-hsi.json` 05:03 EDT (overall HOLD) present | pass |
| Log health | no new ERROR/FAIL/Traceback | 0 error-level lines in hsi-cron/monitor/pnl today; final runs `signal_exit=0`; only expected warnings (iv_gate_block, time_window_blocked, yf_empty CNH=X with fallback) | pass |
| Dashboard prechecks (00:40Z) | — | quality `trusted` (all incl. hsi); health `ok` (hsi 17 trades/30d, 2 open journal-view); actions 7 items (6 MT4 + 1 HSI exposure-concentration info); approvals 0; executions 0 | pass |
| Open P&L | sane | pnl run: realized +0, unrealized +400, net +400 HKD; broker-confirmed open = 1 (PUT P24450000, entry 182) | pass with exit-liquidity warn |
| Exit executability | closes fill when triggered | 26/28 monitor rows NO_QUOTE (bid=0, skipped); 1 CLOSE_DEFERRED (pre_open session guard, bid 302/ask 390 seen 01:15 UTC); peak 582 never monetized | warn (liquidity, by-design skip) |
| Approval-executor alive today | alive, no all-day death | pickups+reports 04:45/05:00/10:17/10:18/13:15 EDT all reported ok (one 04:45 report 404 retried clean 05:00); single `dashboard unreachable` skip 19:48, prior one Sep 19 → no streak | pass |

## What went wrong / anomalies vs baseline

1. **Stale fired-but-unfilled CALL into the weekend (carried, now escalated):** order
   8407749 (HK.HSI261009C24600000 ×1, est 190 HKD, delta 0.54, forced s5 explore) has
   been SUBMITTED since 2026-10-01 06:00 UTC — placed into the closed holiday market,
   then untouched through today's entire live session (0 journal mentions, no fill, no
   cancel, no monitor leg). Dashboard `open_positions=2` is journal-view (includes the
   SUBMITTED CALL); broker-confirmed open is 1 (PUT). Friday's session close + weekend
   gap means a Monday-open fill could land far from the stale 190 HKD ask. This
   morning's executor item `hsi.stale-order-2026-10-02` (human review pre-open) was
   reported executed, but the post-close state is new information — hence one fresh
   manual_only pending approval for weekend review (cancel/amend/confirm at Mon open +
   confirm broker order state vs journal). Nothing auto-cancelled: order lifecycle is
   outside the HSI fix allowlist.
2. **PUT exit bidless all session (live liquidity, by-design handling):** monitor shows
   26× NO_QUOTE (bid=0, "would close but bid=0 (no buyer); skipped"), peak 582.0
   (+219.78% over entry 182) never monetized; the one quoted row (01:15 UTC, bid 302 /
   ask 390, +65.9%) was correctly deferred by the pre_open session guard. P&L
   unrealized +400 / net +400 HKD is quote-derived, not locked. No system fault — the
   guard did its job — but Monday follow-through is the watch item.
3. **PUT-lean distribution on a post-holiday gap day (expected, not degenerate):**
   15 PUT + 13 HOLD with avg final_prob 0.4767 on cash gap −2.955% (fut 23886.0 / cash
   23927.75 vs prev close 24613.27; TA BEAR, RSI 31.2, ADX 18.3; session ret −0.731%).
   Single-session lean, conviction weak/split (max edge distance ~0.0145), gates held —
   this is one session, not ≥5-session degeneracy, so `hsi.band-nudge` (risky) is not
   triggered and no threshold change is proposed.
4. **Exposure-concentration info (report-only):** HSI CALL 50% / PUT 50% of HSI gross
   counts the SUBMITTED CALL at journal-view; broker-confirmed concentration is the
   single PUT. No action.
5. **Benign knowns / out-of-system shadows (no action):** ai-team-cron.log holds only
   MT4-brief-script unquoted-variable lines (`mt4-daily.sh:55`, `mt4-decision.sh:60`,
   mtime 10:18) — MT4-nightly scope, not in HSI allowlist → untouched. FM EOD sleeve
   engine exited 124 (non-fatal; SMLR delisted 404s) with snapshot + black-swan scan
   still flushing clean; Alpaca SIP warnings all fell back to yfinance (benign known);
   pull-social HTTP 403 retries and fm-mirofish forecast 502s are out-of-system with
   working fallbacks. Single 19:48 executor unreachable skip is not a streak.
6. **No new deviations vs daytime baseline:** cadence, band, gates, sidecars, push,
   briefs, and logs all match or improve on the 04:38/05:03 EDT daytime picture; the
   two warns above were both already flagged intraday (now post-close confirmed).

## Fix attempts (allowlist only — 0 applied, cap 3 untouched)

| id | risk | status | before → after / verification |
|---|---|---|---|
| hsi.rebuild-state | safe | skipped (no-op, verified) | before: sidecars consistent with journal (PUT sidecar peak 582 matches journal, orphans `{}`). after: unchanged. verification: positions match journal |
| hsi.repush | safe | skipped (no-op, verified) | before: dashboard hsi fresh (quality trusted, health ok, push-hsi 03:35 landed 3363 trades). after: unchanged. verification: /api/health hsi fresh |
| hsi.band-nudge | risky | not triggered | single-session 15 PUT/13 HOLD lean with weak conviction is not ≥5-session degeneracy with backtest support → no nudge |
| executions precheck | — | nothing to execute | approvals count=0, executions count=0 (00:40Z); no APPROVED-but-unexecuted items |

## Pending approvals

1. `hsi.appr-stale-call-2026-10-02` (manual_only, expires 2026-10-03T20:42:33-04:00):
   human weekend review of Futu SIM order 8407749 (HK.HSI261009C24600000 ×1,
   SUBMITTED since 10-01, est 190 HKD) — confirm still wanted for Mon 10-05 open,
   amend, or cancel; confirm broker order state vs journal. Impact: prevents a
   stale-price Monday fill far from the 190 HKD ask. This supersedes the pre-open
   `hsi.stale-order-2026-10-02` (reported executed this morning) with post-close state.

## Verdict

- status: **warning** · behavior_status: **degraded** — mechanics fully settled (28/28
  runs, in-band decisions, gates held, sidecars match, push landed, logs clean); the
  grade reflects the two live warnings (stale CALL unfilled into the weekend with a
  fresh manual review proposed; PUT exit bidless all session so +400 HKD is
  unrealized-only). No capital risked after hours beyond the carried PUT (entry 182,
  DTE 7). No fixes applied; nothing APPROVED awaiting execution.
