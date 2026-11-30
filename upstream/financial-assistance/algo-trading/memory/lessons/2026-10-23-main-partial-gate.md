---
date_modified: 2026-10-23
tags: [lesson, fund-manager, main-phase, partial-gate, debate-veto, positions-sync, model-outage]
related: ["[[signal-calibration-2026-08-21]]", "[[risk-debate-constraints-2026-08-21]]", "[[lessons/2026-09-15-llm-debate-veto]]", "[[decision-journal-2026-08-21]]"]
status: durable
---

# Lesson: 2026-10-23 main brief — partial gate is by-design, recurring failures stay out of the fix allowlist

Source: `ses_e9647c0f7ffeck58MFGJkKpUcZ` (Fund-manager main brief 2026-10-23).
Long-form record lives outside this repo at
`financial-assistance/memory/ai-team/2026-10-23-main.md`; this note keeps only
what is durable for `algo-trading`.

## What happened (run `20261023-170018-d14ba488`)

- Phase exit=1, 5th straight day with the same signature. Three contributors,
  none touching capital: signal-pipeline `partial` gate
  (`data_unavailable=10`, `issues=[]`), `[main]` FAILED x2 + `[graphify]`
  FAILED x1 on `Model unavailable: opencode-go/deepseek-v4-flash`.
- ETL 10.5s: 100 candidates, 100/100 fundamentals, upserted=83,
  score_range 31.20-43.50, FRED 8/8 cached (no entry_block).
- Signal pass 167.8s: 16/32 scored, 1 engine BUY (G 0.3651) blocked by full
  5-persona debate veto (HOLD buy=0/hold=3/sell=2, conf 0.67, dissent SPLIT).
  Zero-action verdict is RELIABLE (vs 10-22: same 1-vetoed shape, SELL/STRONG).
- TSFA held NVDA+RMD out (ALSN aged out of 30d window vs 3 names on 10-22);
  0 buys submitted. Positions sync dry-run 17:05 UTC showed zero drift
  (`missing_at_broker=[]`, `broker_only=[]`, OPEN INGR/NFG/UTHR) so no
  `--apply` was run and the collection was left untouched.
- CB clear (DD 3.71%, VIX 19.6), LLM cost $0 of $10 cap (1/1 debate call via
  opencode), risk snapshots fresh (intraday/day), morning brief sent 08:00:24.
- Steady-state drags: Alpaca SIP 403 on 100% tickers (yfinance fallback held,
  53 weekly bars), NFG `missing_fundamentals` 12th session, INGR 52% / NFG 42%
  concentration (all HOLD, no close trigger).

## Durable rules re-confirmed

1. **`WorkflowRun.finish()` partial gate is by-design** (`signals/workflow.py:217`):
   `partial` whenever `issues or error or data_unavailable`. 7/7 recent main
   runs are partial; the gate fires on data sparsity alone. `run_logs` +
   `fm_funnel` are already persisted before the `RuntimeError` in
   `signals/engine.py:989`, so exit=1 is a reporting signal, not data loss.
   Do not "fix" by weakening the gate without walk-forward evidence.
2. **Recurring `NameError: _collect_refresh_tickers is not defined`**
   (`signals/fundamentals.py:677`, pre-fundamentals path, 8th straight session
   on 10-23) is non-fatal (ETL still 100/100) but a real code bug needing a
   ticket. Not in the registry fix allowlist, so record, do not repair inline.
3. **Model-string edits are out of scope.** The `[main]`/`[graphify]` outage
   (deepseek-v4-flash, 5th straight day) is fixed by retry-next-run, not by
   editing the MODEL string in `trading-cron.sh` (registry fix allowlist).
   Same for `ai-team-cron.sh` harness quoting and dashboard-side staleness
   (social 14h, mirofish 20h intentional freeze).
4. **Positions-sync protocol: dry-run first, `--apply` only on drift, never
   hand-edit the positions collection** (registry fund-manager section).
   `scripts/resync_positions.py` dry-run is the deterministic reconciler;
   order-lifecycle `[SYNC]/[TRAIL]/[RECON]` lines are the read-only check.
5. **Debate veto precedence holds.** Engine BUY overruled by debate HOLD/SPLIT
   veto with journal Phase A append is the correct no-trade outcome. Distinguish
   from the 09-15 SPOF case ([[lessons/2026-09-15-llm-debate-veto]]): on 10-23
   the pipeline LLM path was 1/1 ok, so the veto is legitimate thesis rejection,
   not infra masquerade.

## Related

- [[signal-calibration-2026-08-21]] (weights 0.2/0.3/0.5, buy_threshold 0.35)
- [[risk-debate-constraints-2026-08-21]] (veto precedence, TSFA guards)
- [[lessons/2026-09-15-llm-debate-veto]] (SPOF vs legitimate veto test)
- [[decision-journal-2026-08-21]] (Phase A/B journal path)
