"""Factor Research — Pydantic schemas

Borrowed from `LLMQuant/quant-mind/quantmind/knowledge/paper.py` (MIT).
The original defines `Paper` (TreeKnowledge) and `PaperKnowledgeCard`
(FlattenKnowledge) — full hierarchical + flat-card knowledge types with
UUID linkage.

We simplify for FundManager's needs:
  - `Factor` is the atomic flat card (one factor per paper, max).
  - `PaperCard` is the paper-level summary card (one per arxiv_id).

A `Factor` is what feeds the debate; a `PaperCard` is the citation anchor.
Tree-based "section navigation" is intentionally skipped — papers are
slow-moving, we summarize once, and the LLM extraction is the bottleneck.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class PaperCard(BaseModel):
    """A distilled summary card of a research paper (one per arxiv_id)."""

    model_config = ConfigDict(extra="forbid")

    item_type: Literal["paper_card"] = "paper_card"

    arxiv_id: str                                   # e.g. "2501.12345"
    title: str
    authors: list[str] = Field(default_factory=list)
    abstract: str = ""
    published_at: Optional[str] = None              # ISO 8601
    primary_category: Optional[str] = None          # e.g. "q-fin.PM"
    categories: list[str] = Field(default_factory=list)
    source_url: Optional[str] = None                # canonical arxiv abs url

    # Extracted text fields
    raw_text: str = ""                              # cleaned PDF text
    raw_text_chars: int = 0                         # pre-truncation length

    # LLM-extracted fields (None until extractor runs)
    summary: Optional[str] = None
    methodology: Optional[str] = None
    key_findings: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    asset_classes: list[str] = Field(default_factory=list)

    # Metadata
    fetched_at: Optional[str] = None                # ISO 8601 (UTC)
    extracted_at: Optional[str] = None              # ISO 8601 (UTC) — when LLM ran
    extraction_status: Literal["pending", "ok", "failed", "skipped"] = "pending"
    extraction_error: Optional[str] = None


class Factor(BaseModel):
    """A single extracted factor/strategy from a research paper.

    One paper can produce at most one Factor here. The factor name + signal
    construction are what feed the debate. Limitations and regime notes
    tell the LLM when NOT to apply it.
    """

    model_config = ConfigDict(extra="forbid")

    item_type: Literal["factor"] = "factor"

    arxiv_id: str                                   # FK to PaperCard.arxiv_id
    name: str                                       # e.g. "Cross-sectional momentum (12-1)"
    category: Literal[
        "momentum",        # price/trend momentum
        "value",           # fundamental valuation
        "quality",         # profitability / balance sheet
        "volatility",      # realized / implied vol
        "carry",           # term structure / roll-down
        "liquidity",       # volume / bid-ask / float
        "growth",          # earnings / sales growth
        "macro",           # cross-asset / regime
        "sentiment",       # news / insider / social
        "other",
    ] = "other"

    # Signal construction (one-line, ≤200 chars)
    signal_construction: str

    # Asset class + universe
    asset_class: Literal["equity_us", "equity_global", "fx", "rates", "credit", "commodity", "multi", "other"] = "equity_us"
    universe: str = ""                              # e.g. "Russell 1000", "S&P 500"

    # Reported performance (None if paper doesn't report)
    reported_sharpe: Optional[float] = None
    reported_alpha_bps: Optional[float] = None
    reported_period: Optional[str] = None           # e.g. "1990-2020"
    lookback_days: Optional[int] = None
    holding_days: Optional[int] = None

    # Regime applicability
    regime_notes: str = ""                          # e.g. "Strong in low-vol regimes; degrades in 2008-style stress"

    # Confidence + freshness
    confidence: float = 0.5                         # 0.0 - 1.0; LLM self-rated
    decay_months: int = 24                          # estimated half-life

    # Audit
    extracted_at: Optional[str] = None              # ISO 8601 (UTC)
    extraction_model: Optional[str] = None          # which LLM extracted it
