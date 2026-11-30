---
date_modified: 2026-10-06T00:26:00Z
tags: [ai-team, fund-manager, nightly, 2026-10-05]
status: final
related: ["[[2026-10-05-eod]]", "[[2026-10-05-main]]", "[[2026-10-05-morning]]", "[[2026-10-02-nightly-fm]]", "[[fundmanager-calibration-policy]]"]
---

# Fund Manager Nightly Heal — 2026-10-05 (detail record)

Trading date Mon 2026-10-05 (ET). Run ~20:20–20:26 EDT (00:20–00:26Z 10-06),
after all pipelines settled (push-stocks 19:00 last). Binding:
`scripts/ai-team/registry.md` (§fund-manager, §global). Filename note: the task
template names `2026-10-05-nightly.md`, but that path is already the MT4 nightly
record (written 20:04 EDT); per repo convention (`2026-10-02-nightly-fm.md`) the
FM record lives here and the brief JSON points at this file.

Daytime FM briefs did the heavy analysis (morning 08:01, main 13:08, eod 16:37 —
all `brief-fm-*.json` present); this nightly verifies end-of-day state, scans
logs for NEW failures, executes APPROVED-but-unexecuted items if mechanically
safe, and fixes ONLY via the allowlist.

## Behavior self-audit (expected vs actual, registry §fund-manager nightly)

| Check | Expected | Actual (with source) | Verdict |
|---|---|---|---|
| Full-day settlement | EOD ran, snapshot flushed, 0 dangling | EOD exit 0, `FUNDMANAGER EOD CRON END: 2026-10-05 16:33:23 EDT`; `risk_snapshots` row 20:33:23Z equity=$96,260.54 daily_pnl=+$170.61; black-swan clean; 0 pending orders of 57 | pass |
| Positions sync (Mongo==Alpaca) | no drift | Agent dry-run tonight 00:20:45Z: `missing_at_broker=[] broker_only=[]`; OPEN=4 (INGR/NFG/NVDA/UTHR). `--apply` NOT run (nothing to write) | pass |
| Circuit breaker | posture known, no false trip | 4.86% ok (< 5% warn), VIX 15.5, `last_action=ok`; cleared from morning warn (5.01%) — half-sizing lifted intraday | pass |
| LLM router / cost cap | healthy, within cap | 26/26 calls failed today (`empty_response`, provider `opencode`), $0.00 spend. BUT: human acted on the 13:15 approval — symlink `/home/herbert/.local/bin/opencode -> /home/herbert/.opencode/bin/opencode` created 14:24, `command -v opencode` resolves. All 26 failures predate the fix (13:00–13:02); EOD makes no LLM calls, so debate-call verification pends tomorrow's main | fail (warning severity; fix landed, unverified) |
| Sleeve engine | exit 0 | `exited 124 (non-fatal)` — `timeout 180s` guard, 2nd consecutive (10-02 also 124). Attribution rows + TIGHTENING regime still written; P&L math exact | warn (chronic, non-fatal) |
| Order lifecycle | SYNC clean, no broker-only | `[SYNC] 0 errors, 0 broker-only open` across 13:00–16:00 + 17:00/18:00/19:00 intraday scans; `[IMPORT] 0 imported, 3 already tracked`; no stop violations; no `[RECON]` warnings; latest fill RMD TRAILING_STOP 10-02 | pass |
| Late pipeline | shadow 17:35, research 18:05, push-stocks 19:00 | regulatory-shadow completed 17:35:16 (COT ok 2/2; SMLR not in SEC directory); fm-research pipeline done 18:05:46; push-stocks `2026-10-05, 200 stocks, marketQuotes 4` ✓; intraday snapshots 17:00/18:00/19:00 ($96,245.27 / $96,244.42 / $96,248.74) ✓ | pass |
| HSI cross-check | pushes landed | push-hsi mtime 03:35 (per mt4-nightly verification); precheck hsi `trusted`, 2 open positions, fired-filled pass | pass |
| MT4 cross-check | healthy | precheck mt4 ok (5 strategies, 127 active, stale_symbols=0); social-signals healthy thru 23:45 + 00:17Z (pushes ok; HTTP 403 retry storms benign) | pass |
| Approval executor | alive today | runs 04:45 + 10:30 + 13:15 EDT all picked up + reported ok. Isolated `dashboard unreachable` skips 10-02/10-04 only — no streak | pass |
| Executions queue | APPROVED-unexecuted run if safe | approvals count=0, executions count=0, both readable → nothing to execute | pass (no-op) |
| Dashboard prechecks | readable, no UNKNOWN gap | quality overall `trusted` (FM reachable, equity positive, 1.33h fresh); health overall `ok` (FM equity 96248.74 / 4 pos / 57 orders); actions 6 items, all MT4/concentration-scoped (FM cited only inside `exposure-concentration`: INGR 47% — watch only, no thesis-health ≤4 evidence) | pass |

## What went wrong / anomalies vs baseline

1. **LLM provider 100% `empty_response`, 8th consecutive partial session** (09-24→10-05
   per main brief). 26/26 failed → fundamentals blind → all 3 BUY signals
   `blocked_data/research_unavailable` → 0 signal-driven orders (conservative block, no
   capital risk). NEW vs yesterday: the approved restore was HUMAN-EXECUTED (symlink
   14:24, PATH resolves). Remaining gap is verification only — one successful debate
   call, expected at tomorrow's main. Not re-proposed.
2. **`--variant` flag still in code** (llm_router.py:243, thesis_review.py:138,
   algo-trading-review.sh:78). Approved 13:15 + reported `executed:true`, but the
   executor result was `needs-agent` (no mechanical mapping) and no human edit followed
   — post-signal notify + graphify updates still dark (failing since ≥09-28). Carried.
3. **Fundamentals `NameError` partially exonerated, not closed.** Morning log showed
   `NameError: _collect_refresh_tickers` at fundamentals.py:677. Tonight's agent check:
   the name IS a module-level def (line 714, in committed baseline — not newly added),
   `import signals.fundamentals` succeeds, `hasattr` True, no shadow installed copy in
   `.venv` (other copies live under trading-dashboard systems dirs — possible stale-code
   source of the morning error). Refresh path not exercised (needs network/Alpaca).
   Needs a developer close-out run. Carried.
4. **Sleeve engine exit 124 recurred** (10-02, 10-05; ~179s vs `timeout 180s`,
   universe-limit 50). Non-fatal (attribution exact, regime computed). No allowlist
   entry covers sleeve timeout/universe pruning → anomaly only, no fix, no approval.
5. **Dead-candidate noise:** SMLR yfinance 404 ×4 (`possibly delisted`) + absent from
   SEC ticker directory (shadow log) — still in candidate universe. Watch only.
6. **ai-team cron script quoting errors persist** (`mt4-daily.sh:55`, `mt4-decision.sh:60`,
   `ai-team-common.sh:204` — unquoted expansions; briefs still emitted: fm
   morning/main/eod + mt4 10:15 + mt4-nightly 20:04). Cosmetic; no allowlist entry;
   never break a working pipeline for cosmetics. First noted in mt4-nightly, recorded
   here for FM-scope completeness (fm briefs unaffected).
7. **fm-mirofish forecast 502 BAD GATEWAY ×3 runs** (10-01/10-02/10-05; gateway + zep
   healthy, 0/250 req used). Shadow-only sidecar; no FM allowlist entry → noted only.
8. **Day was green, book unchanged:** 4 OPEN all session; equity $96,260.54 (+$170.61,
   +0.18%). Drawdown 5.01% (morning warn) → 4.79% (pretrade ok) → 4.86% (EOD ok).

## Fix attempts (allowlist only)

| id | risk | status | before → after / reason |
|---|---|---|---|
| executions-precheck | safe | skipped (no-op) | approvals=0, executions=0, both readable (no `error` gap) → nothing APPROVED-but-unexecuted to run |
| fm.resync-positions | safe | skipped (verified, no-op) | before: Mongo OPEN=4, evening SYNCs 0 broker-only. after: agent dry-run 00:20:45Z → `missing_at_broker=[] broker_only=[]`; `--apply` NOT run (registry: never hand-edit positions) |
| fm.router-failover | safe | skipped | single provider (`['opencode']`), no fallback target; superseded by human symlink fix (see below) |
| fm.appr-opencode-restore-20261005 | manual_only | applied (by human, agent-verified) | before: `/home/herbert/.local/bin/opencode` absent, 26/26 LLM failures. after: symlink created Oct-05 14:24 → `/home/herbert/.opencode/bin/opencode`, `command -v` resolves. verification: symlink + PATH checked tonight; debate-call success still pending (EOD makes no LLM calls) → NOT re-proposed |
| fm.appr-variant-flag-20261005 | manual_only | proposed (carried) | approved 13:15, executor `needs-agent` no-op; flag still present in 3 files → still open, carried to pending_approvals |
| fm.appr-fundamentals-nameerror-20261005 | manual_only | proposed (carried) | approved 13:15; agent import-check passes but morning NameError unexplained by current file → needs developer close-out, carried to pending_approvals |
| fm.idempotency-cleanup | safe | skipped | 0 pending/syncing/submitted/open orders (total 57); no dupe idempotency keys |
| fm.order-lifecycle-watch | safe | not triggered | 0 broker-only opens, no `held_for_orders`, no `[RECON]` warnings |
| fm.cb-reset / fm.atr-nudge | risky | not applicable | CB `ok` (no false trip); no calibrated ATR change |

Risky-fix count this run: 0/3 (untouched). No rollback needed (agent applied nothing).

## Pending approvals (live, none expired, none rejected)

1. `fm.appr-variant-flag-20261005` (manual_only) — drop/rename `--variant` in
   `signals/agents/llm_router.py:243` + `tools/thesis_review.py:138` + `algo-trading-review.sh:78`,
   or pin an opencode CLI version that accepts it. Impact: restores post-signal notify +
   knowledge-graph updates (dark since ≥09-28); zero strategy impact. Lineage:
   main-proposed → approved 13:15 → executor needs-agent no-op → eod-carried → nightly-carried.
2. `fm.appr-fundamentals-nameerror-20261005` (manual_only) — developer close-out for
   `NameError: _collect_refresh_tickers` at `signals/fundamentals.py:677` (morning log);
   current file defines the name and imports cleanly (agent-verified 00:21Z), so confirm
   which copy/path the cron exercised and run one `--refresh-watchlist` to close.
   Impact: restores pre-pipeline fundamentals refresh; no data loss (ETL SQLite 100/100).
   Lineage: main-proposed → approved 13:15 → eod-carried → nightly-carried.

## Decisions

- Day settled clean mechanically AND economically green (+$170.61 on unchanged 4-name book).
- `behavior_status=degraded` (registry aggregate rule: `fm.llm-router` fail at warning
  severity; not downgraded — but the underlying cause is human-fixed, verification pending).
- Nothing applied by the agent tonight (nothing appliable); one human fix observed and
  verified at path level (opencode symlink); two approved items carried, not duplicated.
- CB `ok` — full-size entries re-allowed; far from 10% halt.

## Quotes (evidence)

- `FUNDMANAGER EOD CRON START: 2026-10-05 16:30:02 EDT` → `END: 2026-10-05 16:33:23 EDT`
- `Snapshot: equity=$96,260.54 daily_pnl=$+170.61`
- `[2026-10-05 17:35:16 EDT] regulatory-shadow: completed` / `[2026-10-05 18:05:46 EDT] fm-research: pipeline done`
- `{"ok":true,"asOf":"2026-10-05","topStocks":200,"marketQuotes":4} ✓ Stocks pushed`
- `intraday snapshot equity=$96,245.27 (17:00)` / `$96,244.42 (18:00)` / `$96,248.74 (19:00)`
- `lrwxrwxrwx ... /home/herbert/.local/bin/opencode -> /home/herbert/.opencode/bin/opencode` (Oct 5 14:24)
- `resync dry-run 00:20:45Z: missing_at_broker=[] broker_only=[]`
- `[2026-10-05 13:15:22 EDT] reported: fm.appr-fundamentals-nameerror-20261005 -> {"ok":true,...,"executed":true,...}` (and sibling 13:15 reports)
