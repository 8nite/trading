---
date_modified: 2026-11-04T09:05:00-05:00
tags: [daily-monitor, executor-healthy, h1-stall-regression, pre-publish-drop-day37, store-warn, wti-flip-review]
status: degraded
related: [daily-monitor-2026-11-03, wti-flip-long-2026-10-14, signals-jsonl-compaction-procedure-2026-06-15]
---

# 2026-11-04 09:05-05:00 — HEALTHY execution (7/7 acked 0-34s), realized -234.62, 0 OPEN, H1 STALL REGRESSION (DX 8h worst), store WARN

**TODAY 10 rows / 8 distinct (7 CONSUMED / 3 EXPIRED):** SPX SHORT 13:06Z str 42 → tkt 250226981 ~1s + WTI LONG 10:40Z dup-pair str 151 (second pub CONSUMED tkt 250225766 ~1s, first EXPIRED) + WTI LONG 08:46Z str 345 → tkt 250224311 ~34s + BTC SHORT H1 03:00Z str 130 → tkt 250219797 ~24s + DX SHORT H1 03:00Z dup-pair str 95 both EXPIRED (M1-only-poll) + SPX 01:32Z/01:25Z/01:03Z trio CONSUMED ~24s/23s/0s. Per-symbol latest: SPX/WTI/BTC/DX today, XAU 11-01 23:05Z — NO STARVATION. NEW dup-publish 2 groups today; 6 groups in 50-window (WTI 10:40, DX 03:00 + 4 older DX).

**Execution HEALTHY:** 867x exec polls + 84x signal polls + 62x syncs per 2000-line tail prove alive; `/consumers` age 2344s (~39min) = SERVER STALENESS artifact (known 10-09/10-22), NOT death. Poll found=false (no stale). EA v3.16, bal 5526.10/eq 5526.10.

**Positions:** 597 total, 0 OPEN / 597 CLOSED, no orphans. Realized today -234.62 on 8 closes (7 red, 1 green +43.23); 11-03 full -89.11. Bal 5770.72 → 5526.10.

**Engine:** scans all 5/~30s. Pre-publish drop DAY ~37 — pod-stdout scan sig_gen BTC 92 / DX 71 vs `/logs` API signals=0 pub=0 zero skips = drop at ingest publish stage CONFIRMED by divergence. WTI session_skipped=270 = design. XAU br=0 (no breakouts). Intermittent — today's 10 DID publish.

**Bars:** M1 fresh all 5 (~1-2min), real variance 4/5 (SPX latest flat flicker). H1 STALL REGRESSION: BTC 12:00Z ~2h behind with gaps (missing 03:00Z + 06-11:00Z), DX 06:00Z ~8h behind worst (missing 07-13:00Z). Was resolved 11-03 13:03. Synth-fill lines persist — tick resumption UNCONFIRMED.

**Pods/store:** 1/1 Running restarts 0 age 10h; compactors Completed. Store WARN 43,273/15.0M (trimmed overnight from 58,755/20.4M); ~39th clean day; /data 131.8M prune WATCH (Nov03/04 31M backups anomalous).

**WTI-flip:** today 0/2 LONG red → 6/17 net ~+220.20 (was 6/15 +328.42); 0/4 streak over 2 days — review candidate.

**Actions:** 1) H1 aggregator root cause. 2) Pre-publish drop DAY ~37. 3) /data prune. 4) WTI-flip watch. 5) Confirm ticks. 6) /consumers staleness watch.

Full: logs/daily-trade-monitor.log === 2026-11-04T09:05:00-05:00 ===.
