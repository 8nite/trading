---
date_modified: 2026-10-07T00:21:50Z
tags: [ai-team, fund-manager, nightly, 2026-10-06]
status: final
related: ["[[2026-10-06-eod]]", "[[2026-10-06-main]]", "[[2026-10-06-morning]]", "[[2026-10-05-nightly-fm]]", "[[fundmanager-calibration-policy]]"]
---

# Fund Manager Nightly Heal — 2026-10-06 (detail record)

Trading date Tue 2026-10-06 (ET). Run ~20:20–20:25 EDT (00:20–00:25Z 10-07),
after all pipelines settled (push-stocks 19:00 last). Binding:
`scripts/ai-team/registry.md` (§fund-manager, §global). Filename note: the task
template names `2026-10-06-nightly.md`, but that path belongs to the MT4 nightly
record by repo convention (cf. 10-02, 10-05); the FM record lives here and the
brief JSON points at this file.

Daytime FM briefs did the heavy analysis (morning 08:03, main 13:24, eod 16:37 —
all `brief-fm-*.json` present); this nightly verifies end-of-day state, scans
logs for NEW failures since EOD, executes APPROVED-but-unexecuted items if
mechanically safe, and fixes ONLY via the allowlist.

## Behavior self-audit (expected vs actual, registry §fund-manager nightly)

| Check | Expected | Actual (with source) | Verdict |
|---|---|---|---|
| Full-day settlement | EOD ran, snapshot flushed, 0 dangling | EOD START 16:30:01 → END 16:33:26 EDT; `risk_snapshots` eod row 20:33:25Z equity=$96,411.78 daily_pnl=+$173.96; black-swan clean; 0 pending of 57 orders (Mongo count tonight) | pass |
| Positions sync (Mongo==Alpaca) | no drift | Agent dry-run tonight 00:20:47Z: `missing_at_broker=[] broker_only=[]`; OPEN=4 (INGR/NFG/NVDA/UTHR). `--apply` NOT run (nothing to write) | pass |
| Circuit breaker | posture known, no false trip | `last_action=ok`, drawdown 4.7423% (< 5% warn), updated 17:02Z | pass |
| Order lifecycle | SYNC clean, no broker-only | 17:00/18:00/19:00 intraday SYNCs: 0 reconciled, 0 errors, 0 broker-only open; stop-scans clean; no `[RECON]` warnings | pass |
| Late pipeline | shadow 17:35, research 18:05, push-stocks 19:00 | regulatory-shadow completed 17:35:15 (COT ok 2/2; SMLR absent from SEC directory); fm-research pipeline done 18:13:38; push-stocks `2026-10-06, 200 stocks, marketQuotes 4` ✓; intraday equity $96,411.95 → $96,413.48 → $96,426.39 | pass |
| HSI cross-check | pushes landed | push-hsi mtime 03:35 (landed); journal `trades-2026-10-06.jsonl` has decision rows (9-signal probs + weights present); precheck hsi `trusted`, fired-filled pass | pass |
| MT4 cross-check | healthy | precheck mt4 ok (5 strategies, 130 active, stale_symbols=0); social-signals healthy thru 00:15Z (pushes ok, 0 open social trades) | pass |
| Approval executor | alive today | 04:45 + 10:15 EDT runs picked up + reported ok. No `dashboard unreachable` streak (isolated skips 10-02/10-04 only) | pass |
| Executions queue | APPROVED-unexecuted run if safe | approvals count=0, executions count=0, both readable → nothing to execute | pass (no-op) |
| Dashboard prechecks | readable, no UNKNOWN gap | quality `trusted` (FM reachable, equity positive, 1.33h fresh); health `ok` (FM $96,426.39 / 4 pos / 57 orders); 6 action items, all MT4/concentration-scoped (FM cited only inside `exposure-concentration`: INGR 47% — watch only) | pass |
| Sleeve engine | exit 0 | `exited 124 (non-fatal)` — `timeout 180s` guard, **3rd consecutive** (10-02, 10-05, 10-06). Attribution + TIGHTENING regime still written | warn (chronic, non-fatal) |
| Debate LLM path | 5 personas vote, valid output | Main: rung-1+rung-2 returned opencode CLI usage text → rule fallback HOLD, TILE blocked (contained). **NEW: code fix landed 13:09** (see §What went wrong). No debate ran after the fix → verification pends tomorrow's main | warn (fix landed, unverified) |

## What went wrong / anomalies vs baseline

1. **`--variant` fix partially landed at 13:09 today (new, positive).**
   `signals/agents/llm_router.py` (m. 13:09) and `tools/thesis_review.py` (m. 13:09)
   now fold the variant into the model spec (`model#{variant}`, ponytail comments) —
   the developer response to the main-phase 13:00–13:02 debate garbage. Residual:
   `scripts/algo-trading-review.sh:78` (m. Sep 18, untouched) still passes
   `--variant "$VARIANT"` to the opencode v2 CLI, which removed the flag → the
   graphify/notify path is presumably still dark. One pending_approval for the
   single residual line (manual_only). This supersedes `fm.appr-variant-flag-20261005`
   (2/3 files fixed by other means, not re-proposed as-is).
2. **Debate fix unverified.** `llm_calls` 10-06 (17 rows, $0.00): debate rung-2 garbage
   13:00–13:02 (pre-fix); diag ok 17:07; verify-fix ok 17:11 (diag path, not debate);
   `fm_shadow_research` 22:07–22:13 mixed 4 FAIL / 2 ok (shadow-only, pipeline still
   reported done). No post-13:09 debate call exists (EOD makes none) → first real
   verification is tomorrow's main debate run.
3. **Fundamentals NameError did NOT recur.** No `NameError` in today's
   `algo-trading.log`. `fm.appr-fundamentals-nameerror-20261005` closed by absence —
   not re-proposed (main+eod also declined; no recurrence tonight).
4. **Sleeve engine exit 124, 3rd consecutive session.** Standing baseline per cron
   comment (daily since ~09-11); no allowlist entry covers sleeve timeout/universe
   pruning → anomaly only, no fix, no approval (daily approval would be spam).
5. **Dead-candidate noise:** SMLR yfinance 404 ×4 (`possibly delisted`) + absent from
   SEC ticker directory (shadow log) — still in candidate universe. Watch only.
6. **ai-team cron cosmetic script errors persist** (`mt4-daily.sh:55`,
   `mt4-decision.sh:60`, `ai-team-common.sh:204` — unquoted expansions; briefs still
   emitted: fm morning/main/eod JSONs present, mt4 10:15 decision present). Cosmetic;
   no allowlist entry; never break a working pipeline for cosmetics.
7. **fm-mirofish forecast 502 BAD GATEWAY again** (10-06 run) — 4th consecutive
   (10-01/02/05/06); gateway + zep healthy, 0/250 req used. Shadow-only sidecar;
   no FM allowlist entry → noted only.
8. **signal-api `/healthz` and `/api/health` both 404 from agent curl** — but
   dashboard detectors report mt4 `ok` (5 strategies, 130 signals, stale 0), and the
   monitor history shows the API surface is `/api/v1/*`; almost certainly a wrong
   path on the agent's part, MT4 scope regardless. Not recorded as an FM error.
9. **Day was green, book unchanged:** 4 OPEN all session; EOD equity $96,411.78
   (+$173.96, +0.18%); 19:00 intraday $96,426.39 (+$188.57). 1 signal (TILE, blocked);
   0 buys (TSFA ≤2/day intact). Alpaca SIP bars refused all day; yfinance fallback
   held every scan.

## Fix attempts (allowlist only)

| id | risk | status | before → after / reason |
|---|---|---|---|
| executions-precheck | safe | skipped (no-op) | approvals=0, executions=0, both readable (no `error` gap) → nothing APPROVED-but-unexecuted to run |
| fm.resync-positions | safe | skipped (verified, no-op) | before: Mongo OPEN=4, evening SYNCs 0 broker-only. after: agent dry-run 00:20:47Z → `missing_at_broker=[] broker_only=[]`; `--apply` NOT run (registry: never hand-edit positions) |
| fm.router-failover | safe | skipped | single provider, no fallback target; ladder fallback contained the failure by design; code fix landed 13:09 (outside allowlist — observed, not applied by agent) |
| fm.idempotency-cleanup | safe | skipped | 0 pending/syncing/submitted orders (total 57); no dupe idempotency keys |
| fm.order-lifecycle-watch | safe | not triggered | 0 broker-only opens, no `held_for_orders`, no `[RECON]` warnings |
| fm.cb-reset / fm.atr-nudge | risky | not applicable | CB `ok` (no false trip); no calibrated ATR change |

Risky-fix count this run: 0/3 (untouched). No rollback needed (agent applied nothing).

## Pending approvals (live)

1. `fm.appr-variant-residual-20261006` (manual_only) — remove or fold the residual
   `--variant "$VARIANT"` at `scripts/algo-trading-review.sh:78` (same fold-into-model-spec
   pattern already applied to `llm_router.py:240-246` + `thesis_review.py:137` at 13:09
   today). Impact: restores post-signal notify + graphify-update path (dark since
   ≥09-28); zero strategy impact. Lineage: `fm.appr-variant-flag-20261005`
   (approved 10-05, executor needs-agent no-op) → 2/3 files human-fixed 10-06 13:09 →
   this residual single-line proposal. Expires 2026-10-08T00:21:50Z.

## Decisions

- Day settled clean mechanically AND economically green (+$173.96 on unchanged 4-name book).
- `behavior_status=degraded` (registry aggregate rule: sleeve-124 + debate-garbage
  warns; underlying debate cause human-fixed, verification pending).
- Nothing applied by the agent tonight (nothing appliable); one residual one-line
  manual_only proposal (new information: 2/3 variant fix already landed).
- CB `ok` — full-size entries re-allowed; far from 10% halt.

## Quotes (evidence)

- `FUNDMANAGER EOD CRON START: 2026-10-06 16:30:01 EDT` → `END: 2026-10-06 16:33:26 EDT`
- `Snapshot: equity=$96,411.78 daily_pnl=$+173.96`
- `[eod] Sleeve engine exited 124 (non-fatal)` + `[2026-10-06 16:33:23 EDT] [eod] Writing equity snapshot...`
- `[2026-10-06 17:35:15 EDT] regulatory-shadow: completed` / `[2026-10-06 18:13:38 EDT] fm-research: pipeline done`
- `{"ok":true,"asOf":"2026-10-06","topStocks":200,"marketQuotes":4} ✓ Stocks pushed`
- `resync dry-run 00:20:47Z: missing_at_broker=[] broker_only=[]`
- `llm_router.py` / `thesis_review.py` mtime Oct 6 13:09 (variant fold); `algo-trading-review.sh` mtime Sep 18 (`--variant` intact at :78)
