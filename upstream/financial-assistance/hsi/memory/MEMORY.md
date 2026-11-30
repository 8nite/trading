---
date_modified: 2026-11-26
tags: [hsi, memory, index]
related: ["[[hsi-eod-flatten-2026-10-19]]", "[[hsi-event-gating-upgrade]]", "[[hsi-explore-fill-2026-09-04]]", "[[hsi-full-backtest-2026-07-13]]", "[[hsi-futures-econ-news-upgrade-2026-08-21]]", "[[hsi-history-fetch-stall-2026-07-22]]", "[[hsi-futu-sms-blackout-2026-11-09]]", "[[hsi-mirofish-gate-news-actionability-2026-11-14]]", "[[hsi-profitability-levers-2026-11-14]]", "[[hsi-pnl-reconcile-s1-cap-2026-11-20]]", "[[sleeve-registry]]"]
---

# HSI Memory Index

Durable knowledge for the HSI options paper-trading system. Daily ops live in
`ai-team/` (71 briefs + 71 decision notes, latest 2026-11-20); raw journals in
`trades/`. Topic files below hold cross-session learnings only — no duplicates
of the daily briefs.

## Exit & construction

- [[hsi-eod-flatten-2026-10-19]] — intraday-only CALLs (CLOSE_EOD ≥15:15 HKT) +
  entry-day DTE-urgency exemption; fixes CALL overnight-gap bleed (live
  saves: 2026-10-26 −14 EOD exit vs prior −30%…−60% stops; 2026-10-28
  +7 giveback exit on carried entry-day CALL; 2026-10-29→30 first EOD-flatten
  MISS held overnight, trailing-stopped +39 — counterpoint, rule stands;
  2026-10-30→11-02 weekend hold 23450000C trailing-stopped +23 (6th datapoint);
  2026-11-04 first s1_control flatten 24000000C x5 +115 (+13.7%, n=7:
  5 flatten-saves vs 2 hold-wins); 2026-11-05 second s1_control conversion
  24800000C x5 trailing-stopped +90 (+8.9%, n=8: prior 7 + 1 same-day
  trailing-stop win, +205 combined over two days).
- [[hsi-explore-fill-2026-09-04]] — s5_explore learning budget (~1 paper
  trade/day) through NO_EDGE stretches; attribution vs s1_control.

## Model & signals

- [[hsi-event-gating-upgrade]] — event gating + multi-horizon (3d/7d/14d/28d)
  architecture + IV-spike percentile detection.
- [[hsi-futures-econ-news-upgrade-2026-08-21]] — v07x: futures overnight-gap
  factor, econ-gate demotion, calendar expansion, Chinese news lexicon.
- [[hsi-full-backtest-2026-07-13]] — full-mimic backtest + diagnostics +
  confidence calibration.
- [[notes/hsi-profitability-fixes-2026-06-25]] — profitability audit: calibration,
  sizing, DTE window, time exits.
- [[notes/hsi-fixes-2026-06-27]] — trailing-stop, timezone, concentration, DTE fixes.
- [[hsi-mirofish-gate-news-actionability-2026-11-14]] — news actionability gate
  (thin-day sentiment → None, 0.08 weight redistributed) + MiroFish
  paper/SIMULATE risk-off/high-vol gate enabled 2026-11-26: provenance-complete
  rehearsal only, shrink larger sleeves, block whole-contract/quantity-one
  entries as `MIROFISH_BLOCK`; REAL/stale/partial/dry-run input stays neutral.
- [[hsi-profitability-levers-2026-11-14]] — regime-adaptive model weight
  (20-session IC → scale 0.25–1.0, shrink-only) + CLOSE_EOD P&L accounting fix
  + MiroFish collection armed (stale-seed fallback, headless `wait_for_commands:
  false`, status_key poll fix, first green 11-14); lifetime −724 HKD / −17 per
  trade, macro sole stable IC carrier (+0.17…+0.21).
- [[hsi-pnl-reconcile-s1-cap-2026-11-20]] — full-journal replay (106 files,
  5,353 rows): lifetime −3,917 HKD (not −724; expired-worthless −2,490
  included), journal CLOSED-sum + auto-expire is source of truth; per-contract
  sleeve P&L (s1 −72.6 vs s5 +6.4) rendered on `/hsi-options`; temporary s1
  cap `max_qty: 1` (revert at n=50 s1 closes); 11-20 s5 PUT take-profit
  +77.2% broker-confirmed +152 (s5 realized ≈+375).

## Ops & sleeves

- [[sleeve-registry]] — s1_control baseline, s2_spread / s4_ivsell paper windows,
  kill criteria, demote path (active since 2026-08-21).
- [[hsi-history-fetch-stall-2026-07-22]] — Futu/OpenD fetch stall 07-14→07-22,
  cron lesson.
- [[hsi-futu-sms-blackout-2026-11-09]] — five full-session blackouts (Futu
  OpenD SMS re-auth, 28/28 fetch FAILED each day, $0 by absence); fetch-gate
  safe abort validated at scale, human-action-required failure class, flat-book
  attestation fallback; outage days carry no distribution evidence. RESOLVED
  11-13 ~22:05 EST (human-in-loop SMS, daemon console
  `input_phone_verify_code`, GTWLog `Login successful`); three clean sessions
  11-16→11-18 (28/28 slots each, explore −12 EOD-flat / +34 unrealized hold /
  +119 take-profit, first all-PUT s1 session 11-18).

## Conventions

- Journal (`trades/*.jsonl`) is source of truth; state sidecars are rebuildable.
- Day P&L: read the journal, not the 07:30 UTC pnl snapshot — the snapshot
  races the EOD-flatten broker confirm (seen 2026-10-26, 2026-10-27; 11-05
  agreed only because the close confirmed 05:15 UTC — timing-dependent,
  journal stays source of truth either way).
- No-trade band [0.47, 0.53] (v07y); conviction gate 0.03; HOLD is default.
- Unreachable precheck files + auth-walled direct probes = UNKNOWN, never
  assume zero hsi-owned items (seen 11-18 actions queue).
- New durable findings go in a dated topic file here, never by duplicating a
  daily brief; run retain + graphify refresh after every update.
- Open watch (2026-11-13, RESOLVED 11-13 ~22:05 EST): Futu OpenD SMS
  re-auth completed with human-in-the-loop — daemon restarted (fresh login
  triggers the SMS), code entered via the daemon's own console command
  `input_phone_verify_code -code=<latest>` (bare codes are echoed but NOT
  executed; only the newest SMS is valid; in-band futu-api Verification
  proto is dropped while unverified; TIOCSTI injection blocked EIO).
  GTWLog `Login successful`, SDK ping + HSI snapshot green. Daemon stdin now
  fed from `/tmp/hsi-opend-in.fifo` with an infinite holder (reboot loses
  both — next SMS event needs the same dance; consider persisting in
  `hsi-gateway.sh`). Prior blackout detail (11-09→11-13, 28/28 fetch FAILED
  daily, $0 by absence) stays in [[hsi-futu-sms-blackout-2026-11-09]];
  next live session (Sun 17:15 HKT poller / Mon cron) resumes normal logic.
  Prior (2026-11-06): control CALL-lean 5 sessions (11-02 14/28 →
  11-03/11-04/11-05/11-06 28/28, conversions: 11-04 EOD-flatten +115, 11-05
  trailing-stop +90, +205 combined; 11-06 first zero-fill session, 28/28
  IV-gated ahead of US NFP, $0); conviction collapsed underneath (23/28
  below 0.150 gate vs zero on 11-05, mean conf 0.1188 — and the IV gate
   fires first in the pipeline, so all 28 skips record the IV reason even
   though 23/28 would have been CONVICTION_LOW-blocked anyway); no-fire streak
  broken (was 12 sessions since 10-16); degenerate count for `hsi.band-nudge`
  now 4 (11-03/04/05/06, needs ≥5 + backtest evidence); skew entry filed open in
  financial-assistance `scripts/ai-team/proposals.md`; second straight
  unanimous-majority session on 11-06.
