---
date_modified: 2026-10-28
tags: [fund-manager, nightly-brief, behavior-audit, settlement-verified]
status: durable
related: ["[[fundmanager-calibration-policy]]", "[[market-learning]]"]
---

# Fund Manager Nightly Brief — 2026-10-28 (detail)

Nightly heal ran 2026-10-29T00:20–00:25Z (Oct 28 20:20–20:25 EDT).
Registry `registry.md` read first (binding). Precheck quality/health/actions/
approvals/executions all readable (no `error` keys — no UNKNOWN sources).
FM morning/main/eod briefs read (no re-fix of already applied/failed items).
MT4 nightly brief (same date, `2026-10-28-nightly.md`) read for cross-system
state — settlement accepted there, not re-audited here.

**File-path note (precedent 10-26/10-27):** `2026-10-28-nightly.md` is already
held by the MT4 nightly brief (written 20:08 EDT). Overwriting it would destroy
a durable record, so this FM record lives at `2026-10-28-nightly-fm.md` and the
brief JSON `memory_path` points here. Same deviation as the 10-26/10-27
nightlies, documented in decisions.

## Behavior self-audit (registry §fund-manager, nightly)

| Check | Expected | Actual | Verdict |
|---|---|---|---|
| Full day settled, EOD chain to END | EOD cron START→END exit 0 | `START 16:30:02 → END 16:34:08 EDT`, exit 0 | PASS |
| Risk snapshot flushed | eod row today | Row 2026-10-28 20:34:04 UTC `source=eod`: equity $96,515.84, daily_pnl −$162.47 (−0.17%) | PASS |
| Black-swan scan ran | verdict logged | `✅ No black-swan signatures detected` 16:31:02 | PASS |
| Sleeve P&L sane | sums ≈ portfolio | Untagged 2 pos $10,266 (+$655.27) + Value 1 pos $7,257 (−$766.92); deployed $17,523, unreal −$111.65; broker-exact post-resync | PASS |
| Intraday scans clean (14–19h) | SYNC/TRAIL zeros, no violations | 17:00/18:00/19:00 (re-read tonight): `[SYNC] 0 … 0 broker-only open`, no stop-loss violations, `[TRAIL] broker_matches=3`, equity steady $96,515.84 | PASS |
| Order lifecycle | 0 pending, no RECON gap | 58 orders total, 0 pending; no `held_for_orders` skips; no broker-only-open legs | PASS |
| Mongo == Alpaca | no drift | Nightly dry-run 00:21:57 UTC: `snapshot_status ok, broker_snapshot_ok true`, `missing_at_broker=[] broker_only=[] closed=[]` | PASS |
| LLM router in cap | spend ≤ $10, 0 failures | 4 calls today, 0 fail, cost $0.00 (local ladder) | PASS |
| Circuit breaker | clear or tripped-with-cause | `last_action=ok`, DD 3.02%, VIX 16.9, port vol 1.2%, manual_kill=no | PASS |
| Late pipeline landed | shadow 17:35, research 18:05, stocks 19:00 | Shadow 17:35:01→17:35:17 COT 2/2 push ok; research refresh done 18:11:37 (brier 0.233 vs 0.25); push-stocks 10-28 ✓ (200/4) | PASS |
| Approval queues | readable, respected | approvals + executions both readable, count=0; executor alive (10:15 + 20:15 runs, no unreachable streak) | PASS |
| Infra §infra | 0 unexpected restarts | trading + algotrade: all restartCount=0 except `polymarket-7456856b49-nn6d6` restarts=1 (unchanged vs yesterday, benign completed sidecar, out of FM scope) | PASS |
| Main pipeline (carryover) | exit 0, debates run | **3rd straight exit=1 day** (10-26/27/28): pre-signals timeout-killed 124 mid-pass; G BUY 0.3743 undispositioned; run row orphaned `running` | FAIL (warning severity; fail-safe held, no bad fills) |
| Sleeve engine (carryover) | exit 0 | Exit 124 4th session in 6 days; attribution/snapshot/black-swan decoupled paths survived | WARN (known, proposal 2026-10-15 open) |

## Late-pipeline verification (all landed)

- **fund-manager:** EOD snapshot flushed ($96,515.84/−$162.47); regulatory-shadow
  17:35 ok (COT 2/2, push ok); fm-research 18:05 done (brier 0.233 vs 0.25
  baseline, hit_rate 0.625); push-stocks 10-28 landed (200 stocks, marketQuotes 4).
- **mt4 (per MT4 nightly 20:08, not re-audited):** day settled, 4/4 acked,
  realized +113.64, 1 fresh OPEN, no orphans; EA v3.16 alive; bars fresh.
- **hsi:** push-hsi landing continuously through the evening; `brief-hsi.json`
  2026-10-28 emitted 08:37 UTC (status ok); journal `trades-2026-10-28.jsonl`
  shows decision HOLDs + reasoned skips (IDEMPOTENCY/NO_EDGE); quality precheck
  `fired signals filled: pass`.
- **social:** social-signals runs 23:45 + 00:17 healthy (traces pushed, 0 open
  trades); ECON BLACKOUT active ±24h around FOMC 10-28 — expected idle, benign.
  pull-social HTTP 403 retries with backoff, universe built — benign.
- **fm-mirofish:** sim + report + push all ok (38/38 reconciled, 0 newly
  resolved). Heartbeat log shows `watch held — skipping` every 5 min (cron
  alive, intentional hold) — explains the dashboard stale warning.

## What went wrong / anomalies vs baseline

1. **Main-pipeline exit=1, now a 3-day streak** (baseline through 09-17 was
   phase_rc=0). Same signature: EDGAR-stage stall → signal-pass timeout kill
   124 mid-pass. Fail-safe held all 3 days (vetoes honored, undispositioned
   candidates unexecuted). Carried from main brief; no allowlist fix mutates
   run_logs or the pipeline → report-only.
2. **Sleeve exit 124, 4th session in 6 days** (10-23/26/27/28). Kill landed
   mid-universe (~FSS); tagging + candidate refresh incomplete. Decoupled
   outputs (attribution, equity snapshot, black-swan) all survived — no data
   loss. Covered by open 2026-10-15 proposal; no `sleeve-timeout` allowlist
   entry → report-only.
3. **`[pre-fundamentals] NameError: _collect_refresh_tickers`, 11th straight
   session.** Non-fatal (ETL SQLite path loaded 100/100 anyway). Needs a code
   ticket; out of allowlist → not touched.
4. **`Model unavailable: opencode-go/deepseek-v4-flash`, 8th straight
   session-day.** market-learning analysis skipped; roundup entry still landed
   via scrape path. Outside allowlist (no third-party LLM calls from this
   agent) → reported only.
5. **Orphaned `run_logs` rows ×3** (10-26/27/28 stuck `running`). No allowlist
   entry → reported only, never hand-edited.
6. **push-stocks single `✗ failed` line for 10-25** in the log between the
   10-24 and 10-26 successes. 10-26/27/28 all landed (200/4). Self-recovered;
   report-only, watch for recurrence.
7. **Alpaca SIP 403 on 100% of tickers** — steady-state entitlement gap,
   unchanged for weeks; yfinance fallback held (46 daily bars). Baseline.
8. **yfinance `.news` empty across sleeve universe**; search-API fallback
   returned 2–10/ticker and wrote rows (NVDA 10, GOOGM 10, RMD 3, FSS 2,
   BMI 1). Coverage maintained via fallback.
9. **Concentration (dashboard, pre-existing):** INGR 52% + NFG 42% of FM gross.
   Unchanged; no thesis-health trigger → reported, not proposed (weight changes
   are manual_only).
10. **`fm-mirofish-heartbeat` stale 4h+ (dashboard warning).** Root cause now
    confirmed benign-by-design: 5-min cron alive, `watch held — skipping`.
    Outside FM allowlist → report-only.
11. **ai-team-cron.log script noise** (unquoted grep patterns, `ai-team-common.sh:204`
    syntax errors). Cosmetic — today's briefs/decisions all emitted. Repair
    already proposed as `mt4.ai-team-script-noise-2026-10-28` (manual_only) by
    the MT4 nightly; executor handed it to brief agents at 20:15 and reported
    it. **Not re-proposed here** (would duplicate a live proposal).

## Fix attempts (allowlist-only)

1. `fm.executions-check` (safe) — SKIPPED 00:22 UTC. Trigger: nightly re-check
   of APPROVED-but-unexecuted. Both queues readable, count=0, no error key.
   Executor's 20:15 handoff (`mt4.ai-team-script-noise-2026-10-28`) reviewed:
   already a live MT4 pending approval, not FM-executable → no action, no
   duplicate proposal. Verification: queues re-read empty after review.
2. `fm.resync-positions` (safe) — SKIPPED (no-op path) 00:21:57 UTC. Trigger:
   routine nightly drift check. Deterministic reconciler **dry-run only**:
   `snapshot_status ok, broker_snapshot_ok true`, missing/broker_only/closed
   all empty. EOD's `--apply` (20:36 UTC) already refreshed quotes in place;
   nothing further to write. No delete/drop/replace performed.
3. `fm.order-lifecycle-watch` (safe) — SKIPPED (nothing to do). 17:00/18:00/
   19:00 scans all zeros, 0 pending of 58, no RECON warning, no live-leg
   conflict → no pending_approvals proposal needed.

Risky-fix budget used 0/3. No manual_only threshold met → no new
pending_approvals.

## Decisions

- Day accepted as settled: EOD chain clean, snapshot flushed, book synced to
  the cent, 0 pending, CB clear, black-swan clean → no halt, no hedge, no
  exits. Overnight risk sits in 3 OPEN positions; stop-loss scans clean.
- No orders placed or cancelled by this agent; nothing in the nightly mandate
  requires trading when settlement is clean.
- PCE (10-29 08:30 ET) is the next high-impact event; FOMC statement already
  absorbed (market recovered into the close, −0.17%).
- Main exit=1 streak + sleeve 124 + NameError + model outage stay
  human-tracked carryovers (standing items, consumed by executor as
  needs-agent where applicable). Not normalized: verdict stays degraded on
  merits per the aggregate rule.
