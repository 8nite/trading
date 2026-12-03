---
title: Health check 2026-12-03 (floor working, bleed slowed 10x, no deploy)
date_modified: 2026-12-03
tags: [polymarket, health-check, paper-trading, price-floor, gate1, read-only]
status: active
related: [INDEX, taker-price-floor-v4.59-2026-12-01, pilot-recon-retention-2026-12-01, real-money-pilot-checklist-2026-09-30, live-halt-and-resume-plan-2026-10-25]
---

# Health check 2026-12-03 (read-only, no questions asked)

All probes via public `polymarket.nexvision.cc` (direct; Gamma/CLOB only via HK proxy per AGENTS.md — no external venue calls needed for this pass).

## Verdict: paper healthy, floor working, no deploy, no resume

- Engine `v4.59-taker-floor`: running=true, 8/8 threads, `last_tick_error: null`,
  uptime ~124,250s (~34.5h, anchor 2026-12-01T20:30:30Z intact, 0 restarts seen),
  ticks 24,788 @ 5.0s cadence, windows 1,540 (7 active).
- Latency median ~306ms / p95 ~1,289ms — inside Gate-1 bars (<2s/<5s).
  Gate-1 clock still short (34.5h < 7d) → still RED by rule; latency half green.
  **No deploy** — preserves the clock.
- Fetch/discovery: windows advancing through Dec-03, spot poller fresh
  (BTC $56,870 / ETH $1,595), gamma/clob/spot pollers alive, mirror v4 flowing
  (1,425 accepts, 75 today, 231k verdicts). No fetch outage.
- Live: `live_enabled=false`, `auto_pilot=false`, `total_fills=114` frozen,
  `live_notional_today=$0`. Halt reason still the stale leg-4 text
  (`no shadow twin ...`, ts 2026-12-01T06:05Z) — v4.58 fixed the cause and the
  verify job went GREEN, but the durable halt stays set by design (operator
  clears only at a real resume). Dashboard `warn` on that text is expected.
- Paper equity 119,819.6 (anchor) → 119,658.6 now = **−$161 in ~1.44d
  (~−$112/day)** vs −$1,200/day pre-floor. Floor helped ~10x; still negative
  but only 1.44d into the 3–7d watch — **keep the floor, do not revert yet**.

## Floor audit (the one thing that looked like a leak, isn't)

- Last 1,394 TAKER BUY **order limits**: min 45c, max 60c — floor enforced 100%.
  100 `price_floor` skips in the last 500 tape rows.
- 16 sub-45c **fill** rows in the same window are VWAP averages + MINT arb legs,
  not limit violations (e.g. limit 46c → VWAP 42c; limit 48c → VWAP 42c;
  MINT 17–44c set legs). Paying less than the limit is favorable; MINT set
  economics (Σasks ≤ 98c) are exempt by design. One-line clarifying comment
  added to `engine/strategy.py::taker_min_price` (no behavior change; rides
  the next necessary restart bundle, NOT deployed now).
- Positions: 3 live windows (10 DOWN + 5/5 UP) + the 2 documented Sep zombies
  (50 DOWN $20.80 + 65 UP $13.45 = $34.25, windows pruned from registry,
  Gamma-confirmed losers). Same class as INDEX standing decision — documented,
  never ledger-edited.

## Watch items (observe, no action)

- `persistence.last_error: "OperationalError: database is locked"`
  (writer alive, flush_count 45,930, WAL ~50MB). Known SQLite-contention
  family; latency unaffected. Revisit only if flush stalls or p95 blows out.
- R1/R2 unchanged: R1 floor $162.46 armed, R2 edge still FAIL — **do NOT resume**.
  Next read: 45–60c band attribution at 3–7d post-floor (due ~Dec 04–08);
  revert the floor to 0 only if that band prints negative.
