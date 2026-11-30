---
title: Health check 2026-11-24 (paper healthy, live halt intact, Gate-1 ~19h short)
date_modified: 2026-11-24
tags: [polymarket, health-check, gate1, paper-trading]
status: active
related: [INDEX, real-money-pilot-checklist-2026-09-30, live-halt-and-resume-plan-2026-10-25, health-check-2026-11-22]
---

# Health check — 2026-11-24 ~07:00Z (read-only, public API + repo)

Verdict: **no intervention needed. Nothing is broken; live money is safe
(halted, ledger frozen at 114 rows).** Paper engine healthy. One known
cosmetic leak grew slowly (stale OPEN TRIMs 4 → 6 rows, inert, no ledger
edit per standing 2026-11-22 decision). Gate-1 clock at 6.2d, green
~Nov-25 02:11Z with no restart — do NOT deploy until then.

## Live probes (all green)

- `/api/engine/health`: running, 105,613 ticks @ 5.0s cadence exact
  (+38k since 11-22, cadence unbroken), latency median ~230ms /
  p95 ~944ms (inside <2s/<5s bars, ~5x+ margin; ~2.4x above 11-22's
  94/369ms but stable across 3 samples), `persistence.last_error: null`,
  all 8 threads alive.
- `/api/status`: fetch fresh (`last_fetch` 06:53Z, ~8min old, OK,
  113 markets, circuit CLOSED). No stuck-fetch recurrence.
- `/api/engine/live/status`: `live_enabled=false, auto_pilot=false`,
  `total_fills` frozen at 114, counts MATCHED 2 / POSTED_FOK 58 /
  POST_FAILED 13 / REJECTED 41 — halt intact, zero drift.
- `/api/engine/mirror/status`: lane flowing (182,586 verdicts, +13k/2d;
  886 accepts / 181.7k skips, funnel normal — 0 accepts today UTC is
  correct, 07:00Z = 02:00 ET off-hours). `/mirror/fills` current.
- Version proof: `/fills` rows carry `gas_usd` → **v4.52 live**
  (matches `k8s/polymarket.yaml` pin — no image drift).
- Paper equity $113,708 (cash $113,647 + unrealized −$16); 4 active windows.

## Gate-1: 6.2d unbroken, green ~Nov-25 02:11Z

- `uptime_s` 535,770 → anchor ~2026-11-18 02:13Z — SAME anchor as 11-22
  (02:11Z ± clock). No restart in 2d. Earliest green **~2026-11-25
  02:11Z** with no further restart/redeploy (~19h away at check time).
- The Nov-18 restart remains UNCLASSIFIED (kubeconfig-gated, same as
  11-22) — still needs operator VPS events lookback to close the books,
  but under the 2026-10-24 planned-vs-stability rule the current anchor
  holds as long as nothing else restarts.
- Standing implication: **no deploy, no apply, no pod touch until the
  clock goes green** — any Recreate apply resets 6.2d to zero.

## Paper-only cosmetics (inert — documented, not touched)

- Stale OPEN TRIM SELLs on SETTLED windows grew **4 → 6 rows**: the 4
  from 11-22 (`btc-updown-5m-1795244400` x2, `eth-updown-15m-1795236300`
  x2) plus 2 new (`btc-updown-5m-1795385400`, `eth-updown-5m-1795385400`,
  both confirmed `status: SETTLED` via `/api/engine/windows`, ~33h old).
  Same seam (bypassed in-process settle), same inertness (match pass
  excludes settled windows; books dead). Leak rate ~1 row/day.
  Standing decision holds: **no ledger edit**. Candidate hardening
  (broker-freeze reconcile on scan/boot) still waits for an operator
  deploy AFTER Gate-1 goes green — not now.
- 2 zombie positions unchanged (Sep windows, cost basis $20.80 + $13.45
  = $34.25, Gamma-confirmed losers 11-22). 4 other open positions are
  live windows (1795503600 = now). No action.

## Watch (not touched)

- `model_ms` ~100–300ms/tick vs ~7ms post-v4.28-diet (risk_evaluate still
  ~1ms, so the diet holds; the cost moved to the model stage). Plausibly
  the documented settled-accumulation open issue (1540 windows in state).
  Inside bars with margin — observe, revisit only if p95 nears 2s.
- Repo: monorepo working tree has unrelated dirty files (dashboard/HSI/
  MT4 sessions) — not touched. Prediction-market tree: only
  `memory/INDEX.md` (11-22 session's uncommitted edit, flushed with this
  note) — engine/k8s/scripts clean, image pin = live version.
- Tests not re-run (no code changed — nothing to verify).
- LAN pod state + VPS k3s events still kubeconfig-gated — not verifiable
  from here; operator lookback pending (same as 11-22).
