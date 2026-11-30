"""PDF → markdown text via PyMuPDF

Vendored from `LLMQuant/quant-mind/quantmind/preprocess/format/pdf.py` (MIT).
Upstream uses `pymupdf` (the community-maintained PyMuPDF binding) and runs
in asyncio.to_thread to keep the event loop responsive. We preserve both.

We do NOT adopt upstream's `marker-pdf` / `llama-parse` engines (PR4+
follow-up); plain pymupdf text extraction is enough for our LLM-summarize
pipeline since the LLM does the structural parsing downstream.

MIT License preserved — original copyright (c) LLMQuant contributors.
Source: https://github.com/LLMQuant/quant-mind (master, 2026-06-28)
"""

from __future__ import annotations

import asyncio


class PdfParseError(ValueError):
    """Raised when PyMuPDF refuses to open the byte stream."""


def _extract_text_sync(pdf_bytes: bytes) -> str:
    try:
        import pymupdf
    except ImportError as e:
        raise PdfParseError(f"pymupdf not installed: {e}") from e
    try:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:
        raise PdfParseError(f"pymupdf could not open pdf bytes: {exc}") from exc

    try:
        page_texts: list[str] = []
        for page in doc:
            extracted = page.get_text()  # plain text, not markdown
            text = extracted if isinstance(extracted, str) else ""
            if text.strip():
                page_texts.append(text)
    finally:
        doc.close()

    return "\n\n".join(page_texts)


def pdf_bytes_to_markdown(pdf_bytes: bytes) -> str:
    """Sync PDF → text. For cron / batch use."""
    if not pdf_bytes:
        raise PdfParseError("pdf_bytes is empty")
    return _extract_text_sync(pdf_bytes)


async def pdf_bytes_to_markdown_async(pdf_bytes: bytes) -> str:
    """Async PDF → text. For concurrent pipelines."""
    if not pdf_bytes:
        raise PdfParseError("pdf_bytes is empty")
    return await asyncio.to_thread(_extract_text_sync, pdf_bytes)
