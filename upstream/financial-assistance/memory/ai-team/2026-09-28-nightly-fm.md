---
date_modified: 2026-09-29T00:23:08Z
tags: [ai-team, daily-brief, fund-manager, nightly, 2026-09-28, settlement, llm-outage, sleeve-timeout, memory-path-fm-suffix]
status: completed
related: [brief-fund-manager-nightly, 2026-09-28-morning, 2026-09-28-main, 2026-09-28-eod, positions-resync, llm-router, sleeve-engine]
---

# FundManager Nightly Heal Brief — 2026-09-28 (Monday)

Phase: nightly · System: fund-manager · Run ~20:20–20:25 EDT (2026-09-29T00:20–00:25Z).
Prechecks read: quality / actions / health / approvals / executions (all generated
2026-09-29T00:20Z) + mt4 consumers precheck (00:01Z). Daytime baseline: morning
(exit 0) → main (exit 1, partial, 3/3 BUY blocked_data, 16/16 LLM failed) → eod
(exit 0, snapshot $95,709.76 +$55.20). This note verifies the evening settlement.
Brief JSON: `/home/herbert/financial-assistance/.ai-team/brief-fund-manager-nightly.json`

**Path note:** the task template names `memory/ai-team/2026-09-28-nightly.md`, but that
path is already the MT4 nightly record (written 00:04Z). Per the established
collision precedent (09-23/24/25 `-fm`/`-mt4` suffixes) this FM record lives at
`2026-09-28-nightly-fm.md` and `memory_path` points here — no file was overwritten.

**Verdict: status=warning · behavior_status=degraded** — the full trading day settled
cleanly (EOD snapshot flushed, 5 == broker 5, 0 broker-only opens, all late-pipeline
jobs landed, executor alive), but three carried warnings persist: the LLM router is
still dark (verified again tonight — binary path miss, no fallback keys), the sleeve
engine's exit=124 streak stands at 3 with the human-approved inspection still open,
and the main-phase exit=1 step remains unidentified.

## Behavior self-audit (expected vs actual, registry §fund-manager + nightly heal)

| Check (registry expectation) | Expected | Actual (nightly verify) | Verdict |
|---|---|---|---|
| Day settled, EOD snapshot flushed | risk_snapshots row today | EOD row 20:33:55Z: equity **$95,709.76**, daily_pnl **+$55.20** (matches log `Snapshot:` line; verified in EOD brief). Intraday chain: 17:00 $95,713.84 → 18:00 $95,720.52 → 19:00 $95,723.19 (+$68.63) | ✅ pass |
| Positions sync (Mongo == Alpaca) | no drift | Fresh nightly dry-run 00:22Z (read-only, `--apply` NOT run): 5 OPEN (INGR/NFG/NVDA/RMD/UTHR), `missing_at_broker=[]`, `broker_only=[]`, mode dry-run | ✅ pass |
| Order lifecycle | 0 broker-only opens, exits unblocked | All hourly `[SYNC]` lines: 0 reconciled/filled/rejected/errors, **0 broker-only open**; `[IMPORT] 0 imported, 4 already tracked`; no stop-loss violations; no `[RECON]` warnings | ✅ pass |
| EOD phase executed | exit 0, owned steps done | 16:30:02→16:33:56 EDT, START→END markers, harness exit=0; CB/attribution/macro/alerts/metrics/blackswan/snapshot all ran | ✅ pass |
| Late pipeline: regulatory-shadow 17:35 | ran + completed | `regulatory-shadow-20260928T213506Z`: COT ok 2/2, dashboard push ok, `completed` 17:35:22 | ✅ pass |
| Late pipeline: fm-research 18:05 | ran + pipeline done | `fm-research: pipeline done` 18:06:20 (brier 0.218 vs baseline 0.25) | ✅ pass |
| Late pipeline: push-stocks 19:00 | landed w/ marketQuotes | `✓ Stocks pushed (2026-09-28, 200 stocks)`, asOf 09-28, **marketQuotes=4** | ✅ pass |
| Late pipeline: push-hsi 03:35 | landed | push-hsi.log mtime 03:35, tail all `✓ HSI pushed` (latest 3188 trades) | ✅ pass |
| Late pipeline: social-signals | runs healthy | Runs thru 00:15Z (20:15 EDT), traces + dashboard pushes ok, 0 open social trades | ✅ pass |
| Briefs/decisions emitted today | FM+MT4+HSI present | brief-fm-morning/main/eod, decision-fm 13:19, mt4 morning/decision/laya/nightly, hsi brief 04:37 + decision 05:03 | ✅ pass |
| Executor alive (no unreachable streak) | heartbeats today | approval-executor ran 10:15/13:15/16:45 EDT, all reported ok; no `dashboard unreachable` skips in tail | ✅ pass |
| EA consumers fresh (MT4 cross-check) | polling + acking | executor-11646892 last seen 6s, v3.15, equity 6228 | ✅ pass |
| Circuit breaker | not tripped/halted | `last_action=warn`, dd **5.74%** (warn@5/halt@10/kill@15), VIX 16.1 — warn band by design, sizing halved | ✅ pass (info) |
| Data quality | trusted, no loss | Precheck quality overall `trusted`, FM `trusted` (equity positive); Alpaca SIP denials all day → yfinance fallback (benign known) | ✅ pass |
| Sleeve engine | completes | **exit=124 (timeout kill), 3rd consecutive** (EOD 09-25, morning 09-28, EOD 09-28); no run since EOD; tagging ~3d stale | ⚠ warn (carryover, human-approved inspection open) |
| LLM router | within cap, no outage | **Still dark (verified tonight):** `/home/herbert/.local/bin/opencode` missing, `which opencode` empty, all 3 fallback-key lens 0; `:3030 serve` alive (200). Day: 16/16 failed `empty_response`, $0.00/$10 cap | ⚠ warn (carryover, substance unlanded) |
| Main phase exit | exit 0, step known | exit=1, 2nd occurrence, failing step still undetermined; in-system state coherent (signal pass + snapshot done, 0 orders) | ⚠ warn (carryover) |

## What went wrong / anomalies vs baseline

1. **LLM router outage persists into night (4th calendar day of impact).** Tonight's
   re-verify: binary still absent from PATH, no fallback provider keys, serve alive.
   Consequence already priced in daytime briefs (3/3 BUY → blocked_data, rule-based
   fallback debates). No allowlist action available (`fm.router-failover` needs a
   fallback target that does not exist; minting credentials or rewiring PATH is outside
   the allowlist) → carried as risky pending approval (human-approved 13:15 EDT,
   substance deferred via `needs-agent`, production verified unchanged tonight).
2. **Sleeve engine exit=124 ×3, tagging going stale.** Last run EOD did ~3min of real
   work (FRED 8/8, macro TRANSITION, news writes for 10 tickers) before the 180s
   timeout + 30s kill-after fired. Non-fatal by design (snapshot still written), but
   2/5 positions Untagged (35% of book) is likely downstream staleness. Human-approved
   inspection (`fm.appr-sleeve-timeout-20260928`, approved 16:45 EDT, `needs-agent`
   deferral) has no mechanical path from here → carried as manual_only pending.
3. **Main-phase exit=1, cause still unknown (2nd occurrence: 09-25, 09-28).** No
   traceback in any FM log; signal pass + snapshot + `finished_at` all present; 0
   orders submitted (capital-safe direction). Human-approved harness probe
   (`fm.appr-exit1-probe-20260928`, approved 13:15 EDT) → carried as manual_only.
4. **ai-team-cron.log is pure stderr** (`mt4-daily.sh: line 55: published: command not
   found`, `mt4-decision.sh: line 60: SignalTrader/api-strategy-engine: command not
   found` — unquoted grep patterns). Cosmetic: all 7+ briefs/decisions still emitted
   today. Out of FM allowlist scope → noted only, no fix (never break a working
   harness for cosmetic noise). MT4 nightly cites the same 31 lines.
5. **pull-social.log shows per-ticker HTTP 403 waves** (PODD/ANET/CRM gave up after 4
   attempts; others retried through). Source-side throttling; social snapshot still
   fresh (precheck age 0.24h, social-signals runs green thru 00:15Z). Out of FM
   allowlist scope → info only, no action.
6. **fm-mirofish forecast 502 BAD GATEWAY again** (09-24, 09-25, 09-28 — 3rd time);
   resolver/reconcile steps still succeed (18/18). Out of FM allowlist scope → info
   only.
7. **No FM-severity dashboard actions.** All 5 action items are other systems' scope
   (MT4 SPX500 override critical + WTI bleed + catastrophic-loss warning,
   concentration flags, open_price grandfathered info). Nothing for FM to act on.
8. **signal-api `/healthz` probe from this host returned 404** (likely wrong path on
   my part — MT4 nightly verified healthz/health ok, precheck mt4 `ok`,
   stale_symbols=0, consumers fresh 6s). Not pursued; out of FM scope, no
   contradictory evidence.

## Fix attempts (allowlist only — 0 risky applied, cap 3 untouched)

| id | risk | status | before → after / verification |
|---|---|---|---|
| fm.resync-positions | safe | skipped (no-op, verified) 00:22Z | before: 5 OPEN, intraday `broker_matches=5`. dry-run read-only (`--apply` NOT run): `missing_at_broker=[]`, `broker_only=[]`, mode dry-run. after: 5 == broker 5, zero writes |
| fm.router-failover | safe | skipped | trigger: 16/16 LLM failures in day window. action n/a — 1 provider only, all fallback-key lens 0 → no failover target. error: "no fallback provider configured — SPOF (path-level)" |
| fm.idempotency-cleanup | safe | skipped | no idempotency-key schema, 0 pending-like rows, 0 duplicate attempts |
| fm.order-lifecycle-watch | safe | not triggered | 0 broker-only opens across all syncs, no `[RECON]` warnings, exits unblocked |
| fm.appr-router-fallback-20260928 | risky | skipped (approved by human 13:15 EDT, substance deferred; production verified unchanged tonight — no keys, no binary) | carried as `fm.appr-router-fallback-carry-20260928` |
| fm.appr-exit1-probe-20260928 | manual_only | skipped (approved by human 13:15 EDT; harness inspection is human-side) | carried as `fm.appr-exit1-probe-carry-20260928` |
| fm.appr-sleeve-timeout-20260928 | manual_only | skipped (approved by human 16:45 EDT; runtime-profile inspection is human-side) | carried as `fm.appr-sleeve-timeout-carry-20260928` |

## Pending approvals (for human verdict, expires +24h)

1. `fm.appr-router-fallback-carry-20260928` — fund-manager — **risky** — carryover of
   the human-approved 13:15 EDT item whose substance never landed: configure a second
   LLM provider (set SILICONFLOW/OPENROUTER/DEBATE_LLM key) and/or repair the opencode
   binary path (`shutil.which("opencode")` → `/home/herbert/.local/bin/opencode`;
   real binary at `/home/herbert/.opencode/bin/opencode`, `:3030` serve alive).
   Verified still broken 00:23Z. Impact: debate + research-gate resilience; zero
   order/book risk. Expires 2026-09-30T00:23:08Z.
2. `fm.appr-exit1-probe-carry-20260928` — fund-manager — **manual_only** — carryover
   of the human-approved 13:15 EDT probe: main phase exits 1 with no traceback (2nd
   occurrence); human inspects the phase harness wrapper (command/output capture
   around the 13:00 run). No automated action. Expires 2026-09-30T00:23:08Z.
3. `fm.appr-sleeve-timeout-carry-20260928` — fund-manager — **manual_only** —
   carryover of the human-approved 16:45 EDT inspection: sleeve engine killed by
   timeout (exit 124) 3rd consecutive run; human profiles `scripts/run_sleeves.py`
   (suspect news-fetch fan-out over the 180s budget) and decides budget bump vs
   fetch scoping. No automated action. Expires 2026-09-30T00:23:08Z.

## Verdict

- status: **warning** · behavior_status: **degraded** — settlement fully verified
  (snapshot, sync, lifecycle, late pipeline, executor, briefs); warnings are the three
  carried daytime items (LLM dark, sleeve 124 ×3, exit-1 undetermined) plus by-design
  warn-band drawdown.
- Book intact and consistent (5 == broker 5, 0 drift, 0 pending); day closed +$55.20
  (+0.06%) at $95,709.76 (19:00 ET mark $95,723.19); CB warn only; no capital risked
  after hours.
