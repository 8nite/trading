---
date_modified: 2026-10-27
tags: [ai-team, fund-manager, nightly-phase, daily-brief]
status: durable
related: ["[[fundmanager-calibration-policy]]", "[[market-learning]]"]
---

# Fund Manager — nightly heal detail — 2026-10-27

## Run identity

- Phase: nightly (heal). Run at ~20:22 EDT Tue 2026-10-27 (2026-10-28T00:22Z),
  after all pipelines settled (push-stocks 19:00 last).
- Prechecks generated 2026-10-28T00:19–00:25Z: quality=`trusted` (all 6 sources
  pass), health=`ok` (FM equity $96,678.31, 3 positions, 58 orders), actions=6
  items (1 FM-owned warn), approvals readable count=0, executions readable
  count=0 — no `error` key anywhere, so both queues are genuinely empty.
- Prior briefs today all emitted: morning (08:04, warning/degraded), main
  (13:17, exit=1), eod (16:39, warning/degraded), decisions/2026-10-27.md
  (advisory, HOLD default). Nothing re-fixed here that is already applied.
- PATH NOTE: the task template named `2026-10-27-nightly.md` for this file,
  but that path is already held by today's MT4 nightly brief (written 20:10).
  Per the 10-26 per-system-suffix precedent (`-nightly.md` mt4,
  `-nightly-fm.md`, `-nightly-hsi.md`), FM detail lives here; the brief JSON
  `memory_path` points here. No file was overwritten.

## 1. Expected vs actual per subsystem (registry §fund-manager + nightly late-pipeline)

| Subsystem | Expected | Actual | Verdict |
|---|---|---|---|
| Day settlement | full trading day settles cleanly, EOD chain to END | EOD cron START 16:30:01 → END 16:34:00 EDT, exit 0; equity snapshot written after sleeve kill (decoupled, survived) | pass |
| Risk snapshot flush | `risk_snapshots` row source=eod today | eod row 20:33:57 UTC ($96,678.31 / −$77.04); 5 snapshots today (17:00/18:00/19:00/20:00 UTC intraday + eod) — confirmed in eod brief | pass |
| Regulatory-shadow 17:35 | runs, COT ok, push ok | START 17:35:01 → completed 17:36:20; COT 2/2, 13D 0 filings/50 tickers, dashboard push ok (`inserted_observations: 0` = no new obs, normal) | pass |
| fm-research 18:05 | refresh completes, pipeline done | refresh completed 18:12:14, `pipeline done`; evidence-brief cohort brier 0.233 vs baseline 0.25, hit_rate 0.625 | pass |
| push-stocks 19:00 | lands, marketQuotes fresh | `2026-10-27, 200 stocks, marketQuotes 4` ✓ (only miss nearby: 10-25 fail, recovered 10-26) | pass |
| Intraday snapshots 13–19 UTC | hourly + stop enforcement | 19:00 scan ran: `[SYNC] 0/.../0 errors, 0 broker-only open`, no stop-loss violations; SIP 403 → yfinance fallback held (45 bars × INGR/NFG/UTHR) | pass |
| Positions sync | Mongo == Alpaca | Nightly dry-run 00:21:59 UTC: `missing_at_broker=[] broker_only=[] closed=[]`; OPEN={INGR 77, NFG 62.18, UTHR 9} both sides; quotes fresh (post-EOD `--apply`, `last_resync_at` 2026-10-28 00:21:59 UTC) | pass |
| Order lifecycle | sync clean, 0 broker-only, no RECON | 19:00 `[SYNC]`/`[TRAIL]`/`[IMPORT]` all zeros, broker_matches=3; orders 48 filled / 9 canceled / 1 expired, 0 pending; no `held_for_orders` skips | pass |
| Main pipeline (carryover) | exit 0, 5 debates, ≥1 signal or reason | exit=1 (2nd straight day): signal pipeline timeout-killed 124 in EDGAR stage (16 scored), 0/5 debates; CVSA BUY 0.4484 correctly unexecuted (veto gate held); NameError `_collect_refresh_tickers` 10th session; agent model outage 7th session-day — all root-caused in main brief, standing approvals consumed by executor 13:30 | FAIL (warning; fail-safe held, no capital impact) |
| Sleeve engine (carryover) | completes | exit 124 both main and eod runs (~9th session); proposal 2026-10-15 still `open`; no allowlisted rerun → recorded, not repaired | WARN |
| Circuit breaker | checked, not tripped | DD 2.88%, VIX 17.5, port vol 1.3%, manual kill no, last_action ok | pass |
| Black-swan / alerts / calibration | run + logged | No black-swan signatures; alerts none fired; CALIBRATION_MODE=off (expected) | pass |
| LLM router | within $10 cap | `llm_calls` $0.00 today; no failover trigger | pass |
| Thesis overlay | weekly Fri 18:00 current | No EOD thesis step by design; weekly review current | pass w/ note |
| MiroFish FM shadow | forecast + resolver run | fm-mirofish.log updated 17:22 (16:45 cron): forecast `IncompleteRead` but pushed + reconciled 38/38, resolver 0 newly resolved; heartbeat cron alive every 5 min but `watch held — skipping` → detector `fm-mirofish-heartbeat` stale 4h fires | WARN (detector-side, outside allowlist — report-only, same as 10-26) |
| Exposure concentration | flags sane | INGR 52% / NFG 42% of FM gross persist; HOLD positions, no close trigger (thesis ≤4 + overlay SELL not met) → report-only | WARN (info) |
| Cron harness | briefs/decisions emit | All emitted today (mt4 10:07, decision-mt4 10:18, hsi 04:37, FM morning/main/eod). ai-team-cron.log still holds chronic `command not found` spam (out of allowlist; proposals.md entry open) | WARN (record-only) |
| Approval executor | alive, no skip streak | Ran 10:15 + 13:30 + 20:15 EDT today (consumed SPX rollback + 4 FM items as needs-agent, all reported). No `dashboard unreachable` skip since 10-23 | pass |
| Infra (registry §infra) | 0 unexpected restarts, 0 firing | `trading` + `algotrade` ns: every pod restartCount=0 (incl. signal-api, dashboard); compactors Succeeded | pass |
| Cross-check mt4 | social-signals healthy, no stuck pending | social-signals through 00:15 (0 open, pushes ok; ECON BLACKOUT ±24h FOMC suppressing sentiment by design; pull-social 403s = normal StockTwits limiting); mt4 nightly owns engine detail | pass |
| Cross-check hsi | push-hsi landed, briefs emitted | push-hsi landing nightly (4026 trades tail); hsi brief 04:37 emitted; fired-but-unfilled owned by hsi-nightly | pass |
| signal-api /healthz | reachable, ACTIVE | `trading_state: ACTIVE`, risk_gate enabled (via `/healthz`; `/api/*` paths 404 — informational only) | pass |

## 2. What went wrong today (full-day arc)

1. **Main signal pipeline exit=1, 2nd consecutive day (10-26 → 10-27).** Same
   signature: EDGAR-stage stall → timeout 124 after 16 candidates, 0/5 debates,
   CVSA BUY orphaned-but-correctly-unexecuted. Fail-safe direction (no bad
   fills), but also no review 2 days running. Four manual_only approvals filed
   by the main brief; executor consumed+reported all four at 13:30 as
   needs-agent; queues now empty. Not duplicated here — carried as context.
2. **Sleeve engine exit-124 in both main and eod runs.** Tagging + candidate
   refresh incomplete; attribution reads and equity snapshot decoupled and
   survived. Proposal 2026-10-15 stays `open`.
3. **Pre-fundamentals NameError (10th session) + agent-model outage (7th
   session-day).** Non-fatal (ETL SQLite path loaded 100/100 anyway;
   post-schema + position review completed), but need code/provider tickets —
   outside the brief-agent allowlist, covered by the standing approvals.
4. **MiroFish heartbeat detector firing (stale 4h) while watch is deliberately
   held.** Cron alive (`watch held — skipping` every 5 min through 20:20);
   sidecar itself ran 16:45 (pushed, 38/38 reconciled). Detector-vs-watch
   mismatch, not a pipeline death — report-only.
5. **Steady-state / out-of-scope:** Alpaca SIP 403 on 100% tickers (yfinance
   fallback held everywhere); `mt4-*`, `hsi`, polymarket items belong to other
   systems; ai-team-cron script spam is harness-quality only (briefs emit).

## 3. Anomalies vs baseline

- Exit=1 is a 2-day streak (baseline through 09-17 was phase_rc=0); per
  registry rule NOT normalized — nightly verdict stays `degraded` on merits,
  but not `broken`: EOD chain completed, CB clear, book synced, 0 pending.
- Book: equity $96,678.31 (−$77.04 day) vs 10-26 close $96,755.35 (+$98.78) —
  gave back ~$77; drawdown 2.88% (HWM arithmetic, no discrepancy).
- Intraday shape −$142.89 (14:00) → −$152.60 (15:00) → −$77.04 (16:00/19:00):
  mid-afternoon dip recovered into the close; no stop violations at any scan.
- 0 orders placed today (58 total, 0 pending); failed-SELL-retry guard idle.
- Sleeve marks EOD→EOD: Untagged +$803.92→+$782.32, Value −$676.06→−$731.50 —
  intraday drift, sane, broker-exact.
- Precheck queues genuinely empty (no `error` keys): approvals 0, executions 0.
- Health precheck `stale:true, cached:true` but ages fresh (FM 1.33h, social
  0.07h) — flag noted, data current.

## 4. Fix attempts (allowlist-only)

| id | trigger | risk | action | status |
|---|---|---|---|---|
| fm.executions-check | nightly re-check of APPROVED-but-unexecuted | safe | Read approvals + executions JSON: both readable, count=0, no `error`. 13:30 run already consumed today's 4 FM items as needs-agent; nothing mechanically executable | skipped |
| fm.resync-positions | routine drift check | safe | Deterministic reconciler **dry-run** 00:21:59 UTC: `missing_at_broker=[] broker_only=[] closed=[]`; EOD `--apply` state holds, quotes fresh — `--apply` NOT re-run (no-op write risk avoided), collection untouched, no hand-edits | skipped |
| fm.order-lifecycle-watch | routine lifecycle check | safe | Reviewed 19:00 `[SYNC]`/`[TRAIL]`/`[IMPORT]`: all zeros, 0 broker-only open, no `held_for_orders` skips; no live-leg proposal needed | skipped |
| fm.idempotency-cleanup | duplicate idempotency keys | safe | 0 orders placed today, 0 dupes → not run | skipped |
| fm.router-failover | primary LLM failing | safe | $0.00 cost, 0 failures → not run | skipped |
| fm.cb-reset | false-trip evidence | risky | CB not tripped → not run | skipped |
| fm.atr-nudge | backtest-validated change | risky | No evidence → not run | skipped |

Risky budget used: 0/3. No state changed; no rollback needed.

## 5. Pending approvals

None new. The main phase's 4 manual_only items (pipeline-timeout
investigation + rerun, fundamentals NameError ticket, agent-model remediation,
mirofish cron check) were approved, consumed and reported by the executor at
13:30 — standing context, NOT duplicated here per 10-26 precedent. No risky
fix was applied, so no retro-review approvals arise.

## Bottom line

The day settled cleanly where the nightly heal has authority: EOD chain to
END, risk snapshot flushed, regulatory-shadow + fm-research + push-stocks all
landed, book synced to the broker to the cent with 0 pending, CB clear, zero
restarts, executor alive. Carried items (unchanged in kind from yesterday):
main-pipeline exit=1 streak with 4 standing human-track items, sleeve exit-124
proposal, NameError ticket, model outage, mirofish watch-vs-detector mismatch.
Degraded on those merits; nothing broke tonight.
