---
date_modified: 2026-10-13T00:24:20Z
tags: [ai-team, fund-manager, nightly, 2026-10-12]
status: final
related: ["[[2026-10-12-eod]]", "[[2026-10-12-main]]", "[[2026-10-12-morning]]", "[[2026-10-09-nightly-fm]]", "[[fundmanager-calibration-policy]]"]
---

# Fund Manager Nightly Heal — 2026-10-12 (detail record)

Trading date Mon 2026-10-12 (ET). Run ~20:24 EDT (00:24Z 10-13),
after all late pipelines settled (EOD 16:30 EDT, regulatory-shadow 17:35,
fm-research 18:05, push-stocks 19:00 EDT, social-signals 00:15Z).
Binding: `scripts/ai-team/registry.md` (§fund-manager, §global). Phase
`nightly`: verify the full trading day settled cleanly, scan logs for new
failures, fix ONLY via the allowlist.

**Path note:** the task template names `2026-10-12-nightly.md`, but that path
is already the MT4 nightly record (written ~20:04 EDT by the MT4 agent).
Per prior convention (`2026-10-06-nightly-fm.md` … `2026-10-09-nightly-fm.md`)
this FM record lives here; overwriting the MT4 file would destroy a durable
record. The brief JSON `memory_path` points here.

Precheck queues: approvals `count=0`, executions `count=0`, both readable (no
`error` gap) — nothing APPROVED-but-unexecuted to run, nothing re-proposed
from these queues.

## Behavior self-audit (expected vs actual, registry §fund-manager)

| Check | Expected | Actual (with source) | Verdict |
|---|---|---|---|
| EOD settlement | eod cron exit 0, END marker | `FUNDMANAGER EOD CRON END: 2026-10-12 16:34:08 EDT`, black-swan clean, equity snapshot wrote | pass |
| Risk snapshot flushed | source=eod row for today | **Verified live tonight via Mongo:** `{2026-10-12 20:34:04Z, source eod, equity 96306.60, daily_pnl +108.74, cash 75144.55, positions 21162.05}`. Writer SUCCEEDED — no backfill needed | pass |
| Intraday snapshots 17–19h EDT | clean syncs, no violations | 17:00 ($96,305.58/+$107.72), 18:00 ($96,307.79/+$109.93), 19:00 ($96,298.95/+$101.09): `[SYNC] 0 reconciled…0 broker-only open` ×3, stop scans clean, `[TRAIL]` 4 FM symbols (INGR/NFG/NVDA/UTHR) | pass |
| Positions sync | Mongo == Alpaca | **Verified live tonight:** 4 OPEN (INGR 77 @96.22, NFG 62.18 @79.71, NVDA 17 @226.20, UTHR 9 @550.10), all `last_resync_at 2026-10-12 20:36:34Z` from EOD-phase `--apply`; evening SYNCs 0 broker-only. No drift → resync not re-run (idempotency) | pass |
| Order lifecycle | no stranded rows, no dupes | 0 orders filled/rejected today; evening `[SYNC]`/`[IMPORT]` clean; no `[RECON]` broker-only warnings; no `held_for_orders` skip | pass |
| Circuit breaker | clear | Drawdown 4.18% (< 5% warn), VIX 15.2, vol 12.2%, `last_action ok`, manual_kill false. **Persisted `circuit_breaker_state` doc `updated_at 2026-10-12T17:14:50Z` — the 10-07-stale-doc nit is FIXED** | pass |
| Sleeve attribution | sum ≈ portfolio P&L | Momentum +$539.24 + Untagged +$296.76 + Value −$615.23 = +$220.77 ✓ exact (per EOD brief; post-resync marks reconcile to the cent) | pass |
| Black-swan scan | ran | `✅ No black-swan signatures detected` 16:31:03 | pass |
| Sleeve engine | exit 0 | **`exited 124 (non-fatal)`** at 16:34:03 — timeout-killed, 8th consecutive EOD occurrence. Attribution read succeeded earlier so nothing downstream blocked | warn (chronic) |
| Thesis overlay re-read | explicit re-read | No thesis step in EOD cron log; no position shows sell-grade deterioration (worst INGR −7.6%, stop intact). Logging gap, not trading gap — same note as 10-08/10-09 | warn (info-grade) |
| LLM router / cost | within cap | `llm_calls` today **18 calls, 11 failed** (8× journal_lesson + 2× debate + 1× fm_shadow_research), 7 succeeded, **cost $0.00** vs $10 cap. Debate fallback already covered in main/EOD briefs; `.env` variant fix (`max → xhigh`) in place, 17:15 UTC debate retry succeeded | pass (failures availability, not spend) |
| Approval executor | alive today | 10:15 (`mt4.disable-spx500-2026-10-12`) picked up + reported ok (needs-agent no-op). 11:30 + 14:00 `dashboard unreachable — skip` ×2, not a streak (MT4 nightly concurs) | pass |
| fm-research 18:05 | ran | `fm-research-cron.log`: collect → evaluate (`resolved 0, pending 35, abstain 11`) → refresh promotion gates → `pipeline done` 18:12:38 EDT | pass |
| regulatory-shadow 17:35 | ran + pushed | Collector ran but **`ERROR: collector exited 1` — dashboard push HTTP 400** (`schedule13d.first_seen_at must not precede schedule13d.acceptance_at`). **3rd consecutive trading day (10-08, 10-09, 10-12).** Local audit row still written; dashboard observations missing 3 sessions | fail (warning severity) |
| Late pipeline (adjacent) | pushes land | push-stocks `2026-10-12, 200 stocks, marketQuotes 4` ✓; push-hsi slot ran 03:35 (precheck hsi `trusted`, ageHours 12.3) ✓; social-signals healthy thru 00:15Z (0 open social trades, ECON BLACKOUT ±24h CPI 10-13 — no entries by design) ✓; pull-social 403 retry storms with pushes succeeding (benign) ✓ | pass |
| Daytime briefs | emitted | morning + main + eod FM memory briefs all present for 10-12, plus MT4 nightly | pass |
| Data feeds | bars + news primary paths | **Alpaca SIP bars denied for every ticker** (`subscription does not permit querying recent SIP data`) → yfinance fallback held on every scan; yfinance `.news` empty → search-API fallback. Outcome unaffected (TILE blocked by promotion gate, 0 fills) | warn (external, fallback held) |

## What went wrong / anomalies vs baseline

1. **regulatory-shadow dashboard push failing 3rd trading day (extent +1).**
   Identical payload-validation error on 10-08, 10-09, and tonight 10-12
   (`schedule13d.first_seen_at must not precede schedule13d.acceptance_at`;
   collector exit 1). Local audit (`runs.jsonl`) still written each run, so
   evidence is preserved, but the dashboard has no observations for 3
   sessions. Root cause is a date-ordering bug in the collector payload — a
   developer fix outside the FM allowlist. Re-proposed below under the SAME
   id (prior `fm.appr-regshadow-payload-20261009n` expired 10-11 with no
   recorded human decision; queue reads empty tonight). Also note `SMLR: not
   found in SEC ticker directory` on every recent run — same delisted symbol
   as the yfinance 404s; candidate-level noise.
2. **Sleeve engine exit 124 (non-fatal, chronic, 8th EOD).** Same timeout
   family as every EOD since 10-02. Attribution + snapshots unaffected. No
   allowlist fix covers re-running the sleeve engine — anomaly only. If it
   persists past the coming weekend's maintenance window, file a proposal
   (registry §proposals).
3. **`--variant` mismatch considered resolved, not re-proposed.** EOD brief
   records the fix applied outside this run (`.env` line 23: variant
   `max → xhigh`; `OPENCODE_DEBATE_VARIANT=xhigh` verified present) and the
   17:15 UTC debate retry succeeding. `algo-trading-review.sh:78` still
   passes `--variant "$VARIANT"`, but with a valid value the flag-vs-CLI
   mismatch no longer fires. Tonight: 1 smoke-test + 1 debate success, no new
   review-path failure. Standing proposal `fm.appr-variant-flag-20261008n`
   (expired 10-11, no decision) is left lapsed per the EOD agent's judgment.
4. **Alpaca SIP denial → yfinance fallback, 5th session.** Benign known,
   fallback held with 45 daily bars on every scan.
5. **FM MiroFish heartbeat stale 4h** (dashboard warning) — `stack-watch`
   log shows `watch held — skipping` all evening (1000-line streak); the
   16:45 shadow cron itself ran (prepare/sim/report completed, snapshot
   written, resolver reconciled 23/23 earlier). Shadow-only sidecar, out of
   FM allowlist scope; noted for the sidecar owner. No heartbeat restart
   attempted — never break a working pipeline for a cosmetic gap.
6. **Exposure concentration (info):** FM INGR 47%, NFG 38% of FM gross per
   dashboard. With 78% cash ($75.1k) and 4 positions, concentration is the
   known shape of this book, not a breach. No `fm.position-close` trigger
   (no thesis-health ≤4 + overlay signal).
7. **Precheck dashboard items MT4-scoped** (SPX gate, WTI bleed, execution
   gap, starvation) — covered by tonight's MT4 nightly, out of scope here,
   no FM action.
8. **`ai-team-cron.log` shell errors persist** (`mt4-daily.sh:55`,
   `mt4-decision.sh:60`, `ai-team-common.sh:204`) — pre-existing
   script-quoting noise, no FM allowlist entry, briefs emit fine (also noted
   by MT4 nightly).

## Fix attempts (allowlist only — 0 applied, 5 skipped, 1 proposed)

| id | risk | status | before → after / reason |
|---|---|---|---|
| executions-precheck | safe | skipped (no-op) | approvals + executions queues readable, count 0 → nothing APPROVED-but-unexecuted to run; nothing re-proposed from these queues |
| fm.resync-positions | safe | skipped | live Mongo re-check tonight: 4 OPEN rows `last_resync_at 2026-10-12 20:36:34Z` (EOD `--apply`), evening SYNCs 0 broker-only → zero drift, `--apply` not re-run, no collection mutation |
| fm.idempotency-cleanup | safe | skipped | no duplicate order attempts, 0 fills |
| fm.router-failover | safe | skipped | single provider configured; provider recovered (debate + smoke successes 17:10/17:15 UTC, 5 shadow_research successes 18:12) |
| fm.order-lifecycle-watch | safe | skipped | no `[RECON]` broker-only warning, no `held_for_orders` skip; no live-leg conflict → no approval proposed |
| fm.snapshot-backfill | manual_only | skipped (unneeded) | eod row verified in Mongo — writer succeeded, nothing to backfill |
| fm.appr-regshadow-payload-20261009n | manual_only | proposed (standing, same id) | regulatory-shadow dashboard push 400 3rd trading day; collector date-ordering bug needs developer fix; prior proposal expired 10-11 undecided |

Risky-fix count: 0/3. No rollback needed (nothing applied).

## Pending approvals (1, +24h)

1. `fm.appr-regshadow-payload-20261009n` (manual_only) — fix
   `schedule13d.first_seen_at` preceding `schedule13d.acceptance_at` in the
   regulatory-shadow collector payload (clamp/order the dates or skip the
   offending filing), re-run the 17:35 collector, verify dashboard push ok.
   Impact: restores dashboard observations (local audit already intact); no
   trading behavior change. Expires 2026-10-14T00:24:20Z.

## Decisions

- Day settled clean mechanically: EOD snapshot row verified in Mongo ($96,306.60
  / +$108.74), 3/3 evening intraday runs green, positions match broker (fresh
  resync 20:36Z), SYNC 0 broker-only clean, CB clear (persisted doc fresh
  again), 0 fills (TILE correctly blocked by promotion gate).
- behavior_status `degraded` (regulatory-shadow push fail 3rd day + sleeve-124
  chronic + SIP-fallback 5th day; no critical FM failure). Not broken: every
  money-relevant check passes.
- Nothing applied tonight (nothing safely appliable); one standing manual_only
  carry (regshadow payload, same id); variant-flag item left lapsed as fixed.
- Tomorrow's watch (Tuesday): regshadow 4th-day failure, sleeve-124 9th day,
  CPI 08:30 ET reaction (book holds 4 positions, 78% cash into the print),
  TILE re-debate with xhigh variant on the main run.

## Numbers for the record

- Equity EOD $96,306.60, daily P&L +$108.74; 19:00 intraday $96,298.95/+$101.09.
- Drawdown 4.18% (warn @ 5%), VIX 15.2, portfolio vol 12.2% vs 10% target.
- Book: 4 OPEN (INGR 77, NFG 62.18, NVDA 17, UTHR 9), ~78% cash, 0 pending orders.
- LLM: 18 calls, 11 failed (availability), $0.00 vs $10 cap.
- Prechecks 00:20Z: quality `trusted` (all 6 sources), health `ok`
  (equity 96298.95, 4 pos, 57 orders), actions 2 warnings (mirofish heartbeat
  stale 4h, concentration info), approvals 0, executions 0.
