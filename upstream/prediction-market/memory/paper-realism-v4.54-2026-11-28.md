---
title: Paper realism v4.54 — cumulative FOK/VWAP, fresh books, DST-safe mirror
date_modified: 2026-11-28
tags: [polymarket, paper-trading, realism, execution, depth, vwap, freshness, mirror, dst, live-safety]
status: active
related: [INDEX, weekly-performance-2026-11-28, equity-audit-2026-09-22, fixes-2026-09-25-paper-realism, mirror-shadow-lane-2026-10-26, live-halt-and-resume-plan-2026-10-25]
---

# Paper realism v4.54 — 2026-11-28

## Problem

The weekly audit found that paper P&L was not a reliable real-money prediction:
the mirror used fixed EDT after DST, paper takers ignored submitted limits and
only checked touch depth, stale CLOB books could still trade, and SHADOW evidence
only contained paper-filled intents. Live FOK also rejected beyond touch even
when deeper levels could fill the order.

## Implemented

- Shared canonical cents book walker (`engine/book.py`): BUY asks ascending,
  SELL bids descending, limit-aware cumulative depth, VWAP and shortfall.
- Paper TAKER plus aggressive TRIM/MINT/HEDGE fills now require full cumulative
  depth, fill at VWAP, and charge the taker fee per consumed level. Passive
  maker matching is unchanged.
- CLOB books carry local `received_ts`; `ENGINE_BOOK_MAX_AGE_S=2.0` blocks stale
  execution and stale marks. Strategy/risk quote paths share the freshness gate.
- Valid TAKER intents are written to SHADOW before execution, including paper
  rejects. Recon uses cumulative executable shares and reports paper rejects.
- Fill prices persist as REAL; `/api/engine/fills` returns fractional VWAP plus
  additive `kind` and `token_id`.
- Mirror and offline replay use `America/New_York` through the live helper;
  static gates are shared with live auto-pilot. Mirror dynamic-state read
  failures fail closed and the runtime config flag controls the lane.
- Live FOK uses cumulative depth and rejects shortfall before posting. Manual
  sends enforce venue minimum size, notional floor and expiry cutoff. Halt,
  daily-notional and open-slot gross checks fail closed.
- Mirror status exposes `logic_version=2` and explicit entries-only/no-kill
  scope. Live remains disabled; no TRIM exit port or live resume was attempted.

## Verification

- `venv/bin/python -m pytest tests/ -q --timeout=120`: **670 passed**.
- `compileall` clean; `git diff --check` clean.
- New regressions cover DST boundaries, cumulative BUY/SELL VWAP, limit and
  shortfall rejects, stale books/marks, pre-execution SHADOW, live multi-level
  FOK, fractional persistence/API, fail-closed mirror state and gross cap.

## Deployment

Image: `registry.nexvision.cc/8nite/prediction-market:v4.54-paper-realism-r2`,
digest `sha256:9e9ec9c8b48a89247d6e171ff49f6406cabbbe3e00fae62bdcce381da3ff4925`.
Engine, fetch, shadow-recon, pilot-recon and staged shakedown manifests are
pinned to the same tag. The r2 follow-up preserves fractional VWAP in every
offline `mirror_live.py` cost/P&L path and adds a replay regression.

Planned Gate-1 green-zone rollout: apply **2026-11-28T12:26:08Z**, pod start
**12:26:16Z**, Ready/rollout verified (~8s gap), 0 restarts. New anchor:
**2026-11-28T12:26:16Z**. Live verify: health running, 8/8 threads,
`persistence.last_error=null`, steady-state latency ~50ms median / ~383ms p95,
4 active windows; fresh fills carry `kind`/`token_id`; SHADOW carries cumulative
depth and receipt age; mirror `logic_version=2`; live remains disabled with 114
frozen fills. Dashboard polymarket tests: 21 passed.

## Post-deploy verification (2026-11-28 ~15:40Z)

- Pod image ID matches registry digest `sha256:9e9ec9c8…`; 1/1 ready, 0 restarts,
  pod start 12:26:16Z. Deployment env: `ENGINE_BOOK_MAX_AGE_S=2.0`,
  live/auto `0`, mirror `1`. All fetch/recon CronJobs pin the r2 tag; a
  `polymarket-fetch-29931330` job ran on r2 and completed.
- Back-to-back `/summary` + `/positions` reconciliation: cash equals
  `deposited + realized − cost` to `1e-9`. A first cross-request read differed
  by $10.50 only because fills landed between the two calls — not a ledger bug.
- Last 10,000 fills: `kind`/`token_id` on 10,000/10,000; **9 fractional VWAP
  fills** (e.g. TRIM 74.6667¢), proving multi-level persistence/API.
- Last 500 tape events: 5 stale-book rejects and 4 cumulative-depth shortfall
  rejects, proving the freshness/FOK gates fire in production. No limit reject
  in that short window; unit regression covers it.
- 120 SHADOW rows all carry `received_ts`; 107/120 carry `executable_shares`
  (TRIM rows use touch-only best-effort). Sample book age ~0.02s; advisor quote
  age ~0.27s; 4 active books had 28–225 shares at best ask and 14–52¢ asks.
- Health: all 8 threads alive, `persistence.last_error=null`, latency later
  ~71ms median / ~4.18s p95 (inside <5s but closer than the 0.38s warm reading).
- Targeted post-deploy suite: 111 passed; full suite before r2: 670 passed.

## Residual limits

- Forward network RTT and venue FOK races are not simulated inside paper; the
  separate mirror kill model remains the counterfactual for that friction.
- Paper settlement remains internal spot TWAP; live/mirror use official Gamma.
- Paper exit sizing and live pilot coverage still differ. This change makes
  execution and evidence more realistic; it does not make the paper account
  replicate the current $200/5-share live envelope.
