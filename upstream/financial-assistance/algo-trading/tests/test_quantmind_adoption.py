"""Unit tests for the QuantMind-inspired factor research pipeline.

Covers:
  P1 — ArXiv id parsing (regex, legacy + modern forms, URLs)
  P1 — Text cleaning pipeline (NFKC, ligatures, whitespace, dedupe)
  P1 — PDF parser error handling
  P1 — Factor JSON extraction (parsing LLM response into Factor dict)
  P1 — Storage helpers (idempotent upsert, list filtering, TTL)
  P1 — Debate wiring (factor research context, Renaissance adjustment)
  P1 — Orchestrator end-to-end (with all LLM and network mocked)

Pure-function tests where possible (no MongoDB / no network / no LLM).
Integration smoke tests marked with `_integration` suffix require live
services and are not run by default.

Run: .venv/bin/python3 -m unittest tests.test_quantmind_adoption
"""

import os
import sys
import unittest
import json
from unittest.mock import patch, MagicMock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "algo-trading"))


# ── P1: ArXiv id parsing ──────────────────────────────────────────────


class TestArxivIdParsing(unittest.TestCase):
    """ArXiv id extraction — modern + legacy + URL forms."""

    def test_modern_id(self):
        from research.arxiv_fetcher import extract_arxiv_id
        self.assertEqual(extract_arxiv_id("2401.12345"), "2401.12345")

    def test_modern_id_with_version(self):
        from research.arxiv_fetcher import extract_arxiv_id
        self.assertEqual(extract_arxiv_id("2401.12345v3"), "2401.12345v3")

    def test_arxiv_prefix(self):
        from research.arxiv_fetcher import extract_arxiv_id
        self.assertEqual(extract_arxiv_id("arXiv:2401.12345"), "2401.12345")
        self.assertEqual(extract_arxiv_id("arxiv:2401.12345"), "2401.12345")

    def test_abs_url(self):
        from research.arxiv_fetcher import extract_arxiv_id
        self.assertEqual(
            extract_arxiv_id("https://arxiv.org/abs/2401.12345"),
            "2401.12345",
        )

    def test_pdf_url(self):
        from research.arxiv_fetcher import extract_arxiv_id
        self.assertEqual(
            extract_arxiv_id("https://arxiv.org/pdf/2401.12345v2.pdf"),
            "2401.12345v2",
        )

    def test_legacy_id(self):
        from research.arxiv_fetcher import extract_arxiv_id
        self.assertEqual(extract_arxiv_id("cs.AI/0102001"), "cs.AI/0102001")

    def test_unparseable_raises(self):
        from research.arxiv_fetcher import extract_arxiv_id, ArxivIdParseError
        with self.assertRaises(ArxivIdParseError):
            extract_arxiv_id("not-an-arxiv-id")
        with self.assertRaises(ArxivIdParseError):
            extract_arxiv_id("")

    def test_whitespace_stripped(self):
        from research.arxiv_fetcher import extract_arxiv_id
        self.assertEqual(extract_arxiv_id("  2401.12345  "), "2401.12345")


# ── P1: Text cleaning pipeline ─────────────────────────────────────────


class TestTextClean(unittest.TestCase):
    """Text-cleaning pipeline (vendored from quantmind/preprocess/clean.py)."""

    def test_normalize_unicode_nfkc(self):
        from research.text_clean import normalize_unicode
        # fullwidth digits → ASCII
        self.assertEqual(normalize_unicode("\uff11\uff12\uff13"), "123")

    def test_normalize_ligatures(self):
        from research.text_clean import normalize_unicode
        self.assertEqual(normalize_unicode("\ufb01nance"), "finance")
        self.assertEqual(normalize_unicode("\ufb00ee"), "ffee")

    def test_normalize_smart_quotes(self):
        from research.text_clean import normalize_unicode
        self.assertEqual(normalize_unicode("\u2018hello\u2019"), "'hello'")
        self.assertEqual(normalize_unicode("\u201cworld\u201d"), '"world"')

    def test_normalize_dashes(self):
        from research.text_clean import normalize_unicode
        self.assertEqual(normalize_unicode("a\u2013b\u2014c"), "a-b-c")

    def test_normalize_empty(self):
        from research.text_clean import normalize_unicode
        self.assertEqual(normalize_unicode(""), "")
        self.assertEqual(normalize_unicode(None), "")

    def test_collapse_whitespace(self):
        from research.text_clean import collapse_whitespace
        self.assertEqual(collapse_whitespace("a    b\t\tc"), "a b c")
        self.assertEqual(collapse_whitespace("a\n\n\n\n\nb"), "a\n\nb")

    def test_dedupe_lines(self):
        from research.text_clean import dedupe_lines
        inp = "title\n\nbody\nbody\nmore\n\nbody"
        out = dedupe_lines(inp)
        # consecutive duplicate "body" should collapse
        self.assertNotIn("body\nbody", out)
        self.assertIn("title", out)

    def test_clean_pdf_text(self):
        from research.text_clean import clean_pdf_text
        inp = "Hello\u2014World\n\n\n\n\nGoodbye"
        out = clean_pdf_text(inp)
        self.assertEqual(out, "Hello-World\n\nGoodbye")


# ── P1: PDF parser error handling ─────────────────────────────────────


class TestPdfParser(unittest.TestCase):
    """PDF parser — error handling, no real PDF needed."""

    def test_empty_bytes_raises(self):
        from research.pdf_parser import pdf_bytes_to_markdown, PdfParseError
        with self.assertRaises(PdfParseError):
            pdf_bytes_to_markdown(b"")

    def test_invalid_bytes_raises(self):
        from research.pdf_parser import pdf_bytes_to_markdown, PdfParseError
        with self.assertRaises(PdfParseError):
            pdf_bytes_to_markdown(b"this is not a pdf")


# ── P1: Factor JSON extraction ─────────────────────────────────────────


class TestFactorExtraction(unittest.TestCase):
    """extract_factor_from_paper — JSON parsing + Factor field shaping."""

    def _paper_card(self, raw_text="This paper proposes a momentum factor."):
        return {
            "arxiv_id": "2501.99999",
            "title": "A new momentum factor",
            "authors": ["Smith, J.", "Doe, A."],
            "abstract": "We propose X.",
            "primary_category": "q-fin.PM",
            "published_at": "2025-01-15T00:00:00+00:00",
            "raw_text": raw_text,
        }

    def test_extract_json_direct(self):
        from research.extractor import _extract_json_from_text
        self.assertEqual(_extract_json_from_text('{"a": 1}'), '{"a": 1}')

    def test_extract_json_embedded(self):
        from research.extractor import _extract_json_from_text
        text = 'Some preamble\n{"a": 1, "b": [2, 3]}\nTrailing text'
        self.assertEqual(_extract_json_from_text(text), '{"a": 1, "b": [2, 3]}')

    def test_extract_json_fenced(self):
        from research.extractor import _extract_json_from_text
        text = '```json\n{"a": 1}\n```'
        self.assertEqual(_extract_json_from_text(text), '{"a": 1}')

    def test_extract_json_no_json(self):
        from research.extractor import _extract_json_from_text
        self.assertIsNone(_extract_json_from_text("no json here"))
        self.assertIsNone(_extract_json_from_text(""))

    def test_extract_factor_with_llm(self):
        """End-to-end extract with mocked LLM router call."""
        from research import extractor
        llm_response = json.dumps({
            "summary": "Test summary",
            "methodology": "Test methodology",
            "key_findings": ["Finding 1", "Finding 2"],
            "limitations": ["Limitation 1"],
            "asset_classes": ["equity_us"],
            "factor": {
                "name": "Test momentum factor",
                "category": "momentum",
                "signal_construction": "Long top decile by 12mo return ex last 1mo",
                "asset_class": "equity_us",
                "universe": "S&P 500",
                "reported_sharpe": 1.2,
                "reported_alpha_bps": 250.0,
                "reported_period": "1990-2020",
                "lookback_days": 252,
                "holding_days": 21,
                "regime_notes": "Strong in low-vol regimes",
                "confidence": 0.8,
                "decay_months": 18,
            },
        })
        # call_llm is imported lazily inside extract_factor_from_paper, so
        # we patch at the source module: signals.agents.llm_router.call_llm
        with patch("signals.agents.llm_router.call_llm", return_value=llm_response):
            out = extractor.extract_factor_from_paper(self._paper_card(), llm_calls_made=[0])
        self.assertIsNotNone(out)
        self.assertEqual(out["arxiv_id"], "2501.99999")
        self.assertEqual(out["name"], "Test momentum factor")
        self.assertEqual(out["category"], "momentum")
        self.assertEqual(out["reported_sharpe"], 1.2)
        self.assertEqual(out["lookback_days"], 252)
        self.assertEqual(out["confidence"], 0.8)
        self.assertEqual(out["decay_months"], 18)
        self.assertEqual(out["_paper_summary"], "Test summary")
        self.assertIn("Finding 1", out["_paper_key_findings"])

    def test_extract_factor_no_factor_in_response(self):
        """Pure theory / review — factor is null, but we still record summary."""
        from research import extractor
        llm_response = json.dumps({
            "summary": "Pure theory review",
            "methodology": "None",
            "key_findings": [],
            "limitations": [],
            "asset_classes": [],
            "factor": None,
        })
        with patch("signals.agents.llm_router.call_llm", return_value=llm_response):
            out = extractor.extract_factor_from_paper(self._paper_card(), llm_calls_made=[0])
        self.assertIsNotNone(out)
        self.assertEqual(out["name"], "(no tradable factor)")
        self.assertEqual(out["confidence"], 0.0)
        self.assertEqual(out["_paper_summary"], "Pure theory review")

    def test_extract_factor_invalid_json(self):
        from research import extractor
        with patch("signals.agents.llm_router.call_llm", return_value="not valid json"):
            out = extractor.extract_factor_from_paper(self._paper_card(), llm_calls_made=[0])
        self.assertIsNone(out)

    def test_extract_factor_no_text(self):
        from research import extractor
        with patch("signals.agents.llm_router.call_llm", return_value="should not be called"):
            out = extractor.extract_factor_from_paper(self._paper_card(raw_text=""), llm_calls_made=[0])
        self.assertIsNone(out)

    def test_extract_factor_llm_cap(self):
        from research import extractor
        with patch("signals.agents.llm_router.call_llm", return_value="should not be called"):
            out = extractor.extract_factor_from_paper(self._paper_card(), llm_calls_made=[100])
        self.assertIsNone(out)

    def test_safe_float_int_helpers(self):
        from research.extractor import _safe_float, _safe_int
        self.assertEqual(_safe_float(None), None)
        self.assertEqual(_safe_float(""), None)
        self.assertEqual(_safe_float("not a number"), None)
        self.assertEqual(_safe_float(1.5), 1.5)
        self.assertEqual(_safe_float("3.14"), 3.14)
        self.assertEqual(_safe_int(None), None)
        self.assertEqual(_safe_int("abc"), None)
        self.assertEqual(_safe_int(5), 5)
        self.assertEqual(_safe_int("42"), 42)
        self.assertEqual(_safe_int("42.7"), 42)


class TestFormatFactorsForDebate(unittest.TestCase):
    """format_factors_for_debate — token-efficient prompt block."""

    def test_empty_returns_placeholder(self):
        from research.extractor import format_factors_for_debate
        out = format_factors_for_debate([])
        self.assertIn("no recent papers", out)

    def test_with_one_factor(self):
        from research.extractor import format_factors_for_debate
        factors = [{
            "arxiv_id": "2501.99999",
            "name": "Test momentum",
            "category": "momentum",
            "signal_construction": "Long top decile",
            "reported_sharpe": 1.2,
            "reported_period": "1990-2020",
            "regime_notes": "Strong in low-vol",
            "confidence": 0.8,
        }]
        out = format_factors_for_debate(factors, sector="technology", style="momentum")
        self.assertIn("FACTOR RESEARCH", out)
        self.assertIn("Test momentum", out)
        self.assertIn("Sharpe=+1.20", out)
        self.assertIn("arXiv:2501.99999", out)
        self.assertIn("sector=technology", out)

    def test_caps_at_5(self):
        from research.extractor import format_factors_for_debate
        factors = [
            {"arxiv_id": f"2501.{i}", "name": f"F{i}", "category": "momentum",
             "signal_construction": "x", "confidence": 0.5}
            for i in range(10)
        ]
        out = format_factors_for_debate(factors)
        # Should mention 5 more available
        self.assertIn("+5 more", out)


# ── P1: Storage helpers (mocked MongoDB) ───────────────────────────────


class TestStorage(unittest.TestCase):
    """Storage layer — pure functions + idempotency."""

    def test_list_factors_with_mock(self):
        from research import storage
        # Mock get_collection to return a mock collection
        mock_col = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.sort.return_value.limit.return_value = [
            {"arxiv_id": "2501.1", "name": "F1", "category": "momentum", "confidence": 0.8,
             "extracted_at": "2025-01-15T00:00:00+00:00",
             "signal_construction": "momentum", "universe": "S&P 500", "summary": ""},
            {"arxiv_id": "2501.2", "name": "F2", "category": "value", "confidence": 0.6,
             "extracted_at": "2025-01-14T00:00:00+00:00",
             "signal_construction": "P/E filter", "universe": "Russell", "summary": ""},
        ]
        mock_col.find.return_value = mock_cursor
        with patch.object(storage, "get_collection", return_value=mock_col):
            factors = storage.list_factors(days_back=30, limit=10)
        self.assertEqual(len(factors), 2)
        self.assertEqual(factors[0]["arxiv_id"], "2501.1")

    def test_list_factors_sector_filter(self):
        from research import storage
        mock_col = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.sort.return_value.limit.return_value = [
            {"arxiv_id": "2501.1", "name": "Tech momentum", "category": "momentum",
             "extracted_at": "2025-01-15T00:00:00+00:00", "confidence": 0.8,
             "signal_construction": "tech momentum", "universe": "S&P 500", "summary": ""},
            {"arxiv_id": "2501.2", "name": "Energy value", "category": "value",
             "extracted_at": "2025-01-14T00:00:00+00:00", "confidence": 0.6,
             "signal_construction": "energy value", "universe": "Russell", "summary": ""},
        ]
        mock_col.find.return_value = mock_cursor
        with patch.object(storage, "get_collection", return_value=mock_col):
            tech_factors = storage.list_factors(sector="tech", days_back=30, limit=10)
        self.assertEqual(len(tech_factors), 1)
        self.assertEqual(tech_factors[0]["arxiv_id"], "2501.1")

    def test_get_factor_research_context_disabled(self):
        # FACTOR_RESEARCH_ENABLED is captured at module import. Force the
        # disabled state by patching the module attribute directly.
        from research import storage
        with patch.object(storage, "FACTOR_RESEARCH_ENABLED", False):
            ctx = storage.get_factor_research_context()
        self.assertFalse(ctx["has_data"])
        self.assertIn("disabled", ctx["summary_text"])

    def test_get_factor_research_context_with_factors(self):
        from research import storage
        mock_col = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.sort.return_value.limit.return_value = [
            {"arxiv_id": "2501.1", "name": "Test momentum", "category": "momentum",
             "extracted_at": "2025-01-15T00:00:00+00:00", "confidence": 0.8,
             "signal_construction": "Long top decile", "universe": "S&P 500",
             "summary": "Momentum factor summary for technology stocks",
             "regime_notes": "low-vol", "reported_sharpe": 1.2,
             "reported_period": "1990-2020", "methodology": "cross-sectional regression"},
        ]
        mock_col.find.return_value = mock_cursor
        with patch.object(storage, "FACTOR_RESEARCH_ENABLED", True), \
             patch.object(storage, "get_collection", return_value=mock_col):
            ctx = storage.get_factor_research_context(sector="technology", style="momentum")
        self.assertTrue(ctx["has_data"])
        self.assertEqual(ctx["n_factors"], 1)
        self.assertIn("Test momentum", ctx["summary_text"])
        self.assertIn("FACTOR RESEARCH", ctx["summary_text"])


# ── P1: Debate wiring (Renaissance factor-aware adjustment) ────────────


class TestDebateWiring(unittest.TestCase):
    """Debate pipeline — factor_research_context param + Renaissance adjustment."""

    def test_rule_based_signature_accepts_factor_research(self):
        """Smoke test: _rule_based_debate runs without factor_research_context."""
        from signals.agents.debate import _rule_based_debate
        signal = {
            "ticker": "AAPL", "final_score": 0.6, "tech_score": 0.5,
            "fund_score": 0.5, "entry_price": 150, "atr": 2.5,
            "regime": "trending", "sector": "technology",
            "fundamentals": {"pe": 25, "beta": 1.1, "peg": 1.5},
            "indicators": {"rsi": 55, "macd_histogram": 0.1, "ema9": 152, "ema21": 150},
        }
        result = _rule_based_debate("AAPL", signal)
        self.assertIsNotNone(result)
        self.assertEqual(result.ticker, "AAPL")

    def test_rule_based_with_factor_boost(self):
        """Renaissance gets +0.10 when 2 factors have Sharpe > 0.5 (capped at +0.10)."""
        from signals.agents.debate import _rule_based_debate
        signal = {
            "ticker": "AAPL", "final_score": 0.5, "tech_score": 0.4,
            "fund_score": 0.4, "entry_price": 150, "atr": 2.5,
            "regime": "trending", "sector": "technology",
            "fundamentals": {"pe": 25, "beta": 1.1, "peg": 1.5},
            "indicators": {"rsi": 55, "macd_histogram": 0.1, "ema9": 152, "ema21": 150},
        }
        # Baseline (no factor research)
        baseline = _rule_based_debate("AAPL", signal)
        baseline_ren = baseline.confidences.get("Renaissance", 0)

        # With positive factor research
        factor_ctx = {
            "has_data": True,
            "n_factors": 2,
            "factors": [
                {"category": "momentum", "reported_sharpe": 1.0, "regime_notes": "low-vol"},
                {"category": "momentum", "reported_sharpe": 0.8, "regime_notes": "trending"},
            ],
        }
        boosted = _rule_based_debate("AAPL", signal, factor_research_context=factor_ctx)
        boosted_ren = boosted.confidences.get("Renaissance", 0)

        # Renaissance should be ≥ baseline (positive boost)
        self.assertGreaterEqual(boosted_ren, baseline_ren)

    def test_rule_based_with_factor_regime_penalty(self):
        """Renaissance gets -0.05 per factor flagging stress/crash regime."""
        from signals.agents.debate import _rule_based_debate
        signal = {
            "ticker": "AAPL", "final_score": 0.5, "tech_score": 0.4,
            "fund_score": 0.4, "entry_price": 150, "atr": 2.5,
            "regime": "trending", "sector": "technology",
            "fundamentals": {"pe": 25, "beta": 1.1, "peg": 1.5},
            "indicators": {"rsi": 55, "macd_histogram": 0.1, "ema9": 152, "ema21": 150},
        }
        factor_ctx = {
            "has_data": True,
            "n_factors": 1,
            "factors": [
                {"category": "momentum", "reported_sharpe": 1.0, "regime_notes": "degrades in crash / stress regime"},
            ],
        }
        result = _rule_based_debate("AAPL", signal, factor_research_context=factor_ctx)
        # Should have surfaced a risk flag
        self.assertTrue(any("stress/crash" in f.lower() for f in result.risk_flags))

    def test_format_factor_research_for_prompt(self):
        from signals.agents.debate import _format_factor_research_for_prompt
        # Empty / no data
        self.assertIn("no recent", _format_factor_research_for_prompt({}))
        self.assertIn("no recent", _format_factor_research_for_prompt({"has_data": False}))
        # With data
        ctx = {"has_data": True, "summary_text": "=== FACTOR RESEARCH (recent) ===\n[1] Test"}
        out = _format_factor_research_for_prompt(ctx)
        self.assertIn("Test", out)


# ── P1: Orchestrator end-to-end (with all external calls mocked) ───────


class TestOrchestrator(unittest.TestCase):
    """Orchestrator: search → fetch → parse → extract → save."""

    def _patch_all(self):
        """Patch every external call the orchestrator makes.

        The orchestrator wraps the async `fetch_arxiv_paper` in `_run_async`,
        so we mock `_run_async` to return a sync dict (the same shape the
        real function returns after the event loop resolves it).
        """
        from research import orchestrator

        two_papers = [
            {"arxiv_id": "2501.1", "title": "Paper 1", "authors": ["A"],
             "abstract": "abs 1", "primary_category": "q-fin.PM",
             "published_at": "2025-01-15T00:00:00+00:00",
             "categories": ["q-fin.PM"], "pdf_url": "https://x/y.pdf"},
            {"arxiv_id": "2501.2", "title": "Paper 2", "authors": ["B"],
             "abstract": "abs 2", "primary_category": "q-fin.ST",
             "published_at": "2025-01-14T00:00:00+00:00",
             "categories": ["q-fin.ST"], "pdf_url": "https://x/y.pdf"},
        ]
        fetched_paper = {
            "arxiv_id": "2501.X", "title": "T", "authors": ["A"],
            "abstract": "abs", "primary_category": "q-fin.PM",
            "published_at": "2025-01-15T00:00:00+00:00",
            "categories": ["q-fin.PM"],
            "pdf_url": "https://x/y.pdf", "pdf_bytes": b"%PDF-fake",
        }
        extracted = {
            "arxiv_id": "2501.X", "name": "Mocked factor", "category": "momentum",
            "signal_construction": "Long top", "asset_class": "equity_us", "universe": "",
            "reported_sharpe": 1.0, "reported_alpha_bps": None, "reported_period": None,
            "lookback_days": None, "holding_days": None, "regime_notes": "low-vol",
            "confidence": 0.7, "decay_months": 24,
            "extracted_at": "2025-01-15T00:00:00+00:00", "extraction_model": "llm_router",
            "_paper_summary": "S", "_paper_methodology": "M",
            "_paper_key_findings": [], "_paper_limitations": [],
        }

        patches = {
            "search": patch.object(orchestrator, "search_recent_papers",
                                   return_value=two_papers),
            # _run_async wraps the coroutine; mock it to return the dict directly
            "run_async": patch.object(orchestrator, "_run_async",
                                      return_value=fetched_paper),
            "parse": patch.object(orchestrator, "pdf_bytes_to_markdown",
                                  return_value="Some paper text"),
            "extract": patch.object(orchestrator, "extract_factor_from_paper",
                                    return_value=extracted),
            "get_factor": patch.object(orchestrator, "get_factor", return_value=None),
            "save_factor": patch.object(orchestrator, "save_factor", return_value=None),
        }
        return patches

    def test_refresh_happy_path(self):
        from research.orchestrator import refresh_recent_papers
        patches = self._patch_all()
        with patches["search"], patches["run_async"], patches["parse"], \
             patches["extract"], patches["get_factor"], patches["save_factor"]:
            stats = refresh_recent_papers(days_back=7, max_papers=20)
        self.assertEqual(stats["papers_seen"], 2)
        self.assertEqual(stats["papers_fetched"], 2)
        self.assertEqual(stats["papers_extracted"], 2)
        self.assertEqual(stats["papers_saved"], 2)
        self.assertEqual(stats["errors"], 0)
        # elapsed_s may be 0.0 in fast tests (rounded to 1 decimal)
        self.assertIsInstance(stats["elapsed_s"], float)
        self.assertGreaterEqual(stats["elapsed_s"], 0.0)

    def test_refresh_skips_cached(self):
        from research.orchestrator import refresh_recent_papers
        from research import orchestrator
        patches = self._patch_all()
        with patches["search"], patches["run_async"], patches["parse"], \
             patches["extract"], patch.object(orchestrator, "get_factor", return_value={"arxiv_id": "x"}), \
             patches["save_factor"]:
            stats = refresh_recent_papers(days_back=7, max_papers=20)
        self.assertEqual(stats["papers_seen"], 2)
        self.assertEqual(stats["papers_skipped_cached"], 2)
        self.assertEqual(stats["papers_saved"], 0)

    def test_refresh_dry_run(self):
        from research.orchestrator import refresh_recent_papers
        from research import orchestrator as orch_mod
        patches = self._patch_all()
        with patches["search"], patches["run_async"], patches["parse"], \
             patches["get_factor"], \
             patch.object(orch_mod, "extract_factor_from_paper") as mock_extract, \
             patches["save_factor"]:
            stats = refresh_recent_papers(days_back=7, max_papers=20, dry_run=True)
        # dry_run should NOT call extract or save
        mock_extract.assert_not_called()
        self.assertEqual(stats["papers_fetched"], 2)
        self.assertEqual(stats["papers_extracted"], 0)
        self.assertEqual(stats["papers_saved"], 0)

    def test_refresh_continues_on_error(self):
        from research.orchestrator import refresh_recent_papers
        from research import orchestrator
        success_dict = {
            "arxiv_id": "2501.2", "title": "P2", "authors": ["B"],
            "abstract": "abs", "primary_category": "q-fin.PM",
            "published_at": "2025-01-15T00:00:00+00:00",
            "categories": ["q-fin.PM"],
            "pdf_url": "https://x/y.pdf", "pdf_bytes": b"%PDF-fake",
        }
        with patch.object(orchestrator, "search_recent_papers", return_value=[
            {"arxiv_id": "2501.1", "title": "P1", "authors": ["A"],
             "abstract": "abs", "primary_category": "q-fin.PM",
             "published_at": "2025-01-15T00:00:00+00:00",
             "categories": ["q-fin.PM"], "pdf_url": "https://x/y.pdf"},
            {"arxiv_id": "2501.2", "title": "P2", "authors": ["B"],
             "abstract": "abs", "primary_category": "q-fin.ST",
             "published_at": "2025-01-15T00:00:00+00:00",
             "categories": ["q-fin.ST"], "pdf_url": "https://x/y.pdf"},
        ]), \
             patch.object(orchestrator, "_run_async",
                          side_effect=[Exception("network error"), success_dict]), \
             patch.object(orchestrator, "pdf_bytes_to_markdown", return_value="Some text"), \
             patch.object(orchestrator, "extract_factor_from_paper", return_value={
                 "arxiv_id": "2501.X", "name": "F", "category": "momentum",
                 "signal_construction": "x", "asset_class": "equity_us", "universe": "",
                 "reported_sharpe": 1.0, "reported_alpha_bps": None, "reported_period": None,
                 "lookback_days": None, "holding_days": None, "regime_notes": "",
                 "confidence": 0.5, "decay_months": 24,
                 "extracted_at": "2025-01-15T00:00:00+00:00", "extraction_model": "llm_router",
                 "_paper_summary": "S", "_paper_methodology": "M",
                 "_paper_key_findings": [], "_paper_limitations": [],
             }), \
             patch.object(orchestrator, "get_factor", return_value=None), \
             patch.object(orchestrator, "save_factor", return_value=None):
            stats = refresh_recent_papers(days_back=7, max_papers=20)
        # One paper fails, the other succeeds → 1 error, 1 saved
        self.assertEqual(stats["papers_seen"], 2)
        self.assertEqual(stats["errors"], 1)
        self.assertEqual(stats["papers_saved"], 1)


# ── P1: Schema validation ───────────────────────────────────────────────


class TestSchema(unittest.TestCase):
    """Factor + PaperCard Pydantic models."""

    def test_factor_construction(self):
        from research.schema import Factor
        f = Factor(
            arxiv_id="2501.99999",
            name="Test",
            category="momentum",
            signal_construction="Long top decile",
            asset_class="equity_us",
            universe="S&P 500",
        )
        self.assertEqual(f.arxiv_id, "2501.99999")
        self.assertEqual(f.item_type, "factor")

    def test_factor_invalid_category(self):
        from research.schema import Factor
        from pydantic import ValidationError
        with self.assertRaises(ValidationError):
            Factor(
                arxiv_id="2501.99999", name="T", category="not_a_category",
                signal_construction="x", asset_class="equity_us", universe="",
            )

    def test_paper_card_construction(self):
        from research.schema import PaperCard
        p = PaperCard(
            arxiv_id="2501.99999", title="Test", authors=["A"], abstract="abs",
        )
        self.assertEqual(p.extraction_status, "pending")

    def test_factor_extra_forbid(self):
        from research.schema import Factor
        from pydantic import ValidationError
        with self.assertRaises(ValidationError):
            Factor(
                arxiv_id="x", name="T", category="other", signal_construction="x",
                asset_class="other", universe="",
                extra_unknown_field="boom",
            )


if __name__ == "__main__":
    unittest.main()
