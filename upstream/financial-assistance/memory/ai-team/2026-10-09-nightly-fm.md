---
date_modified: 2026-10-10T00:20:44Z
tags: [ai-team, fund-manager, nightly, 2026-10-09]
status: final
related: ["[[2026-10-09-eod]]", "[[2026-10-09-main]]", "[[2026-10-09-morning]]", "[[2026-10-08-nightly-fm]]", "[[fundmanager-calibration-policy]]"]
---

# Fund Manager Nightly Heal — 2026-10-09 (detail record)

Trading date Fri 2026-10-09 (ET). Run ~20:20 EDT (00:20Z 10-10),
after all late pipelines settled (push-stocks 19:00 EDT, social-signals
00:15Z, intraday 19:00 EDT snapshot). Binding: `scripts/ai-team/registry.md`
(§fund-manager, §global). Phase `nightly`: verify the full trading day settled
cleanly, scan logs for new failures, fix ONLY via the allowlist.

**Path note:** the task template names `2026-10-09-nightly.md`, but that path
is already the MT4 nightly record (written ~00:10Z by the MT4 agent).
Per prior convention (`2026-10-06-nightly-fm.md` … `2026-10-08-nightly-fm.md`)
this FM record lives here; overwriting the MT4 file would destroy a durable
record. The brief JSON `memory_path` points here.

Precheck queues: approvals `count=0`, executions `count=0`, both readable (no
`error` gap) — nothing APPROVED-but-unexecuted to run, nothing re-proposed
from these queues.

## Behavior self-audit (expected vs actual, registry §fund-manager)

| Check | Expected | Actual (with source) | Verdict |
|---|---|---|---|
| EOD settlement | eod cron exit 0, END marker | `FUNDMANAGER EOD CRON END: 2026-10-09 16:33:38 EDT`, sleeve-news pass + equity snapshot wrote | pass |
| Risk snapshot flushed | source=eod row for today | **Verified live tonight via Mongo:** `{timestamp 2026-10-09 20:33:35Z, source eod, equity 96200.75, daily_pnl +156.35}`. Writer SUCCEEDED — no backfill needed | pass |
| Intraday snapshots 17–19h EDT | clean syncs, no violations | 17:00 ($96,202.45/+$158.05), 18:00 ($96,200.58/+$156.18), 19:00 ($96,199.62/+$155.22): `[SYNC] 0 reconciled…0 broker-only open` ×3, stop scans clean, `[TRAIL]` 4 FM symbols | pass |
| Positions sync | Mongo == Alpaca | **Verified live tonight:** Mongo OPEN = 4 rows (qty 77 / 62.18 / 17 / 9, `last_resync_at 2026-10-09 17:26:21Z` from main-phase `--apply`) matching broker symbols/qtys per EOD brief; evening SYNCs 0 broker-only. No drift → resync not re-run (idempotency) | pass |
| Order lifecycle | no stranded rows, no dupes | 0 orders today; broker open orders 0; no rejections; no `[RECON]` broker-only warnings; no `held_for_orders` skip | pass |
| Circuit breaker | clear | Live readings drawdown 4.37% (< 5% warn), VIX 14.8, vol 12.2%, `last_action ok`, manual_kill false. Persisted `circuit_breaker_state` doc still stamped 10-07 (read path live, write stale) | pass + known nit |
| Sleeve attribution | sum ≈ portfolio P&L | Momentum +$593.30 + Untagged +$223.01 + Value −$702.24 = +$114.07 ✓ exact (per EOD brief) | pass |
| Black-swan scan | ran | `✅ No black-swan signatures detected` 16:30:33 | pass |
| Sleeve engine | exit 0 | **`exited 124 (non-fatal)`** — timeout-killed at 180s, 16:33:34. 7th consecutive EOD occurrence (10-02, 05, 06, 07, 08, 09); attribution read succeeded earlier so nothing downstream blocked | warn (chronic) |
| Thesis overlay re-read | explicit re-read | No thesis step in EOD cron; no position shows sell-grade deterioration (worst INGR −8.8% on resync marks, stop intact). Logging gap, not trading gap — same note as 10-08 | warn (info-grade) |
| LLM router / cost | within cap | `llm_calls` today **0 calls, $0.00** vs cap $10.00. No failure evidence | pass |
| Approval executor | alive today | 04:45 (2 HSI items) + 10:15 (`mt4.disable-spx500-2026-10-09`) EDT all picked up + reported ok (needs-agent no-ops). Single 00:16 `dashboard unreachable — skip`, not a streak | pass |
| fm-research 18:05 | ran | `fm-research-cron.log`: refresh + pipeline `completed` 18:05:57 EDT | pass |
| regulatory-shadow 17:35 | ran + pushed | Collector ran but **`ERROR: collector exited 1` — dashboard push HTTP 400** (`schedule13d.first_seen_at must not precede schedule13d.acceptance_at`). **2nd consecutive day (10-08 same error).** Local audit row still written; dashboard observations missing 2 days | fail (warning severity) |
| Late pipeline (adjacent) | pushes land | push-stocks `2026-10-09, 200 stocks, marketQuotes 4` ✓; push-hsi mtime 03:35 ✓ (per MT4 nightly verification); social-signals healthy thru 00:15Z (0 open social trades) ✓; pull-social 403 retry storms with pushes succeeding (benign) ✓ | pass |
| Daytime briefs | emitted | morning + main + eod FM memory briefs all present for 10-09, plus MT4 nightly | pass |
| Data feeds | bars + news primary paths | **Alpaca SIP bars denied for every ticker** (`subscription does not permit querying recent SIP data`) → yfinance fallback held (4th consecutive day); yfinance `.news` empty → search-API fallback. Outcome unaffected (0-signal day by design) | warn (external, fallback held) |

## What went wrong / anomalies vs baseline

1. **regulatory-shadow dashboard push failing 2nd day (NEW extent).**
   Collector exits 1 on 10-08 AND 10-09 with identical payload-validation
   error: `schedule13d.first_seen_at must not precede schedule13d.acceptance_at`.
   Local audit (`runs.jsonl`) still written, so evidence is preserved, but the
   dashboard has no observations for 2 days. Root cause is a date-ordering bug
   in the collector payload (first_seen_at precedes acceptance_at for some 13D
   filing) — a developer fix outside the FM allowlist. Proposed below as
   `fm.appr-regshadow-payload-20261009n` (manual_only). Also note `SMLR: not
   found in SEC ticker directory` on all 3 recent runs — same delisted symbol
   as the yfinance 404s; candidate-level noise.
2. **Sleeve engine exit 124 (non-fatal, chronic, 7th EOD).** Same timeout
   family as every EOD since 10-02. Attribution + snapshots unaffected. No
   allowlist fix covers re-running the sleeve engine — anomaly only.
3. **`$SMLR possibly delisted`** — yfinance 404s in the sleeve universe pass.
   Candidate-level data gap only; not in book. No action.
4. **Alpaca SIP denial → yfinance fallback, 4th day.** Benign known, fallback
   held with 47 bars each on every scan.
5. **Persisted CB doc stale (10-07)** while cron computes fresh readings daily
   (4.53% morning → 4.37% EOD). Observability nit; no allowlist fix, no action.
6. **`--variant` residual at `algo-trading-review.sh:78` still present**
   (verified tonight). No review-path failure today (0 LLM calls), but the
   flag-vs-CLI mismatch persists with no recorded human decision — standing
   re-proposal below (4th: 10-05 approval needs-agent no-op, 10-07 nightly
   re-proposal, 10-08 nightly re-proposal now lapsed 00:30Z, carried here
   under the SAME id per idempotency).
7. **fm-mirofish forecast failing again** (502 + zep extraction_failed on
   10-09; resolver/reconcile still succeed 22/22; heartbeat log shows
   `watch held — skipping` all evening = the 4h-stale heartbeat warning).
   Shadow-only sidecar, out of FM allowlist scope; noted for the sidecar owner.
8. **Precheck dashboard items are MT4-system scoped** (WTI bleed, SPX
   override/gate, execution gap, stuck-pending, starvation, open-price info)
   — covered by tonight's MT4 nightly, out of scope for this FM brief, no FM
   action. FM concentration note (INGR 47% / NFG 38% of FM gross) stays
   informational: no thesis-health ≤4 + overlay signal, so no
   `fm.position-close` proposal.
9. **`ai-team-cron.log` shell errors persist** (`mt4-daily.sh:55`,
   `mt4-decision.sh:60`, `ai-team-common.sh:204`) — pre-existing script-quoting
   noise, no FM allowlist entry, anomaly only (also noted by MT4 nightly).

## Fix attempts (allowlist only — 0 applied, 5 skipped, 2 proposed)

| id | risk | status | before → after / reason |
|---|---|---|---|
| executions-precheck | safe | skipped (no-op) | approvals + executions queues readable, count 0 → nothing APPROVED-but-unexecuted to run; nothing re-proposed from these queues |
| fm.resync-positions | safe | skipped | live Mongo re-check tonight: 4 OPEN rows `last_resync_at 2026-10-09 17:26:21Z`, evening SYNCs 0 broker-only → zero drift, `--apply` not re-run, no collection mutation |
| fm.idempotency-cleanup | safe | skipped | no duplicate order attempts, 0 orders |
| fm.router-failover | safe | skipped | no LLM provider failure today ($0.00, 0 calls) |
| fm.order-lifecycle-watch | safe | skipped | no `[RECON]` broker-only warning, no `held_for_orders` skip; no live-leg conflict → no approval proposed |
| fm.snapshot-backfill | manual_only | skipped (unneeded) | eod row verified in Mongo — writer succeeded, nothing to backfill |
| fm.appr-variant-flag-20261008n | manual_only | proposed (standing, 4th, same id) | `--variant "$VARIANT"` still at `algo-trading-review.sh:78`; prior approvals/proposals have no recorded human decision |
| fm.appr-regshadow-payload-20261009n | manual_only | proposed (new) | regulatory-shadow dashboard push 400 2 days running; collector date-ordering bug needs developer fix |

Risky-fix count: 0/3. No rollback needed (nothing applied).

## Pending approvals (2, +24h)

1. `fm.appr-variant-flag-20261008n` (manual_only) — drop or rename the
   `--variant` flag in `algo-trading-review.sh` [main] step (line 78), or pin
   an opencode CLI version that accepts it. Impact: review-path CLI compat;
   no trading behavior change. Expires 2026-10-11T00:20:44Z.
2. `fm.appr-regshadow-payload-20261009n` (manual_only) — fix
   `schedule13d.first_seen_at` preceding `schedule13d.acceptance_at` in the
   regulatory-shadow collector payload (clamp/order the dates or skip the
   offending filing), re-run the 17:35 collector, verify dashboard push ok.
   Impact: restores dashboard observations (local audit already intact); no
   trading behavior change. Expires 2026-10-11T00:20:44Z.

## Decisions

- Day settled clean mechanically: EOD snapshot row verified in Mongo, 3/3
  evening intraday runs green, positions match broker, SYNC 0 broker-only
  clean, CB clear, 0 orders (0-signal day by design, NVDA held-not-rebought).
- behavior_status `degraded` (regulatory-shadow push fail 2nd day + sleeve-124
  chronic + SIP-fallback 4th day + CB-doc-stale nit; no critical FM failure).
  Not broken: every money-relevant check passes.
- Nothing applied tonight (nothing safely appliable); one standing manual_only
  carry (variant flag, same id) + one new manual_only proposal (regshadow
  payload).
- Tomorrow's watch (Monday): regshadow 3rd-day failure, sleeve-124 8th day,
  any review-path failure implicating the `--variant` flag, INGR/NFG
  concentration on the morning thesis read.

## Numbers for the record

- Equity EOD $96,200.75, daily P&L +$156.35; 19:00 intraday $96,199.62/+$155.22.
- Drawdown 4.37% (warn @ 5%), VIX 14.8, portfolio vol 12.2% vs 10% target.
- Book: 4 OPEN (INGR 77, NFG 62.18, NVDA 17, UTHR 9), ~78% cash, 0 pending orders.
- Prechecks 00:20Z: quality `trusted` (FM ageHours 1.33), health `ok`
  (equity 96199.62, 4 pos, 57 orders), actions 10 items (6 MT4-scoped, 2
  mirofish warnings, 1 concentration info, 1 open-price info).
