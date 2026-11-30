---
date_modified: 2026-10-08T00:24:00Z
tags: [ai-team, fund-manager, nightly, 2026-10-07]
status: final
related: ["[[2026-10-07-eod]]", "[[2026-10-07-main]]", "[[2026-10-07-morning]]", "[[2026-10-06-nightly-fm]]", "[[fundmanager-calibration-policy]]"]
---

# Fund Manager Nightly Heal — 2026-10-07 (detail record)

Trading date Wed 2026-10-07 (ET). Run ~20:20–20:25 EDT (00:20–00:25Z 10-08),
after all pipelines settled (push-stocks 19:00 last). Binding:
`scripts/ai-team/registry.md` (§fund-manager, §global). Filename note: the task
template names `2026-10-07-nightly.md`, but that path holds the MT4 nightly
record by repo convention (cf. 10-02, 10-05, 10-06); the FM record lives here
and the brief JSON points at this file.

Daytime FM briefs did the heavy analysis (morning 08:05, main 13:20, eod 16:40);
this nightly verifies end-of-day state, scans logs for NEW failures since EOD,
executes APPROVED-but-unexecuted items if mechanically safe, and fixes ONLY via
the allowlist (+ human-approved items the executor deferred as needs-agent).

## Behavior self-audit (expected vs actual, registry §fund-manager nightly)

| Check | Expected | Actual (with source) | Verdict |
|---|---|---|---|
| Full-day settlement | EOD ran, snapshot flushed, 0 dangling | EOD START 16:30:04 → END 16:37:42 EDT (exit 0, markers present). `risk_snapshots` had NO `source=eod` row (writer exit=124) → **backfilled tonight** (see §Fix attempts): 1 eod row 20:37:42Z equity=$96,174.71 daily_pnl=−$233.16. 0 pending of 57 orders | pass (recovered) |
| Positions sync (Mongo==Alpaca) | no drift | Mongo OPEN=4 (INGR 77, NFG 62.18, NVDA 17, UTHR 9 — tickers+qtys match eod live broker check). Evening SYNCs 17:00/18:00/19:00: 0 reconciled, 0 errors, 0 broker-only open. `--apply` NOT run (nothing to write) | pass |
| Circuit breaker | posture known, no false trip | Mongo `circuit_breaker_state`: last_action=ok, manual_kill=false, updated 17:02Z. EOD posture: drawdown 4.41% (< 5% warn), VIX 15.1 | pass |
| Order lifecycle | SYNC clean, no broker-only | 17:00/18:00/19:00 intraday SYNCs clean, stop-scans clean, no `[RECON]` warnings, no `held_for_orders` | pass |
| Late pipeline | shadow 17:35, research 18:05, push-stocks 19:00 | regulatory-shadow completed 17:35:19 (COT ok 2/2; 13D partial 1 filing/50; SMLR absent from SEC directory — carried noise). fm-research pipeline done 18:14:17. push-stocks `2026-10-07, 200 stocks, marketQuotes 4` ✓. Intraday snapshots through 19:00 EDT ($96,180.32) ✓ | pass |
| HSI cross-check | pushes landed | push-hsi mtime 03:35 ✓ (last lines 3403→3484 trades ok). brief-hsi.json 04:37 present. precheck hsi `trusted`, fired-filled pass | pass |
| MT4 cross-check | healthy | precheck mt4 ok (5 strategies, 132 active, stale_symbols=0); social-signals healthy thru 00:15Z (pushes ok, 0 open social trades); pull-social 403 retry storms benign (pushes ok) | pass |
| Approval executor | alive today | 04:45 + 10:15 + 16:45 EDT runs all picked up + reported ok. No `dashboard unreachable` streak (isolated skips 10-02/10-04 only). 16:45 run picked up `fm.snapshot-backfill-2026-10-07` → needs-agent → **executed by this run** | pass |
| Executions queue | APPROVED-unexecuted run if safe | approvals count=0, executions count=0, both readable → nothing pending in queue. The one approved item (snapshot backfill) was already consumed by the 16:45 executor run and deferred to the brief agent — executed here | pass |
| Dashboard prechecks | readable, no UNKNOWN gap | quality `trusted` (FM reachable, equity positive, 1.33h fresh); health `ok` (FM $96,180.32 / 4 pos / 57 orders); 6 action items, all MT4/concentration-scoped (FM cited only inside `exposure-concentration`: INGR 47% / NFG 38% — watch only) | pass |
| Sleeve engine | exit 0 | `exited 124 (non-fatal)` — timeout-guard kill, chronic baseline (cron comment: daily since ~09-11). Attribution readable at 12:00 UTC, sums sane (~1% MV diff vs broker close) | warn (chronic, non-fatal) |
| Debate LLM path | 5 personas vote, valid output | Main run `20261007-170027-4172d170`: 32 candidates → 2 BUYs (TILE/CRS), all 5 personas voted, both `blocked_debate`, 0 fills. Tonight `llm_calls` 10-07: 12 rows, $0.00, debate 2/2 success; `fm_shadow_research` 3 FAIL / 3 ok (shadow-only, same family as 10-06) | pass (shadow fails noted) |

## What went wrong / anomalies vs baseline

1. **EOD equity snapshot failed exit=124 (16:37:11→16:37:42) — RECOVERED tonight.**
   First missing-`source=eod` day in recent run (10-01→10-06 all wrote). Same timeout
   family as the sleeve-engine 124s — the box was slow tonight. Human approved the
   eod-proposed backfill; executor 16:45 deferred it (needs-agent); this run inserted
   + verified the row (equity $96,174.71 = cash $75,144.55 + broker close MV
   $21,030.16; daily_pnl −$233.16 vs Alpaca last_equity — note: 19:00 intraday showed
   −$227.55 at $96,180.32; the −$5.61 delta is broker-close vs intraday pricing).
2. **Sleeve engine exit 124 — standing baseline, not new.** No allowlist entry covers
   sleeve timeout → anomaly only, no fix, no approval (daily approval would be spam).
3. **`--variant` residual still present** (`scripts/algo-trading-review.sh:78`, mtime
   Sep 18, flag intact). Yesterday's `fm.appr-variant-residual-20261006` lapsed
   2026-10-08T00:21:50Z with no recorded decision → re-proposed below with fresh
   id/expiry (lapse ≠ rejection).
4. **Red day, book unchanged:** 4 OPEN all session; equity $96,174.71 (−$233.16,
   −0.24%); intraday slide $96,288 → $96,175 → $96,180 close. 2 signals (TILE, CRS)
   both debate-vetoed → 0 buys (TSFA ≤2/day intact, idempotency clean).
   `run_logs` status `partial` (8 data-unavailable + 2 vetoed → 0 fills, not a crash;
   2nd day carrying `partial` — watch if it persists).
5. **Benign knowns (no action):** Alpaca SIP denial → yfinance fallback held every
   scan; pull-social 403 storms with all pushes succeeding; fm-mirofish forecast 502
   (5th day, shadow-only sidecar, out of FM allowlist scope); ai-team cron cosmetic
   quoting errors (`mt4-daily.sh:55`, `mt4-decision.sh:60`, `ai-team-common.sh:204` —
   briefs still emitted); SMLR delisted noise persists.
6. **MT4 action items** (WTI 10% WR bleed, SPX500 override gate, 22 expired signals)
   are out of FM scope — MT4 nightly owns them.

## Fix attempts (allowlist + human-approved deferred item)

| id | risk | status | before → after / reason |
|---|---|---|---|
| fm.snapshot-backfill-2026-10-07 | manual_only (human-approved 10-07, executor needs-agent 16:45) | **applied** 00:22–00:23Z | before: 0 `source=eod` rows for 10-07 (writer exit=124). after: 1 row `_id=6ac6e21c7c30402c23d127d1`, 20:37:42Z, equity=96174.71, daily_pnl=−233.16. Rollback: `db.risk_snapshots.deleteOne({_id:ObjectId('6ac6e21c7c30402c23d127d1')})`. Verification: count-documents eod@10-07 == 1; row re-read matches |
| executions-precheck | safe | skipped (no-op) | approvals=0, executions=0, both readable (no `error` gap) → nothing in queue; the one approved item arrived via executor log, handled above, not re-proposed |
| fm.resync-positions | safe | skipped (verified, no-op) | before: Mongo OPEN=4, evening SYNCs 0 broker-only. EOD dry-run 20:39 UTC already showed zero drift; `--apply` NOT run (registry: never hand-edit positions) |
| fm.idempotency-cleanup | safe | skipped | 0 pending/syncing/submitted orders (total 57); no dupe idempotency keys |
| fm.order-lifecycle-watch | safe | not triggered | 0 broker-only opens, no `held_for_orders`, no `[RECON]` warnings |
| fm.router-failover | safe | skipped | debate 2/2 success tonight, $0.00 cost; no provider failure |
| fm.cb-reset / fm.atr-nudge | risky | not applicable | CB `ok` (no false trip); no calibrated ATR change |

Risky-fix count this run: 0/3 (untouched). No rollback needed (single insert verified).

## Pending approvals (live)

1. `fm.appr-variant-residual-20261007` (manual_only) — remove or fold the residual
   `--variant "$VARIANT"` at `scripts/algo-trading-review.sh:78` into the model spec
   (same fold pattern already applied to `llm_router.py:240-246` +
   `thesis_review.py:137` on 10-06 13:09). Impact: restores post-signal notify +
   graphify-update path (dark since ≥09-28); zero strategy impact. Lineage:
   `fm.appr-variant-flag-20261005` → `fm.appr-variant-residual-20261006` (lapsed
   2026-10-08T00:21:50Z undecided, not rejected) → this re-proposal. Expires
   2026-10-09T00:24:00Z.

## Decisions

- Executed the human-approved EOD snapshot backfill (executor-deferred); EOD
  continuity restored, verified, rollback recorded.
- No orders executed; book unchanged: 4 OPEN (INGR, NFG, NVDA, UTHR), ~78% cash
  ($75,144.55). Red day −$233.16 (−0.24%); drawdown 4.41%, clear of 5% warn line.
- `behavior_status=degraded` (registry aggregate rule: sleeve-124 warn; all else
  pass; snapshot failure recovered but the underlying timeout family persists).
- Nothing else applied (nothing else appliable); one lapsed manual_only item
  re-proposed with fresh expiry.

## Quotes (evidence)

- `FUNDMANAGER EOD CRON START: 2026-10-07 16:30:04 EDT` → `END: 16:37:42 EDT` +
  `[eod] Sleeve engine exited 124 (non-fatal)` + `[eod] Snapshot failed (exit=124, non-fatal)`
- `regulatory-shadow 17:35:19 completed (COT ok 2/2; 13D partial 1/50)` /
  `fm-research 18:14:17 pipeline done` / `push-stocks 2026-10-07 200+marketQuotes 4 ✓`
- `INSERTED _id: 6ac6e21c7c30402c23d127d1; VERIFY 2026-10-07T20:37:42 eod 96174.71 -233.16; EOD rows 10-07 now: 1`
- `llm_calls 10-07: 12 rows, 0 cost, debate 2/2 ok, fm_shadow_research 3 FAIL/3 ok`
- `executor 16:45: executing fm.snapshot-backfill-2026-10-07 → needs-agent → reported ok`
- `prechecks 00:20Z: quality trusted, health ok, actions 6 items (all MT4/concentration), approvals 0, executions 0`
