---
title: Decision Journal with Deferred Reflection
date_modified: 2026-08-21
tags: [fm, decision-journal, reflection, llm, architecture-c3]
status: active
related: [llm-io-ladder-2026-08-21, signal-calibration-2026-08-21]
---

# Decision Journal with Deferred Reflection (architecture C3)

## What

Implements the decision journal with deferred reflection per architecture C3:
- **Phase A**: appends a pending entry per daily decision (ticker, action, scores,
  thesis hash, as_of) with ZERO LLM cost.
- **Phase B**: on next run, resolves pending entries with realized return + alpha
  vs SPY/QQQ benchmark; one flash call generates a 2-4 sentence plain-prose lesson;
  atomically rewrites entry (pending→resolved) in Mongo `fm_decisions` + JSONL file.
- **Injection**: 5 same-ticker + 3 cross-ticker resolved lessons injected into the
  FINAL APPROVER (LLM debate) prompt ONLY — not the rule-based debate, not any
  other agent.
- **Cold start**: zero history → empty lesson block (no template artifacts), Phase B
  no-ops with clean log line, cycle exits cleanly.

## Files changed

- `ai/decision_journal.py` (NEW) — the journal module: Phase A append, Phase B
  resolve, atomic rewrite, lesson injection helpers, thesis hash, sentence counter.
- `signals/engine.py` — Phase A call in `process_candidate()` after signal write;
  Phase B call at start of `run_signal_pass()`. Both gated by `FM_DECISION_JOURNAL`.
- `signals/agents/debate.py` — `run_debate()`, `_llm_debate()`, and
  `_build_debate_prompt()` accept `decision_journal_context`; `_get_decision_journal_context()`
  fetches lessons when flag is on; lesson block injected into prompt after reflections.
- `tests/test_decision_journal.py` (NEW) — 43 tests covering VAL-FM-008..011, 021, 022.

## Feature flag

`FM_DECISION_JOURNAL` — default **OFF** (zero behavior change when off).

**Rollback**: `FM_DECISION_JOURNAL=off` (or unset).

## Storage

- **Mongo**: `fm_decisions` collection in `algo_trading` DB.
- **JSONL**: `output/fm_decision_journal.jsonl` (path configurable via
  `FM_DECISION_JOURNAL_JSONL` env var).

## Atomic rewrite strategy

1. Read current JSONL, find matching pending line.
2. Write updated content to temp file.
3. Update Mongo (atomic document update with `status: "pending"` guard).
4. If Mongo succeeds: rename temp → real JSONL (atomic on POSIX).
5. If Mongo fails: discard temp file. Entry stays pending in BOTH stores.

Mocked-failure tested: `test_atomic_rewrite_mongo_failure_preserves_pre_transaction_state`
proves a Mongo write failure leaves both stores in the pre-transaction (pending) state.

## Skip/retry codes

- `BENCHMARK_UNAVAILABLE` — SPY/QQQ fetch failed; alpha is null (not fabricated);
  realized return still resolves.
- `INSUFFICIENT_PRICE_DATA` — ticker price data missing; return is null; entry
  resolved with skip code.
- `DEFERRED_COST_CAP` — `LLM_DAILY_COST_CAP_USD` reached; lesson deferred; entry
  still resolves with return + alpha.
- `DEFERRED_LLM_FAILED` — LLM call returned None or raised; lesson deferred.

## Lesson generation

One flash call via `ai/llm_io.py` structured-output ladder (architecture C2):
- Schema: `{"lesson": "2-4 sentence plain-prose lesson"}`
- Agent ID: `journal_lesson`
- Timeout: 30s
- Respects `LLM_DAILY_COST_CAP_USD` (checked before call via router's cost tracking)

## Injection details

- `get_lessons_for_injection(ticker)` returns up to 5 same-ticker + 3 cross-ticker
  resolved entries with `lesson_status == "generated"`.
- `format_lessons_for_prompt()` returns empty string on cold start (no template artifacts).
- The lesson block appears in `_build_debate_prompt()` output after the REFLECTIONS
  block and before the 5 AGENTS section.
- The rule-based debate (`_rule_based_debate`) does NOT receive or use the journal
  lessons — injection is final-approver-only by design.

## Existing reflection.py

The existing `reflection.py` (trade-close reflections from `execution/orders.py`)
is separate and unchanged. It records reflections when positions close and injects
via `_get_reflection_context()`. The decision journal operates at the decision level
(pending→resolved lifecycle) and is a separate system. Both coexist.
