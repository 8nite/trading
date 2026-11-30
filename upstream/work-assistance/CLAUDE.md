# CLAUDE.md

This file provides guidelines for Claude Code (claude.ai/code) when working in this repository.

## Memory & Memorization

When there is important context, rules, or information that needs to be permanently remembered, store it as a Markdown (`.md`) file in the `memory/` directory.

## Cron Jobs

Whenever a cron job is created or modified, immediately update `memory/cron-jobs.md` with:
- Schedule (human-readable, e.g. "every 5 hours", "daily at 9 AM HKT")
- Crontab entry (exact string)
- Script/command path
- What it does and why
- Log file location

Also update `memory/MEMORY.md` index if a new memory file is added.

## Task Tracking

For long or multi-step tasks, maintain a progress table in your responses:

| Step | Description | Progress | Review |
|------|-------------|----------|--------|
| 1    | ...         | ✅ Done / 🔄 In Progress / ⏳ Pending | — |

- **Progress**: Update as each step completes.
- **Review**: Fill in after the task is finalized with a brief outcome or note.
