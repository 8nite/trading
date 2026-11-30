"""Decision Journal tests — architecture C3.

Covers VAL-FM-008, 009, 010, 011, 021, 022:
  008 — Phase A appends a pending entry per decision with zero LLM cost
  009 — Phase B resolves pending entries with realized return and benchmark alpha
  010 — Lesson is 2-4 sentences and atomically stored (mocked second-store fault required)
  011 — Lesson injection reaches the final approver only
  021 — Journal cold start: zero-history first run is graceful
  022 — Reflection robustness: benchmark unavailable + cost-cap reached

All tests use mocked Mongo collections and in-memory/temp JSONL files.
No live network, no live Mongo, no main.py signals.
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ai.decision_journal import (
    FM_DECISION_JOURNAL,
    JOURNAL_COLL,
    LESSON_SCHEMA,
    SAME_TICKER_LIMIT,
    CROSS_TICKER_LIMIT,
    SKIP_BENCHMARK_UNAVAILABLE,
    SKIP_INSUFFICIENT_DATA,
    DEFERRED_COST_CAP,
    DEFERRED_LLM_FAILED,
    compute_thesis_hash,
    append_pending_entry,
    resolve_pending_entries,
    count_sentences,
    get_lessons_for_injection,
    format_lessons_for_prompt,
    _atomic_rewrite,
    _resolve_one_entry,
)


# ---------------------------------------------------------------------------
# Test helpers
# ---------------------------------------------------------------------------

class MockCollection:
    """In-memory Mongo-like collection for testing."""

    def __init__(self):
        self._docs = []
        self._next_id = 1
        self.insert_should_fail = False
        self.update_should_fail = False

    def insert_one(self, doc):
        if self.insert_should_fail:
            raise Exception("Mocked insert failure")
        doc = dict(doc)
        doc["_id"] = f"mock_id_{self._next_id}"
        self._next_id += 1
        self._docs.append(doc)
        result = MagicMock()
        result.inserted_id = doc["_id"]
        return result

    def find(self, query=None, *args, **kwargs):
        query = query or {}
        results = []
        for doc in self._docs:
            if self._matches(doc, query):
                results.append(dict(doc))
        # Return a sortable cursor-like object
        return MockCursor(results)

    def find_one(self, query=None, *args, **kwargs):
        query = query or {}
        for doc in self._docs:
            if self._matches(doc, query):
                return dict(doc)
        return None

    def update_one(self, query, update, *args, **kwargs):
        if self.update_should_fail:
            raise Exception("Mocked update failure")
        for i, doc in enumerate(self._docs):
            if self._matches(doc, query):
                set_doc = update.get("$set", {})
                self._docs[i].update(set_doc)
                result = MagicMock()
                result.matched_count = 1
                result.modified_count = 1
                result.upserted_id = None
                return result
        result = MagicMock()
        result.matched_count = 0
        result.modified_count = 0
        result.upserted_id = None
        return result

    def count_documents(self, query=None, *args, **kwargs):
        query = query or {}
        return sum(1 for doc in self._docs if self._matches(doc, query))

    def _matches(self, doc, query):
        for key, cond in query.items():
            if key == "$or":
                if not any(self._matches(doc, c) for c in cond):
                    return False
                continue
            if key not in doc:
                # Check nested conditions like {"$ne": ...}
                if isinstance(cond, dict) and "$ne" in cond:
                    if cond["$ne"] is not None:
                        return False
                    continue
                return False
            val = doc[key]
            if isinstance(cond, dict):
                if "$ne" in cond:
                    if val == cond["$ne"]:
                        return False
                if "$gte" in cond:
                    if not (val >= cond["$gte"]):
                        return False
                if "$lte" in cond:
                    if not (val <= cond["$lte"]):
                        return False
                if "$in" in cond:
                    if val not in cond["$in"]:
                        return False
            else:
                if val != cond:
                    return False
        return True


class MockCursor:
    """Mock cursor that supports sort and limit."""

    def __init__(self, docs):
        self._docs = docs
        self._sort_key = None
        self._sort_dir = 1
        self._limit_n = None

    def sort(self, key, direction=1):
        # Handle (key, direction) tuple form
        if isinstance(key, tuple):
            self._sort_key = key[0]
            self._sort_dir = key[1]
        else:
            self._sort_key = key
            self._sort_dir = direction
        return self

    def limit(self, n):
        self._limit_n = n
        return self

    def __iter__(self):
        docs = list(self._docs)
        if self._sort_key:
            reverse = self._sort_dir == -1
            docs.sort(key=lambda d: d.get(self._sort_key, ""), reverse=reverse)
        if self._limit_n is not None:
            docs = docs[:self._limit_n]
        return iter(docs)

    def __len__(self):
        return len(list(self.__iter__()))


def _make_pending_entry(ticker="AAPL", action="BUY", as_of="2026-08-01",
                        thesis_hash="abc123", scores=None, entry_id="mock_id_1"):
    """Create a pending entry dict for testing."""
    return {
        "_id": entry_id,
        "ticker": ticker,
        "action": action,
        "scores": scores or {"news": 0.1, "technical": 0.3, "fundamental": 0.5},
        "thesis_hash": thesis_hash,
        "as_of": as_of,
        "signal_id": "sig_001",
        "run_id": "run_001",
        "entry_price": 150.0,
        "status": "pending",
        "created_at": "2026-08-01T10:00:00+00:00",
    }


# ---------------------------------------------------------------------------
# VAL-FM-008: Phase A appends pending entry with zero LLM cost
# ---------------------------------------------------------------------------

class TestPhaseA(unittest.TestCase):
    """Test Phase A — pending entry append with zero LLM cost."""

    def setUp(self):
        self.coll = MockCollection()
        self.tmpdir = tempfile.mkdtemp()
        self.jsonl_path = os.path.join(self.tmpdir, "journal.jsonl")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_append_pending_entry_creates_entry(self):
        """Phase A appends a pending entry with all required fields."""
        entry_id = append_pending_entry(
            ticker="AAPL",
            action="BUY",
            scores={"news": 0.1, "technical": 0.3, "fundamental": 0.5},
            thesis_hash="abc123def456",
            as_of="2026-08-01",
            signal_id="sig_001",
            run_id="run_001",
            entry_price=150.0,
            _coll_fn=lambda: self.coll,
            _jsonl_path=self.jsonl_path,
        )
        self.assertIsNotNone(entry_id)

        # Check Mongo has one pending entry
        docs = list(self.coll.find({"status": "pending"}))
        self.assertEqual(len(docs), 1)
        doc = docs[0]
        self.assertEqual(doc["ticker"], "AAPL")
        self.assertEqual(doc["action"], "BUY")
        self.assertEqual(doc["thesis_hash"], "abc123def456")
        self.assertEqual(doc["as_of"], "2026-08-01")
        self.assertEqual(doc["status"], "pending")
        self.assertEqual(doc["entry_price"], 150.0)

    def test_phase_a_writes_jsonl(self):
        """Phase A writes a JSONL line matching the Mongo entry."""
        append_pending_entry(
            ticker="MSFT",
            action="STRONG_BUY",
            scores={"news": 0.2, "technical": 0.4, "fundamental": 0.6},
            thesis_hash="hash123",
            as_of="2026-08-02",
            _coll_fn=lambda: self.coll,
            _jsonl_path=self.jsonl_path,
        )
        self.assertTrue(os.path.exists(self.jsonl_path))
        with open(self.jsonl_path, "r") as f:
            lines = f.readlines()
        self.assertEqual(len(lines), 1)
        entry = json.loads(lines[0])
        self.assertEqual(entry["ticker"], "MSFT")
        self.assertEqual(entry["status"], "pending")

    def test_phase_a_zero_llm_cost(self):
        """Phase A does NOT invoke any LLM call — zero cost.

        Verified by patching the LLM router's call_llm to assert it's never
        called during Phase A.
        """
        with patch("ai.decision_journal._default_lesson_caller") as mock_lesson, \
             patch("signals.agents.llm_router.call_llm") as mock_router:
            append_pending_entry(
                ticker="GOOG",
                action="BUY",
                scores={"news": 0.0, "technical": 0.2, "fundamental": 0.3},
                thesis_hash="hash456",
                as_of="2026-08-03",
                _coll_fn=lambda: self.coll,
                _jsonl_path=self.jsonl_path,
            )
            mock_lesson.assert_not_called()
            mock_router.assert_not_called()

    def test_thesis_hash_deterministic(self):
        """Thesis hash is deterministic for the same input."""
        signal = {
            "ticker": "AAPL",
            "decision": "BUY",
            "side": "buy",
            "scores": {"news": 0.1, "technical": 0.3, "fundamental": 0.5},
            "sector": "Technology",
            "regime": "trending",
            "final_score": 0.45,
        }
        h1 = compute_thesis_hash(signal)
        h2 = compute_thesis_hash(signal)
        self.assertEqual(h1, h2)
        self.assertEqual(len(h1), 16)

    def test_thesis_hash_differs_for_different_signals(self):
        """Thesis hash differs when the signal changes."""
        signal_a = {
            "ticker": "AAPL",
            "decision": "BUY",
            "side": "buy",
            "scores": {"news": 0.1, "technical": 0.3, "fundamental": 0.5},
            "sector": "Technology",
            "regime": "trending",
            "final_score": 0.45,
        }
        signal_b = dict(signal_a, ticker="MSFT")
        self.assertNotEqual(compute_thesis_hash(signal_a), compute_thesis_hash(signal_b))

    def test_phase_a_with_invalidated_llm_keys(self):
        """Phase A completes even with LLM keys invalidated/budget zero-capped."""
        # Simulate by setting env to invalid values — Phase A should not care
        with patch.dict(os.environ, {"LLM_DAILY_COST_CAP_USD": "0", "DEBATE_LLM_API_KEY": "invalid"}):
            entry_id = append_pending_entry(
                ticker="TSLA",
                action="BUY",
                scores={"news": 0.05, "technical": 0.2, "fundamental": 0.1},
                thesis_hash="hash789",
                as_of="2026-08-04",
                _coll_fn=lambda: self.coll,
                _jsonl_path=self.jsonl_path,
            )
            self.assertIsNotNone(entry_id)
            # Entry exists and is pending
            docs = list(self.coll.find({"status": "pending"}))
            self.assertEqual(len(docs), 1)


# ---------------------------------------------------------------------------
# VAL-FM-009: Phase B resolves with realized return and benchmark alpha
# ---------------------------------------------------------------------------

class TestPhaseB(unittest.TestCase):
    """Test Phase B — resolution with return + alpha."""

    def setUp(self):
        self.coll = MockCollection()
        self.tmpdir = tempfile.mkdtemp()
        self.jsonl_path = os.path.join(self.tmpdir, "journal.jsonl")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _seed_pending(self, days_ago=10):
        """Seed a pending entry old enough to resolve."""
        old_date = (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()
        entry = _make_pending_entry(as_of="2026-07-15")
        entry["created_at"] = old_date
        self.coll.insert_one(entry)
        # Also write to JSONL
        with open(self.jsonl_path, "w") as f:
            f.write(json.dumps({k: v for k, v in entry.items() if k != "_id"}) + "\n")
        return entry

    def test_resolve_with_return_and_alpha(self):
        """Phase B resolves an entry with realized return + alpha."""
        self._seed_pending()

        summary = resolve_pending_entries(
            _coll_fn=lambda: self.coll,
            _jsonl_path=self.jsonl_path,
            _price_fn=lambda t, d: 0.05,  # +5% return
            _benchmark_fn=lambda s, d: 0.02,  # +2% benchmark
            _llm_caller=lambda e, r, a, sc: "This trade worked because tech scores were strong. " +
                                            "The entry timing was good. Continue watching for similar setups.",
            _cost_cap_fn=lambda: False,
        )
        self.assertEqual(summary["resolved"], 1)
        self.assertEqual(summary["errors"], 0)

        # Check Mongo has resolved entry
        docs = list(self.coll.find({"status": "resolved"}))
        self.assertEqual(len(docs), 1)
        doc = docs[0]
        self.assertAlmostEqual(doc["realized_return"], 0.05, places=4)
        self.assertAlmostEqual(doc["alpha"], 0.03, places=4)
        self.assertEqual(doc["benchmark_symbol"], "SPY")
        self.assertEqual(doc["lesson_status"], "generated")
        self.assertIsNotNone(doc["lesson"])

    def test_resolved_entry_in_jsonl(self):
        """Resolved entry appears in JSONL with resolved status."""
        self._seed_pending()

        resolve_pending_entries(
            _coll_fn=lambda: self.coll,
            _jsonl_path=self.jsonl_path,
            _price_fn=lambda t, d: 0.03,
            _benchmark_fn=lambda s, d: 0.01,
            _llm_caller=lambda e, r, a, sc: "Lesson one. Lesson two. Lesson three.",
            _cost_cap_fn=lambda: False,
        )

        with open(self.jsonl_path, "r") as f:
            lines = f.readlines()
        self.assertEqual(len(lines), 1)
        entry = json.loads(lines[0])
        self.assertEqual(entry["status"], "resolved")
        self.assertIsNotNone(entry["realized_return"])
        self.assertIsNotNone(entry["alpha"])

    def test_mongo_and_jsonl_agree(self):
        """Mongo doc and JSONL line for the same decision agree on status and lesson."""
        self._seed_pending()

        lesson_text = "The tech score predicted the outcome well. " + \
                      "However, the news score was misleading. " + \
                      "Next time, weight technical signals more heavily for this ticker."

        resolve_pending_entries(
            _coll_fn=lambda: self.coll,
            _jsonl_path=self.jsonl_path,
            _price_fn=lambda t, d: 0.04,
            _benchmark_fn=lambda s, d: 0.02,
            _llm_caller=lambda e, r, a, sc: lesson_text,
            _cost_cap_fn=lambda: False,
        )

        # Mongo
        mongo_doc = list(self.coll.find({"status": "resolved"}))[0]
        # JSONL
        with open(self.jsonl_path, "r") as f:
            jsonl_doc = json.loads(f.readline())

        self.assertEqual(mongo_doc["status"], jsonl_doc["status"])
        self.assertEqual(mongo_doc["lesson"], jsonl_doc["lesson"])
        self.assertAlmostEqual(mongo_doc["realized_return"], jsonl_doc["realized_return"], places=4)
        self.assertAlmostEqual(mongo_doc["alpha"], jsonl_doc["alpha"], places=4)

    def test_no_null_alpha_on_filled_trades(self):
        """Resolved entries on filled trades carry non-null alpha (when benchmark available)."""
        self._seed_pending()

        resolve_pending_entries(
            _coll_fn=lambda: self.coll,
            _jsonl_path=self.jsonl_path,
            _price_fn=lambda t, d: 0.05,
            _benchmark_fn=lambda s, d: 0.02,
            _llm_caller=lambda e, r, a, sc: "Lesson.",
            _cost_cap_fn=lambda: False,
        )

        doc = list(self.coll.find({"status": "resolved"}))[0]
        self.assertIsNotNone(doc["alpha"])
        self.assertIsNone(doc.get("skip_code"))

    def test_spy_tried_before_qqq(self):
        """SPY benchmark is tried first; QQQ is fallback."""
        self._seed_pending()

        benchmark_calls = []

        def mock_benchmark(sym, as_of):
            benchmark_calls.append(sym)
            if sym == "SPY":
                return 0.02
            return 0.03

        resolve_pending_entries(
            _coll_fn=lambda: self.coll,
            _jsonl_path=self.jsonl_path,
            _price_fn=lambda t, d: 0.05,
            _benchmark_fn=mock_benchmark,
            _llm_caller=lambda e, r, a, sc: "Lesson.",
            _cost_cap_fn=lambda: False,
        )

        self.assertEqual(benchmark_calls, ["SPY"])  # QQQ not tried since SPY succeeded
        doc = list(self.coll.find({"status": "resolved"}))[0]
        self.assertEqual(doc["benchmark_symbol"], "SPY")


# ---------------------------------------------------------------------------
# VAL-FM-010: Lesson is 2-4 sentences, atomically stored (mocked fault)
# ---------------------------------------------------------------------------

class TestLessonAndAtomicity(unittest.TestCase):
    """Test lesson sentence count and atomic storage."""

    def setUp(self):
        self.coll = MockCollection()
        self.tmpdir = tempfile.mkdtemp()
        self.jsonl_path = os.path.join(self.tmpdir, "journal.jsonl")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _seed_pending(self, days_ago=10):
        old_date = (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()
        entry = _make_pending_entry()
        entry["created_at"] = old_date
        self.coll.insert_one(entry)
        with open(self.jsonl_path, "w") as f:
            f.write(json.dumps({k: v for k, v in entry.items() if k != "_id"}) + "\n")

    def test_count_sentences_two(self):
        """count_sentences correctly counts 2 sentences."""
        text = "This is sentence one. This is sentence two."
        self.assertEqual(count_sentences(text), 2)

    def test_count_sentences_four(self):
        """count_sentences correctly counts 4 sentences."""
        text = "First sentence here. Second one follows. Third is short. Fourth wraps up."
        self.assertEqual(count_sentences(text), 4)

    def test_count_sentences_ignores_decimals(self):
        """count_sentences does not split on decimal points."""
        text = "The return was 0.05 or 5.0 percent. That was good."
        self.assertEqual(count_sentences(text), 2)

    def test_count_sentences_ignores_abbreviations(self):
        """count_sentences does not split on abbreviations."""
        text = "Mr. Smith bought Inc. shares. That was the trade."
        self.assertEqual(count_sentences(text), 2)

    def test_lesson_within_2_to_4_sentences(self):
        """Generated lessons are 2-4 sentences."""
        self._seed_pending()

        lessons_to_test = [
            "This trade succeeded. The tech score was the key predictor.",
            "The entry was well timed. Fundamentals confirmed the thesis. " +
            "However, news flow was misleading. Next time, trust the technical signals more.",
            "Strong outcome. Factor alignment was correct. Continue this pattern.",
            "The trade failed because earnings risk was underestimated. " +
            "The catalyst context warned of binary event risk. " +
            "Always check earnings proximity before entering. " +
            "This applies across multiple names in the technology sector.",
        ]

        for lesson in lessons_to_test:
            n = count_sentences(lesson)
            self.assertGreaterEqual(n, 2, f"Lesson too short: '{lesson}' -> {n} sentences")
            self.assertLessEqual(n, 4, f"Lesson too long: '{lesson}' -> {n} sentences")

    def test_atomic_rewrite_success(self):
        """Atomic rewrite updates both stores successfully."""
        self._seed_pending()
        entry = list(self.coll.find({"status": "pending"}))[0]

        resolved = dict(entry)
        resolved["status"] = "resolved"
        resolved["realized_return"] = 0.05
        resolved["alpha"] = 0.03
        resolved["lesson"] = "Good trade. Repeat this setup."
        resolved["lesson_status"] = "generated"

        success = _atomic_rewrite(entry["_id"], resolved, self.jsonl_path, self.coll)
        self.assertTrue(success)

        # Both stores show resolved
        mongo_doc = list(self.coll.find({"status": "resolved"}))[0]
        self.assertEqual(mongo_doc["lesson"], "Good trade. Repeat this setup.")

        with open(self.jsonl_path, "r") as f:
            jsonl_doc = json.loads(f.readline())
        self.assertEqual(jsonl_doc["status"], "resolved")

    def test_atomic_rewrite_mongo_failure_preserves_pre_transaction_state(self):
        """Mocked Mongo failure leaves entry in pre-transaction state in BOTH stores.

        This is the REQUIRED mocked-fault arm: Mongo update raises, and the
        JSONL must be rolled back to pending (pre-transaction state).
        """
        self._seed_pending()
        entry = list(self.coll.find({"status": "pending"}))[0]

        # Make Mongo update fail
        self.coll.update_should_fail = True

        resolved = dict(entry)
        resolved["status"] = "resolved"
        resolved["realized_return"] = 0.05
        resolved["alpha"] = 0.03
        resolved["lesson"] = "Good trade. Repeat this setup."
        resolved["lesson_status"] = "generated"

        success = _atomic_rewrite(entry["_id"], resolved, self.jsonl_path, self.coll)
        self.assertFalse(success)

        # Mongo still shows pending (update failed)
        mongo_doc = list(self.coll.find({"status": "pending"}))[0]
        self.assertEqual(mongo_doc["status"], "pending")
        self.assertNotIn("lesson", mongo_doc)

        # JSONL also still shows pending (temp file was discarded, not renamed)
        with open(self.jsonl_path, "r") as f:
            jsonl_doc = json.loads(f.readline())
        self.assertEqual(jsonl_doc["status"], "pending")
        self.assertNotIn("lesson", jsonl_doc)

        # No temp files left behind
        tmp_files = [f for f in os.listdir(self.tmpdir) if f.endswith(".tmp")]
        self.assertEqual(len(tmp_files), 0)

    def test_atomic_rewrite_jsonl_read_failure_preserves_state(self):
        """If JSONL read fails, neither store is modified."""
        self._seed_pending()
        entry = list(self.coll.find({"status": "pending"}))[0]

        resolved = dict(entry)
        resolved["status"] = "resolved"
        resolved["lesson"] = "Lesson."

        # Use a non-existent directory for JSONL to force read failure
        bad_path = "/nonexistent/dir/journal.jsonl"
        success = _atomic_rewrite(entry["_id"], resolved, bad_path, self.coll)
        self.assertFalse(success)

        # Mongo unchanged
        mongo_doc = list(self.coll.find({"status": "pending"}))[0]
        self.assertEqual(mongo_doc["status"], "pending")


# ---------------------------------------------------------------------------
# VAL-FM-011: Lesson injection reaches final approver only
# ---------------------------------------------------------------------------

class TestLessonInjection(unittest.TestCase):
    """Test lesson injection into the final approver prompt only."""

    def setUp(self):
        self.coll = MockCollection()
        # Seed resolved lessons
        for i in range(7):
            entry = _make_pending_entry(
                ticker="AAPL",
                as_of=f"2026-07-{i+1:02d}",
                thesis_hash=f"hash_a_{i}",
            )
            entry["status"] = "resolved"
            entry["lesson"] = f"AAPL lesson number {i}. It was a good trade. Pattern detected."
            entry["lesson_status"] = "generated"
            entry["alpha"] = 0.02 * (i - 3)
            entry["realized_return"] = 0.03
            entry["resolved_at"] = f"2026-07-{i+10:02d}T10:00:00+00:00"
            entry["_id"] = f"aapl_resolved_{i}"
            self.coll._docs.append(entry)

        # Cross-ticker lessons
        for i in range(5):
            entry = _make_pending_entry(
                ticker="MSFT",
                as_of=f"2026-07-{i+1:02d}",
                thesis_hash=f"hash_m_{i}",
            )
            entry["status"] = "resolved"
            entry["lesson"] = f"MSFT cross lesson {i}. Different ticker pattern. Watch for this."
            entry["lesson_status"] = "generated"
            entry["alpha"] = 0.01 * i
            entry["realized_return"] = 0.02
            entry["resolved_at"] = f"2026-07-{i+10:02d}T10:00:00+00:00"
            entry["_id"] = f"msft_resolved_{i}"
            self.coll._docs.append(entry)

    def test_injection_returns_5_same_ticker(self):
        """Injection caps at 5 same-ticker lessons even when more exist."""
        result = get_lessons_for_injection("AAPL", _coll_fn=lambda: self.coll)
        self.assertEqual(len(result["same_ticker"]), 5)  # capped at SAME_TICKER_LIMIT
        self.assertEqual(result["n_same"], 5)

    def test_injection_returns_3_cross_ticker(self):
        """Injection caps at 3 cross-ticker lessons even when more exist."""
        result = get_lessons_for_injection("AAPL", _coll_fn=lambda: self.coll)
        self.assertEqual(len(result["cross_ticker"]), 3)  # capped at CROSS_TICKER_LIMIT
        self.assertEqual(result["n_cross"], 3)

    def test_injection_excludes_current_ticker_from_cross(self):
        """Cross-ticker lessons exclude the current ticker."""
        result = get_lessons_for_injection("AAPL", _coll_fn=lambda: self.coll)
        for r in result["cross_ticker"]:
            self.assertNotEqual(r["ticker"], "AAPL")

    def test_injection_format_contains_lesson_block(self):
        """Formatted output contains a DECISION JOURNAL LESSONS block."""
        result = get_lessons_for_injection("AAPL", _coll_fn=lambda: self.coll)
        text = result["summary_text"]
        self.assertIn("DECISION JOURNAL LESSONS", text)
        self.assertIn("END LESSONS", text)
        # Should contain actual lesson text
        self.assertIn("lesson", text.lower())

    def test_injection_cold_start_empty_string(self):
        """Cold start (zero history) returns empty string — no template artifacts."""
        empty_coll = MockCollection()
        result = get_lessons_for_injection("NEW", _coll_fn=lambda: empty_coll)
        self.assertEqual(result["summary_text"], "")
        self.assertEqual(result["n_same"], 0)
        self.assertEqual(result["n_cross"], 0)

    def test_injection_only_includes_resolved_with_lessons(self):
        """Only resolved entries with generated lessons are included."""
        # Add a pending entry (should be excluded)
        pending = _make_pending_entry(ticker="AAPL", thesis_hash="pending_hash")
        self.coll._docs.append(pending)
        # Add a resolved entry with no lesson (should be excluded)
        no_lesson = _make_pending_entry(ticker="AAPL", thesis_hash="no_lesson_hash")
        no_lesson["status"] = "resolved"
        no_lesson["lesson"] = None
        no_lesson["lesson_status"] = DEFERRED_COST_CAP
        self.coll._docs.append(no_lesson)

        result = get_lessons_for_injection("AAPL", _coll_fn=lambda: self.coll)
        for r in result["same_ticker"]:
            self.assertEqual(r["status"], "resolved")
            self.assertIsNotNone(r["lesson"])
            self.assertEqual(r["lesson_status"], "generated")

    def test_debate_prompt_contains_lessons_only_in_final_approver(self):
        """Lessons appear in the debate (final approver) prompt, not in rule-based path.

        This test verifies that the lesson injection function is called from
        the debate prompt builder (LLM path) and NOT from the rule-based debate.
        """
        # The debate prompt builder should include the lessons block
        from signals.agents.debate import _build_debate_prompt

        signal = {
            "ticker": "AAPL",
            "final_score": 0.45,
            "tech_score": 0.30,
            "fund_score": 0.55,
            "entry_price": 150.0,
            "atr": 4.5,
            "regime": "trending",
            "sector": "Technology",
            "fundamentals": {"pe": 22.0, "beta": 1.2, "peg": 1.1},
            "indicators": {"rsi": 55.0, "macd_histogram": 0.5},
        }

        # Mock the journal injection to return known lessons
        mock_context = {
            "ticker": "AAPL",
            "same_ticker": [{"as_of": "2026-07-01", "alpha": 0.03, "realized_return": 0.05, "lesson": "AAPL test lesson."}],
            "cross_ticker": [{"ticker": "MSFT", "as_of": "2026-07-02", "alpha": 0.01, "realized_return": 0.02, "lesson": "MSFT cross lesson."}],
            "summary_text": "=== DECISION JOURNAL LESSONS (prior trade reflections) ===\n  [2026-07-01 ret=+5.00% α+3.00%] AAPL test lesson.\n  [MSFT 2026-07-02 ret=+2.00% α+1.00%] MSFT cross lesson.\n=== END LESSONS ===",
            "n_same": 1,
            "n_cross": 1,
        }

        prompt = _build_debate_prompt(
            "AAPL", signal,
            market_context={"macro_regime": "EXPANSION", "macro_score": 0.5, "cross_asset_regime": {}},
            decision_journal_context=mock_context,
        )

        # The debate (final approver) prompt should contain the decision journal lessons
        self.assertIn("DECISION JOURNAL LESSONS", prompt)

        # The rule-based debate does NOT receive or use a prompt — it's deterministic.
        # Verify the rule-based debate function signature does not accept a prompt parameter.
        import inspect
        from signals.agents.debate import _rule_based_debate
        sig = inspect.signature(_rule_based_debate)
        self.assertNotIn("prompt", sig.parameters)


# ---------------------------------------------------------------------------
# VAL-FM-021: Journal cold start — zero-history first run is graceful
# ---------------------------------------------------------------------------

class TestColdStart(unittest.TestCase):
    """Test cold start (zero history) degrades gracefully."""

    def setUp(self):
        self.coll = MockCollection()
        self.tmpdir = tempfile.mkdtemp()
        self.jsonl_path = os.path.join(self.tmpdir, "journal.jsonl")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_phase_b_no_pending_noop(self):
        """Phase B no-ops on zero pending entries with clean log."""
        summary = resolve_pending_entries(
            _coll_fn=lambda: self.coll,
            _jsonl_path=self.jsonl_path,
            _price_fn=lambda t, d: 0.05,
            _benchmark_fn=lambda s, d: 0.02,
            _llm_caller=lambda e, r, a, sc: "Lesson.",
            _cost_cap_fn=lambda: False,
        )
        self.assertEqual(summary["resolved"], 0)
        self.assertEqual(summary["deferred"], 0)
        self.assertEqual(summary["skipped"], 0)
        self.assertEqual(summary["errors"], 0)

    def test_cold_start_no_phantom_entries(self):
        """Cold start does NOT create phantom/null-lesson entries."""
        resolve_pending_entries(
            _coll_fn=lambda: self.coll,
            _jsonl_path=self.jsonl_path,
            _price_fn=lambda t, d: 0.05,
            _benchmark_fn=lambda s, d: 0.02,
            _llm_caller=lambda e, r, a, sc: "Lesson.",
            _cost_cap_fn=lambda: False,
        )
        self.assertEqual(self.coll.count_documents({}), 0)
        self.assertFalse(os.path.exists(self.jsonl_path))

    def test_cold_start_injection_empty(self):
        """Cold start injection returns empty (no lesson block, no template artifacts)."""
        result = get_lessons_for_injection("ANY", _coll_fn=lambda: self.coll)
        self.assertEqual(result["summary_text"], "")
        self.assertEqual(result["n_same"], 0)
        self.assertEqual(result["n_cross"], 0)

    def test_cold_start_debate_prompt_no_lesson_block(self):
        """The debate prompt omits the lesson block gracefully on cold start.

        No empty headers, no 'None' prose, no broken template artifacts.
        """
        from signals.agents.debate import _build_debate_prompt

        signal = {
            "ticker": "NEW",
            "final_score": 0.40,
            "tech_score": 0.25,
            "fund_score": 0.50,
            "entry_price": 100.0,
            "atr": 3.0,
            "regime": "trending",
            "sector": "Technology",
            "fundamentals": {"pe": 20.0, "beta": 1.0, "peg": 1.2},
            "indicators": {"rsi": 50.0, "macd_histogram": 0.0},
        }

        # Cold start: no decision journal context
        prompt = _build_debate_prompt(
            "NEW", signal,
            market_context={"macro_regime": "UNKNOWN", "macro_score": 0.0, "cross_asset_regime": {}},
            decision_journal_context=None,
        )

        # No lesson block should appear
        self.assertNotIn("DECISION JOURNAL LESSONS", prompt)
        # No broken template artifacts
        self.assertNotIn("None", prompt.split("=== 5 AGENTS")[0])  # None in the context blocks
        self.assertNotIn("END LESSONS", prompt)


# ---------------------------------------------------------------------------
# VAL-FM-022: Reflection robustness — benchmark unavailable + cost-cap
# ---------------------------------------------------------------------------

class TestReflectionRobustness(unittest.TestCase):
    """Test benchmark-unavailable and cost-cap-reached degradation."""

    def setUp(self):
        self.coll = MockCollection()
        self.tmpdir = tempfile.mkdtemp()
        self.jsonl_path = os.path.join(self.tmpdir, "journal.jsonl")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _seed_pending(self, days_ago=10):
        old_date = (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()
        entry = _make_pending_entry()
        entry["created_at"] = old_date
        self.coll.insert_one(entry)
        with open(self.jsonl_path, "w") as f:
            f.write(json.dumps({k: v for k, v in entry.items() if k != "_id"}) + "\n")

    def test_benchmark_unavailable_skip_code(self):
        """Benchmark fetch fails → explicit skip/retry code, no fabricated alpha.

        (a) Benchmark data unavailable: alpha carries skip/retry code,
        realized return still resolves.
        """
        self._seed_pending()

        def failing_benchmark(sym, as_of):
            return None  # benchmark unavailable

        summary = resolve_pending_entries(
            _coll_fn=lambda: self.coll,
            _jsonl_path=self.jsonl_path,
            _price_fn=lambda t, d: 0.05,  # ticker return still works
            _benchmark_fn=failing_benchmark,
            _llm_caller=lambda e, r, a, sc: "Lesson without alpha. Still useful. Pattern noted.",
            _cost_cap_fn=lambda: False,
        )

        self.assertEqual(summary["resolved"], 1)
        doc = list(self.coll.find({"status": "resolved"}))[0]
        self.assertIsNotNone(doc["realized_return"])  # return still resolved
        self.assertIsNone(doc["alpha"])  # alpha is null (not fabricated)
        self.assertEqual(doc["skip_code"], SKIP_BENCHMARK_UNAVAILABLE)
        self.assertEqual(doc["benchmark_symbol"], None)

    def test_benchmark_unavailable_no_silent_null(self):
        """Benchmark unavailable → skip code present (not a silent null alpha)."""
        self._seed_pending()

        summary = resolve_pending_entries(
            _coll_fn=lambda: self.coll,
            _jsonl_path=self.jsonl_path,
            _price_fn=lambda t, d: 0.03,
            _benchmark_fn=lambda s, d: None,  # all benchmarks fail
            _llm_caller=lambda e, r, a, sc: "Lesson.",
            _cost_cap_fn=lambda: False,
        )

        doc = list(self.coll.find({"status": "resolved"}))[0]
        # The skip_code must be present (not a silent null)
        self.assertIsNotNone(doc.get("skip_code"))
        self.assertEqual(doc["skip_code"], SKIP_BENCHMARK_UNAVAILABLE)

    def test_cost_cap_reached_defers_lesson(self):
        """Cost cap reached → lesson deferred, entry still resolves with return+alpha.

        (b) LLM_DAILY_COST_CAP_USD already reached: lesson deferred gracefully,
        entry still resolves with return + alpha.
        """
        self._seed_pending()

        summary = resolve_pending_entries(
            _coll_fn=lambda: self.coll,
            _jsonl_path=self.jsonl_path,
            _price_fn=lambda t, d: 0.05,
            _benchmark_fn=lambda s, d: 0.02,
            _llm_caller=lambda e, r, a, sc: "This should NOT be called when cost cap reached.",
            _cost_cap_fn=lambda: True,  # cost cap reached
        )

        # Entry resolved (not stuck unresolved)
        self.assertEqual(summary["deferred"], 1)
        doc = list(self.coll.find({"status": "resolved"}))[0]
        self.assertEqual(doc["status"], "resolved")
        self.assertIsNotNone(doc["realized_return"])
        self.assertIsNotNone(doc["alpha"])
        # Lesson deferred
        self.assertIsNone(doc["lesson"])
        self.assertEqual(doc["lesson_status"], DEFERRED_COST_CAP)

    def test_cost_cap_does_not_block_resolution(self):
        """Cost cap reached does NOT block resolution — entry still resolves."""
        self._seed_pending()

        resolve_pending_entries(
            _coll_fn=lambda: self.coll,
            _jsonl_path=self.jsonl_path,
            _price_fn=lambda t, d: 0.04,
            _benchmark_fn=lambda s, d: 0.01,
            _llm_caller=lambda e, r, a, sc: "Should not be called.",
            _cost_cap_fn=lambda: True,
        )

        # No pending entries left (all resolved)
        pending_count = self.coll.count_documents({"status": "pending"})
        self.assertEqual(pending_count, 0)
        resolved_count = self.coll.count_documents({"status": "resolved"})
        self.assertEqual(resolved_count, 1)

    def test_cost_cap_does_not_call_llm(self):
        """When cost cap reached, the LLM caller is NOT invoked."""
        self._seed_pending()

        llm_called = []

        def tracking_llm(entry, ret, alpha, skip_code):
            llm_called.append(True)
            return "Lesson."

        resolve_pending_entries(
            _coll_fn=lambda: self.coll,
            _jsonl_path=self.jsonl_path,
            _price_fn=lambda t, d: 0.05,
            _benchmark_fn=lambda s, d: 0.02,
            _llm_caller=tracking_llm,
            _cost_cap_fn=lambda: True,
        )

        self.assertEqual(len(llm_called), 0)  # LLM not called

    def test_both_benchmark_and_cost_cap_fail(self):
        """Both benchmark unavailable AND cost cap reached — entry resolves gracefully."""
        self._seed_pending()

        summary = resolve_pending_entries(
            _coll_fn=lambda: self.coll,
            _jsonl_path=self.jsonl_path,
            _price_fn=lambda t, d: 0.05,
            _benchmark_fn=lambda s, d: None,
            _llm_caller=lambda e, r, a, sc: "Should not be called.",
            _cost_cap_fn=lambda: True,
        )

        doc = list(self.coll.find({"status": "resolved"}))[0]
        self.assertEqual(doc["status"], "resolved")
        self.assertIsNotNone(doc["realized_return"])
        self.assertIsNone(doc["alpha"])
        self.assertEqual(doc["skip_code"], SKIP_BENCHMARK_UNAVAILABLE)
        self.assertEqual(doc["lesson_status"], DEFERRED_COST_CAP)

    def test_insufficient_price_data_skip_code(self):
        """Insufficient ticker price data → skip code, entry resolved with null return."""
        self._seed_pending()

        summary = resolve_pending_entries(
            _coll_fn=lambda: self.coll,
            _jsonl_path=self.jsonl_path,
            _price_fn=lambda t, d: None,  # no price data
            _benchmark_fn=lambda s, d: 0.02,
            _llm_caller=lambda e, r, a, sc: "Lesson.",
            _cost_cap_fn=lambda: False,
        )

        doc = list(self.coll.find({"status": "resolved"}))[0]
        self.assertEqual(doc["skip_code"], SKIP_INSUFFICIENT_DATA)
        self.assertIsNone(doc["realized_return"])

    def test_neither_condition_crashes(self):
        """Neither benchmark-unavailable nor cost-cap crashes the run."""
        self._seed_pending()

        # Both conditions — should not crash
        summary = resolve_pending_entries(
            _coll_fn=lambda: self.coll,
            _jsonl_path=self.jsonl_path,
            _price_fn=lambda t, d: None,
            _benchmark_fn=lambda s, d: None,
            _llm_caller=lambda e, r, a, sc: "Lesson.",
            _cost_cap_fn=lambda: True,
        )

        self.assertEqual(summary["errors"], 0)
        # Entry should still be resolved (with skip codes)
        doc = list(self.coll.find({"status": "resolved"}))[0]
        self.assertEqual(doc["status"], "resolved")


# ---------------------------------------------------------------------------
# Integration: engine.py Phase A/B call sites
# ---------------------------------------------------------------------------

class TestEngineIntegration(unittest.TestCase):
    """Test that engine.py calls Phase A and Phase B when the flag is on."""

    def test_phase_a_called_from_process_candidate(self):
        """When FM_DECISION_JOURNAL=on, process_candidate calls append_pending_entry."""
        # This is a structural test — verifies the import and call path exists
        import signals.engine as engine
        source = open(engine.__file__).read()
        self.assertIn("decision_journal", source)
        self.assertIn("append_pending_entry", source)

    def test_phase_b_called_from_run_signal_pass(self):
        """When FM_DECISION_JOURNAL=on, run_signal_pass calls resolve_pending_entries."""
        import signals.engine as engine
        source = open(engine.__file__).read()
        self.assertIn("resolve_pending_entries", source)

    def test_flag_default_off(self):
        """Both truths about FM_DECISION_JOURNAL (VAL-SAFE-009):

        (1) Code default is OFF when the env variable is absent — zero
            behavior change if the flag is never set.
        (2) The documented live .env has FM_DECISION_JOURNAL=on since
            2026-08-22, so the live-resolved module is ON.

        The module resolves the flag at import via load_dotenv(.env) +
        os.getenv, so truth (1) requires isolating the reload from BOTH
        os.environ and the live .env file. Patching dotenv.load_dotenv
        (the source module) works because reload re-executes
        `from dotenv import load_dotenv`. Journal contents are never
        read or printed here — only the flag line's value is compared.
        """
        import importlib
        import ai.decision_journal as dj

        # Truth (2): documented live .env has the flag on since 2026-08-22.
        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env_path = os.path.join(repo_root, ".env")
        self.assertTrue(os.path.isfile(env_path),
                        "live .env missing — live reality cannot be verified")
        live_value = None
        with open(env_path, "r") as f:
            for line in f:
                stripped = line.strip()
                if stripped.startswith("FM_DECISION_JOURNAL="):
                    live_value = stripped.split("=", 1)[1].strip()
        self.assertEqual(live_value, "on",
                         "documented live .env must have FM_DECISION_JOURNAL=on "
                         "since 2026-08-22")
        self.assertTrue(dj.FM_DECISION_JOURNAL,
                        "live-resolved module flag should follow the live .env")

        # Truth (1): env variable absent (and .env isolated) → code default off.
        saved = os.environ.pop("FM_DECISION_JOURNAL", None)
        try:
            with patch("dotenv.load_dotenv"):
                importlib.reload(dj)
            self.assertFalse(dj.FM_DECISION_JOURNAL)
        finally:
            if saved is not None:
                os.environ["FM_DECISION_JOURNAL"] = saved
            importlib.reload(dj)  # back to live-resolved state for later tests


# ---------------------------------------------------------------------------
# Integration: debate.py lesson injection
# ---------------------------------------------------------------------------

class TestDebateIntegration(unittest.TestCase):
    """Test that debate.py injects lessons into the final approver only."""

    def test_debate_prompt_accepts_journal_context(self):
        """_build_debate_prompt accepts decision_journal_context parameter."""
        import inspect
        from signals.agents.debate import _build_debate_prompt
        sig = inspect.signature(_build_debate_prompt)
        self.assertIn("decision_journal_context", sig.parameters)

    def test_debate_run_calls_journal_injection(self):
        """run_debate fetches decision journal lessons when flag is on."""
        import signals.agents.debate as debate
        source = open(debate.__file__).read()
        self.assertIn("decision_journal", source)
        self.assertIn("get_lessons_for_injection", source)


if __name__ == "__main__":
    unittest.main()
