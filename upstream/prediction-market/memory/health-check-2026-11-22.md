---
title: Health check 2026-11-22 (paper healthy, live halted, Gate-1 clock short)
date_modified: 2026-11-22
tags: [polymarket, health-check, gate1, paper-trading, forensics]
status: active
related: [INDEX, real-money-pilot-checklist-2026-09-30, live-halt-and-resume-plan-2026-10-25]
---

# Health check — 2026-11-22 ~01:30Z (read-only, public API + repo)

Verdict: **no intervention needed. Nothing is broken; live money is safe
(halted, ledger frozen at 114 rows).** Paper engine healthy. Two
paper-only cosmetic rows documented below (inert, no ledger edit per the
standing 2026-11-14 decision). One process gap recorded (unclassified
restart) — Gate-1 cannot go green before ~Nov-25 regardless.

## Live probes (all green)

- `/api/engine/health`: running, 67,547 ticks @ 5.0s cadence exact,
  latency median ~94ms / p95 ~369ms (bars <2s/<5s, 5x+ margin),
  `persistence.last_error: null`, all 8 threads alive.
- `/api/status`: fetch fresh (`last_fetch` 4min old, OK, 100 markets).
  Nov-19 fetch hang-guard work holds — no stuck-fetch recurrence.
- `/api/engine/live/status`: `live_enabled=false, auto_pilot=false`,
  `total_fills` frozen at 114, counts MATCHED 2 / POSTED_FOK 58 /
  POST_FAILED 13 / REJECTED 41 — halt intact, zero drift.
- `/api/engine/mirror/status`: lane flowing (823 accepts today UTC,
  169k verdicts, skip funnel normal). `/mirror/fills` current.
- Version proof: `/fills` rows carry `gas_usd` → **v4.52 live** (Nov-14 deploy).
- Repo: prediction-market tree clean, main in sync with origin/main
  (Nov-19 watchdog/fetch/recon commits pushed). Test subset green
  (settlement-dedupe + tick-diet + api: 41 passed).

## Gate-1: clock short + restart UNCLASSIFIED (the one gap)

- `uptime_s` 342,866 → **anchor ~2026-11-18 02:11:42Z**, i.e. 3.97d —
  short of the 7d rule. Earliest green **~2026-11-25 02:11Z** with no
  further restart/redeploy.
- No memory line and no repo deploy explains Nov-18 02:11Z (Nov-19
  commits touch cron/watchdog yamls only, not the engine Deployment).
  Standing rule applies: **UNCLASSIFIED restart → Gate-1 stays red**
  until classified. Operational impact nil (live already halted on
  R-gates; paper unaffected).
- Agent could not pull VPS k3s events (kubeconfig-gated) — classification
  needs an operator `KUBECONFIG=~/.kube/config-prod kubectl -n trading
  get events` lookback or forensics-CronJob history.

## Paper-only cosmetic rows (inert — documented, not touched)

- 4 OPEN TRIM SELLs on 2 already-SETTLED windows (Nov-21,
  `btc-updown-5m-1795244400` → DOWN, `eth-updown-15m-1795236300` → UP).
  Cannot fill (match pass excludes broker-settled windows; books dead
  regardless) and cannot affect live (halted). Display-only staleness
  on the DB-backed `/orders?status=OPEN` endpoint.
- 2 ancient zombie positions (Sep-18/25 windows, cost basis $34.25 on
  $110k equity): re-verified 2026-11-22 via Gamma through HK proxy —
  both CLOSED, `umaResolutionStatus: resolved`, both our held sides
  losers (worth $0). Overstatement 0.03%. Standing decision holds:
  **no ledger edit**.
- Root-cause hunt notes (for whoever picks this up): writer is
  INSERT-OR-REPLACE so DB OPEN = memory OPEN; `settle_window` always
  cancels, so these bypassed the in-process settle path — exact seam
  unattributed from outside (needs debug endpoint or tape history).
  Candidate hardening (NOT applied — needs operator deploy + Gate-1
  clock cost): reconcile broker freeze with state-SETTLED verdicts on
  scan/boot (`mark_settled` for state-SETTLED windows missing from
  broker `_settled_windows`; cancel-only, no ledger change).

## Observed but NOT touched

- Default-context (LAN) pod `polymarket-8584cfb8c-ts7q5` is **Running
  1/1** (restart 3d23h ago) vs documented cold-standby 0. Cluster Rule:
  LAN is never a target — no scales/applies. Flagging only; operator
  call whether to re-zero it.
