# Antigravity Rules & Integration

This document defines how the Antigravity agent integrates with the existing Claude configurations in this repository.

## Adherence to CLAUDE.md

- **Progress Tracking**: Every major task update MUST include a progress table.
- **Command Safety**: strictly one terminal command at a time. Never use `&&` or `&`.

## Agent Personas

When performing specific types of tasks, Antigravity follows the workflows defined in `.claude/agents/`:

### 1. Notion Knowledge Agent (`notion-knowledge-agent.md`)
Used for context retrieval and documentation.
- **Workflow**: Search Notion -> Summarize -> Execute -> Document.
- **Memory**: Writes to `.claude/agent-memory/notion-knowledge-agent/`.

### 2. Technical Researcher (`technical-researcher.md`)
Used for technical challenges and tool evolution.
- **Workflow**: Internal Search -> External Research (Reddit/Quora) -> Comparison Table -> Ranked Top 3.
- **Memory**: Writes to `.claude/agent-memory/technical-researcher/`.

## Memory Management

- **Permanent Context**: Stored in `memory/` as Markdown files.
- **Agent specific context**: Stored in `.claude/agent-memory/`.
- **Format**: Use frontmatter (name, description, type) as defined in the agent files.
