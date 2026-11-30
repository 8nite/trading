---
title: Health check 2026-11-26 (paper healthy, Gate-1 GREEN at 8.2d, still no deploy)
date_modified: 2026-11-26
tags: [polymarket, health-check, gate1, paper-trading]
status: active
related: [INDEX, real-money-pilot-checklist-2026-09-30, live-halt-and-resume-plan-2026-10-25, health-check-2026-11-24]
---

# Health check — 2026-11-26 ~07:00Z (read-only, public API + repo)

Verdict: **no intervention needed. Nothing is broken; live money is safe
(halted, ledger frozen at 114 rows).** Paper engine healthy. Gate-1 clock
at 8.2d — green since ~Nov-25 02:11Z (~29h green at check time). Stale
TRIM leak paused (6 → 6 rows, no new in 2d). Judgment: the green clock
LIFTS the no-deploy rule but nothing justifies a reset — still no deploy.

## Live probes (all green)

- `/api/engine/health`: running, 140,117 ticks @ 5.0s cadence exact
  (+34.5k since 11-24, cadence unbroken), latency median ~251ms /
  p95 ~876ms (inside <2s/<5s bars with margin; ~flat vs 11-24's
  230/944ms), `persistence.last_error: null`, all 8 threads alive,
  1540 windows (1536 SETTLED + 4 ACTIVE).
- `/api/status`: fetch fresh (`last_fetch` 06:53Z, ~8min old, OK,
  104 markets, circuit CLOSED). No stuck-fetch recurrence.
- `/api/engine/live/status`: `live_enabled=false, auto_pilot=false`,
  `total_fills` frozen at 114, counts MATCHED 2 / POSTED_FOK 58 /
  POST_FAILED 13 / REJECTED 41 — halt intact, zero drift.
- `/api/engine/mirror/status`: lane flowing (194,474 verdicts, +12k/2d;
  947 accepts / 193.5k skips, funnel normal — 0 accepts today UTC is
  correct, 07:00Z = 02:00 ET off-hours). `/mirror/fills` current.
- Version proof: `/fills` rows carry `gas_usd` → **v4.52 live**
  (matches `k8s/polymarket.yaml` pin — no image drift).
- Paper equity $118,058 (cash $117,988 + unrealized −$2.9, +~$4.3k/2d);
  4 active windows. 11 OPEN TRIMs = 5 live-window working exits + 6
  stale (below).

## Gate-1: GREEN at 8.2d (no-deploy rule lifted, still no deploy)

- `uptime_s` 708,552 → anchor ~2026-11-18 02:1xZ — SAME anchor as 11-22
  and 11-24. No restart in 2d. 7d bar cleared ~Nov-25 02:11Z.
- The Nov-18 restart is STILL UNCLASSIFIED (kubeconfig-gated, same as
  11-22/11-24) — operator VPS events lookback still pending to close
  the books, but under the 2026-10-24 planned-vs-stability rule the
  anchor holds.
- Judgment (the actual decision this check): the standing "no deploy
  until green" rule is now satisfied, but the only waiting candidate
  (broker-freeze reconcile hardening for the inert TRIM leak) is not
  worth a clock reset — 8.2d of stability for 6 cosmetic rows that
  touch no ledger and no money (pilot halted, R-gates red). **Bundle
  the hardening with the next necessary restart instead of spending
  the clock on it.**

## Paper-only cosmetics (inert — documented, not touched)

- Stale OPEN TRIM SELLs on SETTLED windows held at **6 rows** (same 4
  from 11-22 + same 2 from 11-24, all confirmed SETTLED). Leak rate
  ~1 row/day → 0 rows/2d; paused, not growing. Standing decision
  holds: **no ledger edit**.
- 2 zombie positions unchanged (Sep windows, cost basis $20.80 + $13.45
  = $34.25, Gamma-confirmed losers). Other 5 positions are live windows
  (1795676400 = now) with fresh `mark_mid_cents`; zombies carry
  `mark_mid_cents: null` (books dead) as expected.

## Watch (not touched)

- `model_ms` ~206ms/tick vs ~7ms post-v4.28-diet (same as 11-24 watch;
  `risk_evaluate` still ~1ms, so the diet holds — cost sits in the
  model stage, plausibly the 1536 settled windows in state). Inside
  bars with margin — observe, revisit only if p95 nears 2s.
- PVC headroom (estimated, NOT verifiable from here): ~388MB/1Gi on
  10-23 at ~10MB/day → ~73% by now. Operator should confirm via VPS
  before it pages; engine_equity 1 row/sec is the known driver.
- Repo: prediction-market tree clean; monorepo working tree has
  unrelated dirty files (dashboard/HSI/MT4/financial-assistance
  sessions) — not touched. Engine/k8s/scripts pins = live version.
- Tests not re-run (no code changed — nothing to verify).
- LAN pod state + VPS k3s events still kubeconfig-gated — not
  verifiable from here; operator lookback pending (same as 11-22/11-24).
