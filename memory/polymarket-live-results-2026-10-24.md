---
title: Polymarket live trading results on dashboard — 2026-10-24
date_modified: 2026-10-24
tags: [polymarket, prediction-market, dashboard, live-trading, real-money, oversight]
status: active
related: [polymarket-dashboard-2026-09-19, polymarket-live-health-fix-2026-10-24, k8s-deploy-2026-07-22]
---

# Polymarket live trading results on the dashboard — 2026-10-24

Prompt: "after the poly market go live, I want to see the real trading result and stats."

## What shipped (dashboard image `polymarket-live-20261024`)

- `/polymarket` tab now has two panels above the terminal iframe:
  - **Live pilot (real money)**: outcome counts (filled/posted, rejected-depth,
    failed/terminal), committed notional (sums only money-moved rows),
    today-vs-daily-cap, halt banner, slot state, per-day activity chips,
    recent-25 live outcomes table. Settled P&L is explicitly NOT shown —
    dollar-truth (chain vs venue vs ledger + redemptions) is owned by the
    pilot-recon job (Telegram + job logs).
  - **Paper simulation**: the old paper card contents (equity, realized,
    open, windows, exposure, latency), relabelled simulated-not-real.
- Overview Polymarket card: paper lines + live lines (fills,
  filled/posted, committed notional, today-vs-cap, halt). Title
  `Polymarket (paper)` → `Polymarket`.
- `lib/health.ts`: live halt surfaces as `warn` on the polymarket source
  (protective stop, not engine-down); live fetch failure degrades silently
  so paper health never flaps on the new surface.
- `lib/dataquality.ts`: new `live halt clear` check + `live surface
  reachable` check (fails until the engine image carrying the endpoints
  is deployed — the honest redeploy driver).
- Paper P&L stays OUT of the live numbers and live stays OUT of the
  combined rollup: simulated $60k-scale equity and $200-envelope real
  dollars must never mix in one total.
- New tests: `tests/polymarket-live.test.ts` (3 tests). Full suite 193
  pass, `tsc` clean, `npm run build` green.

## Upstream engine change (same session, NOT yet deployed)

- `~/prediction-market/api.py`: two read-only endpoints (no keys, no
  trading actions, degrade-to-empty never-500):
  - `GET /api/engine/live/fills?limit=` (default 100, max 1000)
  - `GET /api/engine/live/status` (enabled/auto flags, halt, slot,
    today-notional, caps, counts-by-status)
- `~/prediction-market/tests/test_live_api.py`: 4 tests green; full
  upstream suite 586 pass (perf suite excluded).
- **Engine image rebuild + rollout still needed** (carries the routes;
  any apply recreates the pod → Gate-1 planned green-zone, log anchor
  + gap + recovery per the checklist rule). Until then the dashboard
  shows "Live ledger unavailable … redeploy the engine image" and paper
  stays unaffected. Dashboard deploy does NOT touch the Gate-1 clock
  (different Deployment).

## Deploy state

- Dashboard image pushed:
  `registry.nexvision.cc/8nite/trading-dashboard:polymarket-live-20261024`
  (digest `sha256:a4a1c099e4a69e40c6386e96175e77650a078a5068c31e90defc1f00f2f4932e`),
  `k8s/deployment.yaml` tag bumped. Operator apply (prod kubeconfig):
  `kubectl apply -f k8s/deployment.yaml`, verify
  `curl -sf https://trading-dashboard.nexvision.cc/api/health`.
- Engine image BUILT + PUSHED + COMMITTED 2026-10-24 (agent):
  `registry.nexvision.cc/8nite/prediction-market:v4.48-live-api`
  (digest `sha256:dd60a819475560de7f42686b2cd6692a41cb165227ac85b2a61db332d798f029`),
  `k8s/polymarket.yaml` both pins (engine + key-copy init) bumped,
  commit `1bf6b6c` pushed to origin/main. APPLIED by agent 2026-10-24
  (Recreate → planned Gate-1 green-zone: pod 0 restarts, latency
  median ~42ms, one p95 ~6.5s post-boot spike inside the 15min warmup
  exclusion). Dashboard `b` tag
  (`trading-dashboard:polymarket-live-20261024b`, MATCHED counted as
  filled, `sha256:4e8eb1c…`) applied same session; `/api/health`
  polymarket ok with live detail (95 fills, today $69.70 of $100 cap,
  halt clear).
- Tag `c` (2026-10-24): cash-reconciled Live realized P&L panel
  (`realized = (pUSD − funded) + open-window cost`; 1 public ERC20
  balanceOf + public Gamma per window + engine ledger; new dep
  `undici@^6` — v8 broke the node:20-alpine docker build, v6 verified
  node:20 + HK proxy → Gamma 200; proxy env consumed ONLY by the P&L
  module). Fills table 50 rows + per-fill WON/LOST/OPEN badges; overview
  realized line. Deployed `polymarket-live-20261024c`
  (`sha256:e26814a…`), pod 0 restarts. Verified read-only 2026-10-24
  ~17:5xZ: pUSD 196.7894 vs 200.1715 funded, realized ≈ **−$1.53** on
  29 closed (8W/21L, 27.6%), $1.85 open in one 15m window.
- Live pilot ground truth at build time (checklist 2026-10-24): pUSD
  ~197.29, position 150 Up (live window) + 40 dead Down, spend $2.98
  (~$2.70 of $100 daily cap); 2h watch: 19 fills, -$17.14 net on $32.78
  risked, 2 auto-redeemed wins, fee ~4.9%.

## Browser verification + P&L debugging (2026-10-24 ~23:30Z, agent-browser)

Verified the real rendered page (authed dev server, throwaway password —
no real secrets touched): P&L panel shows **−$12.71 realized, 10 won /
29 lost (26%), $0.00 open risk**, pUSD 187.46 / 200.17 funded; taxonomy
strip, 100-row scrollable ledger with WON/LOST badges and "— not sent"
states, footnotes — all rendering as designed (screenshot:
`/tmp/opencode/poly-board-final.png`).

Root causes found en route (each proven, not guessed):
1. `0x0x70a08231` ERC20 selector typo in `fetchPusd` — produced the exact
   bor "invalid hex string" error on every lib read; every earlier
   verification used standalone scripts with the correct bare selector,
   which is why the lib path alone failed. Regression test pins the
   `0x[0-9a-f]{72}` shape.
2. Webpack-bundled undici corrupts proxied POST bodies — fixed by
   `serverComponentsExternalPackages: ["undici"]` + Dockerfile copy
   (verified real undici 6.29.1 in the running image).
3. Nano-proxy saturation: 38 parallel Gamma CONNECTs truncate POST bodies
   ("odd length hex" variant) — fixed with batches of 8 + 25s budget.
4. Cold P&L (~12s) blocked first paint — fixed with Suspense boundaries
   (P&L panel, ledger table, overview row stream in).

P&L math re-verified two independent ways (page identity + pod-side
replication): (187.46 − 200.17) + 0.00 = **−$12.71** on 39 closed bets.
Pilot economics since the 2H watch (−$17.14): 8 more wins swept, now
trailing by $12.71 with an empty book.

OBSERVED (not agent-applied): at ~23:0xZ the engine Deployment gained a new
ReplicaSet with `ENGINE_LIVE_TRADING_ENABLED=0` + `ENGINE_LIVE_AUTO_PILOT=0`
— the operator kill switch. Last live fill 21:56Z. No fills since. The
dashboard correctly renders the DISABLED badge from `/api/engine/live/status`.
Gate-1 clock: new pod anchor ~23:0xZ (classification of the restart as
planned vs unplanned belongs to the operator, not this doc).
