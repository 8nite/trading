---
title: Health check 2026-12-08 (ceiling 54 staged, predictor model fixed, no deploy from here)
date_modified: 2026-12-08
tags: [polymarket, health-check, paper-trading, price-ceiling, predictor, read-only]
status: active
related: [INDEX, taker-price-floor-v4.59-2026-12-01, health-check-2026-12-03, real-money-pilot-checklist-2026-09-30, live-halt-and-resume-plan-2026-10-25]
---

# Health check 2026-12-08 (fix what can be fixed, no questions asked)

All probes via public `polymarket.nexvision.cc` (kubectl blocked from this
environment — credential guard refuses `KUBECONFIG` paths, so no cluster
reads/applies; the one apply is a one-liner for the operator).

## Verdict: paper bleeding −$228/d, two faults found, both fixed in tree, neither deployed

- Engine `v4.59-taker-floor`: running=true, 8/8 threads, `last_tick_error: null`,
  uptime ~556,468s (~6.44d, anchor 2026-12-01T20:30Z intact, ticks/uptime
  ratio 99.7% = no restart seen), ticks 111,012 @ 5.0s, windows 1,540 (6 active).
- Latency median ~450ms / p95 ~2,060ms — inside Gate-1 bars (<2s/<5s).
  Gate-1 clock 6.44d, green ~Dec-08 20:30Z if untouched. **No deploy from
  here** (see ceiling note below) — clock preserved.
- Fetch/discovery: windows advancing through Dec-08 07:00Z, spot poller fresh
  (BTC $47,508 / ETH $1,450, ts within seconds), clob/gamma/spot pollers alive,
  mirror v4 flowing (241,793 verdicts, 76 accepts today). No fetch outage.
- Live: `live_enabled=false`, `auto_pilot=false`, `total_fills=114` frozen,
  `live_notional_today=$0`. Halt reason still the stale leg-4 text
  (ts 2026-12-01T06:05Z, cause fixed in v4.58, verify job GREEN) — durable halt
  stays set by design, operator clears only at a real resume. R1/R2 unchanged:
  do NOT resume.
- Paper equity 119,658.6 (Dec-03) → 118,520.3 now = **−$1,138 in ~5.0d
  (~−$228/day)** vs −$112/d at 1.44d post-floor. Floor helped vs pre-floor
  −$1,200/d, but the bleed moved, not died (see attribution).

## Fault 1 (P0): the leak moved to the top of the band — ceiling 54 staged

Entry-side attribution on prod `/api/engine/fills?limit=10000` (Dec-03 12:20Z
→ Dec-08 07:00Z) ⋈ `/api/engine/windows` settled outcomes, TAKER BUY only,
MINT excluded, SELL exits never scored vs settlement (standing method):

| fill-price band | fills | shares | win rate | avg px | EV/share |
|---|---|---|---|---|---|
| <45c (VWAP tails) | 6 | 30 | 16.7% | 43.9c | −28.9c |
| 45–49c | 1,171 | 5,895 | 50.5% | 46.8c | **+1.91c** |
| 50–54c | 612 | 3,125 | 52.5% | 51.8c | −1.07c |
| 55–60c | 1,044 | 5,540 | 50.1% | 57.8c | **−9.40c** |
| >60c | 0 | — | — | — | — |

Coverage caveat: registry holds ~1,540 windows (~2d), so only 2,833 fills
(Dec-06→08) had joinable outcomes; 5,650 older fills sit on pruned windows.
The 55–60c print is 6.5σ against a 60%-win assumption — miscalibration, not
variance. Counterfactual on the scored sample: cutting ≥55c turns net
−$450 (−5.9% on $7,593 risked) into +$70 (+1.6% on $4,392).

Fix: NO code change needed — `ENGINE_TAKER_MAX_PRICE_CENTS` knob already
exists (`engine/config.py`, `strategy.py` ceiling path, tested). One-line
manifest addition in `k8s/polymarket.yaml` (machine-local, gitignored):
`ENGINE_TAKER_MAX_PRICE_CENTS=54` next to the 45c floor. Floor stays (45–49c
still green); 50–54c stays (marginal −1.1c, keep volume, re-check next pass);
live-side `ENGINE_LIVE_TAKER_MAX_PRICE_CENTS=60` UNTOUCHED (Gate-4 territory,
live halted/disabled anyway — operator review if ever resumed).

NOT applied: kubectl unusable from here. Operator one-liner (VPS prod):
`KUBECONFIG=~/.kube/config-prod kubectl apply -f k8s/polymarket.yaml` then log
anchor/gap/recovery. Tradeoff stated: apply resets the 6.44d Gate-1 clock
(green slips to ~Dec-15), but starts post-ceiling R2 evidence immediately;
v4.59-floor precedent (Dec-01) chose bleed-stop over clock. Recommend apply
now — Gate-1 green is not on R2's critical path and R2 blocks resume anyway.

## Fault 2 (P1): predictor model id dead — fixed, smoke-tested

`polymarket_fetcher/predictor.py` pinned `opencode/deepseek-v4-flash-free`,
retired upstream: 945 `Model unavailable` errors in `logs/fetch.log`, 0
predictions exported, and the MiroFish advisor artifact EXPIRED 3.6d ago
(generated Dec-04 13:10Z, `expires_in_s: −309,982`). Advisor overlay
`effective_mode: apply` is safely inert (`stand_down: 105,045`, `stale: 0`,
`errors: 0`) — no bad-overlay risk, but the approved 4h advisory is down.

Fix: `MODEL` → `opencode/deepseek-v4.1-flash-free` (verified live: `opencode
run` replies OK; `predictor._opencode_chat` smoke PASS; result-label + docstring
updated). Artifacts resume on the next fetch/predict cycle — no engine deploy
involved. Historical `prediction_memory/*.md` frontmatter untouched (history).

## Watch items (observe, no action)

- `model_ms` ~630–775ms two samples 5min apart (typical ~13–34ms) — still
  inside Gate-1 bars (p95 2,060ms < 5s); record, revisit if p95 blows out.
  No deployable knob; not a fix trigger.
- `persistence.last_error: "database is locked"` persists (writer alive,
  flush 45,930 → 205,811, WAL ~50MB flat). Known SQLite-contention family;
  latency unaffected.
- Occasional `mark_mid_cents: null` on live-window positions (no fresh ≤2s
  book intra-tick) — transient, not a ledger issue.
- kubectl from this environment stays blocked (credential guard) — forensics
  events / recon-cron / restartCount unverified this pass; HTTPS evidence
  (ticks/uptime continuity) shows no restart. Operator to confirm via VPS.

## Verification this pass

- Full suite 690/690 green (`tests/`, incl. `test_strategy.py` ceiling 32,
  `test_mirofish_polymarket.py` 9) after the predictor edit.
- Fills/windows/mirror/live/tape/advisor/telemetry/health+summary all via
  public API; local `polymarket.db` is a stale Oct snapshot (not prod truth).
- Tree: prediction-market clean except this note + predictor edit; manifest
  edit is gitignored machine-local by design. Nothing committed.
