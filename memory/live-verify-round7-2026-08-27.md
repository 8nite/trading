---
title: live-verify round 7 — Tue-Wed window completed with ZERO publishes; gates held all entries
date_modified: 2026-08-27
tags: [mt4, live-verify, social-gates, hysteresis, validation, window-watch]
status: active
related: [live-verify-round5-interim-2026-08-26, ea-v311-staleness-clock-fix-2026-08-26, social-gates-v3-2026-08-22, mt4-signal-fix-2026-08-21]
---

# live-verify round 7 — final window watch (2026-08-27, all UTC)

Round 7 (post model-provider recovery, GLM worker) ran 01:54Z–02:52Z inside the tail of the
Tue-Wed social window (17:15Z–02:45Z). Gate PASSED on entry: trader `ea_version=3.11` healthy
(age 31s→22s at exit), all 5 bars fresh, zero stale symbols — the terminal restart held all
night. **The window closed at 02:45Z with ZERO social publishes across all 20 runs**, so the
fresh-execution set (VAL-EA-086/087/092, VAL-CROSS-001/002/017/028, VAL-EA-088 conditional)
remains unverifiable — no signal was ever offered to the EA. This is entry-gate absence, not an
EA rejection and not a pipeline failure: every cron run executed, read 4 symbols, pushed traces
and dashboard state.

## Why zero publishes (cron-log forensics, 20 runs)

- 17:15Z run: 1 publish attempt — CLOSE WTI (svc-decay) → HTTP 409 UNKNOWN_POSITION →
  orphan-close branch marked the trade CLOSED, no retries (known-correct M2 behavior; this was
  the last open social trade, ledger now 0 open).
- 17:45Z–23:45Z (13 runs): 1–3 symbols `spike=True` each run but all held at the
  **hysteresis-plateau** gate (band unchanged → `continue` before any log line; trace-only
  reason `hysteresis-plateau`). Notable: XAUUSD svc froze at 0.6993, BTCUSD at 5.6895 from
  00:15Z — the dashboard snapshot (polled every 30m by pull_social) is quasi-static overnight,
  so the band never transitions.
- 00:15Z run: the plateau RELEASED (fresh snapshot) → 4/4 spike=True, first real gate
  evaluations: USDINDEX `skipped — no price confirmation`, WTI `skipped — SL dist 0.06943 <
  5×spread`. XAUUSD/BTCUSD fell below svc/polarity entry thresholds with the new readings.
- 00:45Z–02:45Z (5 runs): back to hysteresis-plateau holds on all four symbols.
- Totals: 52 spike=True readings, 2 gate-skip lines, 0 OPEN publishes, 1 CLOSE attempt (409).

Conclusion: **the gates did their job** — no entry met spike+svc+polarity+confirmation+SL-floor
simultaneously. The pipeline is healthy end-to-end up to the publish step; there was simply no
qualifying market entry tonight.

## Standing passes re-stamped this round

- VAL-EA-085: ea_version 3.11, healthy at 01:54Z and 02:50Z (age 22s).
- VAL-EA-089: WARN `count=17` (`?level=WARN&source=SignalTrader`), oldest 2026-08-26T04:00:26Z;
  ERROR 0 with no ERROR-class failure in the window (VAL-EA-090 second branch).
- VAL-EA-091: across a 1000-entry INFO epoch (573 SignalTrader), ZERO failure/skip-class
  messages at INFO — classification clean.
- VAL-EA-104 / VAL-EA-092-negative: ZERO positions opened since v3.10 install (2026-08-21
  22:18Z); total positions still 462; social-svc CONSUMED lifetime still 0 (consistent — no
  publish, no execution, no phantom).
- VAL-EA-096: `/api/v1/config` serves the renamed keys (`max_risk_pct_of_balance`,
  `poll_interval_seconds=5` …) — round-4/5 verified the EA's Config line mirrors them.
- Dashboard live: `/api/health` overall ok, mt4 ok (`stale_symbols: 0`); `/api/actions` 5 items
  with correct detectors firing (execution-gap 3 expired/7d incl. social, stuck-pending 1 =
  `sig_20260826T001503` ACTIVE>24h — correct, it IS stuck-pending by design until TTL).

## Engine drought continues (VAL-EA-088 still deferred)

Engine trace lines every ~30s: `signals=0 published=0`, e.g. SPX500 M1 `zones=18 breakouts=1
signals=0`, BTCUSD H1 `breakouts=12 signals=0` — the strategy finds breakouts but every candidate
is refused downstream (session/risk/duplicate filters) or below entry thresholds. Last engine
signal generated Aug 24 08:49Z. Per standing policy: generation absence, not EA rejection —
evaluate the ratio only when one executes.

## Dispositions recorded this round

- `sig_20260826T001503` (WTI OPEN, Aug 26 00:15Z): still ACTIVE; v3.10 clock-bug casualty
  (round 3), held in EA dedup ring 72h, server-unpollable >24h; expires 2026-08-28T00:15Z.
- `sig_20260825T004502` (WTI OPEN, Aug 25 00:45Z): **EXPIRED 2026-08-27T00:45Z** (48h TTL).
  No log names it in the retained epoch — but its offerability window coincided with the
  documented terminal-side outage (EA HTTP/log stream dark, round 3): it was never polled
  post-outage (server >24h clamp), so expiry-without-naming-log is absence-of-offer, not a
  silent-skip path. Round-3 record captured the full root cause.
- Position 249254025 (WTI 0.07, engine sig_20260821T134800, opened 13:48Z Aug 21) predates the
  v3.10 install gate (22:18Z) — pre-install, correctly excluded from post-install assertions.

## What remains (unchanged, needs a publish)

VAL-EA-086 (social OPEN→CONSUMED+ticket), VAL-EA-087 (CLOSE→CONSUMED), VAL-EA-092 (lots !=
0.07 == suggested_lots), VAL-CROSS-001/002/017 (money paths across surfaces), VAL-CROSS-028
(first post-install engine execution), VAL-EA-088 (ratio, on first engine execution). These can
only pass when the publisher emits a qualifying entry. Next window: **Thu 2026-08-27
17:15Z–02:45Z** (13:15–22:45 America/Toronto). The 30-min pull_social cadence means plateau
releases cluster around :10/:40 snapshot boundaries — a fresh snapshot (like 00:15Z tonight) is
what unlocks evaluation; if overnight sentiment stays static the plateau holds again.

Evidence: `{missionDir}/evidence/live-verify/round7-window-evidence.json` (cron-run table,
healthz snapshots, WARN inventory, actions snapshot).
