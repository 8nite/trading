---
date_modified: 2026-11-20
tags: [graphify, tooling, memory-graph, learned-pattern, ops]
status: active
---

# Graphify Update Nov 20 (main): 6th straight LLM-stage outage, first debated signals vetoed

## Trigger

Background KB refresh for ended session `ses_e05d212dfffewCuO8F73MiQnzz`.
No transcript source was provided — nothing skimmed, nothing invented.
Two files landed after the 11-20 08:03 EST stamp, skimmed via shell (head/grep):
`memory/ai-team/2026-11-20-main.md` (13:14 EST, FM main brief, exit-1) +
`memory/ai-team/decisions/2026-11-20.md` (13:17 EST, decisions brief).
`market-learning/memory.md` (13:00 touch) re-verified framework-only, no
strategic change — deferred; `trading-journal/trades-structured.json`
(13:09) routine data — deferred per routine-data rule.

## Distilled findings (new vs [[graphify-memory-update-2026-11-20-morning]])

- FM main exit-1, 6th straight LLM-stage outage (11-15…11-20):
  `Model unavailable: opencode-go/deepseek-v4-flash` ×2 (13:09:01 +
  13:09:32 EST, ~1s fails = model infra, not timeout). Market-learning
  synthesis / adaptive-trading / telegram-notify never ran; graphify memory
  update also exit-1 on the same model. No FM-side fix (outside allowlist).
- First debated signals since the outage streak: 32 candidates → 3 BUY
  (URBN 0.4751, EXLS 0.3724, LRCX 0.3624), 15/15 persona votes, ALL vetoed —
  URBN HOLD/SPLIT, EXLS SELL/STRONG_DISAGREEMENT,
  LRCX SELL/STRONG_DISAGREEMENT. 0 orders = correct guard behavior.
  Debate uniformly defensive (Buffett+Graham HOLD ×3, Bridgewater/Citadel/
  Renaissance SELL; STAGFLATION/RISK_OFF + VIX spike + negative Sharpe +
  tariff/China-export risk flags).
- Funnel improved: data_unavailable 8/32 (vs 27/32 yesterday — news leg
  partly recovered via search-API fallback); hold 18 / screened_out 3 /
  vetoed 3. Partial-shape exit-1 since ≥11-16 carries
  (`workflow.finish` marks partial on any data_unavailable, `run_signal_pass`
  raises; `run_logs.issues=[]` carries no per-issue detail). Alpaca SIP 403
  on 100% of bar fetches (standing limit); yfinance weekly fallback covered
  rest (GOOGM/GOOGN 25<26 bars, RSRV/SMID low-liquidity, NFG
  missing_fundamentals, ALSN/OPXS news_unavailable).
- Decisions advisory all-HOLD (book unchanged INGR/NFG/UTHR): NFG held
  re-eval missing output again (flagged pipeline gap, HOLD per
  missing-data rule); UTHR engine-BUY +0.4593 skipped by system itself
  (held no-re-buy, no signals row, no debate — guard working); cooldown
  verified FRESH (last filled BUY FSS 2026-08-20, 92d ago, 30d clear).
- INGR −14.3% intraday (broker 89.42 @18:12 UTC vs $104.21 entry),
  AUTO-EXIT skipped thesis-intact (fund_score 0.414), 5th+ session past
  −12% stop. NFG −7.9%, UTHR +8.4%. Concentration unchanged (INGR ~52% /
  NFG ~42% of FM gross, report-only, `fm.position-close` trigger not met).
- Risk snapshot daily 18:08:47 UTC: equity $95,587.68 (vs $95,487.26),
  day_pnl +$69.73 (+0.07%), cash $81,206.73. CB clear (dd 1.46%,
  VIX 32.3 vs 26.6 on 11-19). Mongo==Alpaca zero-drift (3 OPEN match,
  missing_at_broker=[]; broker_only=[SPY] known 11-19 HEDGE_SHORT leg,
  report-only). No hedge order today, no approvals/executions pending.
- Clean secret handling this run (in-process `.env` parse, results-only
  output, resync dry-run via `.venv`, no credential material in tool
  output). 11-19 MONGO_URI-print rotation action item still stands with
  the key owner.
- Inline semantic extraction (host-agent, no-key flow): new entities are
  continuations (6th-outage streak, first-debated-vetoes, funnel-8/32
  recovery, INGR-carry ×5d, NFG-gap); edges to morning + 11-19-main
  records below.

## Decision (stamp, narrow)

- One main record warranted: this file (new outage count + first vetoes +
  funnel recovery; morning leg already covered, not re-distilled).
- `memory/graphify-out/manifest.json` re-stamped directly for this
  record + `MEMORY.md` index row (md5 content hash, host-agent
  extraction — no headless extract on docs per host rule). ai-team briefs
  themselves stay unstamped per #2015 rule.
- `memory/graphify-out/consolidated.json` refreshed via
  `retain.py --consolidate` (local, deterministic);
  `memory/.last-graphify` touched.
- `MEMORY.md` index extended with this row.

## Related

- [[graphify-memory-update-2026-11-20-morning]]
- [[graphify-memory-update-2026-11-19-main]]
- [[graphify-memory-update-2026-11-19-nightly-fm-hsi]]
- [[fundmanager-calibration-policy]]
- [[MEMORY]]
