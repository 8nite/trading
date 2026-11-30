---
date_modified: 2026-06-27
tags:
  - git
  - github
  - setup
  - infrastructure
---

# GitHub Repo Setup (2026-06-27)

**Repo**: `8nite/financial-assistance` (private) at `https://github.com/8nite/financial-assistance`

**What was done**:
- Initialized as git repo (branch `main`)
- Created private GitHub repo via API
- Pushed initial commit with full project tree (~6248 files)
- Added `.gitignore` excluding `.env`, `.venv/`, `stockAnalyst/`, `node_modules/`, `logs/`, `__pycache__/`, etc.
- Excluded `algo-trading/.venv/` (410MB) and `hsi/.venv/` due to >100MB `.so` files hitting GitHub's limit

**Lessons**:
- `.venv/` directories contain large native `.so` files (llvmlite, numpy, etc.) that exceed GitHub's 100MB limit — must be in `.gitignore` from the start
- Use `**/.venv/` to catch all virtual envs at any depth
- Always check `find . -type f -size +95M` before pushing to avoid rejection
