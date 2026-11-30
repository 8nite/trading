"""Tests for the shadow-only Jev provider — architecture TBD (JEV shadow).

Covers:
  - JEV_ENABLED=0 default → call_jev is a no-op (zero network)
  - Question validation rejects malformed input without network
  - Mocked 200 parses answers + usage; free model costs 0
  - Free-model failure falls back to paid; total failure → None
  - Paid answers carry the $0.042/M-input cost estimate

No live network: requests.post is mocked in every test.
"""
import os
import sys
import unittest
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from signals.agents import llm_router
from signals.agents.llm_router import (
    JevProvider,
    call_jev,
    reset_jev_provider,
    validate_jev_questions,
)

GOOD_Q = {
    "p_up": {"type": "noul", "instructions": "Close up?"},
    "action": {"type": "choice", "instructions": "Action?",
               "criteria": {"CALL": "up", "HOLD": "out"}},
}


def _mock_resp(status=200, payload=None):
    m = MagicMock()
    m.status_code = status
    m.json.return_value = payload if payload is not None else {}
    m.text = str(payload)[:150]
    return m


JEV_OK = {"model": "jev-1.13-free",
          "answers": {"p_up": {"type": "noul", "noul": 0.48}},
          "usage": {"input_tokens": 396, "output_tokens": 57}}


class TestJevValidation(unittest.TestCase):
    def test_good_questions_pass(self):
        self.assertIsNone(validate_jev_questions(GOOD_Q))

    def test_empty_rejected(self):
        self.assertIsNotNone(validate_jev_questions({}))
        self.assertIsNotNone(validate_jev_questions([]))

    def test_unknown_type_rejected(self):
        self.assertIsNotNone(validate_jev_questions(
            {"q": {"type": "essay", "instructions": "x"}}))

    def test_choice_needs_criteria_dict(self):
        self.assertIsNotNone(validate_jev_questions(
            {"q": {"type": "choice", "instructions": "x"}}))

    def test_score_needs_criteria_list(self):
        self.assertIsNotNone(validate_jev_questions(
            {"q": {"type": "score", "instructions": "x",
                   "criteria": {"a": "b"}}}))


class TestJevProvider(unittest.TestCase):
    def test_disabled_by_default_no_network(self):
        with patch.dict(os.environ, {"JEV_ENABLED": "0"}):
            with patch("signals.agents.llm_router.requests.post") as post:
                self.assertIsNone(call_jev("s", GOOD_Q, agent="t"))
                post.assert_not_called()

    def test_invalid_questions_no_network(self):
        with patch.dict(os.environ, {"JEV_ENABLED": "1"}):
            reset_jev_provider()
            with patch("signals.agents.llm_router.requests.post") as post:
                self.assertIsNone(call_jev("s", {}, agent="t"))
                post.assert_not_called()
            reset_jev_provider()

    def test_free_success_zero_cost(self):
        with patch("signals.agents.llm_router.requests.post",
                   return_value=_mock_resp(200, JEV_OK)):
            r = JevProvider().call("state", GOOD_Q, timeout=5)
            self.assertIsNotNone(r)
            self.assertEqual(r.answers["p_up"]["noul"], 0.48)
            self.assertEqual(r.cost_usd, 0.0)
            self.assertEqual(r.tokens_in, 396)

    def test_free_fails_falls_back_to_paid(self):
        paid = {"model": "jev-1.13", "answers": {"a": 1},
                "usage": {"input_tokens": 1_000_000, "output_tokens": 10}}
        posts = []
        def fake_post(*a, **k):
            posts.append(k["json"]["model"])
            if len(posts) == 1:
                return _mock_resp(500, {})
            return _mock_resp(200, paid)
        with patch("signals.agents.llm_router.requests.post", side_effect=fake_post):
            r = JevProvider().call("state", GOOD_Q, timeout=5)
            self.assertIsNotNone(r)
            self.assertEqual(posts, ["jev-1.13-free", "jev-1.13"])
            self.assertAlmostEqual(r.cost_usd, 0.042)

    def test_total_failure_returns_none(self):
        with patch("signals.agents.llm_router.requests.post",
                   side_effect=Exception("down")):
            self.assertIsNone(JevProvider().call("state", GOOD_Q, timeout=5))

    def test_call_jev_logs_and_returns_answers(self):
        with patch.dict(os.environ, {"JEV_ENABLED": "1"}):
            reset_jev_provider()
            with patch("signals.agents.llm_router.requests.post",
                       return_value=_mock_resp(200, JEV_OK)):
                with patch.object(llm_router, "get_collection") as gc:
                    ans = call_jev("state", GOOD_Q, agent="t-agent")
                    self.assertEqual(ans["p_up"]["noul"], 0.48)
                    doc = gc.return_value.insert_one.call_args[0][0]
                    self.assertEqual(doc["agent"], "t-agent")
                    self.assertTrue(doc["success"])
            reset_jev_provider()


if __name__ == "__main__":
    unittest.main()
