"""Tests for the Jev news pre-filter shadow. No live network."""
import os
import sys
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from signals import jev_news_shadow as jn


def test_parse_answers_accepts_valid():
    ans = {"benefit": {"type": "noul", "noul": 0.77},
           "direction": {"type": "choice", "choice": "benefit"}}
    assert jn.parse_answers(ans) == (0.77, "benefit")


def test_parse_answers_rejects_garbage():
    assert jn.parse_answers({}) == (None, None)
    assert jn.parse_answers({"benefit": {"noul": 9}, "direction": {"choice": "benefit"}}) == (None, None)
    assert jn.parse_answers({"benefit": {"noul": 0.5}, "direction": {"choice": "MOON"}}) == (None, None)
    assert jn.parse_answers({"benefit": {"noul": "high"}, "direction": {"choice": "harm"}}) == (None, None)


def test_build_state_clips_and_names_ticker():
    arts = [{"id": "a1", "ticker": "SPY", "title": "t" * 300, "summary": "s" * 900}]
    state = jn.build_state("SPY", arts)
    assert "SPY" in state and "a1" in state and len(state) < 2000


def _doc(ticker="SPY", direction="benefit", noul=0.77, date="2026-11-05"):
    return {"_id": f"{date}:{ticker}", "ticker": ticker,
            "jev_direction": direction, "jev_noul": noul}


def test_collect_stores_covered_skiips_bare_and_abstains():
    arts = [{"id": "a1", "ticker": "SPY", "title": "t", "summary": "s"}]
    good = {"benefit": {"noul": 0.8}, "direction": {"choice": "benefit", "confidence": 0.9}}
    stored = {}

    def fake_col(name):
        m = MagicMock()
        if name == "jev_news_shadow":
            m.update_one.side_effect = lambda f, u, upsert=False: stored.update({f["_id"]: u["$set"]})
        return m

    with patch("signals.jev_news_shadow._col", side_effect=fake_col), \
         patch("signals.news_benefit.get_universe", return_value=["SPY", "BARE", "DOWN"]), \
         patch("signals.news_benefit.get_fresh_articles", return_value=arts), \
         patch("signals.jev_news_shadow.call_jev",
               side_effect=lambda state, q, agent="": good if "SPY" in state else None):
        out = jn.collect("2026-11-05")
    assert out["stored"] == 1 and out["skipped"] == 2
    assert stored["2026-11-05:SPY"]["jev_direction"] == "benefit"


def test_compare_table_math():
    jrows = [{"horizon": "T+1", "direction_correct": True, "jev_noul": 0.8},
             {"horizon": "T+1", "direction_correct": False, "jev_noul": 0.5},
             {"horizon": "T+5", "direction_correct": True, "jev_noul": 0.9}]
    lrows = [{"horizon": "T+1", "direction_correct": True}]

    def fake_col(name):
        m = MagicMock()
        m.find.return_value = jrows if "jev" in name else lrows
        return m

    with patch("signals.jev_news_shadow._col", side_effect=fake_col):
        out = jn.compare()
    assert out["jev"]["T+1"] == {"n": 2, "hits": 1, "hit_rate": 0.5}
    assert out["jev"]["T+5"] == {"n": 1, "hits": 1, "hit_rate": 1.0}
    assert out["llm"]["T+1"]["hit_rate"] == 1.0
    assert out["llm"]["T+5"] == {"n": 0, "hits": 0, "hit_rate": None}
    assert out["jev_high_conviction"] == {"n": 2, "hits": 2, "hit_rate": 1.0}
    assert out["jev_total_n"] == 3


def test_backfill_skips_weekends_and_anchors_windows():
    seen = []
    with patch("signals.jev_news_shadow.collect",
               side_effect=lambda ds, since=None, closes_cache=None: seen.append((ds, since)) or {"stored": 1}), \
         patch("signals.jev_news_shadow.resolve",
               side_effect=lambda ds, closes_cache=None: {"resolved": 1, "skipped": 0}):
        out = jn.backfill("2026-10-23", "2026-10-26")  # Fri..Mon
    dates = [d for d, _ in seen]
    assert dates == ["2026-10-23", "2026-10-26"], dates
    from datetime import date as date_cls, timedelta as td
    assert all(s.hour == 22 and s.date() == date_cls.fromisoformat(d) - td(days=1)
               for d, s in seen)
    assert len(out["dates"]) == 2


def test_resolve_labels_both_horizons_and_skips_immature():
    rows = [_doc()]
    saved = {}

    def fake_col(name):
        m = MagicMock()
        if name == "jev_news_shadow":
            m.find.return_value = rows
        else:
            m.update_one.side_effect = lambda f, u, upsert=False: saved.update({f["_id"]: u["$set"]})
        return m

    closes = [("2026-11-01", 100.0), ("2026-11-05", 100.0),
              ("2026-11-06", 101.0), ("2026-11-07", 101.0)]
    with patch("signals.jev_news_shadow._col", side_effect=fake_col), \
         patch("signals.news_benefit._closes", return_value=closes):
        out = jn.resolve("2026-11-05")
    assert out["resolved"] == 1 and out["skipped"] == 1  # T+1 hit, T+5 immature
    assert saved["2026-11-05:SPY:T+1"]["direction_correct"] is True
    assert saved["2026-11-05:SPY:T+1"]["realized_return_bps"] == 100.0
