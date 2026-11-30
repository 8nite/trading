---
date_modified: 2026-09-30T00:22:44Z
tags: [ai-team, daily-brief, fund-manager, nightly, 2026-09-29, settlement, llm-outage, exit1-identified, sleeve-recovered]
status: completed
related: [brief-fund-manager-nightly, 2026-09-29-morning, 2026-09-29-main, 2026-09-29-eod, positions-resync, llm-router, sleeve-engine]
---

# FundManager Nightly Heal Brief — 2026-09-29 (Tuesday)

Phase: nightly · System: fund-manager · Run ~20:20–20:25 EDT (2026-09-30T00:20–00:25Z).
Prechecks read: quality / actions / health / approvals / executions (all generated
2026-09-30T00:20Z). Daytime baseline: morning (exit 0) → main (exit 1, partial, 3/3 BUY
blocked_data, 18/18 LLM failed, mechanism identified at signals/engine.py:986) → eod
(exit 0, snapshot $95,611.22 −$103.81, sleeve engine completed).
Brief JSON: `/home/herbert/financial-assistance/.ai-team/brief-fund-manager-nightly.json`

**Path note:** the task template names `memory/ai-team/2026-09-29-nightly.md`, but that
path is already the MT4 nightly record (written 00:09Z). Per the established collision
precedent (09-23/24/25/28 `-fm`/`-mt4` suffixes) this FM record lives at
`2026-09-29-nightly-fm.md` and `memory_path` points here — no file was overwritten.

**Verdict: status=warning · behavior_status=degraded** — the full trading day settled
cleanly (EOD snapshot flushed + full 9-row snapshot chain, 5 == broker 5, 0 pending /
0 broker-only opens, all late-pipeline jobs landed, executor alive, all briefs
emitted), and one carryover resolved (sleeve engine completed — exit-124 streak
broken). Two carried warnings persist: the LLM router is still dark (5th day,
verified again tonight — binary path miss, no fallback keys) and the main-phase
exit=1 mechanism is now identified but the design verdict is still owed by a human.

## Behavior self-audit (expected vs actual, registry §fund-manager + nightly heal)

| Check (registry expectation) | Expected | Actual (nightly verify) | Verdict |
|---|---|---|---|
| Day settled, EOD snapshot flushed | risk_snapshots eod row today | EOD row 20:34:05Z: equity **$95,611.22**, daily_pnl **−$103.81** (matches EOD-brief `_id 6abc20bd…`). Full 09-29 UTC chain = **9 rows**: daily 17:05 $95,552.72 + eod 20:34 + intraday 17:00/18:00/19:00/20:00/21:00/22:00/23:00 (23:00 mark $95,644.25, +$33 after close) | ✅ pass |
| Positions sync (Mongo == Alpaca) | no drift | Fresh nightly dry-run 00:22Z (read-only, `--apply` NOT run): 5 OPEN (INGR 77 / NFG 62.18 / NVDA 17 / RMD 25 / UTHR 9), `missing_at_broker=[]`, `broker_only=[]`, `closed=[]`, mode dry-run. Script header confirms nothing written without `--apply` | ✅ pass |
| Order lifecycle | 0 broker-only opens, exits unblocked | All hourly `[SYNC]` lines (13:00→19:00): 0 reconciled/filled/rejected/cancelled/errors, **0 broker-only open**; `[IMPORT] 0 imported, 4 already tracked`; no stop-loss violations; no `[RECON]` warnings; orders 56 total (filled 46 / canceled 9 / expired 1), **0 pending-like** | ✅ pass |
| EOD phase executed | exit 0, owned steps done | 16:30:02→16:34:05 EDT, START→END markers, harness exit=0; black-swan scan clean, attribution balanced (+$44.12 ✓), macro brief sent, metrics flushed | ✅ pass |
| Late pipeline: regulatory-shadow 17:35 | ran + completed | `regulatory-shadow-20260929T213507Z`: COT ok 2/2, dashboard push ok, `completed` 17:35:23 (SMLR absent from SEC directory — same benign note as 09-28) | ✅ pass |
| Late pipeline: fm-research 18:05 | ran + pipeline done | `fm-research: refresh completed` + `pipeline done` 18:06:10 (brier 0.2016 vs baseline 0.25, hit_rate 0.667) | ✅ pass |
| Late pipeline: push-stocks 19:00 | landed w/ marketQuotes | `✓ Stocks pushed (2026-09-29, 200 stocks)`, asOf 09-29, **marketQuotes=4** | ✅ pass |
| Late pipeline: push-hsi 03:35 | landed | push-hsi.log mtime 03:35, tail all `✓ HSI pushed` (3229 trades) — MT4 nightly confirms hsi brief 04:37 + decision 05:03 | ✅ pass |
| Late pipeline: social-signals | runs healthy | Runs thru 00:15Z (traces + dashboard pushes ok, 0 open social trades); precheck social `ok` age 0.18h | ✅ pass |
| Briefs/decisions emitted today | FM+MT4+HSI present | brief-fm-morning 08:05 / main 13:14 / eod 16:37, decision-fm 13:17, mt4 morning/decision/laya/nightly, hsi brief 04:37 + decision 05:03, mt4-nightly 20:10 | ✅ pass |
| Executor alive (no unreachable streak) | heartbeats today | approval-executor ran 10:15 + 13:15 EDT, all items reported ok; no `dashboard unreachable` skips in tail | ✅ pass |
| Circuit breaker | not tripped/halted | `last_action=warn`, dd **5.895%** (warn@5/halt@10/kill@15), VIX ~16 — warn band by design, sizing halved since 09-25 | ✅ pass (by-design warn) |
| Data quality | trusted, no loss | Precheck quality overall `trusted`, FM `trusted` (equity positive, age 1.3h); Alpaca SIP denials all day → yfinance fallback (benign known); SMLR/NWSLL delisted 404s in sleeve universe (guarded) | ✅ pass |
| Sleeve engine | completes | **Completed today** (36 candidates, 5 aggregated orders dry-run, tags written) — breaks the 09-24/25/28 exit-124 streak. 09-28's `fm.appr-sleeve-timeout` carryover is **resolved, not carried** | ✅ pass (recovered) |
| LLM router | within cap, no outage | **Still dark (verified tonight):** `/home/herbert/.local/bin/opencode` missing, `which opencode` empty, all 3 fallback-key lens 0; `:3030` serve alive (200). Day: **18/18 failed** `empty_response`, $0.00/$10 cap. 5th day of impact (09-23 server 500s; 09-25/26/28/29 binary-path) | ⚠ warn (carryover, substance unlanded) |
| Main phase exit | exit 0, step known | exit=1, **3rd occurrence, mechanism identified** (main brief): `workflow.finish()` counts funnel `data_unavailable` (6) → `partial` → `signals/engine.py:986` RuntimeError → uncaught in `main.py cmd_run` → exit 1. In-system state coherent (signal pass + snapshot done, 0 orders). Design question narrowed: should partial-with-zero-executions exit 0 or keep failing loud? | ⚠ warn (carryover, human verdict owed) |

## What went wrong / anomalies vs baseline

1. **LLM router outage persists into night (5th day of impact).** Tonight's re-verify:
   binary still absent from PATH (`/home/herbert/.opencode/bin/opencode` 203MB exists,
   `:3030` serve 200), no fallback provider keys. Consequence priced in daytime briefs
   (3/3 BUY → blocked_data via `llm_provider_fallback` gate, rule-based fallback
   debates conf 0.44–0.51). Drought extends: 0 fills since 08-26. No allowlist action
   available (`fm.router-failover` needs a fallback target that does not exist;
   minting credentials or rewiring PATH is outside the allowlist) → carried as risky
   pending approval (human-approved 13:15 EDT, substance deferred via `needs-agent`,
   production verified unchanged tonight).
2. **Main-phase exit=1, mechanism identified, design verdict owed (3rd occurrence:
   09-25, 09-28, 09-29).** Capital-safe (0 orders submitted; signal pass + snapshot
   completed before the raise). Human-approved probe (`fm.appr-exit1-probe-20260929`,
   approved 13:15 EDT, `needs-agent` deferral) → carried as manual_only with the
   narrowed question.
3. **Sleeve engine recovered — positive deviation.** Completed today vs exit-124 the
   prior 3 sessions; 09-28's sleeve-timeout carryover is closed. No action.
4. **CB drawdown warn persists, ticked up.** 5.895% (was 5.74% on 09-28, 5.90% main
   pretrade). Sizing halved throughout. Not near halt (10%). Day P&L −$103.81 (−0.11%).
5. **ai-team-cron.log tail is cron stderr** (`mt4-daily.sh: line 55: published: command
   not found`, `mt4-decision.sh: line 60: SignalTrader/api-strategy-engine: command not
   found` — unquoted grep patterns). Cosmetic: all briefs/decisions emitted today.
   Out of FM allowlist scope → noted only, no fix (never break a working harness for
   cosmetic noise). MT4 nightly cites the same lines.
6. **pull-social.log shows per-ticker HTTP 403/timeout waves** (recovered; social
   snapshot fresh 0.18h, social-signals runs green thru 00:15Z). Out of FM allowlist
   scope → info only.
7. **fm-mirofish forecast 502 BAD GATEWAY again** (09-24/25/28/29 — 4th time);
   snapshot pushed, resolver/reconcile still succeed (18/18). Out of FM allowlist
   scope → info only.
8. **No FM-severity dashboard actions.** All 5 action items are other systems' scope
   (MT4 SPX500 override critical + WTI bleed + catastrophic-loss warning, HSI
   concentration flags, open_price grandfathered info). Nothing for FM to act on.
9. **Precheck executions + approvals both empty (count 0)** — nothing APPROVED-but-
   unexecuted with a mechanical path to execute tonight. The two main-brief proposals
   were human-approved at 13:15 EDT and executor-deferred (`needs-agent`, reported
   executed:true); substance verified unlanded tonight, hence carried rather than
   applied (registry rule 4: no rejection on record, re-carry is compliant).

## Fix attempts (allowlist only — 0 risky applied, cap 3 untouched)

| id | risk | status | before → after / verification |
|---|---|---|---|
| fm.resync-positions | safe | skipped (no-op, verified) 00:22Z | before: 5 OPEN, intraday `broker_matches=5`. dry-run read-only (`--apply` NOT run; script header: nothing written without `--apply`): `missing_at_broker=[]`, `broker_only=[]`, `closed=[]`, mode dry-run. after: 5 == broker 5, zero writes |
| fm.router-failover | safe | skipped | trigger: 18/18 LLM failures in day window. action n/a — 1 provider only, all fallback-key lens 0 → no failover target. error: "no fallback provider configured — SPOF (path-level)" |
| fm.idempotency-cleanup | safe | skipped | orders schema carries no idempotency keys; 0 pending-like rows; 0 duplicate attempts; 0 buys today |
| fm.order-lifecycle-watch | safe | not triggered | 0 broker-only opens across all syncs, no `[RECON]` warnings, exits unblocked |
| fm.appr-router-fallback-20260929 | risky | skipped (approved by human 13:15 EDT, substance deferred; production verified unchanged tonight — no keys, no binary) | carried to pending |
| fm.appr-exit1-probe-20260929 | manual_only | skipped (approved by human 13:15 EDT; harness semantics question is human-side) | carried to pending |

## Pending approvals (for human verdict, expires +24h)

1. `fm.appr-router-fallback-20260929` — fund-manager — **risky** — carryover of the
   human-approved 13:15 EDT item whose substance never landed: configure a second LLM
   provider (set SILICONFLOW/OPENROUTER/DEBATE_LLM key) and/or repair the opencode
   binary path (`shutil.which("opencode")` → `/home/herbert/.local/bin/opencode`, both
   missing although `/home/herbert/.opencode/bin/opencode` exists; symlink or PATH fix
   is one line). Verified still broken 00:22Z. Impact: debate + research-gate
   resilience; zero order/book risk. Expires 2026-10-01T00:22:44Z.
2. `fm.appr-exit1-probe-20260929` — fund-manager — **manual_only** — carryover of the
   human-approved 13:15 EDT probe, now with identified mechanism: main phase exits 1
   via `signals/engine.py:986` RuntimeError on `partial` (3rd occurrence); in-system
   state coherent (signal pass done, snapshot flushed, 0 orders). Proposed: human rules
   on intended semantics (partial-with-zero-executions → exit 0 vs keep failing loud).
   No automated action. Expires 2026-10-01T00:22:44Z.

Sleeve-timeout inspection (`fm.appr-sleeve-timeout-20260928`) is **closed, not
carried**: the engine completed today, breaking the 124 streak.

## Verdict

- status: **warning** · behavior_status: **degraded** — settlement fully verified
  (snapshot chain, sync, lifecycle, late pipeline, executor, briefs); warnings are the
  two carried daytime items (LLM dark, exit-1 design verdict) plus by-design warn-band
  drawdown. Sleeve recovery is a positive offset.
- Book intact and consistent (5 == broker 5, 0 drift, 0 pending); day closed −$103.81
  (−0.11%) at $95,611.22 (23:00 ET mark $95,644.25); CB warn only; no capital risked
  after hours.
