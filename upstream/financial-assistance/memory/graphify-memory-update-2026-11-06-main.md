---
date_modified: 2026-11-06
tags: [graphify, tooling, memory-graph, learned-pattern, ops, fund-manager, main-phase]
status: active
---

# graphify memory --update 2026-11-06 (main): FM main-phase exit-1 triple failure, no position writes

## Trigger

Background KB refresh for ended session `ses_e4fb13b34ffeuM0wPCoR463Q5H`.
No transcript source was provided with this task — nothing skimmed, nothing
invented. Delta since the 13:01 EST 11-06 stamp (`memory/.last-graphify`) is one
new file: `ai-team/2026-11-06-main.md` (FM main brief, 13:02 EST run) plus a
content-identical mtime-touch on `trading-journal/trades-structured.json`
(md5 unchanged `0bae18594621a1f0d60d9c5df77d8877`, 74 rows — zero delta, no
stamp). Inline semantic extraction performed by the host agent below; manifest
stamped directly (no headless extract on docs per host rule).

## Distilled findings (source: [[ai-team/2026-11-06-main]])

- Main-phase exit 1 via three independent failures (all quoted from
  `trading-cron.log`): (1) signal pipeline `partial` → `RuntimeError` at
  `signals/engine.py:989` (`workflow.finish()` returned partial, non-fatal
  continue); (2) main analysis FAILED attempt 1+2 — `Model unavailable:
  opencode-go/deepseek-v4-flash`, market-learning → adaptive-trading →
  telegram-notify step skipped; (3) graphify FAILED same model outage, 161
  changed files deferred. Status `fm.pipeline-complete` broken per registry
  aggregate rule.
- Signal pass ran to completion (30 candidates, 68.7s, signals=0) then raised.
  Partial state fully explained by input degradation, not engine logic:
  news `+0.000` on every ticker (provider unavailable, 0.2 weight
  contributed nothing); Alpaca SIP 403 on 100% tickers → yfinance weekly
  fallback held (53 bars typical) except GOOGM/GOOGN 23 weekly bars (< 26
  required → `insufficient_bars`); 4 low-liquidity skips (QDMI/RSRV/SMID/SODI).
  Funnel `{screened_out: 5, hold: 2, data_unavailable: 25}` — data-quality
  story, not selectivity.
- Zero-debate pass correct: no BUY dispatched (UTHR 0.4084 skipped pre-debate
  by no-re-buy rule), vacuous pass, no silent skip. Guards clean: NVDA 30d
  cooldown excluded 1, 0 buys, `[SYNC] 0 reconciled`, `[RECON] 0 broker-only`,
  Mongo==Alpaca dry-run clean (missing/broker_only/empty, 3 OPEN INGR
  77 / NFG 62.18 / UTHR 9.0). No allowlist fix for model/news/SIP outage —
  errors + anomalies only, blast-radius 0/3, `--apply` deliberately not run.
- Warns (report-only): INGR stop-breach -13.1% held on intact thesis
  (fund_score 0.414, 10-31 health=10/ADD) but Mongo price stale ($97.42 vs
  broker $90.78 — quotes only); circuit_breaker doc `updated_at` 11-02 stale
  while readings live (drawdown 3.23%, VIX 25.5, port vol 1.4%); dashboard
  news 93h / social 14h stale, concentration INGR 52% / NFG 42% pre-existing.
  Risk snapshot flushed ($95,656.23 -$528.85). No orders (58 rows, 0 pending).
- Inline semantic extraction (host-agent, no-key flow): entities =
  {Nov06-FM-main-exit1-triple-failure, signal-partial-data-quality-25/32,
  flash-outage-model-unavailable, graphify-161-deferred, zero-debate-correct,
  INGR-stop13-held-thesis, Mongo-Alpaca-clean-no-apply};
  edges = {partial -explained-by-> news0+SIP403+lowliq -raises-> exit1,
  flash-outage -kills-> main-analysis+graphify -spares-> debate-none-needed,
  INGR-breach + stale-price -hold-> no-SELL}.

## Decision (stamp, narrow)

- One new topic file warranted: this run record (inline extraction above).
- `memory/graphify-out/manifest.json` stamped directly for the new source
  brief + this record + `MEMORY.md` index row (md5 content hash, host-agent
  extraction — no headless extract on docs per host rule).
- `trading-journal/trades-structured.json` NOT stamped for content (hash
  unchanged, mtime-touch only).
- `memory/graphify-out/consolidated.json` refreshed via
  `retain.py --consolidate` (local, deterministic);
  `memory/.last-graphify` touched.
- `MEMORY.md` index extended with this row.

## Related

- [[ai-team/2026-11-06-main]]
- [[ai-team/2026-11-06-morning]]
- [[graphify-memory-update-2026-11-06-midday]]
- [[graphify-memory-update-2026-11-06-morning]]
- [[graphify-memory-update-2026-11-05-main]]
- [[algo-trading-fixes-2026-10-13]]
- [[MEMORY]]
