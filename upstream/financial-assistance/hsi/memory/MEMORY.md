---
date_modified: 2026-12-13
tags: [hsi, memory, index]
related: ["[[hsi-eod-flatten-2026-10-19]]", "[[hsi-event-gating-upgrade]]", "[[hsi-explore-fill-2026-09-04]]", "[[hsi-full-backtest-2026-07-13]]", "[[hsi-futures-econ-news-upgrade-2026-08-21]]", "[[hsi-history-fetch-stall-2026-07-22]]", "[[hsi-history-truncation-2026-11-24]]", "[[hsi-futu-sms-blackout-2026-11-09]]", "[[hsi-mirofish-gate-news-actionability-2026-11-14]]", "[[hsi-profitability-levers-2026-11-14]]", "[[hsi-pnl-reconcile-s1-cap-2026-11-20]]", "[[hsi-code-audit-fixes-2026-12-01]]", "[[hsi-fix-batch-2026-12-03]]", "[[hsi-live-readiness-fixes-2026-12-06]]", "[[hsi-iv-gate-taxonomy-fix-2026-12-08]]", "[[hsi-health-check-2026-12-10]]", "[[sleeve-registry]]"]
---

# HSI Memory Index

Durable knowledge for the HSI options paper-trading system. Daily ops live in
`ai-team/` (71 briefs + 71 decision notes, latest 2026-11-20); raw journals in
`trades/`. Topic files below hold cross-session learnings only — no duplicates
of the daily briefs.

## Exit & construction

- [[hsi-construction-routing-2026-12-13]] — buy/sell × call/put routing matrix
  by IV pctile + direction (naked buy low-IV, debit vertical mid-IV, defined-risk
  credit spread high-IV/no-edge; never naked short); live path is BUY-only
  single-leg and live `s4_ivsell` actually BUYS at IV≥0.75 (never schedule
  as-is); true spreads sim-only (S2 PF 0.11–0.33, S4 n=7–8) → shadow-log
  first, M4 promotion bar. Also fixes `_load_entry_costs` MONITOR-row identity
  clobber that silently disabled EOD CALL-flatten + max_hold_days (2026-12-09
  CALL held overnight → −79% STOP); regression test, 125 pytest pass.
  Same-day follow-up: EOD window widened to two slots (from_hkt 15:00);
  `scripts/shadow_spreads.py` first run (1y to 2026-12-11, seeds 42–44):
  s2 debit PF 0.19–0.29, s4 credit (M3 legs) PF 0.70–0.90 net-negative —
  M3 S4 magic did not replicate; both shadow_continue, now on ai-manager
  monthly job `cron_ybby2bmtmxlwpzrt` (13th 09:00 ET, verified exit 0).
  Signal audit (`signal_audit.py`, 2,062 rows/77d): no duplicate pairs
  (max |r|=0.34); blend cancelation = structural offsets (model mean 0.631
  vs TA 0.299) + dead volatility (sd 0.016). Recombine A/B
  (`signal_recombine_ab.py`, 73d): log-odds+expanding de-bias sd 0.038 vs
  journal 0.024, fired 31 vs 13, Brier 0.2475 vs 0.2520 — supportive, n too
  small to wire; **full_backtest A/B then REJECTED it**: 1y+conv-gate
  logodds_debias hit 48.1%/PF 1.06 vs relative 65.2%/PF 1.80 (weighted
  64.3%/1.71) — offsets carry regime info; mode stays default-off dead end,
  live v07y relative corroborated. Models snapshot/restored (retrain
  overwrites metrics.json — always snapshot around full_backtest).
  Trade audit (`trade_audit.py`): IV-spike veto REJECTED (s5-era post-spike
  PUT +31/trade = clean +32; all-era effect was legacy confounding); STOP
  fills median −17pp past trigger (7/19 beyond −20pp); underlying-stop
  A/B (`underlying_stop_ab.py`): 1.5×ATR dead (1/15 fired), 0.7×ATR14 fires
  5/15 stops at +26.7pts est Δ with 0/15 winner false-fires (daily-close) →
  intraday shadow now WIRED journal-only in monitor (spot via
  hsi_snapshot, entry spot/ATR set-once in state, `shadow_*` MONITOR fields,
  never drives exits; config kill switch; revisit at n≥20 fired); MiroFish
  gate audit (`mirofish_gate_audit.py`): INSUFFICIENT EVIDENCE — 30% of runs
  blocked but only 2 fired days since 11-26, applied-without-block never
  occurs at qty-1; rerun monthly; regime filter verified
  alive (484 pairs, IC +0.449, scale 1.0 correct, never yet shrunk).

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
- [[hsi-code-audit-fixes-2026-12-01]] — code audit batch: HKT-clock fix
  (`hkt_today`), cooldown hours bug, `or 0.5` → None-check in decision blend,
  pnl open-match + closed/expiry double-count fix (realized −4,101, 53 closes),
  daily-loss provisional-CLOSING leg, DTE defaults 4/11, weights-dict copy.
- [[hsi-fix-batch-2026-12-03]] — health-check follow-up: cooldown date-expiry
  + HKT clocks, None-order_id dedup, (code,order_id) close promotion, spread
  default 0.60, cron WORKDIR/HKT-hour portability (5 wrappers), fail-loud
  config + IV-history logging, dead Friday branch removal.
- [[hsi-live-readiness-fixes-2026-12-06]] — 50× HKD multiplier across sizing/risk/PnL/dashboard,  `strategy.live` small-start caps (`max_qty=1`, `max_open=1`, `max_pos=20k`, `spread=15%`),
  `SIMULATE`-only `s5_explore`, `15:00 HKT` EOD CALL entry cutoff, stale BUY order TTL cancel,
  `ACTIVE` account filter, DST-immune HKT cron schedule. `FUTU_ENVIRONMENT=SIMULATE` kept until
  `FUTU_TRADE_PWD` set and real account funded.
- [[hsi-iv-gate-taxonomy-fix-2026-12-08]] — `IV_EXTREME` restored to
  `SKIP_TAXONOMY` (61 historical IV blocks misfiled as OTHER, history kept
  immutable) + regression test + README horizons correction.
- [[hsi-health-check-2026-12-15]] — watcher bleed guard (step down on negative
  window net; budget file metrics refresh on HOLD — was stale 25d at +259),
  MIROFISH_BLOCK taxonomy requires directional row (79 no-edge mislabels),
  two wall-clock time-bomb tests pinned; conviction gate 0.15 judged correct
  (only 2 s1 trades lifetime, both conf>0.18 wins); 155 pytest green.
- [[hsi-health-check-2026-12-10]] — monitor positions-fetch retry
  (transient OpenD blip no longer kills a 15-min stop window),
  MiroFish `max_age_hours` 20→26 (afternoon sessions were always stale),
  `RotatingFileHandler` for `hsi.log` (27MB unbounded, prior full-disk
  outage) + cron-log gzip.

## Ops & sleeves

- [[sleeve-registry]] — s1_control baseline, s2_spread / s4_ivsell paper windows,
  kill criteria, demote path (active since 2026-08-21).
- [[hsi-history-fetch-stall-2026-07-22]] — Futu/OpenD fetch stall 07-14→07-22,
  cron lesson.
- [[hsi-history-truncation-2026-11-24]] — history parquet collapsed to 45 rows
  after squash move (gitignored data lost); 10y backfill to 2,460 rows +
  `history_days` 60→365 + `MIN_HISTORY_ROWS 150` depth guard.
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
