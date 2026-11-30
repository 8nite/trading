"""Factor Research — orchestrator: fetch → parse → clean → extract → save

Ties together the full pipeline for the weekly cron. Reuses our existing
LLM router (no OpenAI Agents SDK) and existing MongoDB collections (no
LanceDB write path for v1 — RAG is read-only on `factor_research` for now).

Wired into `scripts/cron-factor-research.sh` (Saturday 10:00 ET) and
exposed as `python -m research --refresh` for manual backfills.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from db.log_setup import get_logger
from .arxiv_fetcher import search_recent_papers, fetch_arxiv_paper
from .pdf_parser import pdf_bytes_to_markdown
from .text_clean import clean_pdf_text
from .extractor import extract_factor_from_paper
from .storage import get_factor, save_factor, FACTOR_RESEARCH_CATEGORIES

log = get_logger(__name__)


def _run_async(coro):
    """Run an async coroutine in a fresh event loop (cron-friendly)."""
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            # already inside an event loop (e.g. called from async code)
            return asyncio.run(coro)
        return loop.run_until_complete(coro)
    except RuntimeError:
        # No event loop in this thread — create one
        return asyncio.run(coro)


def refresh_recent_papers(
    days_back: int = 7,
    max_papers: int = 20,
    categories: list[str] = None,
    dry_run: bool = False,
) -> dict:
    """End-to-end refresh: arXiv → PDF → clean → LLM-extract → MongoDB.

    Args:
        days_back: only ingest papers submitted within the last N days
        max_papers: hard cap on the number of papers to process
        categories: arXiv category list (default: q-fin.* broad set)
        dry_run: if True, fetch + parse but skip LLM extraction + save

    Returns a stats dict:
        {papers_seen, papers_fetched, papers_extracted, papers_saved,
         papers_skipped_cached, errors, llm_calls_made, elapsed_s}
    """
    if categories is None:
        categories = FACTOR_RESEARCH_CATEGORIES

    started = time.time()
    stats = {
        "papers_seen": 0,
        "papers_fetched": 0,
        "papers_extracted": 0,
        "papers_saved": 0,
        "papers_skipped_cached": 0,
        "errors": 0,
        "llm_calls_made": 0,
        "elapsed_s": 0.0,
    }
    llm_calls_made = [0]

    log.info(f"Refreshing factor research: days_back={days_back}, max_papers={max_papers}, "
             f"categories={categories}, dry_run={dry_run}")

    # 1. Discover recent papers
    try:
        seen = search_recent_papers(categories, days_back=days_back, max_results=max_papers)
    except Exception as e:
        log.error(f"arXiv search failed: {e}")
        stats["errors"] += 1
        stats["elapsed_s"] = round(time.time() - started, 1)
        return stats
    stats["papers_seen"] = len(seen)
    log.info(f"Found {len(seen)} recent q-fin.* papers")

    for paper_meta in seen:
        arxiv_id = paper_meta.get("arxiv_id", "?")
        try:
            # 2. Skip if already cached and fresh
            cached = get_factor(arxiv_id)
            if cached:
                # Treat any record as "cached" for v1 — TTL is 30d, no
                # re-extraction unless user runs --force
                stats["papers_skipped_cached"] += 1
                log.debug(f"{arxiv_id}: cached, skipping")
                continue

            # 3. Fetch PDF
            try:
                paper = _run_async(fetch_arxiv_paper(arxiv_id))
            except Exception as e:
                log.warning(f"PDF fetch failed for {arxiv_id}: {e}")
                stats["errors"] += 1
                continue
            stats["papers_fetched"] += 1

            # 4. Parse PDF
            try:
                text = pdf_bytes_to_markdown(paper.get("pdf_bytes", b""))
            except Exception as e:
                log.warning(f"PDF parse failed for {arxiv_id}: {e}")
                stats["errors"] += 1
                continue

            # 5. Clean
            cleaned = clean_pdf_text(text)

            # 6. Build paper_card dict (what extractor + storage expect)
            paper_card = {
                "arxiv_id": arxiv_id,
                "title": paper.get("title") or paper_meta.get("title", ""),
                "authors": paper.get("authors") or paper_meta.get("authors", []),
                "abstract": paper.get("abstract") or paper_meta.get("abstract", ""),
                "primary_category": paper.get("primary_category") or paper_meta.get("primary_category"),
                "published_at": paper.get("published_at") or paper_meta.get("published_at"),
                "categories": paper.get("categories") or paper_meta.get("categories", []),
                "raw_text": cleaned,
                "raw_text_chars": len(cleaned),
            }

            if dry_run:
                log.info(f"[dry-run] {arxiv_id}: parsed {len(cleaned)} chars; would extract")
                continue

            # 7. LLM extract
            factor = extract_factor_from_paper(paper_card, llm_calls_made=llm_calls_made)
            if not factor:
                log.warning(f"Extraction returned no factor for {arxiv_id}")
                stats["errors"] += 1
                continue
            stats["papers_extracted"] += 1

            # 8. Persist
            save_factor(factor, paper_card=paper_card)
            stats["papers_saved"] += 1

        except Exception as e:
            log.warning(f"Unexpected error for {arxiv_id}: {e}")
            stats["errors"] += 1
            continue

    stats["llm_calls_made"] = llm_calls_made[0]
    stats["elapsed_s"] = round(time.time() - started, 1)
    log.info(
        f"Factor research refresh complete: seen={stats['papers_seen']}, "
        f"fetched={stats['papers_fetched']}, extracted={stats['papers_extracted']}, "
        f"saved={stats['papers_saved']}, cached_skip={stats['papers_skipped_cached']}, "
        f"errors={stats['errors']}, llm_calls={stats['llm_calls_made']}, "
        f"elapsed={stats['elapsed_s']}s"
    )
    return stats
