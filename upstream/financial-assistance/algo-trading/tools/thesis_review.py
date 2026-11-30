#!/usr/bin/env python3
"""Quarterly thesis review orchestrator (AI Berkshire port).

For each thesis file in memory/trading-journal/thesis/{TICKER}.md:
  1. Read the thesis content
  2. (Optional) Re-score hypotheses via DeepSeek V4 Pro max variant
  3. Compute health = 10 − (⚫×3) − (🔴×2) − (🟡×1) − (red_line×5)
  4. Update the thesis file's Health Score block
  5. Emit SELL/TRIM signals for any health ≤ 4 to
     memory/market-signals/thesis_review_signals.json

Run on cron (Fridays 18:00 ET) to align with the weekly review.

Cost controls:
  - THESIS_REVIEW_USE_LLM=false (default) — fast rule-based scoring
    (counts TBD fields as 🔴, perfect as 🟢). Safe for daily cron.
  - THESIS_REVIEW_USE_LLM=true — uses DeepSeek V4 Pro max variant for
    richer scoring. ~60s per holding. Cap with THESIS_REVIEW_LLM_MAX.
"""
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path("/home/herbert/financial-assistance")
THESIS_DIR = ROOT / "memory" / "trading-journal" / "thesis"
SIGNALS_OUT = ROOT / "memory" / "market-signals" / "thesis_review_signals.json"
THESIS_DIR.mkdir(parents=True, exist_ok=True)
SIGNALS_OUT.parent.mkdir(parents=True, exist_ok=True)

# Health formula
HEALTH_FLOOR = 1
HEALTH_BASE = 10
WEIGHT_BROKEN = 3      # ⚫
WEIGHT_FALSIFIED = 2   # 🔴
WEIGHT_WEAKENING = 1   # 🟡
WEIGHT_RED_LINE = 5

USE_LLM = os.getenv("THESIS_REVIEW_USE_LLM", "false").lower() == "true"
LLM_MAX = int(os.getenv("THESIS_REVIEW_LLM_MAX", "10"))  # cap LLM calls per run


def compute_health(counts: dict, red_line_breaches: int = 0) -> int:
    """Compute health score from hypothesis status counts."""
    raw = (
        HEALTH_BASE
        - (counts.get("broken", 0) * WEIGHT_BROKEN)
        - (counts.get("falsified", 0) * WEIGHT_FALSIFIED)
        - (counts.get("weakening", 0) * WEIGHT_WEAKENING)
        - (red_line_breaches * WEIGHT_RED_LINE)
    )
    return max(HEALTH_FLOOR, raw)


def health_to_action(health: int) -> str:
    """Map health score to action."""
    if health >= 9:
        return "ADD"
    if health >= 7:
        return "HOLD"
    if health >= 5:
        return "HOLD_VIGILANCE"
    if health >= 3:
        return "TRIM_50"
    return "SELL"


def rule_based_score(content: str) -> dict:
    """Cheap rule-based scoring: TBD fields = falsified, complete = holding.

    Heuristic: count `- [ ]` checkboxes (TBD = falsified) vs filled
    checkboxes (holding). Red line breaches are unknown without LLM.
    """
    # Count TBD checkboxes (unchecked = falsified)
    tbd_pattern = re.compile(r"^\s*-\s*\[\s*\]", re.MULTILINE)
    tbd_count = len(tbd_pattern.findall(content))

    # Count filled checkboxes
    done_pattern = re.compile(r"^\s*-\s*\[x\]", re.MULTILINE)
    done_count = len(done_pattern.findall(content))

    # If red line section has any explicit breaches
    red_line_breaches = 0

    return {
        "falsified": tbd_count,  # unchecked = falsified (not yet validated)
        "broken": 0,             # unknown
        "weakening": 0,          # unknown
        "holding": done_count,
        "red_line_breaches": red_line_breaches,
        "method": "rule-based",
    }


def llm_score(ticker: str, content: str) -> dict:
    """Score hypotheses using DeepSeek V4 Pro max variant via opencode CLI.

    Returns counts dict. Falls back to rule-based on any failure.
    """
    prompt = f"""You are scoring a stock investment thesis for {ticker}.

Below is the thesis file. Score each hypothesis checkbox as one of:
  - HOLDING (🟢): hypothesis is still on track
  - WEAKENING (🟡): some evidence against, but not falsified
  - FALSIFIED (🔴): the specific date/number claim has been broken
  - BROKEN (⚫): the underlying thesis is no longer credible

Also count any explicit RED LINE breaches (events that should force a sell
regardless of price).

Count TBD / unfilled entries as FALSIFIED.

Respond with ONLY this JSON exactly (no markdown, no preamble):
{{
  "ticker": "{ticker}",
  "broken": <int>,
  "falsified": <int>,
  "weakening": <int>,
  "holding": <int>,
  "red_line_breaches": <int>,
  "one_line_summary": "<one sentence overall verdict>"
}}

Thesis file content:
```
{content[:6000]}
```
"""
    try:
        result = subprocess.run(
            [
                "/home/herbert/.local/bin/opencode", "run",
                "--dangerously-skip-permissions",
                # ponytail: opencode v2 removed --variant; fold into model spec
                "--model", "opencode-go/deepseek-v4-flash#max",
                prompt,
            ],
            capture_output=True, text=True, timeout=120,
            env={**os.environ, "NO_COLOR": "1", "TERM": "dumb"},
        )
        output = result.stdout.strip()
        # Strip ANSI
        output = re.sub(r'\x1b\[[0-9;]*m', '', output)
        # Strip model header
        output = re.sub(r'^>\s*[^.]+·\s*\S+\s*$', '', output, flags=re.MULTILINE).strip()
        # Extract JSON
        m = re.search(r'\{[^{}]*"ticker"[^{}]*\}', output, re.DOTALL)
        if m:
            data = json.loads(m.group(0))
            data["method"] = "llm"
            return data
    except Exception as e:
        print(f"  LLM scoring failed for {ticker}: {e}")
    # Fallback
    return rule_based_score(content)


def update_thesis_file(path: Path, counts: dict, health: int, action: str) -> None:
    """Update the Health Score block in a thesis file."""
    content = path.read_text()
    new_block = f"""## Health Score (Phase 5.5) — last reviewed {datetime.now(timezone.utc).strftime("%Y-%m-%d")}

```
health = 10 − (⚫×3) − (🔴×2) − (🟡×1) − (red_line×5)
method = {counts.get('method','unknown')}
```

| Status | Count |
|---|---|
| ⚫ (broken) | {counts.get('broken', 0)} |
| 🔴 (falsified) | {counts.get('falsified', 0)} |
| 🟡 (weakening) | {counts.get('weakening', 0)} |
| 🟢 (holding) | {counts.get('holding', 0)} |
| Red line breaches | {counts.get('red_line_breaches', 0)} |
| **Health** | **{health}** → **{action}** |

**Health → Action:**
- 9-10: Add
- 7-8: Hold
- 5-6: Hold with vigilance
- 3-4: Trim 50%
- 1-2: Sell
"""
    # Replace existing block if present
    pattern = re.compile(
        r"## Health Score \(Phase 5\.5\).*?(?=\n## |\Z)",
        re.DOTALL,
    )
    if pattern.search(content):
        content = pattern.sub(new_block.rstrip() + "\n\n", content)
    else:
        content = content.rstrip() + "\n\n" + new_block

    path.write_text(content)


def is_backfilled_grace(path: Path, grace_days: int = 30) -> bool:
    """Backfilled thesis files get a grace period before sell-overlay triggers.

    Reads the frontmatter `date` field (when backfill was written) and returns
    True if still within the grace window. During grace, SELL signals are
    suppressed but health scoring still runs.
    """
    try:
        content = path.read_text()
        m = re.search(r"^date:\s*(\d{4}-\d{2}-\d{2})", content, re.MULTILINE)
        if not m:
            return False  # no date = treat as normal (not backfilled)
        # Check status: backfilled
        if "status: backfilled" not in content:
            return False
        file_date = datetime.strptime(m.group(1), "%Y-%m-%d").replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - file_date).days
        return age < grace_days
    except Exception:
        return False


def main():
    print("=" * 60)
    print("Thesis Review (AI Berkshire port)")
    print(f"  LLM scoring: {USE_LLM} (max {LLM_MAX} calls)")
    print(f"  Thesis dir:  {THESIS_DIR}")
    print(f"  Signals out: {SIGNALS_OUT}")
    print("=" * 60)

    thesis_files = sorted(THESIS_DIR.glob("*.md"))
    print(f"  Found {len(thesis_files)} thesis files")

    signals = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "method": "llm" if USE_LLM else "rule-based",
        "signals": {},  # ticker -> {action, health, ...}
    }

    llm_calls = 0
    for path in thesis_files:
        ticker = path.stem
        content = path.read_text()

        if USE_LLM and llm_calls < LLM_MAX:
            counts = llm_score(ticker, content)
            llm_calls += 1
        else:
            counts = rule_based_score(content)

        health = compute_health(counts, counts.get("red_line_breaches", 0))
        action = health_to_action(health)

        print(f"  {ticker:6} health={health:>2} action={action:<18} method={counts.get('method','?')}")

        update_thesis_file(path, counts, health, action)

        # Emit sell signal for health ≤ 4, unless still in backfill grace period
        grace = is_backfilled_grace(path)
        if health <= 4 and not grace:
            signals["signals"][ticker] = {
                "action": action,
                "health": health,
                "counts": counts,
                "trigger": "thesis_review",
                "ts": datetime.now(timezone.utc).isoformat(),
            }
        elif grace:
            print(f"    (suppressed — backfill grace period)")

    SIGNALS_OUT.write_text(json.dumps(signals, indent=2))
    print()
    print(f"Signals written: {len(signals['signals'])} tickers with health ≤ 4")
    print(f"Output: {SIGNALS_OUT.relative_to(ROOT)}")
    print("=" * 60)


if __name__ == "__main__":
    main()
