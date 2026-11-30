---
title: Knowledge Source of Truth
date_modified: 2026-04-09
tags:
  - workflow
  - memory
  - rules
aliases:
  - Source of Truth Policy
  - Memory First Rule
---

# Knowledge Source of Truth

> [!important]
> The local `memory/` folder is the only durable knowledge base for this project. Do not treat Notion as a required dependency for planning, strategy rules, experiment tracking, or project recall.

## Working Rule

- Search `memory/` before changing architecture, strategy logic, or long-lived workflow rules.
- If a relevant note exists, read it before editing code.
- If a durable fact is learned, write it back into `memory/`.
- Keep repo state aligned with memory-backed decisions in `strategy-progress.md`, `backtest-ledger.csv`, `releases/pine/`, and `signal-api/strategy/`.

## What Changed

- Mandatory Notion verification was removed from the repo instruction flow.
- `[[Strategy Optimization Process]]` now points optimization work to local memory and repo artifacts instead of an external workspace.
- `[[Algo-Trading-Architecture]]` and top-level agent rules should be interpreted with a memory-first workflow.

## Operator Notes

> [!note]
> If a note is missing, that is a documentation gap, not a reason to fall back to chat memory. Create the missing note once the durable rule or result is clear.

This note exists so future sessions can recover the policy without relying on prior conversation state.
