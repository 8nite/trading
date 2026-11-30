"""Unit tests for the ValueCell-inspired enhancements.

Covers:
  P3 — LLM Router: provider chain construction, fallback, cost cap
  P1 — Fundamentals: format helpers, going_concern / moat_signals detection
  P2 — Strategy Health: Sharpe-adaptive scaling, CB kill state

Pure-function tests where possible (no MongoDB / no network). Integration
smoke tests marked with `_integration` suffix require live services.

Run: .venv/bin/python -m tests.test_valuecell_adoption
"""

import os
import sys
import unittest
from unittest.mock import patch, MagicMock

# Add algo-trading to path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "algo-trading"))


# ── P3: LLM Router tests ─────────────────────────────────────────────


class TestLLMRouter(unittest.TestCase):
    """LLM Router — provider chain, fallback, cost cap."""

    def test_build_default_router_no_keys_just_opencode(self):
        """With no API keys, router should have only the opencode provider."""
        from signals.agents.llm_router import _build_default_router, reset_router
        reset_router()
        with patch.dict(os.environ, {
            "DEBATE_LLM_API_KEY": "",
            "SILICONFLOW_API_KEY": "",
            "OPENROUTER_API_KEY": "",
        }, clear=False):
            router = _build_default_router()
            self.assertEqual(len(router.providers), 1)
            self.assertEqual(router.providers[0].name, "opencode")
        reset_router()

    def test_build_default_router_with_siliconflow(self):
        """With SILICONFLOW_API_KEY set, router has opencode + siliconflow."""
        from signals.agents.llm_router import _build_default_router, reset_router
        reset_router()
        with patch.dict(os.environ, {
            "SILICONFLOW_API_KEY": "test-sf-key",
            "OPENROUTER_API_KEY": "",
            "DEBATE_LLM_API_KEY": "",
        }, clear=False):
            router = _build_default_router()
            names = [p.name for p in router.providers]
            self.assertIn("opencode", names)
            self.assertIn("siliconflow", names)
        reset_router()

    def test_openai_compat_provider_no_key_returns_none(self):
        """Provider with no API key should return None without trying."""
        from signals.agents.llm_router import OpenAICompatProvider
        p = OpenAICompatProvider(name="t", base_url="http://x", api_key="", model="m")
        self.assertIsNone(p.call("test"))

    def test_openai_compat_provider_success(self):
        """Successful API call returns LLMResponse with usage stats."""
        from signals.agents.llm_router import OpenAICompatProvider, LLMResponse

        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "choices": [{"message": {"content": "hello"}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        }
        mock_resp.raise_for_status = MagicMock()

        with patch("requests.post", return_value=mock_resp):
            p = OpenAICompatProvider(name="t", base_url="http://x", api_key="k", model="m")
            r = p.call("prompt", timeout=10)
            self.assertIsNotNone(r)
            self.assertEqual(r.text, "hello")
            self.assertEqual(r.tokens_in, 10)
            self.assertEqual(r.tokens_out, 5)

    def test_openai_compat_provider_timeout(self):
        """Timeout returns None, doesn't raise."""
        import requests as req
        from signals.agents.llm_router import OpenAICompatProvider
        with patch("requests.post", side_effect=req.exceptions.Timeout("slow")):
            p = OpenAICompatProvider(name="t", base_url="http://x", api_key="k", model="m")
            self.assertIsNone(p.call("prompt", timeout=1))

    def test_openai_compat_provider_http_error(self):
        """HTTP error returns None, doesn't raise."""
        import requests as req
        from signals.agents.llm_router import OpenAICompatProvider
        mock_resp = MagicMock()
        mock_resp.raise_for_status.side_effect = req.exceptions.HTTPError("500")
        with patch("requests.post", return_value=mock_resp):
            p = OpenAICompatProvider(name="t", base_url="http://x", api_key="k", model="m")
            self.assertIsNone(p.call("prompt", timeout=1))

    def test_router_falls_back_to_next_provider(self):
        """When first provider fails, router tries the next one."""
        from signals.agents.llm_router import LLMProvider, LLMResponse, LLMRouter

        # Provider A always returns None (simulates failure)
        class FailingProvider(LLMProvider):
            name = "fail"
            model = "m"
            type = "test"
            def call(self, prompt, timeout=60, response_format=None, system_prompt=None):
                return None

        # Provider B succeeds
        class SucceedingProvider(LLMProvider):
            name = "ok"
            model = "m2"
            type = "test"
            def call(self, prompt, timeout=60, response_format=None, system_prompt=None):
                return LLMResponse(text="ok", provider="ok", model="m2")

        router = LLMRouter([FailingProvider(), SucceedingProvider()])
        result = router.call("test", agent="test")
        self.assertIsNotNone(result)
        self.assertEqual(result.provider, "ok")

    def test_router_all_providers_fail(self):
        """When all providers fail, returns None."""
        from signals.agents.llm_router import LLMProvider, LLMRouter

        class FailA(LLMProvider):
            name = "a"; model = "m"; type = "test"
            def call(self, prompt, timeout=60, response_format=None, system_prompt=None): return None
        class FailB(LLMProvider):
            name = "b"; model = "m"; type = "test"
            def call(self, prompt, timeout=60, response_format=None, system_prompt=None): return None

        router = LLMRouter([FailA(), FailB()])
        # Patch MongoDB-touching methods to avoid hitting MongoDB in tests
        with patch.object(router, "_daily_cost_exceeded", return_value=False), \
             patch.object(router, "_log_call"):
            self.assertIsNone(router.call("test", agent="test"))

    def test_cost_estimation(self):
        """Cost estimate uses per-provider rates."""
        from signals.agents.llm_router import OpenAICompatProvider
        p = OpenAICompatProvider(name="siliconflow", base_url="http://x", api_key="k", model="m")
        # siliconflow rate: 0.30/M in, 0.30/M out
        # 1M tokens in + 1M tokens out = 0.30 + 0.30 = 0.60
        cost = p._estimate_cost(1_000_000, 1_000_000)
        self.assertAlmostEqual(cost, 0.60, places=4)


# ── P1: Fundamentals tests ──────────────────────────────────────────


class TestFundamentals(unittest.TestCase):
    """Fundamentals — format helpers, section extraction, going_concern detection."""

    def test_extract_key_sections_empty(self):
        from signals.fundamentals import extract_key_sections
        self.assertEqual(extract_key_sections(""), {})

    def test_extract_key_sections_8k_short(self):
        from signals.fundamentals import extract_key_sections
        text = "Item 2.02 Results of Operations"
        result = extract_key_sections(text, form_type="8-K")
        self.assertIn("full", result)
        self.assertEqual(result["full"], text)

    def test_extract_key_sections_10k_business(self):
        from signals.fundamentals import extract_key_sections
        md = """# Cover

Some cover page content.

# Item 1. Business

Apple designs consumer electronics.

# Item 1A. Risk Factors

Supply chain risks.

# Item 7. Management's Discussion and Analysis

We had a good quarter.
"""
        result = extract_key_sections(md, form_type="10-K")
        self.assertIn("business", result)
        self.assertIn("risk_factors", result)
        self.assertIn("mda", result)
        self.assertIn("Apple", result["business"])

    def test_format_summary_for_debate_compact(self):
        from signals.fundamentals import _format_summary_for_debate
        s = {
            "business_overview": "Apple makes iPhones.",
            "moat_signals": ["brand", "ecosystem", "services"],
            "key_risks": ["china", "fx"],
            "going_concern": False,
            "material_weakness": False,
        }
        text = _format_summary_for_debate("10-K", s, "AAPL", "2024-09-28")
        self.assertIn("10-K", text)
        self.assertIn("2024-09-28", text)
        self.assertIn("moat+3", text)
        self.assertIn("china", text)
        self.assertNotIn("GOING_CONCERN", text)

    def test_format_summary_for_debate_going_concern_surfaced(self):
        from signals.fundamentals import _format_summary_for_debate
        s = {
            "business_overview": "X",
            "moat_signals": [],
            "key_risks": [],
            "going_concern": True,
            "material_weakness": True,
        }
        text = _format_summary_for_debate("10-K", s, "X", "2024-01-01")
        self.assertIn("GOING_CONCERN", text)
        self.assertIn("MATERIAL_WEAKNESS", text)

    def test_combine_summaries_for_debate(self):
        from signals.fundamentals import _combine_summaries_for_debate
        filings = [
            {"form_type": "10-K", "summary_text": "[10-K] biz: a"},
            {"form_type": "10-Q", "summary_text": "[10-Q] biz: b"},
        ]
        text = _combine_summaries_for_debate(filings)
        self.assertIn("10-K", text)
        self.assertIn("10-Q", text)
        self.assertIn("FUNDAMENTALS", text)

    def test_combine_summaries_empty(self):
        from signals.fundamentals import _combine_summaries_for_debate
        self.assertEqual(_combine_summaries_for_debate([]), "")


# ── P2: Strategy Health tests ───────────────────────────────────────


class TestStrategyHealth(unittest.TestCase):
    """Strategy Health — Sharpe-adaptive scaling, CB kill effect."""

    def test_format_strategy_health_unavailable(self):
        from signals.agents.debate import _format_strategy_health_for_prompt
        self.assertEqual(_format_strategy_health_for_prompt({}), "Strategy health: unavailable")
        self.assertIn("insufficient", _format_strategy_health_for_prompt({"foo": 1}).lower())

    def test_format_strategy_health_full(self):
        from signals.agents.debate import _format_strategy_health_for_prompt
        sh = {
            "sharpe_30d": -0.3, "sharpe_90d": 0.5,
            "max_dd_pct": 0.062, "cb_state": "warn", "vix_value": 17.2,
        }
        out = _format_strategy_health_for_prompt(sh)
        self.assertIn("sharpe_30d=-0.30", out)
        self.assertIn("sharpe_90d=+0.50", out)
        self.assertIn("drawdown=6.2%", out)
        self.assertIn("CB=warn", out)
        self.assertIn("VIX=17.2", out)

    def test_format_strategy_health_no_cb(self):
        from signals.agents.debate import _format_strategy_health_for_prompt
        sh = {"sharpe_30d": 0.5}
        out = _format_strategy_health_for_prompt(sh)
        self.assertIn("sharpe_30d=+0.50", out)
        self.assertNotIn("CB=", out)


# ── P1+P2: Integration into debate ─────────────────────────────────


class TestDebateIntegration(unittest.TestCase):
    """Verify fundamentals + strategy_health change debate outcomes."""

    BASE_SIG = {
        "final_score": 0.45, "score": 0.45,
        "tech_score": 0.30, "fund_score": 0.55,
        "entry_price": 150.0, "latest_close": 150.0, "atr": 4.5,
        "regime": "trending", "sector": "Technology",
        "indicators": {"rsi": 55.0, "macd_histogram": 0.5},
        "fundamentals": {"pe": 22.0, "beta": 1.2, "peg": 1.1},
    }

    def _run(self, **kwargs):
        from signals.agents.debate import run_debate
        # Bypass all upstream context fetches (which hit MongoDB / network) by
        # passing empty defaults. Tests only need to vary the fundamentals/strategy.
        defaults = {
            "market_context": {},
            "catalyst_context": {},
            "news_context": {},
            "reflection_context": {},
        }
        defaults.update(kwargs)
        return run_debate("AAPL", self.BASE_SIG, use_llm=False, **defaults)

    def test_baseline_buy(self):
        r = self._run(fundamentals_context={}, strategy_health={})
        # With empty contexts all 5 personas vote BUY → STRONG_BUY
        self.assertIn(r.consensus, ("BUY", "STRONG_BUY"))

    def test_going_concern_drops_buffett(self):
        """Going concern should reduce Buffett's confidence (vote may stay BUY if base is high)."""
        r_baseline = self._run(fundamentals_context={}, strategy_health={})
        r_concern = self._run(
            fundamentals_context={
                "has_data": True,
                "summary_text": "[10-K] GOING_CONCERN",
                "filings": [{"form_type": "10-K", "summary": {
                    "going_concern": True, "material_weakness": True,
                    "moat_signals": [], "moat_concerns": ["fraud"],
                }}],
                "risk_flags": ["10-K: going_concern flag"],
            },
            strategy_health={},
        )
        # Buffett's confidence should be lower with going concern
        self.assertLess(
            r_concern.confidences["Buffett"],
            r_baseline.confidences["Buffett"],
        )
        # Graham is more sensitive — should drop below 0.5 (flip to SELL or HOLD)
        self.assertNotEqual(r_concern.votes["Graham"], "BUY")
        # Going concern should be in risk flags
        self.assertTrue(any("going_concern" in f.lower() for f in r_concern.risk_flags))

    def test_moat_signals_boost_buffett(self):
        r_baseline = self._run(fundamentals_context={}, strategy_health={})
        r_moat = self._run(
            fundamentals_context={
                "has_data": True,
                "summary_text": "[10-K] moat+5: brand, ecosystem, services, scale, switching_costs",
                "filings": [{"form_type": "10-K", "summary": {
                    "going_concern": False, "material_weakness": False,
                    "moat_signals": ["brand", "ecosystem", "services", "scale", "switching_costs"],
                    "moat_concerns": [],
                }}],
                "risk_flags": [],
            },
            strategy_health={},
        )
        self.assertGreaterEqual(r_moat.confidences["Buffett"], r_baseline.confidences["Buffett"])
        self.assertIn("moat signals", " ".join(r_moat.risk_flags).lower())

    def test_strategy_drawdown_lifts_bridgewater_warning(self):
        r = self._run(
            fundamentals_context={},
            strategy_health={
                "sharpe_30d": -0.5, "sharpe_90d": 0.2,
                "max_dd_pct": 0.082, "cb_state": "warn", "vix_value": 18.0,
            },
        )
        # Bridgewater should note the drawdown
        self.assertTrue(any("drawdown" in f.lower() for f in r.risk_flags))

    def test_circuit_breaker_kill_forces_citadel_hold(self):
        r = self._run(
            fundamentals_context={},
            strategy_health={
                "sharpe_30d": -1.5, "max_dd_pct": 0.18,
                "cb_state": "kill", "cb_size_mult": 0.0, "vix_value": 22.0,
            },
        )
        # Citadel should be forced to HOLD with low confidence
        self.assertEqual(r.votes["Citadel"], "HOLD")
        self.assertLessEqual(r.confidences["Citadel"], 0.3)
        self.assertTrue(any("circuit_breaker=kill" in f for f in r.risk_flags))

    def test_negative_sharpe_tightens_all_confidences(self):
        r_healthy = self._run(fundamentals_context={}, strategy_health={"sharpe_30d": 1.0})
        r_losing = self._run(fundamentals_context={}, strategy_health={"sharpe_30d": -1.0})
        # All personas should have lower (or equal) confidence when losing
        for agent in ["Buffett", "Graham", "Bridgewater", "Citadel", "Renaissance"]:
            self.assertLessEqual(
                r_losing.confidences[agent], r_healthy.confidences[agent] + 0.01,
                f"{agent}: losing-should-be-<= healthy"
            )

    def test_combined_fundamentals_and_health(self):
        """Going concern + losing streak should produce strong HOLD signal."""
        r = self._run(
            fundamentals_context={
                "has_data": True,
                "summary_text": "[10-K] GOING_CONCERN",
                "filings": [{"form_type": "10-K", "summary": {
                    "going_concern": True, "material_weakness": True,
                    "moat_signals": [], "moat_concerns": ["fraud", "liquidity"],
                }}],
                "risk_flags": ["10-K: going_concern flag", "10-K: material_weakness flag"],
            },
            strategy_health={
                "sharpe_30d": -1.2, "sharpe_90d": -0.4,
                "max_dd_pct": 0.12, "cb_state": "halt", "vix_value": 25.0,
            },
        )
        # Should not be BUY
        self.assertNotEqual(r.consensus, "BUY")
        self.assertNotEqual(r.consensus, "STRONG_BUY")
        # Citadel forced to HOLD by CB
        self.assertEqual(r.votes["Citadel"], "HOLD")
        # Graham likely SELL with going_concern
        self.assertIn(r.votes["Graham"], ["SELL", "HOLD"])


# ── P1-1b: Fundamentals RAG tests (chunking only — no live DB) ──────


class TestFundamentalsRAGChunking(unittest.TestCase):
    """RAG module — pure chunking logic (no I/O)."""

    def test_chunk_short_markdown_returns_one_chunk(self):
        from signals.fundamentals_rag import _chunk_markdown
        md = "Short filing, less than 2000 chars."
        chunks = _chunk_markdown(md, form_type="10-K")
        self.assertEqual(len(chunks), 1)

    def test_chunk_8k_returns_full(self):
        from signals.fundamentals_rag import _chunk_markdown
        chunks = _chunk_markdown("Item 2.02", form_type="8-K")
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0]["section"], "full")

    def test_chunk_10k_finds_sections(self):
        from signals.fundamentals_rag import _chunk_markdown
        # Use long enough markdown to bypass the short-circuit
        md = """# Item 1. Business

Apple makes iPhones and Macs and services and software. """ + ("X" * 2000) + """

# Item 1A. Risk Factors

Supply chain concentration in China. """ + ("Y" * 2000) + """

# Item 7. Management's Discussion

Revenue grew 12% YoY. """ + ("Z" * 2000)
        chunks = _chunk_markdown(md, form_type="10-K")
        sections = {c["section"] for c in chunks}
        self.assertIn("business", sections)
        self.assertIn("risk_factors", sections)
        self.assertIn("mda", sections)

    def test_chunk_long_section_splits_with_overlap(self):
        from signals.fundamentals_rag import _chunk_markdown
        long_business = "# Item 1. Business\n\n" + ("X" * 5000)
        chunks = _chunk_markdown(long_business, form_type="10-K")
        self.assertGreater(len(chunks), 1)
        # Each chunk should respect the max
        for c in chunks:
            self.assertLessEqual(len(c["text"]), 2200)  # 2000 + some slack

    def test_query_returns_empty_when_disabled(self):
        from signals.fundamentals_rag import query_fundamentals
        # Default FUNDAMENTALS_RAG_ENABLED=false; should return [] without trying
        result = query_fundamentals("AAPL", "test")
        self.assertEqual(result, [])


# ── Runner ───────────────────────────────────────────────────────────


if __name__ == "__main__":
    unittest.main(verbosity=2)
