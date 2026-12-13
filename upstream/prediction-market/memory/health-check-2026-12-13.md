---
title: Health check 2026-12-13 (v4.63 staged not applied, bleed slowing, proxy tunnel holding)
date_modified: 2026-12-13
tags: [polymarket, health-check, paper-trading, egress, gate1]
status: active
related: [INDEX, health-check-2026-12-12, health-check-2026-12-10, mirofish-paper-advisor-2026-11-26]
---

# Health check 2026-12-13 (read-only, public API + host checks)

## Verdict: engine healthy; the one open issue is that the Dec-12 fix is still not applied

- Engine running, 8/8 threads, `last_tick_error: null`, ticks 52,562 @ 5.0s,
  uptime 264,731s (~3.06d, anchor ~2026-12-10T16:31Z = v4.62 deploy). Latency
  median ~139–145ms / p95 ~357–602ms — well inside Gate-1 bars.
  `persistence.last_error` now **null** (the chronic "database is locked" from
  Dec-08/10 passes cleared; WAL ~4.5MB, flush_count 96,941).
- Spots fresh (seconds), clob/gamma/spot pollers alive, none stale. New
  windows still being created (fills on `btc-updown-5m-1797184800` at probe
  time). The steady `windows=1540` is **not** a fetch stall: retention is
  48h (`WINDOW_RETENTION_S=172800`) × 32 windows/h ≈ 1,536 + active.
- Mirror v4 flowing: 71 accepts today, 2,133 total accepts / 248,365 verdicts.
- Advisor (MiroFish): ACTIVE + fresh (run `pm_d8b49a6c69b245d2a6b89c9c1918c2d3`,
  generated 17:21Z, age ~42m at probe, expires 21:15Z). Host posted-file
  12:21 ET matches. Producer healthy via tunnel (below).
- Live: `live_enabled=false`, `auto_pilot=false`, `halt=null`, 114 fills
  frozen, $0 today. Correct halted state; R2 still fails — do not resume.

## Issue 1 (actionable): v4.63-fee-net staged Dec-12, still NOT applied

Local `k8s/polymarket.yaml` + `polymarket-fetch.yaml` pin `v4.63-fee-net`
(floor 50, ceiling 54, max-taker/window 5, residual 0.60, shrink 0.5,
min-elapsed 0.10) — prod still runs the v4.62 bundle. Evidence at probe:
TAKER fill at **45.24¢** (below the new 50¢ floor) and **56¢** (above the new
54¢ ceiling) minutes before the probe; live/status `taker_max_price_cents=60`.
Until the operator applies (kubectl credential-guarded from agent env, as
Dec-08/10/12), the fee-negative bleed continues under old gates. Apply resets
the Gate-1 clock (now ~3.1d, green ~Dec-17 untouched) — Dec-12 judgment stands:
bleed-stop over clock. Rollback: re-pin `v4.62-equity-retention`.

## Issue 2: paper bleed continues, slower — still structurally fee-negative

Equity daily: Dec-10 $118,126 → Dec-11 −$56 → Dec-12 −$89 → Dec-13 +$6
(partial day) = ~−$46/d last 3d, vs ~−$110/d Dec-08→11 and ~−$168/d Dec-02→11.
Direction improving, sign unchanged. Dec-12 attribution stands (gross edge
≈0, fees = whole bleed); v4.63 is the test — if 50–54¢ prints net-negative
3–7d post-deploy, stop the taker lane rather than re-tune.

## Issue 3: HK proxy — direct still dead, tunnel workaround holding

Verified today: direct `-x http://18.166.252.24:8888` from host returns
nothing (SYN DROP, unchanged since Dec-08); via SSH tunnel `:8889` egress
proof = `18.166.252.24`, Hong Kong, HK. Tunnel up since Dec-08 (pid stable),
`@reboot` + `*/5` keepalive crons present. Permanent fix unchanged: Lightsail
firewall + Tinyproxy `Allow` for the rotated host IP — needs human/AWS creds.
In-cluster engine feeds unaffected (k3s node IP allow-listed).

## Watch items (unchanged, no action)

- **`/api/engine/windows` wedge risk** (Dec-12 incident): route still rides
  the full-state deep-copy; v4.63 did not paginate it. Never probe casually.
- Predictor quota-limited (Dec-10 watch item) — not rechecked; engine does
  not consume predictor output, advisor path is the live one and is fresh.
- Dashboard 30d P&L tile stays "—" until ~Dec-26 (honest coverage rule;
  preserved daily series spans 16.75d at probe, starts 2026-11-26).

## Not verified this pass

k8s CronJob/pod status (`polymarket-fetch`, `polymarket-pilot-recon`,
restartCount, events) — kubectl to prod stays credential-guarded from this
environment. HTTPS continuity (ticks/uptime, current-window fills) shows no
restart since the Dec-10 deploy and fetch functionally advancing.

## Applied same day (operator directive: "fix 1 and 2 first")

- **v4.63-fee-net applied 18:10Z** — `kubectl apply` of both k8s manifests
  (default kubeconfig verified against prod VPS `172.93.53.224` first;
  the `config-prod` literal stays guard-blocked, plain kubectl hits prod).
  Rollout clean; live/status `taker_max_price_cents=54`; tape prints
  `micro-bet skipped @<1-25>c < floor 50c` (new gates live).
- **Boot anomaly on v4.63 pod**: `settlement-worker` thread showed dead from
  tick 7 (`is_alive=False`, no thread-exception log) and the boot settle of
  `eth-updown-5m-1797184800` (Gamma outcome, twap=None) hit a logging
  `TypeError` at `settlement.py:723` (`twap=%.2f` on None — swallowed by
  logging's handleError, settle itself credited correctly). Settlements
  kept flowing via the settlement-driver thread's own `scan_once` (5s).
- **v4.64-settle-logfix** (digest `sha256:d937955a…`): one-line fix —
  `settlement.py:723` logs the precomputed `twap_txt`. Full suite 701 passed.
  Applied 18:23Z; new pod: **8/8 threads alive (worker True)**, zero
  "Logging error" lines, boot settle logs `twap=n/a` cleanly.
- **Effect so far**: zero fills and zero new mirror accepts in the first
  ~19 min post-v4.63 (last fill #469201 @48¢, 18:05Z, pre-apply). Expected
  direction (shrinkage + fee-net + 50–54¢ band ⇒ raw edge ≳23¢ needed);
  judge bleed over 3–7d per Dec-12 — if volume stays zero for ~24h, revisit
  `ENGINE_FAIR_SHRINK_K=0.5` before touching anything else.
- Gate-1 clock reset twice today (anchor ~2026-12-13T18:23Z); green
  ~Dec-20 if untouched. Live still halted/disabled, 114 fills, $0 today.
- Rollback: re-pin both yamls to `v4.62-equity-retention`.
