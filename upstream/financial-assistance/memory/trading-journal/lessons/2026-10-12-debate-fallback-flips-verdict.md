---
title: "Debate Fallback Flips the Verdict — Rule-Based Said BUY, the LLM Said SELL"
tags:
  - lesson
  - infrastructure
  - debate-veto
  - llm-fallback
  - signal-quality
  - risk-management
lesson_type: infrastructure
date: 2026-10-12
---

# Debate Fallback Flips the Verdict — Rule-Based Said BUY, the LLM Said SELL

## The Lesson
When the debate LLM fails and the engine falls back to the **rule-based** debate, the fallback verdict is **not a weaker version of the LLM verdict — it can be the opposite**. On 2026-10-12 the same TILE signal produced:

| Path | Consensus | Votes | Avg conf | Engine outcome |
|------|-----------|-------|----------|----------------|
| Rule-based fallback (LLM down) | **BUY** | 3 BUY / 2 HOLD | 0.48 | Signal written, then `blocked_data` (`research_unavailable`) on the `llm_provider_fallback` flag |
| Real LLM debate (after `variant` fix) | **SELL** | 3 SELL / 2 HOLD, STRONG_DISAGREEMENT | 0.72 | Would have been **vetoed** (`consensus is SELL`) |

Same ticker, same scores (news 0.00 / tech 0.414 / fund 0.40), same day — opposite answers. The rule-based persona heuristics weight the composite score and technical momentum; the LLM personas read the *absence* of evidence (missing SEC fundamentals, tightening macro vs a Consumer Cyclical, zero news) and voted against.

## Why It Matters
- **A silent infra failure becomes a silent signal-quality failure.** `llm_provider_fallback` is a *risk flag*, but if it were ever dropped or the fallback allowed to execute, the book would take positions the real committee rejects — and it would look "engine-approved" in the journal.
- The `blocked_data` / `research_unavailable` path was the **only thing** standing between a degraded pipeline and a fill. That is a single point of failure whose guard depends on one flag string.
- Direction of error is not random: the fallback is more permissive because it can't see qualitative gaps (missing 10-K financials, regime fit). Expect fallback verdicts to skew toward BUY on score-driven signals.

## Rule
> **Treat any debate verdict carrying `llm_provider_fallback` as `no verdict` — never as an approval, and never as a veto.** A signal may only be executed on a verdict with no fallback flag and `avg_conf ≥ 0.65`. If the fallback flag fires, the run is an infrastructure incident first and a trading day second.

## Action Items
1. Keep the hard block on `llm_provider_fallback` → `blocked_data` (working as designed on 10-12).
2. Alert when the flag fires (per-run metric), because it silently disables the only real risk gate on BUYs.
3. Fix the *cause*, not the symptom: variants must be validated against the provider's model card (`max` ≠ a valid variant for `muse-spark-1.3-contributor`). Prefer failing loudly at config load over silently degrading at runtime.

## Backlinks
- [[daily/2026-10-12]] · [[lessons/2026-08-20-engine-refill-loop]] · [[lessons/2026-08-17-four-buy-day-debate-veto-gap]] · [[memory/market-learning/memory]]
