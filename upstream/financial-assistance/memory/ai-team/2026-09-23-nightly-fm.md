---
date_modified: 2026-09-24T00:27Z
tags: [ai-team, fund-manager, nightly, daily-brief, 2026-09-23, llm-router-recovered, drought-day-23, drawdown-warn, sleeve-timeout, resync-verified, positions-in-sync]
status: degraded
related:
  - 2026-09-23-nightly-mt4.md
  - 2026-09-23-eod.md
  - 2026-09-23-main.md
  - 2026-09-23-morning.md
  - registry
---

# FundManager nightly brief — 2026-09-23 (generated 2026-09-24T00:27Z)

Nightly heal run for trading day 09-23 (Wed). Headline: **the trading day settled
cleanly** — EOD risk snapshot flushed, black-swan scan clean, regulatory-shadow +
fm-research both ran on schedule, push-stocks 19:00 landed, order lifecycle clean
(0 broker-only opens, ALSN trailing exit filled at 13:02 ET, no `[RECON]` warnings
all day), Mongo positions == broker (5 == 5, dry-run re-verified) — but the LLM
router outage from the main run window (20/26 `llm_calls` failed 13:00–17:00Z,
single-provider SPOF) blocked all 3 BUY signals through the research gate, drought
day 23 keeps standing, and drawdown sits in the CB warn band (5.68%).

## Behavior self-audit (expected vs actual, registry §fund-manager)

| Subsystem | Expected | Actual | Verdict |
|---|---|---|---|
| Morning (08:00) | pre-market brief, CB checked, macro next 24h, sleeves loaded | morning brief sent 08:07 EDT; CB 08:00 (dd 5.36% warn); macro "no high-impact events 24h"; sleeves loaded | ✅ pass |
| Main (13:00) | ETL + debate, 5 personas vote, ≥1 signal or explicit none, TSFA intact, Mongo==Alpaca, LLM cost ≤ cap | run `20260923-170038-ec30d5e5` exit 0, elapsed 343s, run_logs `partial`; **3 BUY signals (BLBD 0.369 / CRS 0.431 / TILE 0.382) all `blocked_data` (research_unavailable)** → 0 executable, 0 orders; 5 personas voted via rule-based fallback (conf 0.43–0.44 < 0.65); TSFA guards intact (0 buys, cooldowns honored); Mongo drift (stale ALSN OPEN) fixed at main via sanctioned `resync_positions.py --apply` → 5 == broker; LLM cost $0.0228/26 calls of $10 | ⚠ warn (run partial, signals non-executable, router degraded) |
| EOD (16:30) | risk snapshot flushed, black-swan ran, sleeve P&L attribution sane, thesis overlay re-read | snapshot `eod` 20:33:52Z: equity $95,775.78, daily_pnl −$338.54 (−0.35%), cash $69,640.18 (72.7%); black-swan 16:30:50 EDT ✅ none; sleeve attribution (Momentum 2p $9,387 +$1,096.24 / Value 1p $7,455 −$569.03 / Untagged 2p $9,293 −$317.76) sum +$209.45 ≈ positions unrealized; **sleeve engine exit 124 (timeout, non-fatal, 2nd day)**; macro brief re-sent 16:30:40 EDT | ✅ pass (sleeve timeout non-fatal) |
| Order lifecycle | sync hourly, no broker-only opens, exits never suppressed | `[RECON] 0 broker-only open` on every sync (13:00/14:00/15:00/16:00/17:00…); ALSN trailing-stop SELL filled 13:02:02 ET @ $114.71 (63sh, realized ≈ −$669.06, −8.5%); 0 `[RECON]` lines in today's log; no failed-SELL suppression | ✅ pass |
| Positions | Mongo == Alpaca | 5 OPEN (INGR 77 / NFG 62.18 / NVDA 17 / RMD 25 / UTHR 9) == broker 5; **dry-run re-verified this run 00:23Z: `missing_at_broker=[]`, `broker_only=[]`, `closed=[]`, `dry_run=true`** → no `--apply` needed | ✅ pass |
| LLM router | within $10/day, providers healthy | **20/26 today's `llm_calls` failed (`empty_response`), all 13:00–17:00Z (opencode 500s); router single-provider SPOF (SILICONFLOW/OPENROUTER/DEBATE_LLM keys len 0)**; **6 successes since ~22:07Z (server self-recovered)**; cost $0.0228 ≈ 0 of $10 cap | ⚠ warn (outage contained, recovered) |
| Circuit breaker | not tripped/halted | last_action **warn** (dd 5.68%, warn@5 / halt@10 / kill@15), size halved, manual_kill=no, VIX 15.2, port vol 12.3% vs 10% target; `drawdown_warn` fired 16:30:44 EDT | ✅ pass (correct warn behavior) |
| Data quality | no external data degradation | Alpaca **SIP bar subscription denied for all FM symbols (day ≥4)** → yfinance fallback constant; FRED DGS10 502 at EOD (7/8 cached); SMLR yfinance 404 ×2 (possibly delisted); GOOGM/GOOGN insufficient bars (17<26) skipped | ⚠ warn (self-healed per ticker) |
| Risk snapshots | flushed each phase | eod 20:33:52Z + intraday hourly through 23:00Z (19:00 equity 95,775.61 … 23:00 95,774.81), all σ tiny | ✅ pass |
| diagnostics | no junk | 0 MagicMock/SPY poison rows (recon blocker CLEARED); run issues=[]; equity phantom filter worked as designed | ✅ pass |

## Late-pipeline verification

| Check | Expected | Actual | Verdict |
|---|---|---|---|
| EOD snapshot | risk_snapshots row today | 20:33:52Z `eod` flush, equity 95,775.78, dpnl −338.54 | ✅ pass |
| regulatory-shadow | 17:35 ran | ran 17:35:01→17:35:27 EDT, `regulatory-shadow-20260923T213509Z-23cedf3ade33`: COT 2/2, 13D 0 filings/50, SMLR not-in-directory note, dashboard push ok | ✅ pass |
| fm-research | 18:05 ran | 18:05→18:09:02 EDT: collect 10 tickers (3 analysed, shadow), evaluate 0 resolved / 24 pending, promotion gates `[]`, pipeline done | ✅ pass |
| push-stocks 19:00 | marketQuotes fresh | landed 19:00:17 EDT — asOf 2026-09-23, 200 stocks, **marketQuotes=4** | ✅ pass |
| push-hsi 03:35 | hsi pushed | push-hsi.log landed 03:35:19 EDT (3058 trades, 3 state files, 65 checkpoint-skipped) | ✅ pass |
| social-signals | every 30m healthy | runs through 23:45, dashboard state pushed (12 trades, dryrun=False), 0 open social trades | ✅ pass |
| approval-executor | alive today, no unreachable streak | alive 08:15/10:15/13:30 EDT; **last dashboard-unreachable skip 09-19** (265 total historical, none today) | ✅ pass |
| ai-team cron | briefs/decisions emit for fm | today's FM briefs present (brief-fm-morning/main/eod.json, decision-fm.json, prompt-fund-manager-nightly); shell noise only (`mt4-*.sh` heredoc quoting, cosmetic) | ✅ pass |
| signal-api /healthz | mt4 gateway healthy | reachable, risk_gate enabled / trading_state ACTIVE | ✅ pass |
| dashboard HEALTH | fund-manager source ok | `overall: ok`; fund-manager ageHours 1.34, equity 95,774.81, positions 5, orders 56 | ✅ pass |

## What went wrong / anomalies vs baseline

1. **LLM router outage (main run window) — the dominant day event (carried from
   main/eod briefs).** opencode server 500s 13:00–17:06Z; 20/26 `llm_calls` today
   failed `empty_response` (all run-window). Knock-on: debates rule-based (conf
   0.43–0.44), fundamentals summaries nil → research gate blocked all 3 BUY
   signals (`blocked_data`). **Router is single-provider SPOF** —
   SILICONFLOW/OPENROUTER/DEBATE_LLM keys all present-but-empty (len 0). No
   cost-cap breach ($0.0228). Server self-recovered ~22:07Z (6 late successes in
   fm-research path). **2 consecutive days of opencode 500s (x4 at 17:01Z 09-22,
   full-run today)** — recurring; approved `fm.appr-router-fallback-20260923`
   (granted 13:30 EDT) still needs a real second-provider key to be provisioned
   (needs-agent), deferred.
2. **Drought day 23; first fill-free BUY batch in 3 sessions.** 30 signals → 0
   fills since 08-26. Today's blocker: `data_unavailable` (11 in funnel:
   news_unavailable/low_liquidity/insufficient_bars) + `research_unavailable`
   (3 signals). Order-recon blocker class is CLEARED (0 magicmock rows).
3. **Drawdown warn band, 4th consecutive run, still climbing.** 5.35 → 5.63 →
   5.68% EOD (5.63 pretrade). ~40bps above warn threshold 5%; notch below 10%
   halt. CB sized-down (position count 5, cash 72.7%).
4. **Sleeve engine exit 124 (timeout) 2nd consecutive day** (09-22 and 09-23).
   Candidates refresh truncated ~179s; sleeve attribution unaffected (tags
   pre-exist). Approved `fm.appr-sleeve-fix-20260923` (granted 08:15) = extend
   timeout or manual tags — needs-agent, deferred.
5. **INGR concentration flag re-issued by dashboard actions engine: "Fund
   Manager: INGR 40%".** EOD value-basis ≈ 28.5% (7,455/26,135) — either basis
   above 25% per-name cap; no adds enforced (fm.risk-cap). Carry.
6. **Alpaca SIP bar subscription denied for all FM symbols (day ≥4)** → constant
   yfinance fallback. Self-heals per ticker; data-quality debt, no order impact.
7. **FRED DGS10 502 on EOD fetch** (7/8 series cached; brief used cache).
   Recurring; possible single-series loss.
8. **SMLR yfinance 404 ×2** — likely-delisted ticker still in candidate
   universe (data hygiene noise; also noted in regulatory-shadow directory).
9. **Ambient (context):** pull-social HTTP 403 retry loops after midnight
   (external rate limit, partial completion); fm-mirofish forecast run 502
   (09-22+09-23, resolver + service-status push still fine); ai-team cron shell
   noise is cosmetic (exit 0, briefs still emit).

## Approvals / executions respect (NOT re-proposed)

- `fm.appr-router-fallback-20260923` — granted 09-23 13:30 EDT (approval-executor
  reported executed 17:30:20Z, needs-agent: must provision a second LLM key).
  Keys still empty as of this run → deferred, recorded, **not re-proposed**.
- `fm.appr-sleeve-fix-20260923` — granted 09-23 08:15 (needs-agent: extend EOD
  sleeve timeout or manually tag NFG/UTHR). Sleeve engine still exit 124 →
  deferred, **not re-proposed**.
- Precheck approvals + executions JSON both empty (count 0) → no approved-but-
  unexecuted mechanical fixes to run tonight.

## Fix attempts (this run)

| id | trigger | risk | status | before → after | verify |
|---|---|---|---|---|---|
| fm.resync-positions | Mongo ≠ Alpaca drift | safe | **skipped (no drift)** | dry-run 00:23Z: `missing_at_broker=[] / broker_only=[] / closed=[]`; 5 OPEN == broker 5. No `--apply`; ownership untouched; no delete/replace. | dry-run clean next run |
| fm.order-lifecycle-watch | `[RECON]` broker-only-open / exit skipped | safe | **skipped (not triggered)** | 0 `[RECON]` lines today; every sync "0 broker-only open"; ALSN exit executed cleanly. No conflicting-leg decision. | warning clears |
| fm.router-failover | primary LLM provider failing | safe | **skipped (no fallback target)** | trigger met (20/26 failed run-window) but router has exactly 1 provider; SILICONFLOW/OPENROUTER/DEBATE_LLM empty → no provider to fail to (rule-based + gate blocking is designed degradation). Server self-recovered 22:07Z (6 successes). error: "single-provider SPOF — no fallback credentials". | next debate call succeeds |
| fm.idempotency-cleanup | duplicate order attempts | safe | **skipped** | 0 dupes; sync "0 reconciled, 0 errors" | no dupes next run |
| fm.cb-reset | false-trip CB | risky | **skipped** | CB warn @ 5.68% with real dd evidence (warn band, not broken) — no false-trip evidence | CB healthy |

Executions precheck: **empty** — nothing to mechanically execute. Blast radius: 0
risky fixes applied (0/3 cap).

## Decisions (this run)

- **0 allowlist triggers met → 0 autonomous fixes.** The only candidate (router
  failover) has no fallback provider to switch to; the approved provisioning
  fix is manual (needs a key). Server healthy again.
- Trading day settled cleanly: book consistent (5==5), 1 real order (ALSN
  trailing exit, correct loser-cut), risk pipeline whole, no new critical log
  failures.
- Drought day 23 stands — no fill possible while research/data gates block every
  signal; the gate is intended behavior under an LLM outage + data gaps.
- Drawdown warn (5.68%) is watched, CB harness active — no intervention.

## Pending approvals (new, for human verdict)

- `fm.appr-nightly-llm-resilience-20260923` — system fund-manager — risk `manual_only`
  — reason: 2 consecutive days of opencode 500 outages (x4 09-22, full-run 09-23)
  blocking the research gate and degrading debates; single-provider SPOF. Proposed
  action: provision + validate a real second LLM provider key (SILICONFLOW / OPENROUTER /
  DEBATE_LLM) and confirm the llm_router can actually fail over (this closes the granted
  `fm.appr-router-fallback-20260923` which remains unimplemented). Impact: debate +
  data-quality resilience; zero order/book risk. expires 2026-09-25T00:27Z.

## Notes for next run

- First check: `llm_calls` today success rate (want ≫ 6/26); opencode server
  stability; drawdown trajectory toward 10% halt; INGR concentration basis.
- Sleeve engine runtime: is exit 124 persisting a 3rd day? Deferred approved
  sleeve-fix is the owner.
- SMLR: verify delisting and drop from candidate universe if confirmed.
- Do NOT re-propose granted approvals (router-fallback / sleeve-fix) — record
  deferred status only.
- FRED DGS10 intermittent 502 — cache has held so far.