---
date_modified: 2026-10-05T14:10:00Z
tags: [daily-monitor, signal-api, executor-alive, synth-feed, store-persistence-failure, btc-starvation-broken, wti, h1-gap]
related: [daily-monitor-observations, signals-jsonl-compaction-procedure-2026-06-15, LATEST-SUMMARY]
---

# Daily monitor — 2026-10-05 10:05-04:00 — EXECUTION HEALTHY, FEED SYNTHETIC, **STORE PERSISTENCE FAILED (CRITICAL)**

## Headline

- **Execution HEALTHY:** executor-11646892 `last_seen` 10s (EA v3.15, bal 5975.82 / eq 5975.04); 3 WTI acks today within 20–50s of publish.
- **No signal starvation:** 9 signals today (5× WTI + 4× DX); BTC 10-04 LONG CONSUMED breaks starvation; XAU last 10-01 (2 trading days), SPX last 10-02 — all inside 5-trading-day window.
- **CRITICAL — store persistence lost:** `/data/signals.jsonl` is **0 bytes** (mtime 13:24Z today; was 13–18M on 10-02). API serves full state from memory (525 positions, 50-signal history, bars) so live ops are unaffected, but **any pod restart wipes all state** (positions, signals, 500-bar warmup). `POST /api/v1/admin/compact` returned success yet file still 0 bytes/mtime unchanged → persistence path broken, not just an empty file.
- **Do NOT restart the signal-api pod** until persistence is restored (the usual `kubectl delete pod` fix is forbidden today).
- Feed still 100% SYNTHETIC (`Synth fill ... (no MT4 ticks)` all 8 symbols). H1 aggregation gaps: BTC/DX missing 11:00Z, WTI missing 08:00Z+10:00Z, SPX missing 08:00Z; XAU continuous.
- Today realized −173.99 (3 WTI SHORT closes, all red). 1 OPEN: BTC LONG 10-04 (ticket 249881430, −3.14).

## 1. Signal history (limit=50, spans 09-23 → 10-05)

- By symbol: WTI/M1 19, USDINDEX/H1 18, BTCUSD/H1 3, SPX500/M1 6, XAUUSD/M1 4.
- By status: ACTIVE 2, CONSUMED 27, EXPIRED 21. By direction: SHORT 29 / LONG 21.
- Latest per symbol: WTI SHORT M1 13:57Z ACTIVE (str 318 MAJOR) | DX LONG H1 04:00Z EXPIRED (str 73) | BTC LONG H1 10-04T23:00Z CONSUMED (str 138, ticket 249881430) | SPX SHORT M1 10-02T14:12Z CONSUMED | XAU LONG M1 10-01T17:33Z CONSUMED.
- Today 9 signals: WTI 13:57Z ×2 ACTIVE, 11:30Z / 10:57Z / 07:07Z CONSUMED (tickets 249889470/249889216/249886784); DX 04:00Z ×2 + 02:00Z ×2 EXPIRED. Duplicate-publish pattern persists (same signal_time, two publishes ~2min apart — 4th+ straight day for DX).
- No 5-trading-day starvation on any symbol.

## 2. Bar ingest

- `source=SignalBarCollector` returns 0 rows — that source name does not exist in `/logs`. Ingest evidence is `source=SignalTrader`: 209× `Ingest OK for <SYM> (no signal in response)` in window (SPX/DX/BTC/XAU 42 each, WTI 41) + 367 synth-fill lines. Ingest path PASS.

## 3. Engine (all 5 symbols every ~30s)

- WTI M1: zones=16 br=12–13, `signals=1 published=1` at 13:59:01Z (today's ACTIVE); otherwise `duplicate_skipped=1`, `session_skipped=324` (14:0xZ out of 0300–1100Z window = design), one `risk_skipped=1` (13:58:31Z).
- BTC H1: br=68, DX H1: br=60, SPX M1: br=1 — all `signals=0 published=0` with ALL skip counters 0 → pre-publish drop persists (5th straight day ACTION ITEM).
- XAU M1: br=0 (zones=4).
- bars_processed advancing (BTC 520 / DX 648 / WTI ~1237 / XAU ~1243 / SPX ~1242).

## 4. EA execution — HEALTHY (new best proof)

- `GET /api/v1/consumers`: executor-11646892 age 10s (`last_seen 14:06:41Z`), EA v3.15, balance 5975.82, equity 5975.04.
- 3 acks today: 07:08:20Z (+50s after pub), 10:56:51Z (+20s), 11:29:53Z (+23s).
- `source=SignalExecutor` still 0 rows (known log-shipping gap). Pod stdout (`kubectl logs`) contains ONLY k8s probe traffic (`/healthz` `/readyz`) — prior monitors' pod-log poll grep is not reproducible from stdout; use `/consumers` + acks instead.

## 5. Active poll

- WTI SHORT M1 13:57Z ×2 ACTIVE at check: entry 88.862, SL 89.462, TP 87.3095, str 318 MAJOR; pubs 13:56:30Z (exp 14:01:30Z) / 13:59:01Z (exp 14:04:01Z).
- Both REJECTED stale entry by SignalTrader (WARN): drift 0.11% / 0.13% > 0.10% threshold (market ran away from entry). Expect both to EXPIRE unacked — not an executor miss.

## 6. Positions

- 1 OPEN: BTCUSD LONG ticket 249881430 @86442.53 (SL 84195.52 / TP 88627.3, lots 0.02, −3.14) — matches 10-04T23:00Z consumed signal. Tracked.
- Today closes (3, all WTI SHORT red): 249889470 −55.80, 249886784 −64.57, 249889216 −53.62 → realized **−173.99**.
- Context: 10-02 closes 6 / −309.25; 10-01 closes 2 / −125.47.

## 7. Bars

- M1 latest all fresh (~1 min, 14:00–14:01Z) but SYNTHETIC: XAU/WTI/SPX/DX flat OHLC + `Synth fill (no MT4 ticks)` for all 8 symbols (incl. collect-only EUR/GBP/JPY). No MT4 recovery.
- H1: XAU 13:00Z continuous 09→13Z. Gaps: BTC + DX missing 11:00Z (10:00→12:00 jump); SPX missing 08:00Z; WTI missing 08:00Z and 10:00Z (latest 11:00Z, ~3h). H1 aggregation DEGRADED 4/5 symbols — investigate (recurring pattern: DX gaps on 09-25/09-30 too).

## 8. Pods

- `signal-api-7bcc986c8b-s55r6` 1/1 Running, restarts 3 (34d ago, not recent), age 37d, single revision. PASS.

## 9. Store — CRITICAL FAIL

- `/data/signals.jsonl`: **0 bytes**, mtime 2026-10-05T13:24Z. PVC otherwise empty (no backups, no .tmp). On 10-02 it was 51,808 lines / 17.4M.
- In-app `compact()` (tmp + fsync + rename, keeps 5000 bars/series, all signals/positions) is sound; `POST /api/v1/admin/compact` returned `{"success":true}` in 2.8s but file unchanged → the running process's writes are not landing on the PVC (stale mount or write-path fault; single ReplicaSet/revision, same claim, no redeploy — cause unknown).
- Compactor CronJob failing 4+ days (5 consecutive Failed jobs, backoff-limit 0) — investigate separately; its guards (MIN_BYTES/MIN_LINES, backup+md5) could not have zeroed the file.
- No data loss in memory yet. Auto-fix attempted, did not restore. **MANUAL ACTIONS:** (a) find what truncated the file ~13:24Z (node local-path dir audit); (b) restore file persistence WITHOUT restarting the pod; (c) fix compactor failures. Raw `tail -5000` compaction remains forbidden.

## Fixes / actions

- Fixes: admin compact attempted (no effect on file).
- Actions: STORE PERSISTENCE MANUAL ACTION (see §9) — highest priority, restart-blocker. Pre-publish drop (BTC/DX H1 br≫0, sig=0, zero skips) DAY 5. H1 aggregation gaps 4/5 symbols. Watch BTC LONG OPEN + today's 2 rejected WTI ACTIVEs expiring.

## 13:05 EDT rerun (17:0xZ) — delta vs 10:10 run

- Signals: 9 today confirmed (5 WTI + 4 DX). 2x WTI 13:57Z now EXPIRED unacked (were ACTIVE at 10:10 run). 3 WTI CONSUMED acked 20-50s. No starvation.
- Positions: 525 total, 524 CLOSED / 1 OPEN BTC LONG 10-04 ticket 249881430 (-23.13). Today realized -173.99 (3 WTI red).
- H1 aggregation WORSE: BTC+DX last=12:00Z, missing 11:00Z + 13:00-16:00Z (~5h stale). Engine br BTC=68/DX=60 with sig=0, all skips 0 — pre-publish drop DAY 6.
- Store: still 0 bytes mtime 13:24Z (DAY 2). Compactor Failed 5x (13h/37h/2d13h/3d13h/4d13h). DO NOT restart pod.
- Executor alive: /consumers age 3-6s, EA v3.15, bal 5975.82. Poll found=false, nothing stale.
- Full entry in logs/daily-trade-monitor.log under `=== 2026-10-05T13:05:00-04:00 ===`.
