---
date_modified: 2026-08-19
tags: [daily-monitor, signal-generation, wti-healthy, social-svc-watch, spx500-starvation, usdindex-silence, btcusd-warmup, store-watch, xauusd-dormant]
status: active
related: [daily-monitor-2026-08-18, LATEST-SUMMARY]
---

# Daily Monitor 2026-08-19 (run ~13:06Z)

## Headline

Core pipeline healthy; engine trades flowing (WTI 2 trades today, 1 OPEN now); **no engine signal starvation**. Social-svc watch ESCALATES to 4 unacked ACTIVE signals. Store contained by 04:00Z compactor (8.8MB / 26,669 lines).

## Checks

| Check | Result | Detail |
|---|---|---|
| Signal history | PASS | 50: WTI 36 / XAUUSD 6 / USDINDEX 5 / SPX500 2 / BTCUSD 1. CONSUMED 36, ACTIVE 4, EXPIRED 8, CANCELLED 2. Newest engine: WTI SHORT 08-19T11:53Z CONSUMED |
| Strategy engine | PASS | Per-min logging all 5 symbols. XAUUSD zones=2 brk=2 sig_gen=2 pub=0 | WTI zones=6 brk=8 session_skipped=658 | SPX500 zones=2 brk=0 (dropped from 14-17) | USDINDEX H1 zones=13 brk=32 sig=0 | BTCUSD H1 zones=18 brk=27 bars=442<600 |
| Bar ingest | PASS | SignalTrader per-min ingests all 5, latest 13:05Z. WTI 11:53Z signal delivered via ingest response (zero-latency path working) |
| EA execution | PASS | executor-11646892 online. TRADED: WTI SHORT 11:53Z CONSUMED -> position 249210233 WTI SHORT @84.52 OPEN, matches entry 84.53 |
| Active signal | WARN | Poll found social-svc XAUUSD SHORT sig_20260819T024502 @4355.38, 02:45Z, ACTIVE ~10h, unacked, exp 08-21. +3 more social ACTIVE unacked (WTI LONG 00:45, BTCUSD LONG 00:15 exp 08-21, WTI LONG 08-18 exp 08-20). Engine signals: none pending |
| Positions | PASS | 1 open: WTI SHORT 249210233, <24h, matches signal. No orphan |
| Bars | PASS | XAUUSD/WTI/SPX500 13:05Z ~1min; BTCUSD/USDINDEX 12:59Z (H1 strategies, fine) |
| Pods | PASS | signal-api 1/1 Running 0 restarts 8h; compactor cron 04:00Z Completed |
| Store | PASS/WATCH | 8.8MB / 26,669 lines. Compactor ran 04:00Z (35,203->13,491). 5 backups. Growth ~0.85MB/hr. Above 10k-line guide, under 20MB action |

## New findings

1. **Social-svc signals ESCALATED (4 ACTIVE, never acked).** Root-cause insight: EA polls per-symbol with `max_age_seconds=300`; older social signals are only dispatched on an UNfiltered poll (confirmed via `signal dispatched` log for sig_20260819T024502 at 13:00:28Z from an unfiltered poll). The EA's filtered polls never match 10h+ social signals -> social signals pile up ACTIVE until expiry. Same mechanism as 08-18 finding, now with 4 instances.

2. **SPX500 zones collapsed 14-17 -> 2** (breakouts=0 continues). Concept already retiring (PF~0.50). Remove from priority watch list after 08-31 if no change.

## Store check method (2026-08-19)

`kubectl run busybox` + PVC mount returned EMPTY /data (kubelet mount quirk; pod Scheduled on correct node, no FailedMount events). `kubectl debug node/mail.nexvision.cc` + hostPath to `/var/lib/rancher/k3s/storage/pvc-aef49cfc-c88d-4d39-8740-b64e4132f610_algotrade_signal-api-data` gave authoritative 8.8MB / 26,669 lines + 5 backups. Use the debug-node method going forward; cleanup debug pods after (delete `node-debugger-*` in default ns).

## Second run 2026-08-19 13:00 EDT (~17:00Z) — delta from first run

| Check | Result | Detail |
|---|---|---|
| Signal history | PASS | 4 new engine signals today all CONSUMED: SPX500 SHORT 14:16Z, XAUUSD LONG 14:11Z, WTI SHORT 11:53Z, WTI SHORT 08:05Z. Social-svc 4 ACTIVE unacked unchanged |
| EA execution | PASS | TRADED XAUUSD LONG 14:11Z -> OPEN position 249214911 @4471.48 (matches entry); WTI SHORT 249210233 (first-run OPEN) now CLOSED — lifecycles completing. Poll ~5s/symbol + positions/sync ~15s seen live |
| Positions | PASS | 1 open XAUUSD LONG, <24h, matches signal. No orphan |
| Bars | PASS | All 5 symbols 17:00-17:01Z, ~1min fresh |
| Pods | PASS | **signal-api pod RECREATED 16:35Z via image rollout to `v3.04-bar-dedup-20260819`** (0 restarts; NOT a crash). Bar-dedup behavior now active (XAUUSD sig_gen=2 pub=0) |
| Store | PASS/WATCH | 28,876 lines / 9.7MB (busybox PVC mount worked this run, earlier quirk gone). Compactor 04:00Z ran |

## Carried actions

1. social-svc unacked signals x4 — MANUAL: confirm social-svc trading intent + consumer wiring.
2. SPX500 ~19 trading days silent (last 07-31 CONSUMED) — WATCH (concept retiring).
3. USDINDEX ~13 td silent (last 07-31 EXPIRED; H1 brk=32 sig=0) — H1 consumption unverified; MT4 EA MANUAL.
4. BTCUSD 0 engine signals ever — H1 warmup 446/600 bars — WATCH.
5. Store WATCH: 9.7MB/28,876 lines; compactor containment OK; next review if breach ~15MB.

## 2026-08-19 note: signal-api image `v3.04-bar-dedup-20260819` rolled out ~16:35Z

New image replaces prior pod (old one deleted at rollout, restart=0). Monitor logs post-rollout showed XAUUSD srbreakout scan `signals_generated=2` while ingest `signals_published=0` — bar-dedup may suppress duplicate publishes within a cycle; watch whether CONSUMED engine signal cadence continues (today 4 consumed pre/post rollout).