"""Factor Research — Academic paper → factor/strategy discovery pipeline

Borrowed from `LLMQuant/quant-mind` (1.6k★, MIT, NeurIPS 2025 GenAI in
Finance Workshop). Original is a full knowledge-extraction framework with
two-stage architecture (extraction + retrieval) over a semantic knowledge
graph, and an OpenAI Agents SDK workflow.

We vendor only the pure-function parts that fill a real gap in FundManager:
academic research-paper ingestion + LLM-summarized factor extraction.
QuantMind's broader capabilities (knowledge graph, RAG orchestration, agent
SDK) overlap with our existing stack (`signals/fundamentals.py` +
`fundamentals_rag.py` + `signals/agents/llm_router.py`) and are NOT ported.

What this module does:
  1. Fetches recent arXiv q-fin.* papers (free public API, no auth)
  2. Downloads the PDF, extracts text via PyMuPDF
  3. Cleans/normalizes the text (vendored `text_clean.py`)
  4. Calls the LLM router to extract structured `Factor` records:
     - name, signal construction, regime applicability
     - reported Sharpe / alpha (if paper reports it)
     - asset class, decay / lookback
  5. Persists to MongoDB `factor_research` keyed on (arxiv_id)
  6. Optional: chunks + embeds into LanceDB `factor_research` table (bge-m3,
     reuses `fundamentals_rag.py` pattern) for semantic search
  7. Surfaces a per-ticker/context factor list to the debate prompt

What this module does NOT do:
  - No OpenAI Agents SDK (we use our own LLM router)
  - No semantic knowledge graph (LanceDB RAG is enough for v1)
  - No auto-trading — factors are signals/context for the debate, not orders

Constraints honored:
  - Per-arxiv-paper only (no end-of-day market data)
  - Caches aggressively (TTL configurable, default 30d for arxiv papers)
  - Cost-capped via `FACTOR_RESEARCH_LLM_MAX_PER_RUN` (default 8)
  - Graceful failure — never blocks the signal pipeline
  - MIT license preserved in vendored files (see header in each)

Usage:
    from research import refresh_recent_papers, get_factor_research_context

    # Weekly cron (Saturday 10:00 ET)
    refresh_recent_papers(days_back=7, max_papers=20)

    # Per-ticker debate context (sector-style keyword)
    ctx = get_factor_research_context(sector="technology", style="momentum")
    if ctx:
        print(ctx["summary_text"])
"""

from .schema import Factor, PaperCard
from .arxiv_fetcher import (
    search_recent_papers,
    fetch_arxiv_paper,
    extract_arxiv_id,
)
from .pdf_parser import pdf_bytes_to_markdown
from .text_clean import normalize_unicode, collapse_whitespace, dedupe_lines
from .storage import (
    save_factor,
    get_factor,
    list_factors,
    get_factor_research_context,
    FACTOR_RESEARCH_COLLECTION,
)
from .extractor import extract_factor_from_paper, format_factors_for_debate
from .orchestrator import refresh_recent_papers

__all__ = [
    "Factor",
    "PaperCard",
    "search_recent_papers",
    "fetch_arxiv_paper",
    "extract_arxiv_id",
    "pdf_bytes_to_markdown",
    "normalize_unicode",
    "collapse_whitespace",
    "dedupe_lines",
    "save_factor",
    "get_factor",
    "list_factors",
    "get_factor_research_context",
    "FACTOR_RESEARCH_COLLECTION",
    "extract_factor_from_paper",
    "format_factors_for_debate",
    "refresh_recent_papers",
]
