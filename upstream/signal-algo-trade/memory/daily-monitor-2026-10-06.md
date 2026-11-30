---
date_modified: 2026-10-06T13:05:00Z
tags: [daily-monitor, signal-api, executor-alive, synth-feed, store-persistence-failure, wti, h1-gap, duplicate-publish]
related: [daily-monitor-observations, signals-jsonl-compaction-procedure-2026-06-15, LATEST-SUMMARY]
---

# Daily monitor — 2026-10-06 09:00-04:00 — EXECUTION HEALTHY, FEED SYNTHETIC, **STORE PERSISTENCE FAILED DAY 2 (CRITICAL)**

## Headline

- **Execution HEALTHY:** executor-11646892 `last_seen` 15s (EA v3.15, bal 5975.82 / eq 5965.52); today's WTI SHORT 12:00Z CONSUMED, acked in 25.6s (pub 12:00:31Z → ack 12:00:57Z, ticket 249903054, now OPEN −3.37).
- **No signal starvation:** 3 signals today (1× WTI CONSUMED + 2× DX H1 EXPIRED duplicate-pair); latest per symbol WTI today, DX today, BTC 10-04 CONSUMED, SPX 10-02, XAU 10-01 — all inside 5-trading-day window.
- **CRITICAL — store persistence still lost DAY 2:** `/data/signals.jsonl` is **0 bytes** (mtime Oct 5 13:24, unchanged; PVC otherwise empty, `/data/` 4.0K). API serves full state from memory (526 positions, 50-signal history, bars) so live ops are unaffected, but **any pod restart wipes all state**. Compactor CronJob `signals-compactor` Failed 5× (9h/33h/2d9h/3d9h/4d9h).
- **Do NOT restart the signal-api pod** until persistence is restored.
- Feed still 100% SYNTHETIC (`Synth fill ... (no MT4 ticks)` all 8 symbols @12:59:29Z). H1 aggregation DEGRADED: BTC missing 08:00Z, DX missing 08:00Z+09:00Z (current-hour 12:00Z bars present for both).
- Today realized 0.00 (0 closes); 2 OPEN: WTI today −3.37, BTC LONG 10-04 −6.22 (~38h). Yesterday (10-05) realized −173.99 (3 WTI red).

## 1. Signal history (limit=50, spans 09-23 → 10-06)

- By symbol: WTI/M1 18, USDINDEX/H1 20, BTCUSD/H1 2, SPX500/M1 6, XAUUSD/M1 4.
- By status: CONSUMED 25 / EXPIRED 25 (in 50-window; no ACTIVE — today's WTI already acked).
- Latest per symbol: WTI SHORT M1 12:00Z CONSUMED str 173 (ticket 249903054) | DX SHORT H1 11:00Z EXPIRED str 72 (dup-pair pub 11:00:30/11:02:04) | BTC LONG H1 10-04T23:00Z CONSUMED (ticket 249881430) | SPX SHORT M1 10-02T14:12Z CONSUMED | XAU LONG M1 10-01T17:33Z CONSUMED.
- Duplicate-publish pattern persists 5th straight day for DX (same signal_time, two publishes ~2min apart — same 10-05/10-02/10-01/09-30 pattern).
- No 5-trading-day starvation on any symbol (SPX 10-02 = 2 trading days back, XAU 10-01 = 3 trading days back).

## 2. Bar ingest

- `source=SignalBarCollector` returns 0 rows — that source name does not exist in `/logs` (naming gap, same as 10-05).
- Ingest evidence is `source=SignalTrader`: `Ingest OK for <SYM> (no signal in response)` + 8 synth-fill lines @12:59:29Z; engine `bars_processed` advancing (M1 1072–1105, H1 BTC 527 / DX 653). Generation path alive — 3 signals published today. Ingest PASS.

## 3. Engine (all 5 symbols every ~30s)

- XAUUSD M1: zones=8, breakouts=0, signals=0.
- SPX500 M1: zones=15–16, breakouts=0, signals=0.
- WTI M1: zones=15, breakouts=4, signals=0, session_skipped=217 at 13:0xZ (out-of-0300-1100Z-window = design) — **but** 12:00Z WTI signal was CONSUMED while 12:00Z is also out-of-window → session-config question, verify window/threshold.
- BTCUSD H1: zones=17, breakouts=70, signals=0, all skip counters 0 → pre-publish drop DAY 6.
- USDINDEX H1: zones=15, breakouts=62, signals=0, all skip counters 0 → pre-publish drop DAY 6 — **except** the 13:00:30Z scan logged signals=1/published=1, so publishing works intermittently.
- Pre-publish drop = breakouts detected but zero signals with zero risk/session/duplicate/expired/too_old skips; present since 09-30.

## 4. EA execution

- `source=SignalExecutor` returns 0 rows for entire history — known logging gap (EA acks land as signal `acknowledged_by`, not `/logs` rows; pod stdout = only k8s probes).
- Executor proven alive via `/consumers` (age 15s, EA v3.15) + today's ack in 25.6s. `/logs` last-1000 = only api-strategy-engine (428) + SignalTrader (572).

## 5. Active poll

- `GET /signals/poll` without consumer_id → `consumer_id is required` (expected).
- `poll?consumer_id=executor-11646892` → found=false — none pending. No stale >30min signal.

## 6. Positions (526 total: 524 CLOSED / 2 OPEN)

- OPEN: WTI SHORT 12:00:56Z @86.632 (ticket 249903054, −3.37) ↔ CONSUMED sig_20261006T120000; BTC LONG 10-04T23:01Z @86442.53 (ticket 249881430, −6.22, ~38h) ↔ CONSUMED sig_20261004T230000. Both match ACKED signals — no orphan.
- Realized: 10-06: 0 closes, 0.00. 10-05: 3 closes −173.99 (−55.80/−53.62/−64.57, all WTI SHORT red). 10-02: 6 closes −309.25. 10-01: 2 closes −125.47.

## 7. Bars (all M1 fresh ~1–2min; H1 current-hour present)

- XAUUSD M1 12:59:00Z (O4170.09/C4171.26); WTI M1 12:59:00Z; SPX500 M1 12:59:00Z; BTC M1 12:59:00Z; DX M1 12:59:00Z — all PASS-SYNTH.
- BTC H1 12:00:00Z current-hour BUT missing 08:00Z → DEGRADED. DX H1 12:00:00Z current-hour BUT missing 08:00Z+09:00Z → DEGRADED.
- No real MT4 ticks since Aug (all synth fills).

## 8. Pods

- signal-api-7bcc986c8b-s55r6 1/1 Running, restarts 3 (last 34d ago, 09-01 exit 255 Unknown), age 38d — stable, no recent restart. Pod stdout = only k8s `/readyz`+`/healthz` probes.

## 9. Store (CRITICAL, DAY 2)

- `/data/signals.jsonl` 0 bytes, mtime Oct 5 13:24, unchanged since yesterday's P0; PVC otherwise empty. Memory state intact via API (526 positions). **DO NOT restart pod.**
- Compactor CronJob `signals-compactor` (0 4 * * *) Failed 5×: 9h/33h/2d9h/3d9h/4d9h ago.
- No compaction attempted (raw `tail` forbidden; file already empty). Helper pod `pvc-size-check` created and deleted.

## Actions

- [ ] P0 MANUAL: store persistence broken DAY 2 — audit write path/truncation ~10-05 13:24Z, re-establish file writes + structured backup WITHOUT pod restart.
- [ ] INVESTIGATE pre-publish drop DAY 6 (BTC br=70 / DX br=62, all skips 0; DX intermittently publishes — 13:00:30Z scan signals=1/published=1).
- [ ] INVESTIGATE H1 aggregation gaps (BTC −08:00Z, DX −08:00Z/−09:00Z).
- [ ] VERIFY WTI session config (12:00Z CONSUMED despite out-of-0300-1100Z-window; session_skipped=217 at 13:0xZ).
- [ ] Standing MANUAL: synthetic feed since Aug — MT4 terminal access needed for real ticks.

Full log: `logs/daily-trade-monitor.log` (2026-10-06T13:05:00-04:00 block).

## Addendum — 14:05Z follow-up run (10:00-04:00)

Deltas vs the 13:05Z run above:

- **4 new signals since 13:05Z (7 total today):** WTI SHORT M1 13:32Z dup-pair — first pub 13:32:31 EXPIRED unacked, second pub 13:34:01 CONSUMED acked in **1s** (ticket 249904102, str 142); DX SHORT H1 13:00Z dup-pair (pub 13:00:30/13:02:20, str 100, both EXPIRED — duplicate-publish pattern 6th straight day, now confirmed across both DX and WTI).
- **Today's first close:** WTI 12:00Z ticket 249903054 CLOSED −53.26 at 13:12:42Z → realized today −53.26 (balance 5975.82 → 5922.56, exact match). **12 most recent closes ALL red** (10-06 ×1, 10-05 ×3, 10-02 ×6, 10-01 ×2; last green day 09-30 +372.95) — losing streak WATCH, not a monitor FAIL.
- **Positions 527 (+1):** 2 OPEN — new WTI SHORT 13:33:59Z @87.261 (tkt 249904102, −6.57) ↔ CONSUMED 13:32Z; BTC LONG 10-04T23:01Z @86442.53 (tkt 249881430, −2.80, held ~63h) ↔ CONSUMED 10-04. No orphans.
- **H1 aggregation RECOVERED:** all 5 symbols show continuous 12:00Z + 13:00Z (current-hour) — morning BTC/DX gaps no longer visible in window.
- **Bars show real OHLC variance today** (e.g. XAU M1 O4152.45/H4155.43/L4151.66/C4154.32 — not flat) but `Synth fill (no MT4 ticks)` persists for all 8 → still synthetic, feed MANUAL action stands.
- **Executor healthy:** `/consumers` age 14s, EA v3.15, bal 5922.56/eq 5912.48; ack latencies today 26s + 1s. Poll → found=false, none pending.
- **Store CRITICAL DAY 2, NEW LEAD:** `/data/signals.jsonl` still 0 bytes but mtime is now **Oct 6 13:24:33Z** — re-touched at ~13:24Z again, 2nd day same wall-time. Possible daily 13:24Z truncation event (compactor runs 04:00Z, so not the CronJob) — check for a sidecar/cron truncating at 13:24Z. Compactor Failed 5 consecutive daily runs. DO NOT restart pod.
- Pre-publish drop DAY 6 (BTC H1 br=70–71, DX H1 br=62–63, sig=0, zero skips). No starvation on any symbol.

Full log: `logs/daily-trade-monitor.log` (2026-10-06T10:02:00-04:00 block).

## Addendum — 17:05Z run (13:00-04:00)

Deltas vs the 14:05Z run above:

- **2 new signals since 14:05Z (9 total today): NEW DX SHORT H1 16:00Z CONSUMED** (pub 16:00:31Z, acked 16:00:51Z in ~20s, ticket 249905782, str 129 STRONG, entry 101.81 SL 101.9301 TP 101.6899) — **FIRST DX H1 ack after 6+ days of all-DX-H1-expired.** Timeframe-mismatch lead may be breaking: EA picked up an H1 signal. Verify if EA H1 polling fixed or one-off.
- **50-window: 22 CONSUMED / 28 EXPIRED** (WTI 17 / DX 23 / SPX 6 / XAU 3 / BTC 1). DX dup-publish pairs 11:00Z (str 72) + 13:00Z (str 100) all EXPIRED — duplicate-publish 7th straight day.
- **Realized today −112.26** (2 closes: WTI 12:00Z tkt 249903054 −53.26 @13:12Z + WTI 13:32Z tkt 249904102 −59 @15:35Z; balance 5975.82→5922.56→5863.56 exact). **14 most recent closes ALL red** — losing streak extended, WATCH.
- **Positions 528 (+1):** 2 OPEN — new DX SHORT 16:00Z @101.806 (tkt 249905782, −45.12) ↔ CONSUMED 16:00Z; BTC LONG 10-04T23:01Z @86442.53 (tkt 249881430, −16.64, ~66h). No orphans.
- **Executor healthy:** `/consumers` age 6s, EA v3.15, bal 5863.56/eq 5801.09; 3 acks today (25.6s + 1s + 20s). Poll → found=false. SignalExecutor log source still 0 rows (known gap).
- **Engine all 5/30s:** WTI br=9 session_skipped=334–336 (design, but 12:00Z+13:32Z published out-of-window → session-config question stands); BTC H1 br=72 / DX H1 br=64 sig=0 zero skips = pre-publish drop DAY 7 (intermittent — DX 16:00Z DID publish).
- **H1 aggregation HEALTHY:** all 5 continuous 14:00Z+15:00Z+16:00Z.
- **Bars M1 fresh 16:59Z (~2min) but FLAT OHLC** (o=h=l=c all 5: XAU 4156.98, BTC 85571.63, DX 101.84, WTI 88.71, SPX 7834.10) = synth fills (34/60 SignalTrader logs). NOTE: 14:05Z run saw real OHLC variance — feed alternates flat/variance intraday, still 100% synthetic either way.
- **Store CRITICAL DAY 2:** 0 bytes, mtime Oct 6 13:24:33Z UNCHANGED since 14:05Z run; PVC otherwise empty; compactor Failed 5x (13h/37h/2d13h/3d13h/4d13h). DO NOT restart pod.

Open items carried:
- [ ] P0 MANUAL: store persistence — audit write path + daily ~13:24Z truncation event, restore without restart.
- [ ] Pre-publish drop DAY 7 (BTC/DX H1 high br, zero sig, zero skips, intermittent).
- [ ] WTI session-config question (out-of-window publishes).
- [ ] WATCH: 14-close red streak; BTC LONG ~66h; DX H1 ack comeback durability.
- [ ] Standing MANUAL: synthetic feed since Aug — MT4 terminal access.

Full log: `logs/daily-trade-monitor.log` (2026-10-06T13:00:00-04:00 block).
