---
date_modified: 2026-10-09T00:25:00Z
tags: [ai-team, fund-manager, nightly, 2026-10-08]
status: final
related: ["[[2026-10-08-eod]]", "[[2026-10-08-main]]", "[[2026-10-08-morning]]", "[[2026-10-07-nightly-fm]]", "[[fundmanager-calibration-policy]]"]
---

# Fund Manager Nightly Heal — 2026-10-08 (detail record)

Trading date Thu 2026-10-08 (ET). Run ~20:20–20:30 EDT (00:20–00:30Z 10-09),
after all late pipelines settled (push-stocks 19:00 EDT, social-signals
00:15Z, intraday 19:00 EDT snapshot). Binding: `scripts/ai-team/registry.md`
(§fund-manager, §global). Phase `nightly`: verify the full trading day settled
cleanly, scan logs for new failures, fix ONLY via the allowlist.

**Path note:** the task template names `2026-10-08-nightly.md`, but that path
is already the MT4 nightly record (written ~00:03Z by the MT4 agent).
Per prior convention (`2026-10-06-nightly-fm.md`, `2026-10-07-nightly-fm.md`)
this FM record lives here; overwriting the MT4 file would destroy a durable
record. The brief JSON `memory_path` points here.

Precheck queues: approvals `count=0`, executions `count=0`, both readable (no
`error` gap) — nothing APPROVED-but-unexecuted to run.

## Behavior self-audit (expected vs actual, registry §fund-manager)

| Check | Expected | Actual (with source) | Verdict |
|---|---|---|---|
| EOD settlement | eod cron exit 0, END marker | `FUNDMANAGER EOD CRON END: 2026-10-08 16:33:27 EDT`, sleeve-news pass + equity snapshot wrote | pass |
| Risk snapshot flushed | source=eod row for today | **Verified live tonight via Mongo:** `{timestamp 2026-10-08 20:33:26Z, source eod, equity 96053.67, daily_pnl -120.36}`. Writer SUCCEEDED — no backfill needed (contrast 10-07 exit-124 miss) | pass |
| Intraday snapshots 17–19h EDT | clean syncs, no violations | 17:00 ($96,057.62/−116.41), 18:00 ($96,056.30/−117.73), 19:00 ($96,059.87/−114.16): `[SYNC] 0 reconciled…0 broker-only open` ×3, stop scans clean, `[TRAIL]` 4 FM symbols | pass |
| Positions sync | Mongo == Alpaca | **Verified live tonight:** Mongo OPEN = INGR 77 / NFG 62.18 / NVDA 17 / UTHR 9 — identical to broker per EOD brief; evening SYNCs 0 broker-only. No drift → resync not run | pass |
| Order lifecycle | no stranded rows, no dupes | 0 pending local orders all day; no rejections; no `[RECON]` broker-only warnings | pass |
| Circuit breaker | clear | Live readings drawdown 4.54% (< 5% warn), VIX 15.4, vol 12.2%, `last_action ok`. Persisted `circuit_breaker_state` doc still stamped 10-07 (read path live, write stale) | pass + known nit |
| Sleeve attribution | sum ≈ portfolio P&L | Momentum +618.29 + Untagged +47.61 + Value −700.70 = −34.80 ✓ exact | pass |
| Black-swan scan | ran | `✅ No black-swan signatures detected` 16:30:24 | pass |
| Sleeve engine | exit 0 | **`exited 124 (non-fatal)`** — timeout-killed at 180s, 16:33:24. 6th consecutive EOD occurrence flag (10-02, 05, 06, 07, 08); attribution read succeeded earlier so nothing downstream blocked | warn (chronic) |
| LLM router / cost | within cap | Main brief: 3 calls today, $0.00. No failure evidence tonight | pass |
| Approval executor | alive today | 04:45 (HSI stale-call) + 10:15 (`mt4.spx-rollback-2026-10-08`) runs picked up + reported ok; **no `dashboard unreachable` streak** | pass |
| Late pipeline (adjacent) | pushes land | push-stocks `2026-10-08, 200 stocks, marketQuotes 4` ✓; social-signals healthy thru 00:15Z (one 502 retry recovered) ✓; pull-social 403 storms with push success (benign) ✓ | pass |
| Daytime briefs | emitted | morning + main + eod memory briefs all present for 10-08 | pass |

## What went wrong / anomalies vs baseline

1. **Sleeve engine exit 124 (non-fatal, chronic).** Same timeout family as
   every EOD since 10-02. Attribution + snapshots unaffected. No allowlist fix
   covers re-running the sleeve engine — anomaly only, 6th daily note.
2. **`$SMLR possibly delisted`** — yfinance 404s in the sleeve universe pass
   (16:33:20–22). Candidate-level data gap only; not in book. No action.
3. **Alpaca SIP denial → yfinance fallback** on all intraday trail scans
   (benign known, fallback held with 47 bars each).
4. **Persisted CB doc stale (10-07)** while cron computes fresh readings daily.
   Observability nit carried from main brief; no allowlist fix, no action.
5. **`--variant` residual at `algo-trading-review.sh:78` still present**
   (verified tonight). No review-path failure today (all LLM calls succeeded),
   but the flag-vs-CLI mismatch persists with no recorded human decision —
   standing re-proposal below (3rd: 10-05 approval lapsed, 10-07 nightly
   re-proposal, now).
6. **fm-mirofish forecast 502s ×3 today** (seeds 908B/909B/1111B) — shadow-only
   sidecar, resolver/reconcile steps still succeed (21/21). Out of FM
   allowlist scope; noted for the sidecar owner.
7. **Precheck dashboard items are MT4-system scoped** (WTI bleed, SPX
   override/gate, execution gap, concentration, open-price info) — out of
   scope for this FM brief, no FM action. FM concentration note (INGR 47% /
   NFG 38% of FM gross) stays informational: no thesis-health ≤4 + overlay
   signal, so no `fm.position-close` proposal.
8. **`ai-team-cron.log` shell errors persist** (`mt4-daily.sh:55`,
   `mt4-decision.sh:60`, `ai-team-common.sh:204`) — pre-existing script-quoting
   noise, no FM allowlist entry, anomaly only (also noted by MT4 nightly).

## Fix attempts (allowlist only — 0 applied, 5 skipped, 1 proposed)

| id | risk | status | before → after / reason |
|---|---|---|---|
| executions-precheck | safe | skipped (no-op) | approvals + executions queues readable, count 0 → nothing APPROVED-but-unexecuted to run; nothing re-proposed from these queues |
| fm.resync-positions | safe | skipped | live Mongo re-check tonight: OPEN=4 tickers match broker, evening SYNCs 0 broker-only → zero drift, `--apply` not run, no collection mutation |
| fm.idempotency-cleanup | safe | skipped | no duplicate order attempts, 0 pending |
| fm.router-failover | safe | skipped | no LLM provider failure today |
| fm.order-lifecycle-watch | safe | skipped | no `[RECON]` broker-only warning, no `held_for_orders` skip |
| fm.snapshot-backfill | manual_only | skipped (unneeded) | 10-07 needed it (writer exit-124); tonight the writer succeeded — eod row verified, nothing to backfill |
| fm.appr-variant-flag-20261008n | manual_only | proposed (standing, 3rd) | `--variant "$VARIANT"` still at `algo-trading-review.sh:78`; prior approval + 10-07 re-proposal have no recorded decision |

Risky-fix count: 0/3. No rollback needed (nothing applied).

## Pending approvals (1, +24h)

1. `fm.appr-variant-flag-20261008n` (manual_only) — drop or rename the
   `--variant` flag in `algo-trading-review.sh` [main] step (line 78), or pin
   an opencode CLI version that accepts it. Impact: review-path CLI compat;
   no trading behavior change. Expires 2026-10-10T00:30Z.

## Decisions

- Day settled clean mechanically: EOD snapshot row verified in Mongo, 3/3
  evening intraday runs green, positions match broker, poll-equivalent
  (SYNC 0 broker-only) clean, CB clear, no orders (0-signal day by design).
- behavior_status `degraded` (sleeve-124 chronic warn + standing CB-doc-stale
  nit + variant residual; no critical FM failure). Not broken: every
  money-relevant check passes.
- Nothing applied tonight (nothing safely appliable); one standing
  manual_only re-proposal (variant flag, 3rd).
- Tomorrow's watch: sleeve-124 7th day, any review-path failure implicating
  the `--variant` flag, INGR/NFG concentration on thesis read.

## Numbers for the record

- Equity EOD $96,053.67, daily P&L −$120.36; 19:00 intraday $96,059.87/−114.16.
- Drawdown 4.54% (warn @ 5%), VIX 15.4, portfolio vol 12.2% vs 10% target.
- Book: 4 OPEN (INGR 77, NFG 62.18, NVDA 17, UTHR 9), ~78% cash, 0 pending orders.
- Prechecks 00:20Z: quality `trusted` (FM ageHours 1.33), health `ok`
  (equity 96059.87, 4 pos, 57 orders), actions 6 items (all MT4-scoped).
