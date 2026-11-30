---
date_modified: 2026-11-19
tags: [graphify, tooling, memory-graph, learned-pattern, ops]
status: active
---

# Graphify Update Nov 19 (main): 5th straight LLM-stage outage + INGR −15.78%

## Trigger

Background KB refresh for ended session `ses_e0cbea752ffeqZgcwAuyCCSrqx`
(same session already distilled in [[graphify-memory-update-2026-11-19-morning]];
this record covers only what landed after that stamp).
No transcript source was provided — nothing skimmed, nothing invented.
Two files landed after the morning stamp, skimmed via shell (head/grep):
`memory/ai-team/2026-11-19-main.md` (13:09 EST, FM main brief) +
`memory/ai-team/decisions/2026-11-19.md` (13:17 EST, decisions brief).
`market-learning/memory.md` diff re-verified routine roundup backfill —
deferred per routine-backfill rule.

## Distilled findings (new vs [[graphify-memory-update-2026-11-19-morning]])

- FM main exit-1, 5th straight LLM-stage outage (11-15…11-19): `opencode run
  -m opencode-go/deepseek-v4-flash` → `Model unavailable` ×2 (13:02:01 +
  13:02:31 EST). Market-learning synthesis / adaptive-trading / telegram-notify
  never ran; graphify memory update also exit-1 on the same model. No FM-side
  fix (model infra, outside allowlist) → errors only.
- Signal pipeline exit-1 non-fatal, same shape 4th+ day: 32 candidates /
  0 signals / partial (hold 2 / data_unavailable 27 / screened_out 3);
  news leg 100% failed, Alpaca SIP 403 on 100% of bar fetches (yfinance weekly
  fallback covered all but GOOGM/GOOGN 25<26 bars → insufficient_bars);
  QDMI/RSRV/SMID low-liquidity screens. Zero-debate correct (nothing to debate).
- Decisions advisory all-HOLD: INGR 0.60 (+0.1124 below 0.35 threshold),
  NFG 0.55 (held re-eval missing output 31st straight session, flagged gap),
  UTHR engine-BUY +0.3563 double-vetoed (no-re-buy + debate-veto). No BUY
  (no signal), no SELL (thesis-intact, no overlay). Cooldown verified fresh
  (last filled BUY FSS 2026-08-20, 91d ago, 30d window clear).
- INGR drawdown deepened to live −15.78% ($87.77 vs $104.21 entry; Mongo
  current_price 91.11 stale, engine uses live broker px); 4th session carried
  past the −12% stop, thesis-intact skip (fund_score 0.414). NFG −5.8%,
  UTHR +14.0%. Exposure concentration unchanged (INGR ~52% / NFG ~42% of FM
  gross, report-only).
- VIX fear spike intraday: pretrade 26.6 vs 22.3 morning (cross-asset VIX +8.2%
  1d, +42.1% 5d; 10Y 5.06%). Risk snapshot daily 18:01:47 UTC: equity
  $95,487.26 (vs $95,979.21 prior), day P&L −$315.20 (−0.33%). CB clear
  (dd 1.56%), Mongo==Alpaca zero-drift (3 OPEN + standing SPY broker-only gap).
- HEDGE: `[HEDGE] HEDGE_SHORT SPY sell 1x` (stagflation regime, pct=50%)
  submitted 13:01:07 EST. Sleeve attribution stood (Momentum +$585.45 /
  Value −$1,131.90 / Untagged −$327.70; $15,268 deployed, −$874.15 unrealized).
- SECURITY incident (durable lesson, no secret recorded): the brief-run agent
  printed the full `MONGO_URI` (password included) into tool output via shell
  grep against `algo-trading/.env` — persisted in opencode.db, sent to LLM
  provider. Clean pattern used afterwards (in-process `.env` parse,
  results-only output). Standing rule reinforced (cf. 11-12 dotenv-cat
  incident): never cat/grep secret files to stdout; rotate on exposure —
  algo_trading MongoDB password rotation required.
- Inline semantic extraction (host-agent, no-key flow): new entities are
  continuations (5th-outage streak, INGR-stop ×4d, NFG-gap ×31, VIX-spike);
  edges to morning + 11-18-main records below.

## Decision (stamp, narrow)

- One main record warranted: this file (new numbers + security lesson;
  morning leg already covered, not re-distilled).
- `memory/graphify-out/manifest.json` re-stamped directly for this
  record + `MEMORY.md` index row (md5 content hash, host-agent
  extraction — no headless extract on docs per host rule). ai-team briefs
  themselves stay unstamped per #2015 rule.
- `memory/graphify-out/consolidated.json` refreshed via
  `retain.py --consolidate` (local, deterministic);
  `memory/.last-graphify` touched.
- `MEMORY.md` index extended with this row.

## Related

- [[graphify-memory-update-2026-11-19-morning]]
- [[graphify-memory-update-2026-11-19]]
- [[graphify-memory-update-2026-11-18-main]]
- [[graphify-memory-update-2026-11-12-morning]]
- [[MEMORY]]
