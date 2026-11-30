from signals import news_benefit as nb


def item(**overrides):
    fields = dict(ticker="META", direction="benefit", magnitude=0.7,
                  horizon="T+1", reason="Muse adoption lifts ad spend outlook",
                  invalidation="Muse rollout paused", article_ids=["a1"])
    fields.update(overrides)
    return fields


def test_valid_item_passes_both_sides():
    uni = {"META", "NVDA"}
    for direction in ("benefit", "harm"):
        errors, doc = nb.validate_item(item(direction=direction), uni, "2026-10-09")
        assert errors == []
        assert doc["_id"] == "2026-10-09:META"
        assert doc["direction"] == direction


def test_outside_universe_rejected():
    errors, doc = nb.validate_item(item(ticker="XYZ"), {"META"}, "2026-10-09")
    assert doc is None
    assert any("universe" in e for e in errors)


def test_execution_shaped_fields_rejected():
    for key in ("shares", "qty", "order", "market_buy", "exec", "shell"):
        errors, doc = nb.validate_item(item(**{key: 1}), {"META"}, "2026-10-09")
        assert doc is None, key
        assert any("not allowed" in e for e in errors)


def test_bounds_enforced():
    uni = {"META"}
    assert nb.validate_item(item(magnitude=1.5), uni, "2026-10-09")[1] is None
    assert nb.validate_item(item(direction="neutral"), uni, "2026-10-09")[1] is None
    assert nb.validate_item(item(horizon="T+20"), uni, "2026-10-09")[1] is None
    assert nb.validate_item(item(reason=""), uni, "2026-10-09")[1] is None
    assert nb.validate_item(item(reason="x" * 141), uni, "2026-10-09")[1] is None
    assert nb.validate_item(item(article_ids=["a"] * 9), uni, "2026-10-09")[1] is None


def test_payload_dedupes_tickers_and_caps_items():
    uni = {"META"}
    errors, docs = nb.validate_payload(
        {"items": [item(), item(direction="harm")]}, uni, "2026-10-09")
    assert len(docs) == 1 and any("duplicate" in e for e in errors)
    errors, docs = nb.validate_payload({"items": "nope"}, uni, "2026-10-09")
    assert docs == []
    big = {"items": [dict(item(ticker=f"T{i}")) for i in range(51)]}
    errors, docs = nb.validate_payload(big, {f"T{i}" for i in range(51)}, "2026-10-09")
    assert docs == [] and any("capped" in e for e in errors)


def test_direction_correct_is_sign_match():
    assert nb.direction_correct("benefit", 10.0)
    assert nb.direction_correct("harm", -10.0)
    assert not nb.direction_correct("benefit", -1.0)
    assert not nb.direction_correct("harm", 1.0)
    assert not nb.direction_correct("benefit", 0.0)


def test_analyzer_input_truncates():
    payload = nb.build_analyzer_input(
        "2026-10-09", ["meta", "nvda"],
        [{"article_id": "x", "ticker": "meta", "title": "t\nline",
          "summary": "s", "source": "y", "published_at": "2026-10-09"}] * 30)
    assert payload["universe"] == ["META", "NVDA"]
    assert len(payload["articles"]) == nb.ARTICLE_LIMIT
    assert "\n" not in payload["articles"][0]["title"]
