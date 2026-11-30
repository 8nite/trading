"""
Exports predictions to markdown files in prediction_memory/ for graphify indexing.
Each market gets its own .md file with wikilinks to related concepts.
"""
import json
import re
import sqlite3
import logging
from pathlib import Path

MEMORY_DIR = Path(__file__).parent.parent / "prediction_memory"
logger = logging.getLogger(__name__)


def _safe_filename(text: str) -> str:
    return re.sub(r"[^a-z0-9_-]", "_", text.lower())[:60]


def export_predictions_to_markdown(db_path: str = "polymarket.db") -> int:
    """Write each market's latest prediction to prediction_memory/<slug>.md.
    Returns number of files written."""
    MEMORY_DIR.mkdir(exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("""
        SELECT p.market_id, p.question, p.probability_yes, p.probability_no,
               p.confidence, p.bull_argument, p.bear_argument, p.reasoning,
               p.key_factors, p.model, p.predicted_at, m.liquidity, m.end_date
        FROM predictions p
        LEFT JOIN markets m ON p.market_id = m.id
        INNER JOIN (
            SELECT market_id, MAX(predicted_at) AS max_ts
            FROM predictions GROUP BY market_id
        ) latest ON p.market_id = latest.market_id AND p.predicted_at = latest.max_ts
        ORDER BY p.predicted_at DESC
    """).fetchall()
    conn.close()

    written = 0
    for row in rows:
        factors = json.loads(row["key_factors"]) if row["key_factors"] else []
        wikilinks = " ".join(f"[[{f}]]" for f in factors)
        slug = _safe_filename(row["question"])
        filename = MEMORY_DIR / f"{slug}.md"

        content = f"""---
market_id: {row["market_id"]}
question: "{row["question"]}"
probability_yes: {row["probability_yes"]}
probability_no: {row["probability_no"]}
confidence: {row["confidence"]}
liquidity: {row["liquidity"] or 0}
end_date: {row["end_date"] or "unknown"}
predicted_at: {row["predicted_at"]}
model: {row["model"]}
tags: [{", ".join(factors[:3])}]
date_modified: {row["predicted_at"][:10]}
---

# {row["question"]}

## Prediction

- **YES probability**: {row["probability_yes"]:.0%}
- **NO probability**: {row["probability_no"]:.0%}
- **Confidence**: {row["confidence"]:.0%}

## Reasoning

{row["reasoning"] or "_No reasoning available._"}

## Key Factors

{wikilinks or "_None identified._"}

## Bull Argument

{row["bull_argument"] or "_Not available._"}

## Bear Argument

{row["bear_argument"] or "_Not available._"}
"""
        filename.write_text(content, encoding="utf-8")
        written += 1

    logger.info(f"Exported {written} predictions to {MEMORY_DIR}")
    return written
