---
title: Health check 2026-12-10 (Gate-1 GREEN 8.44d, ceiling 54 reversed, bleed −$140/d)
date_modified: 2026-12-10
tags: [polymarket, health-check, paper-trading, price-ceiling, gate1, read-only]
status: active
related: [INDEX, real-money-pilot-checklist-2026-09-30, health-check-2026-12-08, taker-price-floor-v4.59-2026-12-01, live-halt-and-resume-plan-2026-10-25]
---

# Health check 2026-12-10 (read-only, no questions asked)

All probes via public `polymarket.nexvision.cc` (direct; no external venue
calls, no cluster reads/applies — kubectl stays blocked from this environment).

## Verdict: Gate-1 GREEN, paper still bleeding, one staged fix reversed, no deploy

- Engine `v4.59-taker-floor`: running=true, 8/8 threads, `last_tick_error: null`,
  uptime ~729,007s (~8.44d, anchor 2026-12-01T20:30Z intact, ticks/uptime 99.7%
  = 0 restarts seen), ticks 145,395 @ 5.0s, windows 1,540 (7 active).
- Latency median ~167–169ms / p95 ~415–447ms — inside Gate-1 bars (<2s/<5s)
  with 10x+ margin. **Gate-1 GREEN**: 8.44d > 7d rule, zero unplanned restarts
  in window, steady-state latency green. First green clock since the v4.59
  deploy. **No deploy** — preserves the clock.
- Fetch/discovery: registry at 1,540 windows advancing through Dec-10, spot
  poller fresh (BTC $48,780 / ETH $1,487, ts within seconds), clob/gamma/spot
  pollers alive. No fetch outage.
- Live: `live_enabled=false`, `auto_pilot=false`, `total_fills=114` frozen,
  `live_notional_today=$0`. Halt reason still the stale leg-4 text
  (ts ~Dec-01, cause fixed in v4.58, verify job GREEN) — durable halt stays
  set by design, operator clears only at a real resume. R1/R2 unchanged:
  **do NOT resume**.
- Advisor (MiroFish): `effective_mode: apply`, artifact ACTIVE and fresh
  (run `pm_d038c098ae57413f9db25553e57098e2`, age ~1.8h, ~2h to expiry).
  Producer recovered via the :8889 tunnel workaround — no advisory gap.
- Paper equity 118,520.3 (Dec-08) → ~118,240.6 now = **−$280 in ~2.0d
  (~−$140/day)** vs −$228/d at Dec-08 and −$112/d at Dec-03. Floor still
  helping vs pre-floor −$1,200/d, but the book is still net negative.

## Reversal (the one judgment call): ceiling 54 staged Dec-08, NOT applied, now reverted

The Dec-08 pass staged `ENGINE_TAKER_MAX_PRICE_CENTS=54` (machine-local
`k8s/polymarket.yaml`) on a 55–60c print of −9.40c/share @50.1% win
(1,044 fills/2d, 6.5σ miscalibration). It was never applied (kubectl blocked).

Re-scored Dec-08→10 on prod `/api/engine/fills?limit=10000` ⋈ `/api/engine/windows`
outcomes, TAKER BUY only, MINT excluded, SELL exits never scored vs settlement
(standing method) — 2,228 joinable fills over ~1.99d:

| fill-price band | fills | shares | win rate | avg px | EV/share |
|---|---|---|---|---|---|
| <45c (VWAP tails) | 10 | 50 | 30.0% | 44.0c | −14.02c |
| 45–49c | 1,090 | 5,485 | 47.5% | 46.6c | **+0.85c** |
| 50–54c | 412 | 2,170 | 59.0% | 51.8c | **+5.78c** |
| 55–60c | 716 | 3,905 | 57.5% | 57.9c | **−0.12c** |

The top-band leak is gone: 55–60c went 50.1% → 57.5% win at the same ~57.9c
price (breakeven), and 50–54c flipped −1.07c → +5.78c (best band). Cutting
≥55c now saves ~$2/d but resets the 8.44d Gate-1 clock to 0 on a stale signal
in a high-variance regime — a bad trade (Dec-08's "apply now" rationale of
R2-evidence-over-clock depended on a −9.4c leak that no longer exists).

Fix: local `k8s/polymarket.yaml` reverted 54 → 60 (= code default, pinned by
`test_engine_skeleton`), comment records the reversal. File matches prod
(tape still prints `ceiling 60c`) — zero drift, zero clock impact (no apply).
Re-observe the 45–60c bands in 3–7d; re-stage a ceiling only if 55–60c prints
negative again at volume.

## Watch items (observe, no action)

- Predictor (`polymarket_fetcher/predictor.py`, Dec-08 bump to
  `deepseek-v4.1-flash-free`): the `Model unavailable` class is gone — now
  quota-limited (`Free usage limit reached`, 5 predictions still exported per
  cycle). Engine never consumes predictor output (advisor is the live path and
  is fresh), so no engine impact and no code fix exists for quota. Revisit only
  if the quota restores and a new model retires.
- Proxy: direct `:8888` still SYN DROP (curl exit 28 — Lightsail firewall +
  tinyproxy still pin the old host IP); `:8889` tunnel healthy (egress HK
  `18.166.252.24`, keepalive crons present). Permanent fix needs human/AWS
  creds per `mirofish-polymarket-proxy-outage-2026-12-08.md`. In-cluster engine
  feeds unaffected (k3s node IP allow-listed).
- `model_ms` 90–363ms across two samples (typical ~13–34ms) — inside bars
  (p95 447ms < 5s); transient, record only.
- `persistence.last_error: "database is locked"` persists (writer alive, flush
  205,811 → 269,371, WAL ~50MB flat). Known SQLite-contention family; latency
  unaffected.
- Occasional `mark_mid_cents: null` on live-window positions (no fresh ≤2s
  book intra-tick) — transient, not a ledger issue.

## Verification this pass

- Full suite 690/690 green (`tests/`, 155.8s) after the manifest revert
  (comment + value only; code default 60 unchanged, pinned by tests).
- Fills/windows/mirror/live/advisor/telemetry/health+summary all via public
  API; local `polymarket.db` is a stale Oct snapshot (not prod truth).
- Tree: prediction-market docs + predictor edit scoped-commit only; manifest
  edit is gitignored machine-local by design.
