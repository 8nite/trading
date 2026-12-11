---
title: Memory Index
date_modified: 2026-12-11
tags: [index, memory]
status: active
---

# Memory Index (algo-trading)

Topic notes (durable). Graph: `graphify-out/graph.json` (151 nodes, 250 links, stamped 2026-12-11).

## Architecture (2026-08-21)

- [[signal-calibration-2026-08-21]] — C1 rank-transform + Platt, weights 0.2/0.3/0.5, buy_threshold 0.35
- [[llm-io-ladder-2026-08-21]] — C2 structured-output ladder + defensive parser
- [[decision-journal-2026-08-21]] — C3 Phase A/B journal, lesson injection
- [[risk-debate-constraints-2026-08-21]] — C4 3-way debate, veto precedence, hard constraints

## Repairs & Providers

- [[backtest-lab-repair-2026-08-16]] — backtest lab fix + Phase-2 flags (V2+Chandelier live)
- [[jev-shadow-provider-2026-11-05]] — Jev shadow-only provider (JEV_ENABLED=0 default); backfill n=26 NO promotion, re-read at n≈100; block promotion until walk-forward Brier check
- [[mirofish-tilt-and-jev-2026-11-07]] — MiroFish paper decision tilt (enabled; native BUY/STRONG_BUY only, max 0.02, Alpaca NYSE freshness, ≤10% surviving-BUY sizing trim, full attribution) + Jev provider restore (11/11 tests); CDM not implemented
- [[news-fallback-repair-2026-11-19]] — yfinance `.news` raise → query1 search-API fallback repair; 606-article refill, 93/99 tickers `ok`
- [[llm-decision-gate-2026-12-11]] — FM_LLM_DECISION off/shadow/gate (mode B: LLM decides, HOLD→BUY promotion, score fallback on failure); **gate is code default** (operator 2026-12-11); 1012 tests pass

## Lessons

- [[lessons/2026-09-15-llm-debate-veto]] — outage masquerading as veto (SPOF test)
- [[lessons/2026-09-15-trail-exit-bug]] — trail exit full-QTY held_for_orders bug
- [[lessons/2026-10-23-main-partial-gate]] — partial gate by-design; fix allowlist; positions-sync dry-run-first; legit-veto test

## Journals (raw, excluded from distillation)

- `trading-journal/`, `daily/`, `trades/` — source material for lessons above

## Lessons (test/runtime hygiene)

- [[lessons/2026-11-24-test-fixture-journal-leak]] — tests wrote 423 TESTCAL rows to live journal; stub `append_pending_entry`
- [[lessons/2026-11-26-test-env-isolation-repair]] — 8 env-dependent failures fixed test-only (override=False reload window, quote-strip, dynamic paths, stub trace_line); 946 passed / 0 failed
- [[lessons/2026-12-01-fund-health-fix]] — risk paper/live URL mirror, candidates ETL hardening, close_position --dry-run, bare-except cleanup; veto mapped to blocked_data, TESTCAL 0 (stub holds); fixes committed as b8c24d6 + paper-mode parity guard test (test_paper_mode_parity.py)
