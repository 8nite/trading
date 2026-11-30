"""Fundamental RAG — Vector search over 10-K/10-Q/8-K text

Phase 1b of the ValueCell DeepResearch port. Builds on `signals/fundamentals.py`:

  - `fundamentals.py` does fetch + LLM-summarize. Summaries are short.
  - This file (`fundamentals_rag.py`) does full-text vector search over
    the raw filing markdown. Used when Buffett/Graham/Renaissance want
    to drill into a specific question ("what does the 10-K say about
    the moat in the Services segment?") rather than a pre-baked summary.

Architecture (mirrors ValueCell's `agents/research_agent/knowledge.py`):

  - LanceDB vector store at `algo-trading/.lancedb/fundamentals/`
  - Embeddings: SiliconFlow BAAI/bge-m3 (1024-dim, ~$0.01/M tokens)
  - Chunking: section-aware (Business / Risk Factors / MD&A / Financials)
    with a soft cap on chars per chunk (~2000 chars, ~500 tokens)
  - Metadata: {ticker, form_type, period_of_report, section, filing_date}
  - Fault-tolerant lazy degradation: if LanceDB/embeddings unavailable,
    the module returns None and `signals.fundamentals` falls back to the
    Phase 1a direct summary.

When FUNDAMENTALS_RAG_ENABLED=false (the default for now), this module
no-ops; `signals.fundamentals` never calls into it.

Usage:
    from signals.fundamentals_rag import ingest_filing, query_fundamentals

    ingest_filing("AAPL", markdown_text, form_type="10-K",
                  period_of_report="2024-09-28", filing_date="2024-11-01")

    results = query_fundamentals("AAPL", "competitive moat in Services",
                                  top_k=5)
    for r in results:
        print(r["section"], r["score"], r["text"][:200])
"""

from __future__ import annotations

import os
import sys
import re
import time
import json
import logging
from dataclasses import dataclass
from typing import Optional

from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from db.log_setup import get_logger

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"), override=True)

log = get_logger(__name__)

# ── Config ────────────────────────────────────────────────────────────
FUNDAMENTALS_RAG_ENABLED = os.getenv("FUNDAMENTALS_RAG_ENABLED", "false").lower() == "true"
LANCEDB_PATH = os.getenv("LANCEDB_PATH", os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".lancedb", "fundamentals"
))
EMBEDDING_TABLE_NAME = "filings"

SILICONFLOW_API_KEY = os.getenv("SILICONFLOW_API_KEY", "").strip()
SILICONFLOW_BASE_URL = os.getenv("SILICONFLOW_BASE_URL", "https://api.siliconflow.cn/v1").rstrip("/")
EMBEDDING_MODEL = os.getenv("SILICONFLOW_EMBEDDING_MODEL", "BAAI/bge-m3")
EMBEDDING_DIM = 1024  # bge-m3 native dim

CHUNK_MAX_CHARS = int(os.getenv("RAG_CHUNK_MAX_CHARS", "2000"))
CHUNK_OVERLAP_CHARS = int(os.getenv("RAG_CHUNK_OVERLAP_CHARS", "200"))
EMBED_TIMEOUT = int(os.getenv("RAG_EMBED_TIMEOUT", "30"))


# ── Lazy imports ──────────────────────────────────────────────────────
# LanceDB is heavy. We only import it when actually needed (RAG enabled).
_db = None
_table = None


def _get_db():
    """Lazy-init LanceDB connection. Returns None on failure."""
    global _db
    if not FUNDAMENTALS_RAG_ENABLED:
        return None
    if _db is not None:
        return _db
    try:
        import lancedb
        os.makedirs(LANCEDB_PATH, exist_ok=True)
        _db = lancedb.connect(LANCEDB_PATH)
        log.info(f"LanceDB connected at {LANCEDB_PATH}")
        return _db
    except Exception as e:
        log.warning(f"LanceDB init failed (RAG disabled): {e}")
        return None


def _get_table():
    """Lazy-init the filings table. Returns None on failure."""
    global _table
    if not FUNDAMENTALS_RAG_ENABLED:
        return None
    db = _get_db()
    if db is None:
        return None
    try:
        if EMBEDDING_TABLE_NAME in db.table_names():
            _table = db.open_table(EMBEDDING_TABLE_NAME)
        else:
            # First time — create empty table with the expected schema
            import pyarrow as pa
            schema = pa.schema([
                ("id", pa.string()),
                ("ticker", pa.string()),
                ("form_type", pa.string()),
                ("period_of_report", pa.string()),
                ("filing_date", pa.string()),
                ("section", pa.string()),
                ("text", pa.string()),
                ("vector", pa.list_(pa.float32(), EMBEDDING_DIM)),
            ])
            _table = db.create_table(EMBEDDING_TABLE_NAME, schema=schema, mode="create")
            log.info(f"Created LanceDB table {EMBEDDING_TABLE_NAME}")
        return _table
    except Exception as e:
        log.warning(f"LanceDB table init failed: {e}")
        return None


# ── Embedding client ──────────────────────────────────────────────────


def _embed_texts(texts: list[str]) -> Optional[list[list[float]]]:
    """Call SiliconFlow embeddings API for a batch of texts.

    Returns a list of vectors (each length EMBEDDING_DIM) or None on failure.
    The bge-m3 model supports batch embedding.
    """
    if not SILICONFLOW_API_KEY:
        return None
    try:
        import requests
        headers = {
            "Authorization": f"Bearer {SILICONFLOW_API_KEY}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": EMBEDDING_MODEL,
            "input": texts,
            "encoding_format": "float",
        }
        resp = requests.post(
            f"{SILICONFLOW_BASE_URL}/embeddings",
            headers=headers,
            json=payload,
            timeout=EMBED_TIMEOUT,
        )
        resp.raise_for_status()
        data = resp.json()
        return [item["embedding"] for item in data.get("data", [])]
    except Exception as e:
        log.warning(f"Embedding call failed: {e}")
        return None


# ── Chunking ──────────────────────────────────────────────────────────


_SECTION_HEADERS = [
    ("business",     r"(?im)^#+\s*(?:item\s*1\.?\s*)?business\b"),
    ("risk_factors", r"(?im)^#+\s*item\s*1a\.?\s*risk\s*factors"),
    ("mda",          r"(?im)^#+\s*item\s*7\.?\s*(?:management|md&a)"),
    ("financials",   r"(?im)^#+\s*item\s*8\.?\s*financial"),
]


def _chunk_markdown(markdown: str, form_type: str = "10-K") -> list[dict]:
    """Split a filing into section-anchored chunks.

    Returns list of {section, text} where text is ≤ CHUNK_MAX_CHARS.
    For very long sections, splits with overlap (CHUNK_OVERLAP_CHARS).
    For 8-K (short), returns one chunk with the full text.
    """
    if not markdown:
        return []
    if form_type == "8-K" or len(markdown) < CHUNK_MAX_CHARS:
        return [{"section": "full", "text": markdown[:CHUNK_MAX_CHARS * 2]}]

    # Find section boundaries
    lines = markdown.split("\n")
    boundaries: list[tuple[int, str]] = []  # (line_idx, section_name)
    for i, line in enumerate(lines):
        for name, pat in _SECTION_HEADERS:
            if re.search(pat, line):
                boundaries.append((i, name))
                break

    if not boundaries:
        # Fallback: greedy chunks
        chunks = []
        for i in range(0, len(markdown), CHUNK_MAX_CHARS - CHUNK_OVERLAP_CHARS):
            chunks.append({"section": "head", "text": markdown[i:i + CHUNK_MAX_CHARS]})
        return chunks

    # Extract each section
    chunks = []
    for idx, (start, name) in enumerate(boundaries):
        end = boundaries[idx + 1][0] if idx + 1 < len(boundaries) else len(lines)
        section_text = "\n".join(lines[start:end]).strip()
        if not section_text:
            continue
        # Split into overlapping chunks
        if len(section_text) <= CHUNK_MAX_CHARS:
            chunks.append({"section": name, "text": section_text})
        else:
            for i in range(0, len(section_text), CHUNK_MAX_CHARS - CHUNK_OVERLAP_CHARS):
                chunk_text = section_text[i:i + CHUNK_MAX_CHARS]
                if len(chunk_text) > 50:  # skip trivially small
                    chunks.append({"section": name, "text": chunk_text})
    return chunks


# ── Public API ────────────────────────────────────────────────────────


def ingest_filing(
    ticker: str,
    markdown: str,
    form_type: str = "10-K",
    period_of_report: str = "unknown",
    filing_date: str = "unknown",
) -> bool:
    """Embed a filing's chunks and write them to LanceDB.

    Idempotent on (ticker, form_type, period_of_report): re-ingesting
    the same filing overwrites the existing chunks (we delete by id first).

    Returns True on success, False on any failure (logged but non-fatal).
    """
    if not FUNDAMENTALS_RAG_ENABLED:
        return False
    table = _get_table()
    if table is None:
        return False

    chunks = _chunk_markdown(markdown, form_type=form_type)
    if not chunks:
        log.debug(f"No chunks extracted for {ticker} {form_type}")
        return False

    texts = [c["text"] for c in chunks]
    vectors = _embed_texts(texts)
    if not vectors or len(vectors) != len(chunks):
        log.warning(f"Embedding count mismatch for {ticker} {form_type}: "
                    f"got {len(vectors) if vectors else 0} vectors for {len(chunks)} chunks")
        return False

    # Build rows
    rows = []
    for i, (chunk, vector) in enumerate(zip(chunks, vectors)):
        chunk_id = f"{ticker}_{form_type}_{period_of_report}_{chunk['section']}_{i}"
        rows.append({
            "id": chunk_id,
            "ticker": ticker,
            "form_type": form_type,
            "period_of_report": period_of_report,
            "filing_date": filing_date,
            "section": chunk["section"],
            "text": chunk["text"],
            "vector": vector,
        })

    # Delete existing chunks for this filing (idempotent re-ingest)
    try:
        existing_ids = [
            r["id"] for r in table.to_pandas().query(
                "ticker == @ticker and form_type == @form_type and period_of_report == @period_of_report"
            )["id"].tolist()
        ]
        if existing_ids:
            table.delete(f"id in {json.dumps(existing_ids)}")
    except Exception as e:
        log.debug(f"Pre-delete check failed (non-fatal): {e}")

    # Add new chunks
    try:
        table.add(rows)
        log.info(f"Ingested {len(rows)} chunks for {ticker} {form_type} {period_of_report}")
        return True
    except Exception as e:
        log.warning(f"LanceDB add failed for {ticker} {form_type}: {e}")
        return False


def query_fundamentals(
    ticker: str,
    question: str,
    top_k: int = 5,
    form_type: Optional[str] = None,
) -> list[dict]:
    """Vector-search a ticker's filing chunks for a question.

    Returns a list of {text, section, score, filing_date} dicts sorted
    by relevance, or [] on failure / RAG disabled.
    """
    if not FUNDAMENTALS_RAG_ENABLED:
        return []
    table = _get_table()
    if table is None:
        return []

    question_vec = _embed_texts([question])
    if not question_vec:
        return []

    try:
        # LanceDB vector search
        search = table.search(question_vec[0]).limit(top_k)
        if ticker:
            search = search.where(f"ticker = '{ticker}'")
        if form_type:
            search = search.where(f"form_type = '{form_type}'")
        results = search.to_list()
        return [
            {
                "text": r.get("text", ""),
                "section": r.get("section", ""),
                "form_type": r.get("form_type", ""),
                "filing_date": r.get("filing_date", ""),
                "score": float(r.get("_distance", 0.0)),
            }
            for r in results
        ]
    except Exception as e:
        log.warning(f"Vector search failed for {ticker}: {e}")
        return []


# ── CLI ───────────────────────────────────────────────────────────────


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Fundamental RAG (vector search over SEC filings)")
    parser.add_argument("--query", help="Query a single ticker for a question")
    parser.add_argument("--ticker", help="Ticker for --query")
    parser.add_argument("--ingest-ticker", help="Ingest a ticker's filings into LanceDB")
    parser.add_argument("--top-k", type=int, default=5, help="Top K results for --query")
    parser.add_argument("--status", action="store_true", help="Print RAG status (enabled, table row count)")
    args = parser.parse_args()

    print(f"RAG enabled: {FUNDAMENTALS_RAG_ENABLED}")
    print(f"LanceDB path: {LANCEDB_PATH}")
    print(f"Embedding model: {EMBEDDING_MODEL}")

    if args.status:
        table = _get_table()
        if table:
            try:
                count = table.count_rows()
                print(f"Table rows: {count}")
            except Exception as e:
                print(f"count_rows failed: {e}")
        else:
            print("Table not initialized (RAG disabled or init failed)")

    if args.ingest_ticker:
        from signals.fundamentals import fetch_filing_markdown, fetch_latest_filing
        for form in ("10-K", "10-Q", "8-K"):
            meta = fetch_latest_filing(args.ingest_ticker, form)
            if not meta:
                continue
            md = fetch_filing_markdown(args.ingest_ticker, form)
            if not md:
                continue
            period = meta.get("period_of_report") or meta.get("filing_date")
            ok = ingest_filing(
                args.ingest_ticker, md, form_type=form,
                period_of_report=period, filing_date=meta.get("filing_date"),
            )
            print(f"  {form} {period}: {'OK' if ok else 'FAILED'}")

    if args.query:
        if not args.ticker:
            parser.error("--ticker required with --query")
        results = query_fundamentals(args.ticker, args.query, top_k=args.top_k)
        if not results:
            print("No results.")
        else:
            for r in results:
                print(f"\n--- {r['section']} ({r['form_type']} {r['filing_date']}) score={r['score']:.3f} ---")
                print(r["text"][:300])
