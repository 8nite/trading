"""ArXiv fetcher — paper metadata + PDF download

Vendored from `LLMQuant/quant-mind/quantmind/preprocess/fetch/arxiv.py` (MIT).
Original is async (asyncio.to_thread + httpx) for use with their paper_flow
async pipeline. We keep the same async signature for forward-compat but
expose a sync `search_recent_papers()` for cron use.

MIT License preserved — original copyright (c) LLMQuant contributors.
Source: https://github.com/LLMQuant/quant-mind (master, 2026-06-28)

Deviations from upstream:
  - Drop `quantmind.preprocess.fetch.http` import for the User-Agent string;
    define our own in line with the rest of the system.
  - Add `search_recent_papers()` convenience wrapper using arxiv.Search
    with `submittedDate` filter (the upstream `fetch_arxiv` only resolves
    a single known id; we want a feed of new q-fin.* papers).
  - Sync entry point `fetch_arxiv_paper_sync()` for the cron path —
    asyncio.to_thread wrapping is preserved inside the async variant
    so tests can use either.
"""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

import arxiv
import httpx

_NEW_ID_PATTERN = re.compile(r"\d{4}\.\d{4,5}(?:v\d+)?")
_LEGACY_ID_PATTERN = re.compile(r"[a-z\-]+(?:\.[A-Z]{2})?/\d{7}(?:v\d+)?")

DEFAULT_USER_AGENT = (
    "FundManager-research/1.0 "
    "(+https://github.com/anomalyco/opencode) "
    "research.arxiv_fetcher"
)


class ArxivIdParseError(ValueError):
    """Raised when an arXiv id/URL cannot be parsed."""


def extract_arxiv_id(id_or_url: str) -> str:
    """Pull the canonical arXiv id from a raw user input.

    Accepts: 2401.12345, 2401.12345v3, arXiv:2401.12345, full abs/pdf URL,
    or legacy cs.AI/0102001 form.

    Raises:
        ArxivIdParseError: If no recognizable arXiv id can be extracted.
    """
    candidate = id_or_url.strip()
    for prefix in ("arXiv:", "arxiv:"):
        if candidate.startswith(prefix):
            candidate = candidate[len(prefix):]
    match = _NEW_ID_PATTERN.search(candidate) or _LEGACY_ID_PATTERN.search(candidate)
    if match is None:
        raise ArxivIdParseError(f"could not parse arXiv id from input: {id_or_url!r}")
    return match.group(0)


def _to_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _arxiv_metadata_sync(arxiv_id: str) -> arxiv.Result:
    """Sync metadata fetch via the `arxiv` lib (vendored pattern)."""
    client = arxiv.Client()
    search = arxiv.Search(id_list=[arxiv_id])
    results = list(client.results(search))
    if not results:
        raise LookupError(f"arXiv id not found: {arxiv_id!r}")
    return results[0]


def _arxiv_search_sync(
    query: str,
    max_results: int,
    sort_by: arxiv.SortCriterion = arxiv.SortCriterion.SubmittedDate,
) -> list[arxiv.Result]:
    """Sync list-search via the `arxiv` lib."""
    client = arxiv.Client(page_size=max_results, delay_seconds=3.0, num_retries=3)
    search = arxiv.Search(
        query=query,
        max_results=max_results,
        sort_by=sort_by,
        sort_order=arxiv.SortOrder.Descending,
    )
    return list(client.results(search))


def search_recent_papers(
    categories: list[str],
    days_back: int = 7,
    max_results: int = 20,
) -> list[dict]:
    """Search arXiv for recent papers in the given q-fin.* categories.

    Sync (cron-friendly). Returns a list of dicts:
        [{arxiv_id, title, authors, abstract, published_at, primary_category, categories, pdf_url}]

    Args:
        categories: arXiv category prefixes, e.g. ["q-fin.PM", "q-fin.ST", "q-fin.CP"]
        days_back: filter to papers submitted within the last N days (default 7)
        max_results: hard cap on returned papers (default 20)

    Uses the arxiv API's category filter syntax: `cat:q-fin.PM OR cat:q-fin.ST`.
    """
    if not categories:
        return []
    cat_query = " OR ".join(f"cat:{c}" for c in categories)
    try:
        results = _arxiv_search_sync(cat_query, max_results=max_results * 3)  # overfetch; filter by date below
    except Exception as e:
        from db.log_setup import get_logger
        log = get_logger(__name__)
        log.warning(f"arXiv search failed for {categories}: {e}")
        return []

    cutoff = datetime.now(timezone.utc) - timedelta(days=days_back)
    out: list[dict] = []
    for r in results:
        published = _to_utc(r.published)
        if published is None or published < cutoff:
            continue
        out.append({
            "arxiv_id": r.entry_id.rsplit("/", 1)[-1],  # arxiv lib includes 'abs/' prefix; strip
            "title": (r.title or "").strip().replace("\n", " "),
            "authors": [str(a) for a in (r.authors or [])],
            "abstract": (r.summary or "").strip().replace("\n", " "),
            "published_at": published.isoformat() if published else None,
            "primary_category": r.primary_category,
            "categories": [str(c) for c in (r.categories or [])],
            "pdf_url": r.pdf_url,
        })
        if len(out) >= max_results:
            break
    return out


def _fetch_pdf_bytes_sync(pdf_url: str) -> bytes:
    """Sync PDF download (httpx sync used inside asyncio.to_thread)."""
    headers = {"User-Agent": DEFAULT_USER_AGENT}
    with httpx.Client(timeout=60.0, follow_redirects=True) as client:
        resp = client.get(pdf_url, headers=headers)
        resp.raise_for_status()
        return resp.content


async def fetch_arxiv_paper(id_or_url: str) -> dict:
    """Fetch arXiv metadata + PDF bytes for a single paper (async).

    Returns:
        dict with keys: arxiv_id, title, authors, abstract, published_at,
        primary_category, categories, pdf_url, pdf_bytes (bytes)

    Raises:
        ArxivIdParseError: If the id cannot be parsed.
        LookupError: If arXiv has no record for the parsed id.
        httpx.HTTPError: On PDF download failure.
    """
    arxiv_id = extract_arxiv_id(id_or_url)
    result = await asyncio.to_thread(_arxiv_metadata_sync, arxiv_id)
    pdf_url = result.pdf_url
    if not pdf_url:
        raise LookupError(f"arxiv result has no pdf_url for {arxiv_id!r}")
    pdf_bytes = await asyncio.to_thread(_fetch_pdf_bytes_sync, pdf_url)
    published = _to_utc(result.published)
    return {
        "arxiv_id": arxiv_id,
        "title": (result.title or "").strip().replace("\n", " "),
        "authors": [str(a) for a in (result.authors or [])],
        "abstract": (result.summary or "").strip().replace("\n", " "),
        "published_at": published.isoformat() if published else None,
        "primary_category": result.primary_category,
        "categories": [str(c) for c in (result.categories or [])],
        "pdf_url": pdf_url,
        "pdf_bytes": pdf_bytes,
    }
