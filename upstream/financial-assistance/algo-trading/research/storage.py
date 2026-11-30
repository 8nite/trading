"""Factor Research — MongoDB persistence + per-ticker context

Stores `Factor` records in the `factor_research` MongoDB collection, keyed
on `arxiv_id` (one factor per paper max). Mirrors the persistence pattern
from `signals/fundamentals.py` (TTL-based refresh, idempotent upsert).

The public `get_factor_research_context(sector=, style=)` returns a
token-efficient dict that the debate prompt can inject — same shape as
`_get_fundamentals_context()` so the wiring in `debate.py` is symmetric.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, asdict
from datetime import datetime, timezone, timedelta
from typing import Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from db.log_setup import get_logger
from db.mongo import get_collection
from .extractor import format_factors_for_debate

log = get_logger(__name__)

FACTOR_RESEARCH_ENABLED = os.getenv("FACTOR_RESEARCH_ENABLED", "true").lower() == "true"
FACTOR_RESEARCH_CACHE_TTL_DAYS = int(os.getenv("FACTOR_RESEARCH_CACHE_TTL_DAYS", "30"))
FACTOR_RESEARCH_DEFAULT_DAYS_BACK = int(os.getenv("FACTOR_RESEARCH_DEFAULT_DAYS_BACK", "14"))
FACTOR_RESEARCH_MAX_RESULTS = int(os.getenv("FACTOR_RESEARCH_MAX_RESULTS", "20"))
FACTOR_RESEARCH_CATEGORIES = os.getenv(
    "FACTOR_RESEARCH_CATEGORIES",
    "q-fin.PM,q-fin.ST,q-fin.CP,q-fin.GN,q-fin.MF,q-fin.TR,q-fin.EC",
).split(",")

FACTOR_RESEARCH_COLLECTION = "factor_research"


@dataclass
class FactorRecord:
    """MongoDB-backed factor record (one per arxiv_id)."""
    arxiv_id: str
    name: str
    category: str
    signal_construction: str
    asset_class: str
    universe: str
    reported_sharpe: Optional[float]
    reported_alpha_bps: Optional[float]
    reported_period: Optional[str]
    lookback_days: Optional[int]
    holding_days: Optional[int]
    regime_notes: str
    confidence: float
    decay_months: int
    extracted_at: str

    # Paper-level sidecar
    title: str = ""
    authors: list = None
    primary_category: Optional[str] = None
    published_at: Optional[str] = None
    summary: Optional[str] = None
    methodology: Optional[str] = None
    key_findings: list = None
    limitations: list = None

    def to_dict(self) -> dict:
        return asdict(self)


def _save_factor(factor: dict, paper_card: dict) -> None:
    """Idempotent upsert keyed on arxiv_id."""
    if not factor or not factor.get("arxiv_id"):
        return
    try:
        record = {
            "arxiv_id": factor["arxiv_id"],
            "name": factor.get("name", ""),
            "category": factor.get("category", "other"),
            "signal_construction": factor.get("signal_construction", ""),
            "asset_class": factor.get("asset_class", "other"),
            "universe": factor.get("universe", ""),
            "reported_sharpe": factor.get("reported_sharpe"),
            "reported_alpha_bps": factor.get("reported_alpha_bps"),
            "reported_period": factor.get("reported_period"),
            "lookback_days": factor.get("lookback_days"),
            "holding_days": factor.get("holding_days"),
            "regime_notes": factor.get("regime_notes", ""),
            "confidence": factor.get("confidence", 0.5),
            "decay_months": factor.get("decay_months", 24),
            "extracted_at": factor.get("extracted_at", datetime.now(timezone.utc).isoformat()),
            # paper-level sidecar
            "title": paper_card.get("title", ""),
            "authors": paper_card.get("authors", []),
            "primary_category": paper_card.get("primary_category"),
            "published_at": paper_card.get("published_at"),
            "summary": factor.get("_paper_summary"),
            "methodology": factor.get("_paper_methodology"),
            "key_findings": factor.get("_paper_key_findings", []),
            "limitations": factor.get("_paper_limitations", []),
        }
        get_collection(FACTOR_RESEARCH_COLLECTION).update_one(
            {"arxiv_id": factor["arxiv_id"]},
            {"$set": record},
            upsert=True,
        )
        log.info(f"Saved factor {factor['arxiv_id']}: {factor.get('name', '?')[:60]}")
    except Exception as e:
        log.warning(f"Save factor failed for {factor.get('arxiv_id')}: {e}")


def save_factor(factor: dict, paper_card: dict = None) -> None:
    """Public: persist a Factor + paper_card sidecar to MongoDB.

    Backward-compatible wrapper around _save_factor. If `paper_card` is
    not provided, we store only the factor fields (no paper-level context).
    """
    if paper_card is None:
        paper_card = {}
    _save_factor(factor, paper_card)


def get_factor(arxiv_id: str) -> Optional[dict]:
    """Load a single factor record by arxiv_id."""
    try:
        return get_collection(FACTOR_RESEARCH_COLLECTION).find_one({"arxiv_id": arxiv_id})
    except Exception as e:
        log.debug(f"Load factor failed: {e}")
        return None


def list_factors(
    sector: str = "",
    style: str = "",
    category: str = "",
    days_back: int = 60,
    limit: int = 20,
    min_confidence: float = 0.0,
) -> list[dict]:
    """List factors with optional sector/style/category filtering.

    Args:
        sector: optional sector keyword (matched in universe + summary)
        style: optional style keyword (matched in category + name)
        category: filter by exact category match
        days_back: only factors with extracted_at within last N days
        limit: hard cap on returned records (newest first by extracted_at)
        min_confidence: floor on the LLM-rated confidence

    Returns a list of dicts, newest first.
    """
    try:
        cutoff = datetime.now(timezone.utc) - timedelta(days=days_back)
        query: dict = {"extracted_at": {"$gte": cutoff.isoformat()}}
        if category:
            query["category"] = category
        if min_confidence > 0:
            query["confidence"] = {"$gte": min_confidence}
        cursor = (
            get_collection(FACTOR_RESEARCH_COLLECTION)
            .find(query)
            .sort("extracted_at", -1)
            .limit(limit * 3)  # overfetch; filter below
        )
        out: list[dict] = []
        for doc in cursor:
            doc.pop("_id", None)
            if sector or style:
                haystack = " ".join([
                    doc.get("name", ""),
                    doc.get("signal_construction", ""),
                    doc.get("universe", ""),
                    doc.get("summary", ""),
                    doc.get("methodology", ""),
                ]).lower()
                if sector and sector.lower() not in haystack:
                    continue
                if style and style.lower() not in haystack and doc.get("category") != style.lower():
                    continue
            out.append(doc)
            if len(out) >= limit:
                break
        return out
    except Exception as e:
        log.warning(f"list_factors failed: {e}")
        return []


def _is_fresh(record: dict) -> bool:
    """Check if a cached factor is still within its TTL window."""
    if not record or "extracted_at" not in record:
        return False
    try:
        extracted = datetime.fromisoformat(record["extracted_at"])
        return (datetime.now(timezone.utc) - extracted) < timedelta(days=FACTOR_RESEARCH_CACHE_TTL_DAYS)
    except Exception:
        return False


def get_factor_research_context(
    sector: str = "",
    style: str = "",
    days_back: int = 30,
    max_factors: int = 5,
) -> dict:
    """Get the factor research context for the debate prompt.

    Returns a dict with the same shape as `get_fundamental_context()`:
      - sector, style, fetched_at, has_data (bool), n_factors
      - factors: list of factor dicts
      - summary_text: token-efficient one-liner for debate injection
    """
    if not FACTOR_RESEARCH_ENABLED:
        return {
            "sector": sector, "style": style, "has_data": False,
            "summary_text": "Factor research: disabled", "n_factors": 0, "factors": [],
        }

    factors = list_factors(
        sector=sector, style=style,
        days_back=days_back, limit=max_factors, min_confidence=0.0,
    )
    if not factors:
        return {
            "sector": sector, "style": style,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "has_data": False, "n_factors": 0, "factors": [],
            "summary_text": "Factor research: no recent papers match this setup",
        }

    from .extractor import format_factors_for_debate
    return {
        "sector": sector, "style": style,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "has_data": True, "n_factors": len(factors), "factors": factors,
        "summary_text": format_factors_for_debate(factors, sector=sector, style=style),
    }
