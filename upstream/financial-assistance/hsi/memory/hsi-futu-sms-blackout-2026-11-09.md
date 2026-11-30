---
title: Futu OpenD SMS-re-auth full-session blackout — 2026-11-09→11-13
date_modified: 2026-11-18
tags: [hsi, futu, opend, outage, data-fetch, cron, fetch-gate, attestation]
status: active
related: [hsi-history-fetch-stall-2026-07-22, sleeve-registry]
---

# Futu OpenD SMS-re-auth blackout — 2026-11-09→11-13 (Mon→Fri HKT sessions, 0/28 × 5)

## Symptom (day 1: 11-09)
Zero journal rows for date=2026-11-09 (`memory/trades/trades-2026-11-09.jsonl`
does not exist): all 28 cron slots of the Monday HKT session failed at the
fetch step. Futu OpenD quote context refused to connect with
`msg=SMS verification code required`; the fetch wrapper hit its 5-min timeout
(exit=124) and the cron aborted the signal run by design. First-ever occurrence
in `hsi-cron.log` (812 SMS-fail lines 11-08 + 1077 on 11-09, zero on any
earlier date; 0 FAILED fetches on 11-06). Failure started ~30 min into the
morning session and never recovered. Blast radius inside hsi: signal + monitor
+ pnl crons (same SMS loop / `[pnl] TIMED OUT`). Cross-checks
[[ai-team/2026-11-09-main]] (day 1), [[ai-team/2026-11-10-main]] (day 2).

## Extension (day 2: 11-10 — second straight total blackout)
Tuesday session 0/28 again (12 slots 11-09 21:00–23:45 EST + 16 slots 11-10
00:00–03:50 EST = full 02:00→08:50 UTC window); still
`msg=SMS verification code required`, fetch exit=124, clean fetch-gate aborts.
First two consecutive full-session misses in log history. Last
`signal_run_done` still 2026-11-06T08:45Z; `trades-2026-11-10.jsonl` absent.
Dashboard corroborates (`last run 94h ago`, `trades_30d: 14` unchanged);
monitor + pnl crons down the same way. Book presumed flat (journal-close +
`open_positions: 0`, unverified-by-pnl-cron day 2). 11-09's SMS-reauth
`pending_approvals` entry lapsed (count 0, no recorded decision) — re-filed
11-10 with new expiry per registry rule 4.

## Durable rules earned
- **Fetch-gate safe failure holds at full-session scale.** 28/28 clean aborts
  (12 + 16), no partial/stale signals printed, no partial writes. The abort
  path that was theory before 11-09 is now the validated behavior — same class
  of guard as the 07-22 `max_stale_days` refusal in
  [[hsi-history-fetch-stall-2026-07-22]], one layer earlier in the pipeline.
- **New failure class: human-action-required infra.** SMS re-auth needs a human
  with the Futu-linked phone; nothing in the fix allowlist matches it, so it
  goes to `pending_approvals` (manual_only, +24h expiry) and the risky-fix
  count stays untouched. Do not burn fix budget probing it from the agent side.
- **Flat-book attestation fallback.** With the pnl cron down, book state rests
  on journal-close (flat Friday) + dashboard `open_positions: 0`, flagged as
  unverified-by-pnl-cron. Next successful pnl run should reconcile
  (`closed=0, open_n=0, net=0`). No fills could have been priced without the
  feed, and none are recorded anywhere.
- **$0 by absence is not $0 by gating.** Unlike 11-06 (28 gated skips, $0 by
  IV-gate design), 11-09 printed nothing: IV regime unsampled (no iv_pct), NFP
  over, opportunity cost unknowable — no counterfactual, no distribution
  evidence either way. Outage days do **not** count toward degenerate-session
  tallies (`hsi.band-nudge` stays at 4: 11-03/04/05/06).
- **Window roll-off is not data loss.** `trades_30d` 17 → 14 across the
  weekend is three aged fills leaving the 30d window plus the blackout, not
  missing data.

## Extension (day 3: 11-11 — third straight total blackout)
Wednesday session 0/28 again (12 slots 11-10 21:00–23:xx EST + 16 slots 11-11
00:00–03:50 EST = full 02:00→08:50 UTC window); same SMS cause, uninterrupted
since 2026-11-08 21:00:35 EST, no human re-auth. Last `signal_run_done` still
2026-11-06T08:45Z; `trades-2026-11-11.jsonl` absent. Dashboard corroborates
(`last run 118h ago`, `trades_30d: 14` unchanged); monitor + pnl crons down
the same way. Book presumed flat (journal-close + `open_positions: 0`,
unverified-by-pnl-cron day 3). SMS-reauth `pending_approvals` lapsed without
human action two days running (not rejected) — re-filed 11-11 with new expiry
per registry rule 4. Cross-check [[ai-team/2026-11-11-main]].

## Extension (days 4–5: 11-12 Thu + 11-13 Fri — fifth straight total blackout)
Thursday 11-12 session 0/28 (12 slots 11-11 21:00–23:45 EST + 16 slots 11-12
00:00–03:50 EST); Friday 11-13 session 0/28 again (12 slots 11-12 21:00–23:45
EST + 16 slots 11-13 00:00–03:50 EST). Same SMS cause, uninterrupted since
2026-11-08 21:00:35 EST, no human re-auth. Last `signal_run_done` still
2026-11-06T08:45Z; `trades-2026-11-12.jsonl` and `trades-2026-11-13.jsonl`
absent. Dashboard corroborates (`last run 142h ago` Thu → `166h ago` Fri,
`trades_30d` 14 → 13 → 12 by window roll-off, not data loss);
`open_positions: 0`, book presumed flat (unverified-by-pnl-cron day 5).
SMS-reauth `pending_approvals` lapsed without human action four days running
(not rejected) — re-filed 11-12 and 11-13 with new expiry per registry
rule 4. Cumulative SMS-fail lines in hsi-cron.log: 7557 (Thu) → 9440 (Fri).
Fetch-gate held at 28/28 clean aborts all five days: no partial/stale
signals, no partial writes, scheduler on time throughout. Decisions
[[ai-team/2026-11-12-main]] + [[ai-team/2026-11-13-main]] both REVIEW
(infra flag, flat book — outage is not patience, not NO_EDGE).
Outage days carry no distribution evidence: `hsi.band-nudge` degenerate
count stays 4 (11-03/04/05/06); next live session re-enters normal
model-only logic, 11-09→11-13 are data gaps excluded from counting.

## Record-keeping gap CLOSED (11-11)
The "missing `proposals.md`" flag from the 11-09/11-10 briefs is resolved —
the file was never missing. The 11-06 §proposals follow-up lives at
`financial-assistance/scripts/ai-team/proposals.md` (11-03 open entry +
11-04/11-05/11-06 follow-ups, Status: open; verified by direct read 11-11).
Prior briefs searched only the hsi subtree and missed the scripts/ai-team
location. Lesson: cross-system artifacts live at the parent level — search
`financial-assistance/` before filing a missing-file flag.

## Resolution (11-13 ~22:05 EST, human-in-the-loop)

Re-auth completed live with the operator relaying SMS codes. Durable
procedure for the next event (daemon has no API for this; all in-band paths
fail — futu-api `Verification` proto is dropped while unverified, TIOCSTI
injection blocked EIO):

1. Restart OpenD (fresh upstream login = the SMS trigger; only the newest
   SMS is ever valid): kill daemon, start with **stdin from a FIFO**
   (`/tmp/hsi-opend-in.fifo`, infinite holder loop so no EOF), stdout to file.
2. Confirm `SMS verification code requested successfully` (GTWLog
   `~/.com.futunn.FutuOpenD/Log/GTWLog_0_*.log` is authoritative — daemon
   stdout lies by buffering).
3. Operator relays the **newest** SMS code; feed the daemon's own console
   command verbatim: `input_phone_verify_code -code=<code>` (bare codes are
   echoed at the `>>>` prompt but never executed — this burned two codes).
4. Verify: GTWLog `Login successful` + SDK ping + quote snapshot.

Do NOT run a full `run_signal.py` dry-run on a closed market to "test" —
it journals an off-session decision row. Quote ping + snapshot is sufficient
proof; the next scheduled cron resumes normally.

## Recovery confirmed (11-16 first live session)

Feed restored, 28/28 decision slots clean (0 fetch-FAILED, 0 SMS lines, all
`signal_exit=0`) — first clean session since 11-06. s1_control 27/27 HOLD
(NO_EDGE patience); s5_explore forced CALL filled and EOD-flattened
broker-confirmed −12 HKD (−8.39%), book flat, pnl-attested. Regime model
scale healthy (IC +0.352). Blackout over; outage days carry no distribution
evidence per the fetch-gate rule above.

## Recovery held (11-17 second clean session)

28/28 slots clean again (0 fetch-FAILED, all `signal_exit=0`); s1_control
25 HOLD + 3 late post-close PUTs correctly refused at execution
(`conviction_gate_skip` + `time_window_blocked` — decision-level fire with
`trade_blocked: false` but execution-level refuse is the layered gates
working as designed, not missed fills). s5_explore forced PUT filled and
held overnight (+34 HKD / +14.9% unrealized) — first overnight hold since
the blackout; EOD-flatten did not fire (PUT sleeve by design, see
[[hsi-eod-flatten-2026-10-19]]).

## Recovery closed (11-18 third clean session, best since blackout)

28/28 slots clean a third day; overnight PUT resolved at the +50% take rail
for **+119 HKD (+52.2%)** broker-confirmed, book flat — see
[[hsi-explore-fill-2026-09-04]] ledger (≈ +130 realized over 5 known fills)
and [[hsi-eod-flatten-2026-10-19]] PUT-path resolution. s1_control ran a
perfect 28/28 cadence with all 28 PUT-leaning refused at execution
(NO_EDGE by refusal, market-explained −1.18% gap day). Ops caveat: both
precheck files returned `unreachable` and direct `/api/actions` is
auth-walled, so the actions queue is UNKNOWN this run — unreachable ≠ zero.
