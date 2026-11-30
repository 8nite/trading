---
date_modified: 2026-09-22T00:40:00Z
tags: [ai-team, fund-manager, nightly, daily-brief, 2026-09-21, alsn-leg-conflict, drawdown-warn, zero-fill-streak, fm-order-lifecycle-watch]
status: degraded
related:
  - 2026-09-21-morning.md
  - 2026-09-21-main.md
  - 2026-09-21-eod.md
  - 2026-09-21-nightly-mt4.md
  - 2026-09-18-eod.md
---

# fund-manager nightly brief — 2026-09-21 (generated 2026-09-21 ~20:40 ET)

Nightly heal run: trading day 09-21 settled clean (EOD snapshot flushed, black-swan
scan clean, positions Mongo==Alpaca 7/7); no new mechanical failures in log tails.
Truth spans: morning 08:07 / main 13:33 / decision 13:21 / eod 16:40 ET briefs all
emitted and ingested (200 OK). This nightly adds the post-close window (17:00–19:00
ET intraday snapshots, regulatory-shadow 17:35, fm-research 18:05, push-stocks 19:00).

## Behavior self-audit (expected vs actual, registry §fund-manager)

| Subsystem | Expected | Actual | Verdict |
|---|---|---|---|
| EOD cron (16:30) | exit 0, snapshot, black-swan, macro | `FUNDMANAGER EOD CRON 16:30:29→16:33:49 EDT` exit 0; macro brief sent; `drawdown_warn` fired (by design); black-swan: no signatures; sleeve engine exited 124 (**daily baseline since 09-04**, non-fatal — news decks + FRED fetched, attribution still computed) | ✅ pass (baseline 124) |
| Risk snapshot | eod row in `risk_snapshots` today | 9 rows for 09-21: **1 eod** (20:33:48Z equity $96,367.38 daily_pnl $171.95) + 1 daily + 7 intraday (hourly through 23:00Z: equity $96,352.59, day_pnl $157.16); cash+positions reconcile ($56,821.21 + $39,531.38) | ✅ pass |
| Sleeve attribution | sum ≈ portfolio P&L | Momentum +$1,159.25 / Untagged +$683.62 / Value −$960.47 = **+$882.40** on $39,513 deployed (38% non-sleeve-tagged by value, 3/7 untagged — carried, main brief) | ✅ pass |
| Positions sync | Mongo == Alpaca, no drift | eod dry-run resync: `missing_at_broker=[]`, `broker_only=[]`, no writes; G drift (Mongo OPEN vs broker CLOSED 151/151 FILLED) already corrected at main via sanctioned `fm.resync-positions --apply` (7 rows refreshed, no deletes) | ✅ pass |
| Order lifecycle | no stale opens; exits not suppressed | **[RECON] ALSN/SELL/NEW broker-only open with no local row, day 3** (17:00/18:00/19:00 ET each `1 broker-only open`); [TRAIL] ALSN exit SKIPPED `0 of 63 shares available (rest held by open legs)` day 3; clamped, not 403-looped; never auto-cancelled | ⚠ fail (known conflict, warning) |
| Entry pipeline | ≥1 signal or explicit reason | run `20260921-170119`: **signals=0** explicit — core+hedge blocked `order_reconciliation_incomplete` (ALSN broker-only order); 18 candidate BUYs blocked; 8/8 HOLD; zero-fill streak **day 21** | ⚠ fail (same root cause) |
| TSFA guards | dedup/cooldown/caps intact | buy 0/2 cap, 6 tickers 30d cooldown, no re-buys (ALSN +0.60, NVDA +0.46, RMD +0.38 labels skipped) | ✅ pass |
| LLM router | within `LLM_DAILY_COST_CAP_USD` | **$0.00 used vs $10 cap**; 0 debate calls (no candidates, by design); main reported 4 `journal_lesson` failures (opencode 500 — infra, not primary LLM; no fallback provider key provisioned; 09-18 fallback-key approval consumed needs-agent) | ⚠ warn (cost ok, lesson writes failed) |
| Circuit breaker | not tripped | CB clear — dd 5.13% (warn band ≥5%, halt @10%, kill @15%); `drawdown_warn` accepted as by-design (entries 50% sized) | ✅ pass (warn-band, by design) |
| Data feeds | Alpaca bars/native feeds | Alpaca SIP denial all day (`subscription does not permit querying recent SIP data`) → **yfinance fallback OK** (45×1d bars/symbol); benign known, carried | ✅ pass (fallback) |
| Late pipeline: regulatory-shadow | 17:35 ET ran | 17:35:01→17:35:25 EDT; COT ok 2/2; **13D scan error** (0 filings vs ~2 partial prior days); observations 2 (vs 4 prior); dashboard push ok | ⚠ warn (13D sub-scan) |
| Late pipeline: fm-research | 18:05 ET ran | 18:05:01→18:09:11 EDT; status `ready`, 12 tickers, 3 analyses, ladder rung-1→rung-2 falls (normal); resolved 0 / pending 12 | ✅ pass |
| Late pipeline: push-stocks | 19:00 ET landed | 200 stocks, asOf 2026-09-21, **marketQuotes=4** fresh | ✅ pass |
| Approval-executor | alive, no unreachable streak | ran 04:45/08:15/10:15/13:45 ET; picked 6 approved items, all reported needs-agent; **0 "dashboard unreachable" skips today** (streak ended 09-19) | ✅ pass |
| Approvals / executions queues | n/a | precheck `approvals` count 0; `executions` count 0 — nothing pending, nothing to mechanically execute | ✅ pass |

## What went wrong / anomalies vs baseline

1. **ALSN conflicting leg, day 3 (carried, unresolved).** Broker-only GTC SELL stop
   @99.52 (id 35a22bd4) holds all 63 ALSN shares: trailing exit SKIPPED each hour
   (`held_for_orders`) and 18 candidate BUYs blocked (`order_reconciliation_incomplete`).
   Prior approvals `fm.appr-alsn-order-20260921` (13:45) and `fm.appr-alsn-g-legs-20260921`
   (08:15) were approved→consumed→reported "needs-agent" with **no mechanical action
   (agent = brief agent)**; eod 16:40 re-proposed the wording, but approvals precheck
   shows 0 pending. Decision re-issued this run as a fresh actionable approval with a
   firm recommendation (see pending_approvals). Registry `fm.order-lifecycle-watch`:
   report + propose, **never auto-cancel live legs** — respected.
2. **Zero-fill streak day 21** — 0 fills since ~08-31; today signals=0 with explicit
   blocked reason, so the streak is pipeline-blocked, not engine-silent. Worsens only
   via #1.
3. **regulatory-shadow 13D sub-scan errored** — "13D error 0 filings across 50 tickers"
   vs "13D partial 2 filings" on 09-15…09-18; observations 2 vs 4. COT fine, dashboard
   push ok. Likely SEC endpoint/rate-limit flake; watch next run.
4. **LLM `journal_lesson` ×4 failures at main** (opencode 500) — non-critical
   (lesson persistence), $0 cost, cap $10. Failover not executable (no fallback key).
5. **Cross-system (context, handled by MT4 nightly):** dashboard quality detector timed
   out on signal-api `/healthz` at precheck (00:20Z); **direct verify → 200 in 0.7s
   (transient)**. MT4 nightly (`2026-09-21-nightly-mt4.md`) flags executor consumer
   heartbeat stale ~10h + 100% synthetic feed — EA-side, deferred with approval
   `mt4.appr-executor-liveness-2026-09-21`.
6. **Flag, info:** dashboard actions engine — "Fund Manager:INGR 25%" concentration
   flag (alongside Polymarket BTC-UPDOWN 42%); G 33% concentration warn no longer
   applicable (G closed 151/151 09-21).
7. **File collision (memory hygiene, resolved):** MT4 nightly agent wrote its long-form
   to the same `memory/ai-team/2026-09-21-nightly.md` path this run was mandated to
   use; preserved MT4 record by rename → `2026-09-21-nightly-mt4.md` + patched
   `brief-mt4-nightly.json.memory_path`.

## Fix attempts (this run)

| id | trigger | risk | action | status | before → after | verify |
|---|---|---|---|---|---|---|
| fm.order-lifecycle-watch | `[RECON]` ALSN broker-only open day 3; exit skipped `held_for_orders`; 18 entries blocked | safe | report + propose single conflicting-leg decision in pending_approvals (no auto-cancel) | **proposed** | leg holds 63sh, exits+entries blocked → decision proposal issued `fm.appr-alsn-leg-decision-2026-09-21` | warning clears; approval resolved |
| fm.resync-positions | Mongo ≠ Alpaca drift | safe | deterministic reconciler dry-run | **skipped (no-op)** | eod dry-run: no drift; G drift already applied at main 13:33 | no drift next precheck |
| fm.router-failover | primary LLM provider failing | safe | switch router to fallback | **skipped** | 0 debate calls/$0 cost; 4 journal_lesson failures are opencode-infra 500; no fallback key provisioned (09-18 approval consumed needs-agent) | next debate succeeds |
| fm.cb-reset | CB tripped w/o tail-risk evidence | risky | reset CB | **skipped** | CB clear (dd 5.13% < 10% halt) — no trigger | — |
| fm.position-close | thesis health ≤4 + overlay | manual_only | propose SELL | **skipped** | current 7 positions: no thesis-health ≤4 names (thesis-review 09-19 SELLs already acted; G SELL filled 09-21) | — |
| fm.nightly-file-collision | MT4 nightly file collided with FM mandated path | safe | rename + patch pointer (memory hygiene, no runtime effect) | **applied** | `2026-09-21-nightly.md`(MT4 content) → `2026-09-21-nightly-mt4.md`; brief-mt4-nightly.json memory_path updated | both records intact; FM file at canonical path |

Executions precheck: **empty** — no approved-but-unexecuted mechanically-safe items to
execute this run (mt4's 3 + fm's 2 + hsi's 1 approvals were all picked & reported by
approval-executor today; substantive actions are EA/infra/human-side, tracked in the
respective nightly briefs). Blast radius: 0 risky fixes applied (0/3 cap).

## Decisions

- No allowlist fix met threshold for application; only report+propose path used (ALSN
  leg). Strategy config and thresholds untouched.
- ALSN recommendation: **cancel/replace the broker-only SELL stop @99.52 at next open**
  (restores 63 shares for the trailing exit and unblocks candidate entries); retain
  clamped-exit behavior until then. Deferred to human approval — never auto-cancel.
- EOD held all 7 positions (ALSN 63, INGR 77, NFG 62.18, NVDA 17, RMD 25, SEIC 54,
  UTHR 9): 0 buys of 2-day cap, 0 sells; drought day 21 is entry-blocked by #1.
- CB stays untouched: dd 5.13% within warn band, halt far; drawdown_warn alert accepted.

## Pending approvals (new)

- `fm.appr-alsn-leg-decision-2026-09-21` — fund-manager — ALSN broker-only SELL stop
  @99.52 GTC (35a22bd4) blocks trailing exit (0 of 63 sh) + all 18 candidate BUYs
  `order_reconciliation_incomplete`, day 3; prior approvals consumed needs-agent
  without action. Proposed: cancel/replace the leg at next open (restores shares for
  trailing exit) OR keep + clamp exits around it (current behavior). Impact: single
  protective leg, target-side only; no cash position touched. risk `risky`, expires
  ~2026-09-23T00:40Z.

## Notes for next run

- First check: ALSN leg resolution + approvals queue (day 4); if still broker-only,
  escalate to manual_only ask.
- Watch: regulatory-shadow 13D scan status (error today vs partial prior), push-stocks
  marketQuotes freshness, ingress of new signals once leg resolves (streak end).
- Do NOT re-propose the 6 approvals consumed by executor today (executions queue empty).
- MT4 cross-system items remain in the MT4 nightly's court (executor liveness, synth
  feed, monitor-cron); signal-api healthz transient timeout self-cleared.