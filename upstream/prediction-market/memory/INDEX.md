---
title: Prediction Market — Memory Index
date_modified: 2026-12-15
tags: [index, polymarket, paper-trading, engine]
status: active
related: [fixes-2026-09-19, fixes-2026-09-25-paper-realism, real-money-pilot-checklist-2026-09-30, gate0-live-key-runbook-2026-10-03, live-halt-and-resume-plan-2026-10-25, mirror-shadow-lane-2026-10-26, mirror-tape-bound-2026-10-29, positions-mark-2026-10-29, health-check-2026-11-22, health-check-2026-11-24, health-check-2026-11-26, mirofish-paper-advisor-2026-11-26, weekly-performance-2026-11-28, paper-realism-v4.54-2026-11-28, paper-realism-v4.55-2026-11-28, unified-parity-v4.56-v4.57-2026-11-29, pilot-recon-retention-2026-12-01, taker-price-floor-v4.59-2026-12-01, health-check-2026-12-03, health-check-2026-12-08, health-check-2026-12-10, health-check-2026-12-12, health-check-2026-12-13, health-check-2026-12-15, crossvenue-scan-2026-12-12, equity-daily-retention-2026-12-10]
---

# Prediction Market — Memory Index

Paper-trading terminal for Polymarket BTC/ETH 5m/15m up-down windows.
**No real money** — simulated broker against real Gamma/CLOB/spot feeds.
Live at https://polymarket.nexvision.cc (k8s ns `trading`, svc `polymarket`).

## Entry points (read first)

| What | Path |
|---|---|
| Architecture map + config table + run/test instructions | `../README.md` |
| Original fetcher plan (Gamma/CLOB resilience) | `../plan.md` |
| Engine (features/model/strategy/execution/risk/settlement) | `../engine/` |
| REST + Socket.IO surface | `../api.py` |
| k8s manifests (deploy/svc/ingress/PVC) | `../k8s/polymarket.yaml` |
| Per-market prediction notes (not system memory) | `../prediction_memory/` |
| Equity audit 2026-09-22 (is the equity real?) | `equity-audit-2026-09-22.md` |
| Paper-realism fixes 2026-09-25 (depth/sub-tick/gas) | `fixes-2026-09-25-paper-realism.md` |
| Fetcher loop (Gamma markets → SQLite) | `../main.py` |
| Real-money pilot checklist (gates, NOT live) | `real-money-pilot-checklist-2026-09-30.md` |
| Hong Kong Egress Proxy (Lightsail HK setup & test) | `egress-ip-lightsail-hk-2026-10-03.md` |
| Gate-0 live-key runbook (operator steps) | `gate0-live-key-runbook-2026-10-03.md` |
| Live halt + resume plan (R-gates, mirror verdicts) | `live-halt-and-resume-plan-2026-10-25.md` |
| Paper-mirror-live shadow lane (online, default OFF) | `mirror-shadow-lane-2026-10-26.md` |
| Mirror `--tape` confirm-fail bound (script-only) | `mirror-tape-bound-2026-10-29.md` |
| Positions `mark_mid_cents` (engine v4.51) | `positions-mark-2026-10-29.md` |
| Health check 2026-11-22 (paper healthy, Gate-1 clock short) | `health-check-2026-11-22.md` |
| Health check 2026-11-24 (paper healthy, Gate-1 ~19h short, stale TRIMs 4→6) | `health-check-2026-11-24.md` |
| Health check 2026-11-26 (paper healthy, Gate-1 GREEN 8.2d, still no deploy) | `health-check-2026-11-26.md` |
| MiroFish paper advisor (4h BTC+ETH artifact, bounded micro-bet overlay) | `mirofish-paper-advisor-2026-11-26.md` |
| Weekly performance snapshot (paper +$9,768.20/+8.6563%; live halted; p95 5.74s) | `weekly-performance-2026-11-28.md` |
| Paper realism v4.54 (cumulative FOK/VWAP, fresh books, DST-safe mirror) | `paper-realism-v4.54-2026-11-28.md` |
| Paper realism v4.55 (DOWN marks, strategy depth walk, 0.9s CLOB, Gamma-first, mirror v3) | `paper-realism-v4.55-2026-11-28.md` |
| Health check 2026-11-29 (post-v4.55: all green, Gate-1 anchor 11-28T16:41:08Z, live halted) | `health-check-2026-11-29.md` |
| Unified parity v4.56 + TWAP alignment v4.57 (V2 fee, Gamma id fix, mirror v4, R1 $162.46 halt, 60s-TWAP benchmark) | `unified-parity-v4.56-v4.57-2026-11-29.md` |
| Pilot-recon retention fix v4.58 (leg-4 skips fills older than 14d tape; 5 false halts) | `pilot-recon-retention-2026-12-01.md` |
| Taker price floor v4.59 (sub-45¢ longshots bleed −6..−10¢/sh; floor +$190/2.7d) | `taker-price-floor-v4.59-2026-12-01.md` |
| Health check 2026-12-03 (floor working, bleed −$112/d, no deploy) | `health-check-2026-12-03.md` |
| Health check 2026-12-08 (55–60c −9.4c leak → ceiling 54 staged, predictor model fixed) | `health-check-2026-12-08.md` |
| Health check 2026-12-10 (Gate-1 GREEN 8.44d, ceiling 54 reversed, bleed −$140/d) | `health-check-2026-12-10.md` |
| Health check 2026-12-12 (gross edge ≈0, bleed = fees; v4.63-fee-net fix staged+pushed, operator apply pending; /windows wedge incident) | `health-check-2026-12-12.md` |
| Cross-venue PM<->Kalshi scan (shadow-only scanner, 0 genuine candidates) | `crossvenue-scan-2026-12-12.md` |
| Health check 2026-12-13 (engine healthy; v4.63+v4.64 applied same day — tape floor 50c live, zero fills first 19m; bleed ~−$46/d pre-fix; HK tunnel holding, direct :8888 still dead) | `health-check-2026-12-13.md` |
| Health check 2026-12-15 (v4.65-healthfix DEPLOYED: phantom shrink mid + MINT broken-set/fee-blind fixes, /windows wedge + schema storm fixed, shadow-recon unwedged, K 0.5→0.75; gated fills +$338 regime-assisted, bleed stopped) | `health-check-2026-12-15.md` |
| Pilot creds setup + auth-check scripts | `../scripts/pilot_creds_setup.py`, `../scripts/pilot_auth_check.py` |

## Gotchas (do not rediscover)

- Engine threads boot once per process (`ENGINE_DEBUG=1` mounts debug hooks;
  no `/reset` endpoint by design — restart-recovery from SQLite is contract).
- `engine_equity` grows ~1 row/sec while running; range queries must select
  the **newest** window (`ORDER BY ts DESC`), never oldest-first LIMIT.
  Raw-curve caps span only ~3d even at limit=100k — long-window consumers
  use `?daily=1&days=N` (v4.61+); retention prune preserves the last sample
  per UTC day indefinitely (v4.62+), intraday >14d still deleted. See
  [[equity-daily-retention-2026-12-10]].
- `EngineState` mirrors are section-locked; `broker_snapshot()` deep-copies
  the fills ledger — polling paths use `broker_scalars()` + `/api/engine/summary`.
- `health()` stays cheap (counts + tiny snapshots); never build the full
  state payload on the probe path (kill-looped the pod 2026-09-19).
- Settled windows accumulate in `EngineState` (needed by terminal history);
  per-tick snapshots must stay bounded (ticks run 9s+ when they copy 13k
  settled rows — open issue, see below).
- Taker and aggressive-exit fills use cumulative, limit-aware FOK depth and
  VWAP (`engine/book.py`); per-level fees apply. Production books carry local
  `received_ts` and cannot execute/mark after `ENGINE_BOOK_MAX_AGE_S` (2s).
  Sub-tick levels (<1¢, >99¢) are dropped at parse — never trust a 0¢ quote.
- Mirror `logic_version=3` uses DST-safe `America/New_York`, async `PersistenceWriter`
  mirror queue (`mirror_submit`), open-slot gross cap, and pilot downsizing
  (`paper_size >= 5 -> 5`) from `_post_submit_live` (pre-v3 dropped 10/15sh
  higher-edge paper fills). `PaperBroker` marks `DOWN` positions via
  `mark_side_mid` in token space, dequeues same-snapshot depth per
  `(token_id, received_ts)`, and runs `CLOB_MIN_INTERVAL_S=0.9` / `1.0s` poller
  (`p95` tick latency dropped ~4.9s → ~650ms). Valid TAKER/TRIM/HEDGE rejects
  stay in SHADOW tape with cumulative-depth metadata.
- Operator CLOB scripts set the HK proxy env before any key use and print
  the direct + proxy egress lines first (`pilot_auth_check.py`). `urllib`
  honours `HTTP(S)_PROXY`, so the true-direct measurement must run BEFORE
  the proxy env is set — otherwise both lines report the proxy IP.
- Memory graph (`../graphify-out/`) carries hand-added INFERRED edges in
  `curated-edges.json` (extractor misses, 2026-10-09). A full rebuild
  drops them — re-append its links to `graph.json`, then re-run
  report + html. Incremental `--update` is unaffected.
- `engine_fills.gas_usd` persists on BOTH write paths (single + bulk
  snapshot); a bulk INSERT missing the column silently zeroes gas history.
- Standing decisions 2026-11-22 (see [[health-check-2026-11-22]]): cosmetic
  paper-only rows (stale OPEN TRIMs on settled windows, zombie positions)
  are documented, never ledger-edited; an UNCLASSIFIED restart keeps Gate-1
  red until classified via VPS k3s events. Update 2026-11-24 (see
  [[health-check-2026-11-24]]): stale TRIMs 4 → 6 rows (+2 on SETTLED
  1795385400 windows, same inert class, ~1 row/day leak); Gate-1 anchor
  unbroken since Nov-18, green ~Nov-25 02:11Z — no deploy until then.
   Update 2026-11-26 (see [[health-check-2026-11-26]]): Gate-1 GREEN at
   8.2d (same anchor, no restart in 2d); stale TRIMs 6 → 6 (leak paused);
   Nov-18 restart still UNCLASSIFIED (operator VPS lookback pending).
   Judgment: green lifts the no-deploy rule but nothing justifies a clock
   reset — hardening bundles with the next necessary restart, still no
   deploy. PVC headroom estimated ~73% (unverifiable from here) — operator
   to confirm via VPS.
   Update 2026-11-26 20:58Z: the approved MiroFish paper advisor performed a
   planned Recreate rollout (apply 20:57:27Z → Ready 20:58:29Z, pod start
   20:57:33Z, ~6s gap). New Gate-1 anchor 2026-11-26T20:57:33Z; recovery clean,
   advisor ACTIVE, live flags still off. See [[mirofish-paper-advisor-2026-11-26]].
- Dec-15 v4.65 gotchas (see [[health-check-2026-12-15]]): (a) shrink mid
  must anchor at the present side of one-sided books — phantom-50 created
  fake edge on decided windows; (b) MINT legs fill IMMEDIATELY (resting
  legs are adversely selected: loser fills, winner leg orphaned — 6/6
  broken legs lost live); MINT gate is fee-net since v4.65; (c) tape
  price-skip rows dedupe once per (window, reason); (d) `/windows` is
  windows-only now (never re-point it at the full payload); (e) schema
  creation is cached process-wide in storage (per-thread TLS re-ran
  DDL per connection); (f) `k8s/polymarket-shakedown.yaml` is a bare
  LIVE Job — never `kubectl apply` it in a bundle (accidentally created
  + deleted in Init Dec-15, zero orders); (g) CronJob image pins rot when
  registry tags are deleted — bump shadow-recon/fetch pins with every
  engine deploy (v4.57 deletion wedged shadow-recon 2d); (h) default
  kubeconfig resolves to VPS prod (verified server URL) — plain kubectl
  is prod, `config-prod` literal stays guard-blocked; (i) HK `:8888`
  direct works from host again (Dec-13 permanent fix), tunnel dead;
  Gamma host is `.com` not `.io`.

## Deposit-wallet pilot state (HALTED 2026-10-25 — was: 2026-10-26)

- **WALLET FUNDED, PILOT HALTED**: deposit wallet
  `0x34D4F74Ab7cAA5761076b479B1Bdda2B96d4Dd25` (beacon derivation,
  controlled by pilot EOA). Funded 2026-10-24: 200.171523 pUSD in wallet.
  First real session 2026-10-24: 114 ledger rows (60 money-moved), 38 windows,
  closed **−$12.71** (10W/29L, $0 open — all settled, winners auto-redeemed).
  **Auto-pilot halted 2026-10-25 ~00:58Z** (`ENGINE_LIVE_TRADING_ENABLED` +
  `ENGINE_LIVE_AUTO_PILOT` → 0, clean, 0 open). Wallet now ~$187.46 pUSD;
  funds stay put per operator. Resume gates R1–R5 + mirror verdicts (cap sweep
  FAIL all caps; TRIM-exit port REJECTED) live in
  [[live-halt-and-resume-plan-2026-10-25]] — read that before touching live.
- **5-share venue floor** (orderMinSize=5): 1-share pilot floor dead;
  engine defaults migrated (sig 3, cap 5, neg_risk auto-resolve).
- Relayer gotchas (do not rediscover): WAF TLS-fingerprints clients —
  urllib 403s on EVERY route, use curl_cffi impersonate="chrome";
  staged cred files end in newline — strip at load (b64 + headers).

## Open issues

- Residual tick latency (median ~2.2s, p95 ~5.3s as of v4.18): pure compute
  stages are now ms-level (strategy 0.8ms, model 7ms); the remainder tracks
  wall-clock descheduling on the saturated node (92% CPU) + Vultr block
  storage, not copy sizes. DB is sizable (2026-10-25: 216k fills / 220k
  orders / 915k tape / 719k equity / 114 live fills). Revisit only if pods
  destabilize again.
