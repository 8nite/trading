"""normalize_live_book: wire order -> walk-compatible touch-first order.

2026-10-24 the first live shakedown REJECTED 6/6 while paper filled
100%: get_order_book returns wire order (asks descending / bids
ascending) but walk_book breaks on the first level past the limit,
so it walked zero levels on every token. normalize_live_book is the
seam; these tests pin orientation, units, and object tolerance.
"""
import pytest

from engine import live_exec as le


def _wire_book():
    # Raw wire shape: probability-price strings, asks descending,
    # bids ascending (py-clob-client OrderBookSummary.__dict__).
    # Ladder tops (0.99 ask) sit above any sane pilot limit — the
    # raw order breaks walk_book on the first level.
    return {"asks": [{"price": "0.99", "size": "4"},
                     {"price": "0.52", "size": "10"},
                     {"price": "0.50", "size": "2"}],
            "bids": [{"price": "0.46", "size": "7"},
                     {"price": "0.48", "size": "10"}]}


def test_normalize_orientations_and_touch():
    norm = le.normalize_live_book(_wire_book())
    assert [l["price"] for l in norm["asks"]] == [0.50, 0.52, 0.99]
    assert [l["price"] for l in norm["bids"]] == [0.48, 0.46]
    assert norm["ask_size"] == 2 and norm["bid_size"] == 10
    assert (norm["best_ask_cents"], norm["best_ask_size"]) == (50.0, 2)
    assert (norm["best_bid_cents"], norm["best_bid_size"]) == (48.0, 10)


def test_normalize_tolerates_objects_and_drops_empties():
    class Lvl:
        def __init__(self, price, size):
            self.price = price
            self.size = size

    raw = {"asks": [Lvl("0.52", "10"), Lvl("0.50", "0"), Lvl(None, "3")],
           "bids": []}
    norm = le.normalize_live_book(raw)
    assert [l["price"] for l in norm["asks"]] == [0.52]
    assert norm["ask_size"] == 10 and norm["bid_size"] is None


def test_walk_after_normalize_finds_depth():
    norm = le.normalize_live_book(_wire_book())
    walk = le.LiveExecutor.walk_book(norm, "BUY", 5, 52)
    assert walk["shortfall"] == 0 and walk["avg_cents"] == 51.2
    walk = le.LiveExecutor.walk_book(norm, "SELL", 5, 48)
    assert walk["shortfall"] == 0
    # Canonical walker now sorts either wire orientation; normalization still
    # supplies stable touch fields and object/dict tolerance.
    assert le.LiveExecutor.walk_book(_wire_book(), "BUY", 5, 52)[
        "shortfall"] == 0


def test_touch_prefers_explicit_keys():
    assert le._touch({"ask_size": 4, "asks": [{"size": 99}]}, "asks") == 4
    assert le._touch({"asks": [{"size": 99}]}, "asks") == 99  # legacy path
    assert le._touch({}, "asks") is None
