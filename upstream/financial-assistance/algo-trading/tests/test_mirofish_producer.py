"""Offline FM MiroFish producer/status wiring tests (no network or secrets)."""
import copy
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

SCRIPT_DIR = Path(__file__).resolve().parents[2] / "scripts" / "mirofish"
sys.path.insert(0, str(SCRIPT_DIR))
import fm_snapshot  # noqa: E402
import fm_mirofish_forecast as runner  # noqa: E402
with patch.dict(os.environ, {"INGEST_API_KEY": "test-key"}):
    import fm_mirofish_status as status  # noqa: E402


class Cursor(list):
    def sort(self, key, direction=None):
        keys = key if isinstance(key, list) else [(key, direction or 1)]
        for field, order in reversed(keys):
            super().sort(key=lambda d: (d.get(field) is not None,
                                        str(d.get(field)) if isinstance(d.get(field), datetime)
                                        else d.get(field)),
                         reverse=order == -1)
        return self

    def limit(self, n):
        return Cursor(self[:n])


class Collection:
    def __init__(self, docs=()):
        self.docs = copy.deepcopy(list(docs))
        self.last_query = None

    def find(self, query):
        self.last_query = query
        return Cursor(copy.deepcopy(self.docs))


def _article(**overrides):
    row = {
        "article_id": "a1", "ticker": "AAPL", "additional_tickers": [],
        "title": "Fresh relevant FM headline", "summary": "Point-in-time summary",
        "source": "Fixture Wire", "url": "https://example.invalid/a1",
        "published_at": datetime(2026, 11, 25, 20, 0, tzinfo=timezone.utc),
        "first_seen_at": datetime(2026, 11, 25, 20, 5, tzinfo=timezone.utc),
    }
    row.update(overrides)
    return row


def _headline():
    raw = _article()
    return {
        "article_id": raw["article_id"], "title": raw["title"],
        "summary": raw["summary"], "source": raw["source"], "url": raw["url"],
        "tickers": ["AAPL"], "published_at": raw["published_at"].isoformat(),
        "first_seen_at": raw["first_seen_at"].isoformat(),
        "provenance": "mongodb:news_articles",
    }


def _series():
    dates = [(datetime(2026, 11, 25, tzinfo=timezone.utc) - timedelta(days=i)).date().isoformat()
             for i in range(70, 0, -1)]
    dates[-1] = "2026-11-25"
    return {
        "SPY": {"symbol": "SPY", "dates": dates,
                "closes": [100 + i / 10 for i in range(70)], "volumes": [1_000_000] * 70,
                "source_meta": {"last_raw_bar_date": "2026-11-25", "last_close_is_nan": False}},
        "VIX": {"symbol": "^VIX", "dates": dates[-2:], "closes": [15.0, 15.2],
                "volumes": [1, 1], "source_meta": {}},
        "DXY": {"symbol": "DX-Y.NYB", "dates": dates[-2:], "closes": [98.0, 98.1],
                "volumes": [1, 1], "source_meta": {}},
        "US10Y": {"symbol": "^TNX", "dates": dates[-2:], "closes": [42.0, 42.1],
                  "volumes": [1, 1], "source_meta": {}},
    }


def _snap(headlines=None, events=None):
    derived = fm_snapshot.derive(_series(), "2026-11-25")
    return {"session_date": "2026-11-25", "target": "SPY", "derived": derived,
            "series": _series(), "scheduled_events": events or [],
            "headlines": headlines or []}


def test_headlines_use_relevant_universe_and_strict_cutoff(monkeypatch):
    candidates = Collection([{"ticker": "AAPL", "fundamental_score": 1.0}])
    fresh = _article()
    rows = [
        fresh,
        _article(article_id="stale", published_at=datetime(2026, 11, 24, 19, 0, tzinfo=timezone.utc)),
        _article(article_id="future", published_at=datetime(2026, 11, 25, 22, 0, tzinfo=timezone.utc)),
        _article(article_id="seen-late", first_seen_at=datetime(2026, 11, 25, 22, 0, tzinfo=timezone.utc)),
        _article(article_id="irrelevant", ticker="TSLA"),
        _article(article_id="naive", published_at=datetime(2026, 11, 25, 20, 0)),
        _article(article_id="no-seen", first_seen_at=None),
    ]
    news = Collection(rows)
    monkeypatch.setattr(fm_snapshot, "_mongo_collection",
                        lambda name: candidates if name == "candidates" else news)

    headlines = fm_snapshot.fetch_headlines("2026-11-25")

    assert [h["article_id"] for h in headlines] == ["a1"]
    assert headlines[0]["source"] == "Fixture Wire"
    assert headlines[0]["published_at"] == "2026-11-25T20:00:00+00:00"
    assert headlines[0]["first_seen_at"] == "2026-11-25T20:05:00+00:00"
    assert headlines[0]["provenance"] == "mongodb:news_articles"
    assert candidates.last_query["eligible"] == {"$ne": False}
    assert news.last_query["$and"][1]["published_at"]["$lte"] == \
        datetime(2026, 11, 25, 21, 30, tzinfo=timezone.utc)


def test_headline_archive_failure_preserves_empty_fallback(monkeypatch):
    def unavailable(name):
        raise RuntimeError("mongo unavailable")
    monkeypatch.setattr(fm_snapshot, "_mongo_collection", unavailable)
    assert fm_snapshot.fetch_headlines("2026-11-25") == []


def test_snapshot_calendar_has_no_weekday_fallback(monkeypatch):
    monkeypatch.setattr(fm_snapshot, "exchange_open_dates", lambda *a, **k: None)
    assert fm_snapshot.is_trading_session("2026-11-25") is False
    with pytest.raises(fm_snapshot.SnapshotError, match="calendar unavailable"):
        fm_snapshot.cutoff_check(datetime(2026, 11, 25, 17, 0))
    monkeypatch.setattr(fm_snapshot, "NY", None)
    with pytest.raises(fm_snapshot.SnapshotError, match="timezone unavailable"):
        fm_snapshot.ny_now()


def test_build_snapshot_wires_fresh_headlines_with_provenance(monkeypatch):
    monkeypatch.setattr(fm_snapshot, "ny_now",
                        lambda: datetime(2026, 11, 25, 17, 0, tzinfo=ZoneInfo("America/New_York")))
    monkeypatch.setattr(fm_snapshot, "is_trading_session", lambda day: day == "2026-11-25")
    monkeypatch.setattr(fm_snapshot, "fetch_series", _series)
    monkeypatch.setattr(fm_snapshot, "fetch_events", lambda: [])
    monkeypatch.setattr(fm_snapshot, "fetch_headlines", lambda day: [_headline()])

    snap = fm_snapshot.build_snapshot("2026-11-25")

    assert snap["headlines"][0]["provenance"] == "mongodb:news_articles"
    assert snap["sources"]["headlines"]["lookback_hours"] == 24
    assert snap["sources"]["headlines"]["cutoff"] == "16:30 America/New_York"


def test_canonical_seed_includes_headline_source_and_timestamps():
    headline = _headline()
    seed = runner.canonical_seed(_snap([headline])).decode()
    assert "Fresh relevant FM headline" in seed
    assert "Fixture Wire" in seed
    assert "2026-11-25T20:00:00+00:00" in seed
    assert "mongodb:news_articles" in seed


def test_thin_seed_keeps_snapshot_derived_entities_without_inventing_news():
    seed = runner.canonical_seed(_snap()).decode()
    assert "Seeded instrument and participant universe" in seed
    assert "snapshot-derived, no news source" in seed
    assert "Fresh relevant FM headline" not in seed


def test_final_forecast_digest_receives_headlines(monkeypatch):
    captured = {}

    def fake_synthesis(prompt, timeout):
        captured["prompt"] = prompt
        return {"horizons": {}}, {}

    monkeypatch.setattr(runner, "_post_synthesis", fake_synthesis)
    monkeypatch.setattr(runner, "remaining", lambda: 600)
    snap = _snap([_headline()])
    runner.final_forecast(snap, "d" * 64, "report")
    assert "Fresh relevant FM headline" in captured["prompt"]
    assert "Fixture Wire" in captured["prompt"]


def test_calendar_outage_is_failure_not_clean_holiday_skip(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "FM_STATE", str(tmp_path))
    monkeypatch.setattr(runner, "ENABLED", True)
    monkeypatch.setattr(runner, "DRYRUN", False)
    monkeypatch.setattr(sys, "argv", ["runner", "--session-date", "2026-11-25"])
    monkeypatch.setattr(runner, "gateway_usage", lambda: {"date": "2026-11-25"})

    def unavailable(*a, **k):
        raise fm_snapshot.SnapshotError(
            "market closed or NYSE calendar unavailable (2026-11-25) — skipping")

    monkeypatch.setattr(fm_snapshot, "load_or_build", unavailable)
    monkeypatch.setattr(runner, "push_dashboard", lambda record: True)
    monkeypatch.setattr(runner, "run_mirofish", lambda *a, **k: pytest.fail("inference reached"))
    assert runner.main() == 1


def test_guard_env_override_wins_without_api(monkeypatch):
    monkeypatch.setenv("FM_MIROFISH_ENABLED", "true")
    monkeypatch.setattr(status, "get_json", lambda *a, **k: pytest.fail("API must not be called"))
    assert status.guard_enabled_now() is True
    monkeypatch.setenv("FM_MIROFISH_ENABLED", "0")
    assert status.guard_enabled_now() is False


@pytest.mark.parametrize("job,expected", [
    ({"enabled": True, "commandPreview": "env FM_MIROFISH_ENABLED=1 /bin/bash fm-mirofish-cron.sh"}, True),
    ({"enabled": True, "commandPreview": "python fm_mirofish_forecast.py --session-date 2026-11-25"}, True),
    ({"enabled": False, "commandPreview": "python fm_mirofish_forecast.py"}, False),
    ({"enabled": True, "commandPreview": "python unrelated.py"}, False),
])
def test_guard_uses_enabled_ai_manager_job_state(monkeypatch, job, expected):
    monkeypatch.delenv("FM_MIROFISH_ENABLED", raising=False)
    monkeypatch.setenv("AI_MANAGER_URL", "http://manager.invalid")
    seen = []

    def fake_get(url, timeout=5):
        seen.append(url)
        return [job]

    monkeypatch.setattr(status, "get_json", fake_get)
    assert status.guard_enabled_now() is expected
    assert seen == ["http://manager.invalid/api/cronjobs"]


def test_guard_api_failure_and_commented_crontab_do_not_arm(monkeypatch):
    monkeypatch.delenv("FM_MIROFISH_ENABLED", raising=False)
    monkeypatch.setattr(status, "get_json", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    assert status.guard_enabled_now() is False


@pytest.mark.parametrize("detail", [
    "upstream quota/resource code 1113 (insufficient balance — recharge needed)",
    "opencode-go quota/auth failure (insufficient balance)",
    "opencode-quota: unauthorized",
    "authentication failed",
])
def test_quota_detection_recognizes_current_and_legacy_failures(detail):
    assert status.quota_auth_failure(detail) is True


def test_generic_429_is_not_mislabeled_as_quota():
    assert status.quota_auth_failure("hard-stopped: upstream HTTP 429") is False


def test_gateway_surfaces_opencode_quota_block(monkeypatch):
    health = {"caps": {"requests": 250, "input": 1_000_000, "output": 1_000_000},
              "requests": 0, "input_tokens": 0, "output_tokens": 0,
              "ready": False, "ready_detail": "opencode-go quota/auth failure (unauthorized)"}
    monkeypatch.setattr(status, "get_json", lambda url: health)
    service = status.probe("glm-gateway", status.check_gateway)
    assert service["up"] is True
    assert service["ready"] is False
    assert service["quota_auth_blocked"] is True
    assert "QUOTA/AUTH BLOCKED" in service["detail"]
